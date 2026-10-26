"""Сценарии: клипы прогона — удаление, дорезка («+ Ещё клип») и замена.

Те же три запроса шлёт frontend/src/legacy.js: commitClipDelete
(DELETE /api/jobs/{id}/clips/{ключ}), requestClipOps с путём `/clips` («+ Ещё
клип», выбор момента) и requestClipReplace («Заменить»). Сторона — M.

Правило набора (§5.4): на маршрут один успех и по эталону на каждый код
отказа, который воспроизводится без внешних сервисов. Образец для следующих
модулей: функции-запросы наверху, затем сценарии — по одному на ответ.
"""
from .engine import scenario, skipped, volatile

AREA = "clips"
DELETE = "DELETE /api/jobs/{job_id}/clips/{key}"
ADD = "POST /api/jobs/{job_id}/clips"
REPLACE = "POST /api/jobs/{job_id}/clips/{key}/replace"

volatile("op-id", r"[0-9a-f]{12}", keys=("id",), under="ops",
         what="id операции дорезки (ops[].id): 12 случайных hex-символов")

# Подмены мира, которые видит каждый сценарий (см. world.py): задача в очередь не
# уходит — воркера нет, дорезка остаётся queued. Остальное — настоящие база и код.
QUEUE_NOTE = "Очередь подменена: дорезка остаётся в статусе queued, воркер не запускается."
LOCAL_MODE = ("501 `local_mode` отдаётся только без базы (локальный режим), а эталоны "
              "снимаются в сервисном режиме (§1.4): там store.service_mode() всегда верно.")


# --- запросы ----------------------------------------------------------------------
# `who` — клиент: по умолчанию владелец прогона; w.guest, w.other.client и
# w.unverified.client — гость, чужой человек и человек без подтверждённой почты.

def delete(w, run, key="uid-c1", who=None):
    return (who or w.owner.client).delete(f"/api/jobs/{run.id}/clips/{key}")


def add(w, run, who=None, **body):
    return (who or w.owner.client).post(f"/api/jobs/{run.id}/clips", json=body)


def replace(w, run, key="uid-c1", who=None, **body):
    return (who or w.owner.client).post(f"/api/jobs/{run.id}/clips/{key}/replace", json=body)


def accepted(answer):
    """Подготовка сценария: промежуточный запрос обязан пройти, иначе эталон был бы о другом."""
    if answer.status_code not in (202, 204):
        raise RuntimeError(f"подготовка не удалась: {answer.status_code} {answer.text}")
    return answer


# --- состояния прогона, на которых набор клипов менять нельзя ------------------------

STATES = {
    "run_active": (lambda w: w.run(status="running"),
                   "Прогон ещё идёт: его итог пишется целиком в конце, правка сейчас потерялась бы."),
    "comparison": (lambda w: w.run(result={"comparison": {"comparison_id": "x"}}),
                   "Слепое сравнение: оценка идёт по всему показанному набору сразу."),
    "union": (lambda w: w.run(result={"ranking_groups": {"mode": "chat_ml_union"}}),
              "Режим двух топов: клипы можно только удалять."),
    "single_clip": (lambda w: w.run(params={"mode": "clip"}),
                    "Нарезка готового Twitch Clip: других моментов у записи нет."),
}


def refusals(route, call, names, extra=""):
    """Отказ 409 по состоянию прогона: по сценарию на каждое имя из STATES."""
    for name in names:
        build, why = STATES[name]

        @scenario(route, name, 409, code=name, area=AREA, notes=(why + " " + extra).strip())
        def _refusal(w, build=build, call=call):
            return call(w, build(w))


# --- DELETE /api/jobs/{job_id}/clips/{key} ------------------------------------------------

@scenario(DELETE, "ok", 204, area=AREA,
          notes="Клип удалён вместе с файлами; тела нет. Хранилища (S3) в снятии нет: файлы только на диске.")
def delete_ok(w):
    return delete(w, w.run())


