"""Сценарии: запуск задания, его состояние, отмена, активное задание и здоровье сервера.

Те же запросы шлёт frontend/src/legacy.js: startJob (POST /api/jobs через
jobRequests.submitJob), pollJob и pollJobOnce (GET /api/jobs/{id}?log_from=),
cancelCurrentJob (POST /api/jobs/{id}/cancel), resumeRun (GET /api/jobs/active).
useRunActive.js опрашивает GET /api/jobs/active, ProfilePage.jsx —
GET /api/runs/active и отмену, форма и шапка — GET /api/health. Сторона — M.

Состояния задания заведены данными, как в app/tests/test_queue.py и
test_resume_run.py: строка в таблице jobs, снимок прогресса и журнал в Redis
(DB 15); воркер не запускается. Снимки прогресса пишет настоящий модуль
src/progress.py, версию клипа — настоящий src/clip_contract.py, адреса клипа —
api.helpers._attach_urls. Площадки не трогаются: запуск только ставит задачу
в очередь (queue.enqueue подменён в мире, как в clips.py), скачивание делает
воркер. Всё, что подменено сверх мира, названо в `notes` эталона.
"""
import copy
import uuid
from contextlib import contextmanager
from datetime import timedelta

from .clips import QUEUE_NOTE, accepted
from .clips import add as add_clips
from .engine import scenario, skipped
from .world import candidate

AREA = "jobs"
SYSTEM = "system"
START = "POST /api/jobs"
STATUS = "GET /api/jobs/{job_id}"
CANCEL = "POST /api/jobs/{job_id}/cancel"
ACTIVE_JOB = "GET /api/jobs/active"
ACTIVE_RUN = "GET /api/runs/active"
HEALTH = "GET /api/health"

DEV = {"X-Peakclip-Dev": "1"}   # quota.DEV_HEADER: режим разработчика

# Тело запуска — как его собирает форма (legacy.js startJob): все поля, что шлёт страница.
VOD = "https://www.twitch.tv/videos/2345678901"
BODY = {
    "url": VOD, "top": 3, "candidate_count": 15, "reranker": "off", "model_track": "active",
    "comparison_mode": False, "max_duration": 45, "ignore_start": 300, "ignore_end": 0,
    "delay_compensation": 15, "use_asr": True, "refine": True, "vertical": "off",
    "resolution": "720p", "asr_model": "large-v3-turbo", "platform": "twitch",
    "mode": "highlights", "seq_start": 0, "dynamic_duration": False,
    "source_credit": False, "audio_language": None,
}

SOURCE_NOTE = "Адрес площадки не открывается: запуск только ставит задачу в очередь, скачивание делает воркер."
SEED = ("Состояние задано данными, как в test_queue.py и test_resume_run.py: строка в jobs, снимок "
        "прогресса и журнал в Redis; воркер не запускался. Хранилища (S3) в снятии нет: адреса клипов "
        "/files/..., без подписанных ссылок.")
LOG = ["Читаю информацию о стриме", "Запись: Стрим, 2 ч 00 мин", "Сканирую чат: 40 окон",
       "Найдено сообщений: 52310", "Моменты найдены: 3", "Клип 1 из 3: готов"]
CURVE = [3, 4, 3, 5, 4, 9, 6, 4, 3, 12, 8, 5, 4, 3, 15, 9, 6, 4, 3, 5, 4, 3, 4, 3]


# --- запросы ----------------------------------------------------------------------

def ready(answer, status=200):
    """Подготовка сценария: промежуточный запрос обязан ответить так, как ждём."""
    if answer.status_code != status:
        raise RuntimeError(f"подготовка не удалась: {answer.status_code} {answer.text}")
    return answer


def forget_starts(w):
    """Счётчики запусков (jobs:minute — 5 в минуту, jobs — 20 в час) у всех людей мира в ноль.

    Сценарии идут подряд быстрее минуты, и без этого пятый же успешный запуск
    ответил бы 429 не по делу. Сам лимит проверяет сценарий `rate_limited`."""
    from auth import ratelimit
    client = ratelimit._client()   # noqa: SLF001 — чистим то, что сами заполнили
    for account in w.accounts.values():
        for action in ("jobs:minute", "jobs"):
            key = f"{action}:{account.user_id}"
            ratelimit._local_hits.pop(key, None)   # noqa: SLF001
            if client is not None:
                client.delete(key)
            if key not in w.limited:
                w.limited.append(key)   # мир уберёт ключ из Redis и в конце


