"""Прогон в воркере: то, что раньше делал поток внутри веб-процесса.

Здесь живёт вся разница между «инструментом» и «сервисом». Раньше состояние
прогона лежало в словаре веб-процесса: перезапуск сервера — и прогон пропал,
второй пользователь — и он видит чужой журнал. Теперь задача берётся из
очереди, состояние пишется в базу, а то, на что смотрят во время ожидания
(прогресс и журнал), — в Redis.

Что осталось от прежнего устройства и почему это нормально: модульные глобалы
в progress.py. RQ выполняет каждую задачу в отдельном дочернем процессе, так
что «одно состояние на процесс» и «одно состояние на прогон» — это одно и то
же. На Windows (SimpleWorker, без ветвления) процесс общий, но и прогон там
один: это машина разработчика.
"""
import os
import math
import threading
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _path in (BASE_DIR, os.path.join(BASE_DIR, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import progress  # noqa: E402
import timings  # noqa: E402
from api.schemas import JobRequest  # noqa: E402
from config import OUTPUT_DIR  # noqa: E402
from disk_capacity import require_free_disk  # noqa: E402
import blobs  # noqa: E402
from jobs import bus, uploads  # noqa: E402
from obs import failures, journal  # noqa: E402

# Снимок прогресса уходит не чаще двух раз в секунду. set_scan зовётся на
# каждом шаге скана чата — без ограничения это тысячи записей в Redis за
# прогон ради картинки, которая обновляется раз в 1.2 секунды.
PUBLISH_INTERVAL = 0.5
# Ответ «не отменили ли?» кешируется: его спрашивают из горячих циклов, и
# ходить в Redis на каждый вызов нельзя.
CANCEL_CACHE = 0.5
# Как часто воркер отмечается живым. По этой метке сборщик отличает идущий
# прогон от брошенного (см. sweep_stale).
HEARTBEAT_INTERVAL = 30
# Check ownership of the run more often than the DB heartbeat is written.
# A worker can resume after the cleaner has declared it lost.
STATUS_POLL_INTERVAL = 5
# A completed pipeline must have time to persist its result after a brief DB
# outage. RQ's one-hour job timeout remains the outer limit.
FINISH_RETRY_SECONDS = 600


class IncompleteUpload(Exception):
    """Pipeline finished, but one or more clips are unavailable in storage."""

    def __init__(self, result, failed, details, budget_exhausted=False):
        message = ("Клипы не сохранились: лимит хранения исчерпан. "
                   "Минуты возвращены. Удалите старые нарезки и запустите снова."
                   if budget_exhausted else
                   f"Клипы не сохранились: ошибка загрузки {failed} клип(ов). "
                   "Минуты возвращены. Запустите снова.")
        super().__init__(message)
        self.result = result
        self.failed = failed
        self.details = details


class _Publisher:
    """Снимок прогресса в Redis, не чаще PUBLISH_INTERVAL."""

    def __init__(self, job_id):
        self.job_id = job_id
        self.last = 0.0

    def __call__(self, snapshot):
        now = time.monotonic()
        terminal = snapshot.get("stage") in ("done", "error", "cancelled")
        if not terminal and now - self.last < PUBLISH_INTERVAL:
            return
        self.last = now
        bus.publish_progress(self.job_id, snapshot)


class _CancelWatcher:
    """Проверка отмены с коротким кешем."""

    def __init__(self, job_id):
        self.job_id = job_id
        self.checked = 0.0
        self.value = False

    def __call__(self):
        now = time.monotonic()
        if now - self.checked < CANCEL_CACHE:
            return self.value
        self.checked = now
        self.value = bus.is_cancelled(self.job_id)
        return self.value


class _QuotaGate:
    """Резерв минут, как только стала известна длина записи.

    Не влезло в тариф — прогон останавливается тем же путём, что и отмена,
    а отказ запоминается, чтобы итогом стала ошибка с понятным текстом, а не
    «отменено пользователем», которого человек не делал.
    """

    def __init__(self, job_id, user_id, params):
        self.job_id = job_id
        self.user_id = user_id
        self.params = params
        self.refused = ""
        self.failure_kind = "QuotaRefused"
        self.failure_detail = ""
        self.checked = False

    def __call__(self, _title, duration):
        # Длительность приходит один раз, но пайплайн вправе переспросить.
        if self.checked:
            return
        self.checked = True
        try:
            length = float(duration)
        except (TypeError, ValueError, OverflowError):
            length = 0
        if not math.isfinite(length) or length <= 0:
            self.failure_kind = "UnknownDuration"
            self.refused = ("Не удалось определить длительность записи. "
                            "Попробуйте другую ссылку или позже; минуты не списаны.")
            progress.request_cancel()
            return
        from jobs import quota
        try:
            refusal = quota.reserve(self.job_id, self.user_id, length, self.params,
                                    require_running=True)
        except quota.SourceWindowEmpty:
            self.failure_kind = "SourceWindowEmpty"
            self.refused = ("Пропущенные начало и конец не оставляют времени для клипов. "
                            "Уменьшите пропуски и запустите запись снова; минуты не списаны.")
            progress.request_cancel()
            return
        except Exception as exc:  # noqa: BLE001 — при сбое учёта нарезку останавливаем
            self.failure_kind = "QuotaUnavailable"
            self.refused = ("Не удалось проверить остаток минут. Попробуйте позже; "
                            "минуты не списаны.")
            self.failure_detail = failures.describe(exc)["detail"]
            journal.exception("quota_reserve_failed", exc)
            progress.request_cancel()
            return
        if refusal:
            self.refused = refusal
            print(refusal, flush=True)
            progress.request_cancel()


class _LogStream:
    """Вывод прогона: в журнал контейнера и построчно в Redis.

    Пайплайн рассказывает о себе обычным print — их там сотни. Переписывать
    всё на logging ради этого места значило бы тронуть половину src/ в этапе,
    который и без того переносит прогон в другой процесс. Поэтому поток
    перехватывается, а строки уходят туда, где их ждёт страница.

    В журнал контейнера строка уходит двумя разными путями, и это не
    придирка. В текстовом режиме (машина разработчика) кусок пишется в
    настоящий stdout сразу, как пришёл: пайплайн рисует прогресс возвратом
    каретки, и построчная выдача сломала бы картинку. В json-режиме (прод)
    пишется целая строка записью с `job_id` — иначе историю прогона не
    собрать из журналов двух процессов (7.2 плана).
    """

    def __init__(self, job_id, real_stdout):
        self.job_id = job_id
        self.real = real_stdout
        self.buffer = ""
        # Обработчик журнала держит настоящий stdout, захваченный при старте
        # воркера, поэтому запись отсюда не возвращается в этот же поток.
        self.structured = journal.json_mode()

    def write(self, chunk):
        if not self.structured:
            self.real.write(chunk)
        self.buffer += chunk
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            if line.strip():
                # Pipeline prints may include raw ffprobe/ffmpeg exceptions.
                # Keep full diagnostics on the worker, but redact the copy
                # returned to the job owner by /api/jobs/{job_id}.
                bus.append_log(self.job_id, failures.strip_paths(line))
                if self.structured:
                    journal.line(line)
        return len(chunk)

    def flush(self):
        self.real.flush()

    def close(self):
        if self.buffer.strip():
            bus.append_log(self.job_id, failures.strip_paths(self.buffer))
            if self.structured:
                journal.line(self.buffer)
        self.buffer = ""


def job_output_dir(job_id):
    """Папка результата — по идентификатору задачи, а не по названию стрима.

    Прежнее имя (`<название>_<vod_id>`) у двух человек, режущих один и тот же
    стрим, совпадало: они писали бы в одну папку и перетирали друг другу
    клипы. Человекочитаемое название осталось полем задачи в базе.
    """
    path = os.path.join(OUTPUT_DIR, str(job_id))
    os.makedirs(path, exist_ok=True)
    return path


def run_job(job_id: str):
    """Точка входа задачи RQ. Всё состояние — в базе и в Redis."""
    from db import session_factory
    from models import Job

    job_id = str(job_id)
    real_stdout = sys.stdout
    stream = _LogStream(job_id, real_stdout)

    with session_factory()() as db:
        # Serialize pickup with API reconciliation after an uncertain Redis
        # enqueue. A late RQ delivery must not revive a failed/cancelled job.
        job = db.get(Job, job_id, with_for_update=True)
        if job is None:
            print(f"Задача {job_id} не найдена в базе — пропускаю", flush=True)
            return
        if job.status != "queued":
            # Cancelled or failed before pickup, or already picked up once.
            return
        params = dict(job.params or {})
        url = job.source_url
        user_id = job.user_id
        job.status = "running"
        job.started_at = progress_now()
        job.heartbeat_at = job.started_at
        job.worker = os.environ.get("HOSTNAME", "")[:64]
        db.commit()

    # Дальше каждая запись журнала этого процесса помечена прогоном: и наши
    # события, и строки пайплайна. Это тот самый общий ключ, по которому
    # история «человек нажал → воркер взял → упало» собирается из журналов
    # API и воркера (7.2 плана).
    journal.bind(job_id=job_id, user_id=str(user_id) if user_id else None)
    # Ссылки на запись здесь нет намеренно: в ней бывают параметры площадки,
    # а журналу довольно того, что это за прогон (6.9 плана).
    journal.event("job_started", platform=params.get("platform", ""),
                  clips=params.get("top"), reranker=params.get("reranker", ""))

    progress.reset()
    gate = _QuotaGate(job_id, user_id, params)
    progress.bind(publisher=_Publisher(job_id), cancel_checker=_CancelWatcher(job_id),
                  vod_gate=gate)
    started = time.monotonic()

    beating = threading.Event()
    bus.touch_worker(job_id)
    heartbeat = threading.Thread(target=_supervisor, args=(job_id, beating), daemon=True)
    heartbeat.start()

    result, status = None, "done"
    # Ошибка живёт тремя частями: `human` уходит на страницу, `kind` и
    # `detail` остаются в базе для разбора (obs/failures.py).
    failure = {"kind": "", "human": "", "detail": ""}
    sys.stdout = stream
    try:
        # A queued job may start long after API admission, when another job
        # has consumed the remaining disk. Fail before downloading media.
        require_free_disk()
        output_dir = job_output_dir(job_id)
        result = _run_pipeline(url, params, job_id, output_dir)
        if not result.get("clips"):
            # Pipeline вправе вернуть пустой результат без исключения: нет
            # кандидатов либо ни один найденный момент не удалось вырезать.
            # Для сервиса это не успешное задание, даже если локальный pipeline
            # закончил свою работу штатно.
            progress.fail()
            status = "error"
            if result.get("status") == "empty":
                failure = {
                    "kind": "NoMoments",
                    "human": ("Не удалось найти моменты для нарезки: запись могла быть "
                              "недоступна или подходящих моментов нет. Минуты не списаны."),
                    "detail": "Pipeline returned status=empty and no clips",
                }
            else:
                failure = {
                    "kind": "NoClipsProduced",
                    "human": ("Моменты найдены, но ни один клип не удалось создать. "
                              "Попробуйте ещё раз; минуты не списаны."),
                    "detail": f"Pipeline returned status={result.get('status')} and no clips",
                }
            journal.event("job_empty_result", pipeline_status=result.get("status"))
    except InterruptedError:
        if gate.refused:
            # Остановил тариф, а не человек: это ошибка с причиной, и минуты
            # за неё не списываются (резерва и не было).
            progress.fail()
            status = "error"
            failure = {"kind": gate.failure_kind, "human": gate.refused,
                       "detail": gate.failure_detail}
        else:
            status = "cancelled"
            failure = {"kind": "", "human": "Задача отменена пользователем", "detail": ""}
    except IncompleteUpload as exc:
        progress.fail()
        status = "error"
        result = exc.result
        failure = {"kind": "IncompleteUpload", "human": str(exc),
                   "detail": "\n".join(exc.details)}
        sys.stdout = real_stdout
        journal.event("job_storage_failed", failed_clips=exc.failed)
    except Exception as exc:  # noqa: BLE001 — граница задачи
        progress.fail()
        status = "error"
        failure = failures.describe(exc)
        # Стек — в журнал процесса: человеку он не показывается никогда, а
        # разбирать падение без него нечем. Печать идёт мимо перехваченного
        # потока, иначе стек уехал бы ещё и на страницу прогона.
        sys.stdout = real_stdout
        journal.exception("job_failed", exc, error_kind=failure["kind"])
    finally:
        sys.stdout = real_stdout
        stream.close()
        progress.bind(None, None)

    try:
        render_seconds = time.monotonic() - started
        if not _finish_with_retry(job_id, status, failure, result, params, render_seconds):
            journal.event("job_late_finish_ignored", requested_status=status)
            return
        # The publisher settles atomically with its terminal transition.
        with session_factory()() as db:
            saved = db.get(Job, job_id)
            publishing = saved is not None and saved.status == "publishing"
        if not publishing:
            _settle(job_id, status, result, render_seconds)
        journal.event("job_finished", status=status, error_kind=failure["kind"],
                      clips=len((result or {}).get("clips") or []),
                      seconds=round(time.monotonic() - started, 1))
    except Exception as exc:
        journal.exception("job_result_persist_failed", exc)
        raise
    finally:
        beating.set()
        journal.clear()


def _finish_with_retry(job_id, status, failure, result, params, render_seconds=None):
    """Keep the worker lease alive while a transient DB outage blocks finish."""
    from sqlalchemy.exc import OperationalError, TimeoutError as SQLTimeoutError

    deadline = time.monotonic() + FINISH_RETRY_SECONDS
    delay = 1.0
    while True:
        try:
            return _finish(job_id, status, failure, result, params, render_seconds)
        except (OperationalError, SQLTimeoutError) as exc:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            bus.touch_worker(job_id)
            journal.event("job_result_persist_retry", error_kind=type(exc).__name__)
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 10.0)


def _settle(job_id, status, result, seconds):
    """Резерв минут — в факт. После записи итога: учёт не должен его задержать."""
    from jobs import quota
    clips = len((result or {}).get("clips") or [])
    try:
        quota.settle(job_id, status, progress.snapshot(), clips=clips, seconds=seconds)
    except Exception as exc:  # noqa: BLE001 — итог прогона уже записан
        print(f"Квота: итог прогона не учтён ({exc})", flush=True)


def _supervisor(job_id, stop):
    """Присматривает за прогоном со стороны: стук и отмена.

    Два дела в одном потоке, потому что оба — про «пока идёт»:

    Стук. Скан чата и кодирование не публикуют клипы минутами, и без отметки
    прогон не отличить от брошенного. По ней же сборщик (jobs/sweeper.py)
    закрывает прогоны умерших воркеров.

    Отмена. Пайплайн спрашивает «не отменили ли?» между шагами, а внутри
    получасового кодирования не спрашивает никто: замер показал 52 секунды от
    нажатия до остановки. Поэтому наблюдатель смотрит сам раз в секунду и
    гасит текущий ffmpeg, не дожидаясь, пока пайплайн дойдёт до проверки.
    """
    from db import session_factory
    from models import Job

    ticks = 0
    cancel_requested = False
    while not stop.wait(1):
        ticks += 1
        # Keep a Redis witness even through a prolonged Postgres outage. A
        # newly recovered cleaner must not close a still-running pipeline.
        bus.touch_worker(job_id)
        if not cancel_requested:
            try:
                if bus.is_cancelled(job_id):
                    progress.request_cancel()
                    cancel_requested = True
            except Exception:
                pass

        if ticks % STATUS_POLL_INTERVAL:
            continue
        try:
            with session_factory()() as db:
                job = db.get(Job, job_id)
                if job is None or job.status != "running":
                    progress.request_cancel()
                    return
                if ticks % HEARTBEAT_INTERVAL == 0:
                    job.heartbeat_at = progress_now()
                    db.commit()
        except Exception as exc:
            print(f"Стук воркера не записан ({exc})", flush=True)


def progress_now():
    from auth.sessions import now
    return now()


def _run_pipeline(url, params, job_id, output_dir):
    """Вызов пайплайна ровно с теми параметрами, что пришли из формы."""
    from api.helpers import _attach_urls
    from pipeline import run_pipeline

    request = JobRequest(url=url, **{key: value for key, value in params.items()
                                     if key != "url"})
    # Вторая проверка адреса, уже в том процессе, который по нему пойдёт
    # (8.1 плана). Первая стоит в маршруте, и её достаточно ровно до тех пор,
    # пока в базу попадает только то, что прошло через маршрут. Строка в
    # таблице переживает выкаты и правки кода, а yt-dlp запускает воркер —
    # значит, и решать, можно ли туда идти, должен он.
    import sources
    source_kind = "twitch_clip" if request.mode == "clip" else request.platform
    request = request.model_copy(
        update={"url": sources.normalize(request.url, source_kind)})
    remote = blobs.enabled()
    published = []
    staging_errors = []
    # Какие файлы клипа уже в хранилище: {имя горизонтального файла: {вид: id}}.
    # Нужно, чтобы итоговый список, собранный заново после прогона, не заливал
    # те же файлы второй раз.
    stored = {}
    budget_exhausted = False
    upload_errors = []
    # Постоянный идентификатор клипа в прогоне: по нему клип удаляют (а позже —
    # заменяют). Один на файл, поэтому одинаковый в частичном списке и в
    # итоговом, который собирается заново. У прогонов до 2026-10-04 его нет —
    # там ключом служит имя файла (jobs/clip_files.clip_key).
    uids = {}
    # The local-file mode keeps its existing asynchronous partial-card path.
    # Remote publication is owned by the separate CPU service and needs no
    # upload thread in the GPU process.
    upload_pool = None if remote else ThreadPoolExecutor(max_workers=1)

    def with_files(record, track=True):
        nonlocal budget_exhausted
        entry = _attach_urls(dict(record), output_dir)
        if record.get("clip"):
            entry["uid"] = uids.setdefault(record["clip"], uuid.uuid4().hex)
        if remote:
            name = record.get("clip")
            if name and name not in stored:
                try:
                    # Фоновая заливка в отчёт о времени не пишется: он о
                    # критическом пути, а ждут её только в конце прогона.
                    with timings.track("upload") if track else nullcontext():
                        stored[name] = uploads.store_clip(job_id, record, output_dir)
                except Exception as exc:  # noqa: BLE001 — показ не должен ронять нарезку
                    from jobs.output_budget import OutputBudgetExceeded
                    if isinstance(exc, OutputBudgetExceeded):
                        budget_exhausted = True
                    print(f"  клип не залит в хранилище ({exc})")
                    # Не кешировать провал: в конце пайплайна повторим попытку.
                    upload_errors.append(f"{name}: {type(exc).__name__}: {exc}")
            entry["files"] = stored.get(name, {})
        return entry

    def publish(record):
        if remote:
            from jobs.publication import stage_clip
            try:
                stage_clip(job_id, record, output_dir)
            except Exception as exc:
                # Some cutters swallow callback exceptions and omit the clip.
                # Remember the failed durable handoff so render cannot succeed.
                staging_errors.append(exc)
                raise
            return
        # Клип появляется на странице сразу, как только залит: прогон идёт
        # минуты, и всё это время смотреть было бы не на что. Ссылка на
        # хранилище должна появиться вместе с карточкой, поэтому карточка
        # ждёт своей заливки — а следующий клип её уже не ждёт.
        def upload_and_show():
            try:
                entry = with_files(record, track=False)
                if remote and not _stored_clip_ready(record, entry):
                    return
                published.append(entry)
                _save_partial(job_id, published)
            except Exception as exc:  # noqa: BLE001 — показ не должен ронять нарезку
                print(f"  (не удалось показать клип сразу: {exc})")
        upload_pool.submit(upload_and_show)

    try:
        result = run_pipeline(
            request.url,
            top=request.top,
            candidate_count=request.candidate_count,
            reranker=request.reranker,
            model_track=request.model_track,
            comparison_mode=request.comparison_mode,
            job_id=job_id,
            output_dir=output_dir,
            max_duration=request.max_duration,
            ignore_start=request.ignore_start,
            ignore_end=request.ignore_end,
            delay_compensation=request.delay_compensation,
            burn_subs=request.burn_subs,
            use_asr=request.use_asr,
            refine=request.refine,
            vertical_mode=request.vertical,
            subtitle_style=request.subtitle_style,
            signal_mode=request.signal_mode,
            audio_filter=request.audio_filter,
            asr_model=request.asr_model,
            language=request.language or None,
            resolution=request.resolution,
            platform=request.platform,
            source_credit=getattr(request, "source_credit", False),
            audio_language=getattr(request, "audio_language", None),
            mode=request.mode,
            seq_start=request.seq_start,
            dynamic_duration=request.dynamic_duration,
            on_clip=publish,
        )
    finally:
        if upload_pool is not None:
            with timings.track("upload"):
                upload_pool.shutdown(wait=True)
    if request.source_stream_job_id and result.get("clips"):
        from jobs.stream_archive import mark_archive_clips

        mark_archive_clips(job_id, request, result["clips"])
    if remote:
        if staging_errors:
            raise staging_errors[0]
        # No network work on the GPU process. The final list and callback
        # reconciliation are committed together in _finish.
        return result
    # Итоговый список собирается заново: он источник истины, а опубликованные
    # по ходу записи могли отстать — обработчик мог не сработать, а порядок
    # обязан совпадать с clips.csv.
    ready, missing = [], 0
    for clip in result["clips"]:
        entry = with_files(clip)
        if remote and not _stored_clip_ready(clip, entry):
            missing += 1
            upload_errors.append(f"{clip.get('clip')}: required file missing from storage")
        else:
            ready.append(entry)
    result["clips"] = ready
    if remote:
        try:
            with timings.track("upload"):
                result["plot_id"] = uploads.store_plot(job_id, output_dir)
        except Exception as exc:  # noqa: BLE001 — график не должен скрыть готовые клипы
            print(f"  график не залит в хранилище ({exc})")
            upload_errors.append(f"plot: {type(exc).__name__}: {exc}")
    if missing:
        raise IncompleteUpload(result, missing, upload_errors,
                               budget_exhausted=budget_exhausted)
    return result


def _stored_clip_ready(record, entry):
    """Не публиковать ссылку /files, которую сервис с бакетом отдаёт как 404."""
    files = entry.get("files") or {}
    if not files.get("horizontal"):
        return False
    if record.get("vertical_file") and not files.get("vertical"):
        return False
    if entry.get("subtitle_url") and not files.get("subtitle"):
        return False
    return True


def _save_partial(job_id, clips):
    """Клипы, готовые прямо сейчас. Пишется по ходу прогона."""
    from db import session_factory
    from models import Job
    with session_factory()() as db:
        job = db.get(Job, job_id, with_for_update=True)
        if job is None or job.status != "running":
            return
        payload = dict(job.result or {})
        payload["clips"] = clips
        job.result = payload
        job.heartbeat_at = progress_now()
        db.commit()


def _finish(job_id, status, failure, result, params=None, render_seconds=None):
    """Записать итог только живого прогона; вернуть False для позднего воркера."""
    from db import session_factory
    from models import Job
    import timings

    with session_factory()() as db:
        # Serialize with the sweeper's conditional UPDATE. A worker that
        # resumes after WorkerLost must not replace the error with free success.
        job = db.get(Job, job_id, with_for_update=True)
        if job is None:
            return False
        if job.status == "publishing" and blobs.enabled():
            data = job.publication_data or {}
            return data.get("status") == status and data.get("failure") == failure
        if job.status != "running":
            # A lost commit reply can make a retry observe our own durable
            # result. The single pickup fence rules out a second worker.
            return (job.finished_at is not None and job.status == status
                    and (job.error_kind or "") == (failure.get("kind") or "")[:64])
        prior_result = job.result
        job.status = status
        job.error = failure.get("human", "")
        job.error_kind = (failure.get("kind") or "")[:64]
        job.error_detail = failure.get("detail", "")
        job.finished_at = progress_now()
        job.progress = progress.snapshot()
        # Разбивка по стадиям: timings считает её и так, а печаталась она
        # только в отчёт прогона и умирала вместе с ним (этап 7 плана).
        try:
            job.timings = timings.snapshot()
        except Exception:
            job.timings = None
        job.facts = _facts(result, params)
        if result is not None:
            payload = _public_result(result)
            payload["clips"] = result.get("clips", [])
            job.result = payload
            if not job.title or job.title == "Unknown Title" or job.title.startswith(("http://", "https://")):
                vod = (job.progress or {}).get("vod") or {}
                cand_title = vod.get("title", "")
                if not cand_title or cand_title == "Unknown Title" or cand_title.startswith(("http://", "https://")):
                    from utils import get_cached_vod_title
                    cand_title = get_cached_vod_title(job.source_url)
                if not cand_title:
                    try:
                        from utils import get_vod_title
                        cand_title = get_vod_title(job.source_url) or ""
                    except Exception:
                        cand_title = ""
                if not cand_title:
                    import re
                    for clip in result.get("clips", []):
                        m = re.match(r"^Часть\s+\d+[\.:\s\-]+(.+)$", clip.get("title", ""), re.IGNORECASE)
                        if m and m.group(1).strip():
                            cand_title = m.group(1).strip()
                            break
                if cand_title and cand_title != "Unknown Title":
                    job.title = cand_title
        job.render_seconds = render_seconds
        if blobs.enabled():
            from jobs.publication import handoff_in_session
            if handoff_in_session(db, job, status, failure, result, job.progress,
                                  render_seconds, params):
                # Only the CPU publisher can expose confirmed Clip references.
                job.result = prior_result
                job.error = job.error_kind = job.error_detail = ""
        db.commit()
        return True


def _facts(result, params=None):
    """Чем прогон обходился на самом деле (7.5 плана).

    Смысл в тихих деградациях. У этого проекта есть свойство, которое на своей
    машине было достоинством, а в сервисе стало риском: не хватает чего-то —
    он не падает, а работает хуже. Пропала видеокарта — кодирует процессором,
    в два с половиной раза дольше. Нет распознавания речи — клипы без
    субтитров и без автоназваний. Отвалился Ollama — порядок клипов обычный,
    а не переранжированный.

    В журнале это или одна строка среди сотен, или вовсе ничего. Здесь —
    поле, по которому метрика считается одним запросом, а оповещение
    срабатывает на первом же прогоне с процессорным кодированием.
    """
    facts = {}
    try:
        import encoder
        facts["encoder"] = encoder.name()
        facts["cpu_encoded"] = facts["encoder"] != "h264_nvenc"
    except Exception:  # noqa: BLE001 — сведения о прогоне не стоят падения
        pass
    try:
        import speech
        facts["asr"] = speech.is_available()
    except Exception:  # noqa: BLE001
        pass
    if result:
        facts["degradation_reason"] = result.get("degradation_reason", "") or ""
        facts["clips"] = len(result.get("clips") or [])
    if params:
        facts["reranker"] = params.get("reranker", "")
        facts["vertical"] = params.get("vertical", "")
    return facts


def _public_result(result):
    """Что из результата пайплайна стоит хранить.

    Кандидаты нужны странице (по ним рисуются отметки на кривой), а вот
    внутренние срезы вроде `reranked_all` — это десятки килобайт на прогон,
    которые никто не читает. Разбор кандидатов для ответа делает маршрут.
    """
    keep = ("output_dir", "moments", "candidates", "reranked", "comparison",
            "ranking_groups", "status", "degradation_reason", "run_id", "plot_id")
    payload = {key: result.get(key) for key in keep if key in result}
    plot = os.path.join(result.get("output_dir", ""), "engagement_plot.png")
    if result.get("output_dir") and os.path.exists(plot):
        payload["plot_url"] = f"/files/{os.path.basename(result['output_dir'])}/engagement_plot.png"
    return payload