@scenario(DELETE, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def delete_unauthorized(w):
    return delete(w, w.run(), who=w.guest)


@scenario(DELETE, "not_found", 404, code="not_found", area=AREA,
          notes="Чужой прогон неотличим от несуществующего: тот же ответ.")
def delete_not_found(w):
    return delete(w, w.run(), who=w.other.client)


@scenario(DELETE, "clip_not_found", 404, code="clip_not_found", area=AREA,
          notes="Повторное удаление того же клипа (удалён с другой вкладки). legacy.js считает 404 успехом.")
def delete_clip_not_found(w):
    run = w.run()
    accepted(delete(w, run))
    return delete(w, run)


refusals(DELETE, lambda w, run: delete(w, run), ("run_active", "comparison"))


@scenario(DELETE, "clip_busy", 409, code="clip_busy", area=AREA,
          notes="Клип стоит в дорезке на замену (замена принята первым запросом). " + QUEUE_NOTE)
def delete_clip_busy(w):
    run = w.run()
    accepted(replace(w, run, "uid-c1"))
    return delete(w, run, "uid-c1")


@scenario(DELETE, "render_pending", 409, code="render_pending", area=AREA,
          notes="Клип перерисовывается. Подмена: queue.render_touches отвечает «да» — настоящая очередь "
                "перерисовок не заполнялась.")
def delete_render_pending(w):
    from jobs import queue
    with w.patched(queue, "render_touches", lambda *args: True):
        return delete(w, w.run())


# --- POST /api/jobs/{job_id}/clips -----------------------------------------------------------

@scenario(ADD, "ok", 202, area=AREA,
          notes="Два клипа к трём имеющимся (потолок тарифа free — пять). " + QUEUE_NOTE)
def add_ok(w):
    return add(w, w.run(), count=2)


@scenario(ADD, "ok_candidate", 202, area=AREA,
          notes="Момент выбран вручную (панель «Выбрать момент»): тело с candidate_id, операция chosen. "
                + QUEUE_NOTE)
def add_ok_candidate(w):
    return add(w, w.run(), candidate_id="c4")


@scenario(ADD, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def add_unauthorized(w):
    return add(w, w.run(), who=w.guest, count=1)


@scenario(ADD, "email_not_verified", 403, code="email_not_verified", area=AREA,
          notes="Вошёл, но почта не подтверждена: дорезка занимает видеокарту.")
def add_email_not_verified(w):
    return add(w, w.run(), who=w.unverified.client, count=1)


@scenario(ADD, "not_found", 404, code="not_found", area=AREA, notes="Чужой прогон.")
def add_not_found(w):
    return add(w, w.run(), who=w.other.client, count=1)


refusals(ADD, lambda w, run: add(w, run, count=1), ("run_active", "comparison", "union", "single_clip"))


@scenario(ADD, "busy", 409, code="busy", area=AREA,
          notes="У человека идёт другой прогон: активная задача на человека одна (уникальный индекс).")
def add_busy(w):
    run = w.run()
    w.run(status="running")
    return add(w, run, count=1)


@scenario(ADD, "moment_unavailable", 409, code="moment_unavailable", area=AREA,
          notes="Момент c1 уже стоит в наборе.")
def add_moment_unavailable(w):
    return add(w, w.run(), candidate_id="c1")


@scenario(ADD, "candidate_needs_one_clip", 400, code="Выбранный момент — это один клип", area=AREA,
          notes="count больше 1 вместе с candidate_id. detail — строка, не объект.")
def add_candidate_needs_one_clip(w):
    return add(w, w.run(), count=2, candidate_id="c4")


@scenario(ADD, "plan_clips", 402, code="plan_clips", area=AREA,
          notes="Три клипа и ещё три — больше потолка тарифа free (пять). detail — QuotaError.payload().")
def add_plan_clips(w):
    return add(w, w.run(), count=3)


@scenario(ADD, "plan_clip_ops", 402, code="plan_clip_ops", area=AREA,
          notes="В прогоне уже пять добавлений и замен (ops_used) — потолок тарифа free.")
def add_plan_clip_ops(w):
    return add(w, w.run(result={"ops_used": 5}), count=1)


@scenario(ADD, "invalid_body", 422, area=AREA, notes="count меньше единицы: проверка тела pydantic.")
def add_invalid_body(w):
    return add(w, w.run(), count=0)


@scenario(ADD, "rate_limited", 429, code="Слишком часто. Подождите немного и повторите.", area=AREA,
          notes="Счётчик «clip-ops» человека исчерпан (settings.renders_per_hour в час): "
                "заполнен вызовами ratelimit.hit на тот же ключ.")
def add_rate_limited(w):
    limited = w.account("limited")
    w.exhaust(limited, "clip-ops")
    return add(w, w.run(account=limited), who=limited.client, count=1)


@scenario(ADD, "queue_unavailable", 503, code="queue", area=AREA,
          notes="Очередь недоступна: подменённый queue.enqueue отвечает отказом. Дорезка помечена ошибкой.")
def add_queue_unavailable(w):
    w.queue_up = False
    return add(w, w.run(), count=1)


skipped(ADD, "local_mode", LOCAL_MODE)


# --- POST /api/jobs/{job_id}/clips/{key}/replace -----------------------------------------------

@scenario(REPLACE, "ok", 202, area=AREA,
          notes="Заменить клип c1 следующим по силе моментом: тело пустое. " + QUEUE_NOTE)
def replace_ok(w):
    return replace(w, w.run(), "uid-c1")


@scenario(REPLACE, "ok_candidate", 202, area=AREA,
          notes="Замена выбранным моментом c4. " + QUEUE_NOTE)
def replace_ok_candidate(w):
    return replace(w, w.run(), "uid-c1", candidate_id="c4")


@scenario(REPLACE, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def replace_unauthorized(w):
    return replace(w, w.run(), who=w.guest)


@scenario(REPLACE, "email_not_verified", 403, code="email_not_verified", area=AREA,
          notes="Вошёл, но почта не подтверждена.")
def replace_email_not_verified(w):
    return replace(w, w.run(), who=w.unverified.client)


@scenario(REPLACE, "not_found", 404, code="not_found", area=AREA, notes="Чужой прогон.")
def replace_not_found(w):
    return replace(w, w.run(), who=w.other.client)


@scenario(REPLACE, "clip_not_found", 404, code="clip_not_found", area=AREA,
          notes="Клипа с таким ключом в наборе нет.")
def replace_clip_not_found(w):
    return replace(w, w.run(), "nope")


refusals(REPLACE, lambda w, run: replace(w, run), ("run_active", "comparison", "union", "single_clip"))


@scenario(REPLACE, "sequential_replace", 409, code="sequential_replace", area=AREA,
          notes="Режим «подряд»: части не заменяются, дорезаются следующие.")
def replace_sequential(w):
    from .world import candidate
    pool = [{**candidate("p1", 0, 0), "mode": "sequential", "part_number": 1}]
    return replace(w, w.run(("p1",), pool=pool), "uid-p1")


@scenario(REPLACE, "clip_busy", 409, code="clip_busy", area=AREA,
          notes="Этот клип уже стоит в дорезке на замену (второе нажатие). " + QUEUE_NOTE)
def replace_clip_busy(w):
    run = w.run()
    accepted(replace(w, run, "uid-c1"))
    return replace(w, run, "uid-c1")


@scenario(REPLACE, "busy", 409, code="busy", area=AREA,
          notes="У человека идёт другой прогон: активная задача на человека одна.")
def replace_busy(w):
    run = w.run()
    w.run(status="running")
    return replace(w, run, "uid-c1")


@scenario(REPLACE, "moment_unavailable", 409, code="moment_unavailable", area=AREA,
          notes="Выбранный момент c2 уже стоит в наборе.")
def replace_moment_unavailable(w):
    return replace(w, w.run(), "uid-c1", candidate_id="c2")


@scenario(REPLACE, "plan_clip_ops", 402, code="plan_clip_ops", area=AREA,
          notes="В прогоне уже пять добавлений и замен (ops_used) — потолок тарифа free.")
def replace_plan_clip_ops(w):
    return replace(w, w.run(result={"ops_used": 5}), "uid-c1")


@scenario(REPLACE, "invalid_body", 422, area=AREA,
          notes="Лишнее поле в теле: модель запрещает неизвестные поля (extra=forbid).")
def replace_invalid_body(w):
    return replace(w, w.run(), "uid-c1", unknown=1)


@scenario(REPLACE, "rate_limited", 429, code="Слишком часто. Подождите немного и повторите.", area=AREA,
          notes="Счётчик «clip-ops» человека исчерпан: он общий с добавлением клипов.")
def replace_rate_limited(w):
    limited = w.account("limited")
    w.exhaust(limited, "clip-ops")
    return replace(w, w.run(account=limited), "uid-c1", who=limited.client)


@scenario(REPLACE, "queue_unavailable", 503, code="queue", area=AREA,
          notes="Очередь недоступна: подменённый queue.enqueue отвечает отказом.")
def replace_queue_unavailable(w):
    w.queue_up = False
    return replace(w, w.run(), "uid-c1")


skipped(REPLACE, "local_mode", LOCAL_MODE)


# --- GET /api/jobs/{job_id}/moments ------------------------------------------------------
# Панель «Свободные моменты» (legacy.js: loadMoments): моменты пула, которых нет в
# наборе и которые не режутся сейчас.

MOMENTS = "GET /api/jobs/{job_id}/moments"


def moments(w, run, who=None):
    return (who or w.owner.client).get(f"/api/jobs/{run.id}/moments")


@scenario(MOMENTS, "ok", 200, area=AREA,
          notes="Три клипа из восьми моментов: свободны c4–c8.")
def moments_ok(w):
    return moments(w, w.run())


@scenario(MOMENTS, "ok_busy", 200, area=AREA,
          notes="Момент c4 уже режется (дорезка с candidate_id): его в списке нет. " + QUEUE_NOTE)
def moments_ok_busy(w):
    run = w.run()
    accepted(add(w, run, candidate_id="c4"))
    return moments(w, run)


@scenario(MOMENTS, "single_clip", 200, area=AREA,
          notes="Нарезка готового Twitch Clip: других моментов у записи нет, список пуст.")
def moments_single_clip(w):
    return moments(w, w.run(params={"mode": "clip"}))


@scenario(MOMENTS, "not_found", 404, code="not_found", area=AREA, notes="Чужой прогон.")
def moments_not_found(w):
    return moments(w, w.run(), who=w.other.client)


@scenario(MOMENTS, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def moments_unauthorized(w):
    return moments(w, w.run(), who=w.guest)


@scenario(MOMENTS, "comparison", 409, code="comparison", area=AREA,
          notes="Слепое сравнение: набор клипов не меняется, моментов не показываем.")
def moments_comparison(w):
    return moments(w, w.run(result={"comparison": {"comparison_id": "x"}}))


skipped(MOMENTS, "local_mode", LOCAL_MODE)