def start_job(w, client=None, headers=None, reset=True, **changes):
    """POST /api/jobs от имени `client` (по умолчанию владельца): тело формы с правками."""
    if reset:
        forget_starts(w)
    return (client or w.owner.client).post("/api/jobs", json={**BODY, **changes}, headers=headers or {})


def get_job(w, run, client=None, **query):
    return (client or w.owner.client).get(f"/api/jobs/{run.id}", params=query or None)


def cancel_job(w, run, client=None):
    return (client or w.owner.client).post(f"/api/jobs/{run.id}/cancel")


def admin(w):
    """Администратор: обычный человек мира с ролью admin (роль читается при каждом запросе)."""
    from db import session_factory
    from models import User
    account = w.account("admin")
    with session_factory()() as db:
        db.get(User, account.user_id).role = "admin"
        db.commit()
    return account


# --- состояния задания ---------------------------------------------------------------

def pool():
    """Пул моментов, как его оставляет анализатор: восемь, у каждого процентиль, охват и доля реакций.

    Секунды и оценка — дробные, как у анализатора (в мире они целые)."""
    return [{**{key: float(value) if isinstance(value, int) else value
                for key, value in candidate(f"c{n}", n * 300, 100 - n).items()},
             "rank_percentile": round(99.5 - n, 1), "coverage": 0.62, "reaction_share": 0.31}
            for n in range(1, 9)]


def run_params(**changes):
    """Параметры прогона, как их пишет store.create: JobRequest целиком."""
    from api.schemas import JobRequest
    return JobRequest(**{**BODY, "url": "https://www.twitch.tv/videos/1", **changes}).model_dump(mode="json")


def snapshots():
    """Снимки прогресса: настоящим модулем progress, теми же вызовами, что у пайплайна."""
    import progress

    moments = [{"time": c["time"], "z": z, "clip_start": c["clip_start"], "clip_end": c["clip_end"],
                "event_seconds": c["event_seconds"], "rank_percentile": c["rank_percentile"],
                "reaction_users": users}
               for c, z, users in zip(pool(), (7.2, 6.1, 5.4), (48, 37, 29))]
    snaps = {}
    progress.reset()
    progress.set_stage("resolving", 1.0)
    progress.set_vod("Стрим", 7200.0)
    progress.set_scan(14, 40, 18230)
    progress.set_coverage(35.0)
    snaps["scanning"] = copy.deepcopy(progress.snapshot())
    progress.set_scan(40, 40, 52310)
    progress.set_coverage(100.0)
    progress.set_scan(5, 5, 52310, phase="refine")
    progress.set_signal(progress.signal_preview(list(enumerate(CURVE)), 7200.0, points=12))
    progress.set_moments(moments)
    progress.set_cutting(2, 3, "Клип 2 из 3", "Кодирую видео")
    snaps["cutting"] = copy.deepcopy(progress.snapshot())
    progress.set_cutting(3, 3, "Клип 3 из 3", "Готово")
    progress.finish()
    snaps["done"] = copy.deepcopy(progress.snapshot())
    progress.reset()
    return snaps


def patch(run, **fields):
    """Поля строки задания, которые `world.run` не выставляет."""
    from db import session_factory
    from models import Job
    with session_factory()() as db:
        job = db.get(Job, run.id)
        for name, value in fields.items():
            setattr(job, name, value)
        db.commit()


def cut_records(run):
    """Записи клипов, как их оставляет пайплайн (src/cutter.py) и runner.with_files.

    Версия клипа — настоящий clip_contract.clip_version (и файл версии на диске), адреса —
    api.helpers._attach_urls, `uid` — как в мире. Без хранилища нет `files`, `thumb_url` и
    подписанных ссылок."""
    from api.helpers import _attach_urls
    from clip_contract import clip_version, save_version
    from db import session_factory
    from models import Job

    with session_factory()() as db:
        job = db.get(Job, run.id)
        minimal, moments = list(job.result["clips"]), {c["candidate_id"]: c for c in job.result["candidates"]}
        url = job.source_url
    records = []
    for item in minimal:
        moment = moments[item["candidate_id"]]
        window = {"start": moment["clip_start"], "end": moment["clip_end"]}
        version = clip_version(moment, url, window, window, boundary_source="chat",
                               settings={"renderer": "cutter-v1", "max_duration": 45, "resolution": "720p",
                                         "asr_model": "large-v3-turbo", "language": item["language"],
                                         "use_asr": True, "audio_filter": "clean", "vertical_mode": "",
                                         "subtitle_style": "tiktok_classic", "dynamic_duration": False})
        record = _attach_urls({
            "clip_version": version, "version_manifest": save_version(run.folder, version),
            "candidate_id": item["candidate_id"], "clip": item["clip"], "event_time": moment["time"],
            "duration_s": round(moment["clip_end"] - moment["clip_start"], 1), "title": item["title"],
            "subtitle_lines": 0, "boundary_source": "chat", "vertical_file": "", "vertical_mode": "",
            "vertical_confidence": 0.0, "vertical_template": "", "vertical_reason": "",
            "subtitle_style": "tiktok_classic", "title_profile": "tiktok_classic", "words": False,
            "subtitles": {"burned": False, "style": "tiktok_classic", "position": "auto"},
            "subtitle_warning": "", "subtitle_error": "", "audio_filter": "clean",
            "language": item["language"], "description": "",
        }, run.folder)
        record["uid"] = item["uid"]
        records.append(record)
    return records


def queued_run(w, account=None):
    """Задача ждёт воркера: ни прогресса, ни результата, ни времени старта."""
    run = w.run((), status="queued", account=account, params=run_params(), pool=pool())
    patch(run, started_at=None, result=None)
    return run


def running_run(w, ready_clips=0, account=None, heartbeat=None):
    """Прогон идёт: воркер стучит, готовые клипы уже в частичном списке (runner._save_partial)."""
    from auth.sessions import now
    run = w.run(("c1", "c2", "c3")[:ready_clips], status="running", account=account,
                params=run_params(), pool=pool())
    patch(run, result={"clips": cut_records(run)} if ready_clips else None,
          heartbeat_at=heartbeat or now())
    return run


def done_run(w, account=None):
    """Прогон закончен: три клипа, итог и последний снимок прогресса в базе (runner._finish)."""
    run = w.run(("c1", "c2", "c3"), status="done", account=account, params=run_params(), pool=pool())
    patch(run, progress=snapshots()["done"],
          result={"clips": cut_records(run), "candidates": pool(), "status": "ok",
                  "degradation_reason": "", "run_id": str(uuid.uuid4()),
                  "plot_url": f"/files/{run.id}/engagement_plot.png"})
    return run


def job_status(run):
    from db import session_factory
    from models import Job
    with session_factory()() as db:
        return db.get(Job, run.id).status


@contextmanager
def live(run, snapshot=None, lines=()):
    """Журнал и снимок прогресса идущей задачи в Redis (bus.append_log, bus.publish_progress)."""
    from jobs import bus
    try:
        for line in lines:
            bus.append_log(str(run.id), line)
        if snapshot is not None:
            bus.publish_progress(str(run.id), snapshot)
        yield
    finally:
        bus.clear(str(run.id))


# --- POST /api/jobs -------------------------------------------------------------------------

@scenario(START, "ok", 202, area=AREA,
          notes="Тело формы как у startJob. Остаток минут и потолки тарифа free в порядке. "
                + SOURCE_NOTE + " " + QUEUE_NOTE)
def start_ok(w):
    return start_job(w)


@scenario(START, "ok_dev_unlimited", 202, area=AREA,
          notes="Администратор с заголовком X-Peakclip-Dev: 1 (режим разработчика): шесть клипов при потолке "
                "free в пять проходят, лимиты тарифа сняты. " + SOURCE_NOTE + " " + QUEUE_NOTE)
def start_ok_dev_unlimited(w):
    return start_job(w, admin(w).client, headers=DEV, top=6)


@scenario(START, "clip_ok", 202, area=AREA,
          notes="Готовый Twitch Clip из React-формы: один клип, без скрытого ML. "
                + SOURCE_NOTE + " " + QUEUE_NOTE)
def start_clip_ok(w):
    return start_job(w, url="https://www.twitch.tv/example/clip/TestClip", top=1,
                     candidate_count=30, mode="clip", reranker="off", refine=False)


@scenario(START, "kick_highlights_ok", 202, area=AREA,
          notes="Kick highlights from the React form, including its smart selection defaults. "
                + SOURCE_NOTE + " " + QUEUE_NOTE)
def start_kick_highlights_ok(w):
    return start_job(w, url="https://kick.com/streamer/videos/12345678-1234-1234-1234-123456789abc",
                     platform="kick", top=5, candidate_count=30, reranker="local_ml_only")


@scenario(START, "youtube_sequential_ok", 202, area=AREA,
          notes="YouTube sequential from the React form; skipped start is always zero. "
                + SOURCE_NOTE + " " + QUEUE_NOTE)
def start_youtube_sequential_ok(w):
    return start_job(w, url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                     platform="youtube", mode="sequential", top=5, candidate_count=30,
                     ignore_start=0, reranker="off", refine=False)


def idempotent(w, key=None, ignored=False, **changes):
    """Два запроса с одним Idempotency-Key. Возвращает второй; первый проверяется здесь."""
    from jobs import bus
    key = key or str(uuid.uuid4())
    try:
        first = ready(start_job(w, headers={"Idempotency-Key": key}), 202)
        second = start_job(w, headers={"Idempotency-Key": key}, **changes)
        if not ignored and second.json().get("job_id") != first.json()["job_id"]:
            raise RuntimeError(f"повтор с тем же ключом дал другое задание: {second.status_code} {second.text}")
        return second
    finally:
        client = bus.raw_client()
        if client is not None:
            client.delete(f"idempotency:job:{w.owner.user_id}:{key}")


@scenario(START, "idempotent_repeat", 202, area=AREA,
          notes="Повтор с тем же Idempotency-Key (окно 60 с, Redis): job_id тот же, что у первого запроса "
                "(сверено при снятии), новой задачи нет. Первый запрос — как в `ok`. " + SOURCE_NOTE + " " + QUEUE_NOTE)
def start_idempotent_repeat(w):
    return idempotent(w)


@scenario(START, "idempotent_other_body", 202, area=AREA,
          notes="Тот же ключ с другим телом (top 4 вместо 3): M тела не сравнивает и отдаёт job_id первого "
                "запроса (сверено при снятии); в P это 409 idempotency_conflict. " + SOURCE_NOTE + " " + QUEUE_NOTE)
def start_idempotent_other_body(w):
    return idempotent(w, top=4)


@scenario(START, "idempotency_key_ignored", 409, area=AREA,
          code="Уже выполняется другой запуск. Дождитесь его завершения.",
          notes="Ключ длиннее 128 символов молча игнорируется: повтор не узнан, пошёл как новый запуск и упёрся "
                "в первую задачу (в P это 400 invalid_idempotency_key). Первый запрос принят, как в `ok`. "
                + SOURCE_NOTE + " " + QUEUE_NOTE)
def start_idempotency_key_ignored(w):
    return idempotent(w, key="a" * 129, ignored=True)


@scenario(START, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def start_unauthorized(w):
    return start_job(w, w.guest)


@scenario(START, "email_not_verified", 403, code="email_not_verified", area=AREA,
          notes="Вошёл, но почта не подтверждена: прогон занимает видеокарту. detail — строка-код.")
def start_email_not_verified(w):
    return start_job(w, w.unverified.client)


@scenario(START, "plan_clips", 402, code="plan_clips", area=AREA,
          notes="Шесть клипов при потолке тарифа free в пять. detail — QuotaError.payload(): код и числа.")
def start_plan_clips(w):
    return start_job(w, top=6)


@scenario(START, "plan_resolution", 402, code="plan_resolution", area=AREA,
          notes="У тарифа free потолок качества временно опущен до 720p, как в test_quota.py (сейчас у всех "
                "тарифов он 1080p, миграция 9d3f6b1a4c27); запрошено 1080p. Строка тарифа возвращена после запроса.")
def start_plan_resolution(w):
    from db import session_factory
    from models import Plan

    def set_height(value):
        with session_factory()() as db:
            db.get(Plan, "free").max_height = value
            db.commit()

    set_height(720)
    try:
        return start_job(w, resolution="1080p")
    finally:
        set_height(1080)


@scenario(START, "quota_exhausted", 402, code="quota_exhausted", area=AREA,
          notes="Минуты месяца израсходованы: в usage_events 300 минут (весь тариф free) за текущий месяц. "
                "Запись расхода удалена после запроса.")
def start_quota_exhausted(w):
    from db import session_factory
    from jobs import quota
    from models import UsageEvent
    from sqlalchemy import delete

    with session_factory()() as db:
        db.add(UsageEvent(user_id=w.owner.user_id, source_minutes=300.0, clips=5,
                          period=quota.period_of(), kind="final"))
        db.commit()
    try:
        return start_job(w)
    finally:
        with session_factory()() as db:
            db.execute(delete(UsageEvent).where(UsageEvent.user_id == w.owner.user_id))
            db.commit()


@scenario(START, "already_running", 409, code="Уже выполняется другой запуск. Дождитесь его завершения.",
          area=AREA, notes="У человека уже идёт прогон: активная задача на человека одна (уникальный индекс "
                           "uq_jobs_one_active_per_user). detail — строка. legacy.js в этом случае "
                           "показывает идущий прогон (resumeRun).")
def start_already_running(w):
    running_run(w)
    return start_job(w)


@scenario(START, "invalid_body", 422, area=AREA, notes="top меньше единицы: проверка тела pydantic.")
def start_invalid_body(w):
    return start_job(w, top=0)


@scenario(START, "rate_limited", 429, code="Слишком часто. Подождите немного и повторите.", area=AREA,
          notes="Счётчик «jobs:minute» человека исчерпан (settings.job_starts_per_minute — пять в минуту): "
                "заполнен вызовами ratelimit.hit на тот же ключ. Заголовка Retry-After у M нет.")
def start_rate_limited(w):
    from auth import ratelimit
    from settings import settings

    limited = w.account("jobs_limited")
    forget_starts(w)
    key = f"jobs:minute:{limited.user_id}"
    for _ in range(settings.job_starts_per_minute):
        ratelimit.hit(key, settings.job_starts_per_minute, 60)
    return start_job(w, limited.client, reset=False)


# Отказы формы и режима: до очереди, тарифа и счётчиков, без единого внешнего вызова.
VALIDATION = [
    ("bad_url", 400, "Ссылка не похожа на Twitch VOD (нужен адрес вида twitch.tv/videos/12345)",
     "Адрес не с Twitch: текст sources.normalize, detail — строка.", {"url": "https://example.com/watch/123"}),
    ("candidate_count_below_top", 400, "candidate_count must be at least top",
     "Десять клипов при пуле в пять (оба в пределах схемы).", {"top": 10, "candidate_count": 5}),
    ("kick_needs_highlights", 400, "Kick поддерживает только завершённые записи с поиском моментов по чату",
     "Kick с режимом «подряд».", {"platform": "kick", "mode": "sequential"}),
    ("clip_mode_twitch_only", 400, "Готовый клип поддерживается только для Twitch",
     "Режим «готовый клип» на YouTube.", {"platform": "youtube", "mode": "clip",
                                          "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}),
    ("local_ml_scope", 400, "Локальная ML: только Twitch/Kick highlights, не слепое A/B",
     "«Умный отбор» (local_ml) на YouTube: проверка до обращения к модели.",
     {"reranker": "local_ml", "platform": "youtube", "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}),
    ("local_ml_pool", 400, "Пул кандидатов для локальной ML должен быть от 6 до 30 (2–10× числа клипов)",
     "«Умный отбор» (local_ml) с пулом в пять при трёх клипах. Нужны файлы обученной модели в образе: "
     "health.local_ml.available равно true; без них ответ был бы 503.",
     {"reranker": "local_ml", "top": 3, "candidate_count": 5}),
    ("staged_model_dev_only", 403,
     "Экспериментальная модель умного отбора доступна только в режиме разработчика",
     "Модель staged_v3 без заголовка X-Peakclip-Dev: проверка до обращения к модели.",
     {"reranker": "local_ml", "model_track": "staged_v3", "candidate_count": 15}),
]

for _name, _status, _code, _why, _changes in VALIDATION:
    @scenario(START, _name, _status, code=_code, area=AREA, notes=_why + " " + SOURCE_NOTE)
    def _validation(w, changes=_changes):
        return start_job(w, **changes)


@scenario(START, "tools_missing", 503, area=AREA,
          code="Не хватает инструментов: ffmpeg. Пересоберите образ: docker compose up --build",
          notes="Подмена: api.routers.public.missing_tools отвечает «нет ffmpeg» (как в тестах); в образе "
                "peakclip-app:dev все инструменты на месте.")
def start_tools_missing(w):
    from api.routers import public
    with w.patched(public, "missing_tools", lambda: ["ffmpeg"]):
        return start_job(w)


@scenario(START, "queue_not_configured", 503, area=AREA,
          code="Очередь недоступна: не настроен PEAKCLIP_REDIS_URL или Redis не отвечает",
          notes="Подмена: jobs.queue.available отвечает «очереди нет» (Redis при этом жив и работает).")
def start_queue_not_configured(w):
    from jobs import queue
    with w.patched(queue, "available", lambda: False):
        return start_job(w)


@scenario(START, "queue_unavailable", 503, code="Очередь недоступна: задача не поставлена", area=AREA,
          notes="Очередь приняла строку, но не задачу: подменённый queue.enqueue отвечает отказом; "
                "задача помечена ошибкой (error_kind QueueUnavailable). " + SOURCE_NOTE)
def start_queue_unavailable(w):
    w.queue_up = False
    return start_job(w)


@scenario(START, "queue_full", 503, code="Очередь заполнена. Попробуйте позже.", area=AREA,
          notes="Подмена: settings.queue_max_waiting равен нулю (как в test_queue.py), настоящую очередь из "
                "десяти задач не набирали. Заголовок Retry-After: 30. " + SOURCE_NOTE)
def start_queue_full(w):
    from settings import settings
    with w.patched(settings, "queue_max_waiting", 0):
        return start_job(w)


skipped(START, "local_mode",
        "В локальном режиме (без базы) store.create отвечает None, и маршрут отдаёт 409 с текстом «...Дождись его "
        "завершения.»; эталоны снимаются в сервисном режиме (§1.4).")
skipped(START, "local_ml_not_ready",
        "503 от ready_model (модель умного отбора не готова) не снят: в образе модель есть, а убрать её файлы "
        "значило бы править каталог проекта. Остальные отказы локальной ML снимаются: local_ml_scope, "
        "local_ml_pool, staged_model_dev_only.")


# --- GET /api/jobs/{job_id} ----------------------------------------------------------------------

@scenario(STATUS, "queued", 200, area=AREA,
          notes="Задача в очереди, воркер её не взял: прогресс пуст, времени старта нет. " + SEED)
def status_queued(w):
    return get_job(w, queued_run(w), log_from=0)


@scenario(STATUS, "running_scanning", 200, area=AREA,
          notes="Первый опрос идущего прогона (log_from=0): сканирование чата, клипов ещё нет, в прогрессе "
                "scan и coverage. " + SEED)
def status_running_scanning(w):
    run = running_run(w)
    with live(run, snapshots()["scanning"], LOG[:3]):
        return get_job(w, run, log_from=0)


@scenario(STATUS, "running", 200, area=AREA,
          notes="Очередной опрос идущего прогона: log_from=3 из шести строк журнала, пришли три новые. "
                "Нарезка второго клипа, первый уже в списке. " + SEED)
def status_running(w):
    run = running_run(w, ready_clips=1)
    with live(run, snapshots()["cutting"], LOG):
        return get_job(w, run, log_from=3)


@scenario(STATUS, "done", 200, area=AREA,
          notes="Законченный прогон с тремя клипами, пулом моментов и графиком. Журнал и снимок в Redis "
                "истекли (живут сутки): прогресс из базы, log_lines пуст. " + SEED)
def status_done(w):
    return get_job(w, done_run(w))


@scenario(STATUS, "done_extending", 200, area=AREA,
          notes="Законченный прогон, к которому принята дорезка двух клипов (настоящий POST .../clips): "
                "в `extension` активная дорезка с операциями. " + QUEUE_NOTE + " " + SEED)
def status_done_extending(w):
    run = done_run(w)
    accepted(add_clips(w, run, count=2))
    return get_job(w, run)


@scenario(STATUS, "error", 200, area=AREA,
          notes="Прогон закрыт сборщиком зависших (jobs/sweeper): воркер перестал стучать больше трёх минут. "
                "Сборщик настоящий, его запустил запрос GET /api/jobs/active; снимок и журнал — "
                "что успел опубликовать воркер. " + SEED)
def status_error(w):
    from auth.sessions import now
    run = running_run(w, heartbeat=now() - timedelta(minutes=10))
    with live(run, snapshots()["scanning"], LOG[:3]):
        ready(w.owner.client.get("/api/jobs/active"))
        if job_status(run) != "error":
            raise RuntimeError("сборщик не закрыл зависший прогон")
        return get_job(w, run, log_from=0)


@scenario(STATUS, "cancelled", 200, area=AREA,
          notes="Задача, отменённая в очереди настоящим POST .../cancel: сразу cancelled, error с текстом "
                "отмены, finished_at. " + SEED)
def status_cancelled(w):
    run = queued_run(w)
    ready(cancel_job(w, run))
    return get_job(w, run, log_from=0)


@scenario(STATUS, "unauthorized", 401, code="Нужно войти", area=AREA,
          notes="Гость (или сессия кончилась посреди прогона: legacy.js тогда просит войти и ждёт).")
def status_unauthorized(w):
    return get_job(w, queued_run(w), w.guest)


@scenario(STATUS, "not_found", 404, code="Задача не найдена", area=AREA,
          notes="Чужая задача неотличима от несуществующей: тот же ответ. legacy.js считает 404 "
                "перезапуском сервера посреди работы.")
def status_not_found(w):
    return get_job(w, queued_run(w, account=w.other))


# --- POST /api/jobs/{job_id}/cancel ------------------------------------------------------------------

@scenario(CANCEL, "ok_queued", 200, area=AREA,
          notes="Задача ещё в очереди: закрыта сразу, статус cancelled. " + SEED)
def cancel_ok_queued(w):
    run = queued_run(w)
    answer = cancel_job(w, run)
    if job_status(run) != "cancelled":
        raise RuntimeError("задача из очереди не закрыта")
    return answer


@scenario(CANCEL, "ok_running", 200, area=AREA,
          notes="Идущий прогон: ответ тот же, что у очереди, но строка остаётся running (проверено при снятии) — "
                "в Redis выставлен флаг отмены, прогон закроет воркер; исход покажет опрос. " + SEED)
def cancel_ok_running(w):
    run = running_run(w, ready_clips=1)
    with live(run, snapshots()["cutting"], LOG):
        answer = cancel_job(w, run)
        if job_status(run) != "running":
            raise RuntimeError("идущий прогон не должен закрываться из маршрута")
        return answer


@scenario(CANCEL, "already_done", 200, area=AREA,
          notes="Отмена пришла, когда прогон уже закончился: не ошибка, ok равно false, статус текущий. " + SEED)
def cancel_already_done(w):
    return cancel_job(w, done_run(w))


@scenario(CANCEL, "already_cancelled", 200, area=AREA,
          notes="Повторная отмена (двойное нажатие): ok равно false, статус cancelled. " + SEED)
def cancel_already_cancelled(w):
    run = queued_run(w)
    ready(cancel_job(w, run))
    return cancel_job(w, run)


@scenario(CANCEL, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def cancel_unauthorized(w):
    return cancel_job(w, queued_run(w), w.guest)


@scenario(CANCEL, "not_found", 404, code="Задача не найдена", area=AREA,
          notes="Чужая задача неотличима от несуществующей: чужую оборвать нельзя. legacy.js считает 404 принятой "
                "отменой.")
def cancel_not_found(w):
    return cancel_job(w, queued_run(w, account=w.other))


# --- GET /api/jobs/active -----------------------------------------------------------------------------

@scenario(ACTIVE_JOB, "running", 200, area=AREA,
          notes="Идёт прогон: Describe с временем старта и публичными параметрами (url, platform, mode, top, "
                "burn_subs, vertical). " + SEED)
def active_job_running(w):
    running_run(w, ready_clips=1)
    return w.owner.client.get("/api/jobs/active")


@scenario(ACTIVE_JOB, "queued", 200, area=AREA,
          notes="Прогон ждёт воркера: started_at равно null. " + SEED)
def active_job_queued(w):
    queued_run(w)
    return w.owner.client.get("/api/jobs/active")


@scenario(ACTIVE_JOB, "none", 200, area=AREA, notes="Прогона нет: обычный ответ, а не 404.")
def active_job_none(w):
    done_run(w)
    return w.owner.client.get("/api/jobs/active")


@scenario(ACTIVE_JOB, "guest", 200, area=AREA,
          notes="Гость получает тот же пустой ответ, а не 401: шапка спрашивает на каждой странице.")
def active_job_guest(w):
    queued_run(w)
    return w.guest.get("/api/jobs/active")


@scenario(ACTIVE_JOB, "extend", 200, area=AREA,
          notes="Активная задача человека — дорезка готового прогона (настоящий POST .../clips): kind равен "
                "extend, parent_id — прогон. legacy.js в этом случае показывает родителя. "
                + QUEUE_NOTE + " " + SEED)
def active_job_extend(w):
    run = done_run(w)
    accepted(add_clips(w, run, count=1))
    return w.owner.client.get("/api/jobs/active")


# --- GET /api/runs/active ---------------------------------------------------------------------------------

@scenario(ACTIVE_RUN, "running", 200, area=AREA,
          notes="Идёт прогон: Run истории с status, live (стадия, процент, нарезка 2 из 3) и первым готовым "
                "клипом. Опрашивает карточка «режется» в профиле. " + SEED)
def active_run_running(w):
    run = running_run(w, ready_clips=1)
    with live(run, snapshots()["cutting"], LOG):
        return w.owner.client.get("/api/runs/active")


@scenario(ACTIVE_RUN, "queued", 200, area=AREA,
          notes="Прогон ждёт воркера: status queued, live.stage равно queued, клипов нет. " + SEED)
def active_run_queued(w):
    queued_run(w)
    return w.owner.client.get("/api/runs/active")


@scenario(ACTIVE_RUN, "none", 200, area=AREA,
          notes="Прогона нет (или он закончился): {run: null}, профиль перечитывает историю.")
def active_run_none(w):
    done_run(w)
    return w.owner.client.get("/api/runs/active")


@scenario(ACTIVE_RUN, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость: роутер закрыт целиком.")
def active_run_unauthorized(w):
    queued_run(w)
    return w.guest.get("/api/runs/active")


@scenario(ACTIVE_RUN, "during_extension", 200, area=AREA,
          notes="Идёт только дорезка готового прогона: в истории активным считается лишь kind=run, поэтому "
                "{run: null}, тогда как GET /api/jobs/active отдаёт дорезку. " + QUEUE_NOTE + " " + SEED)
def active_run_during_extension(w):
    run = done_run(w)
    accepted(add_clips(w, run, count=1))
    return w.owner.client.get("/api/runs/active")


skipped(STATUS, "publishing",
        "Статус publishing появится с публикацией клипа W01 (§1.7); в коде M его нет, эталон снимается после "
        "коммита автора.")
skipped(ACTIVE_JOB, "publishing", "То же: статуса publishing в коде M ещё нет (§1.7).")
skipped(ACTIVE_RUN, "publishing", "То же: статуса publishing в коде M ещё нет (§1.7).")
skipped(STATUS, "comparison",
        "Прогон слепого сравнения (comparison, ranking_groups, feedback_submitted) не снимался: отдельная ветка "
        "формы, для неё нужны два набора клипов и отзыв A/B.")


# --- GET /api/health -----------------------------------------------------------------------------------------

OLLAMA_NOTE = ("Подмена: public._ollama_status отвечает «Ollama недоступен» — внешний сервис не опрашивается, "
               "иначе ответ зависел бы от машины. Остальное (asr, faces, asd, local_ml, missing_tools) "
               "настоящее, из образа peakclip-app:dev; на другом образе будет другим.")


def health(w, client, headers=None):
    from api.routers import public
    from reranker import OllamaClient

    ollama = OllamaClient()
    unreachable = {"provider": "ollama", "reachable": False, "model": ollama.model,
                   "embedding_model": ollama.embedding_model, "model_available": False,
                   "embedding_model_available": False}
    with w.patched(public, "_ollama_status", lambda: unreachable):
        return client.get("/api/health", headers=headers or {})


@scenario(HEALTH, "guest", 200, area=SYSTEM,
          notes="Гость: общий состав (да/нет и причина local_ml без путей). " + OLLAMA_NOTE)
def health_guest(w):
    return health(w, w.guest)


@scenario(HEALTH, "admin", 200, area=SYSTEM,
          notes="Администратор: дополнительно missing_tools, faces_status, asd_status, asd_problems, полные "
                "reranker и local_ml, context. " + OLLAMA_NOTE)
def health_admin(w):
    return health(w, admin(w).client)


@scenario(HEALTH, "user_dev_header", 200, area=SYSTEM,
          notes="Обычный человек с заголовком X-Peakclip-Dev: 1: состав как у гостя. Режим разработчика на "
                "здоровье не влияет; расширенный состав видят администратор и локальный режим без аккаунтов. "
                + OLLAMA_NOTE)
def health_user_dev_header(w):
    return health(w, w.owner.client, headers=DEV)
