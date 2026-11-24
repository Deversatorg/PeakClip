"""Квоты: сколько минут исходного видео человек может отдать в обработку.

Единица — минута записи, а не клип: пять клипов из трёхчасового стрима стоят
втрое дороже пяти из часового, потому что скан чата и поиск моментов идут по
всей записи (раздел 5.1 плана).

Жизнь одной записи расхода (таблица usage_events, одна строка на прогон):

    reserved  — воркер узнал длительность записи и занял под неё минуты;
    final     — прогон закончился, в строке то, что реально потрачено;
    released  — прогон упал по вине сервиса, минуты вернулись целиком.

    unmetered — незавершённый прогон в режиме разработчика;
    unmetered_final — окончательный расход прогона без лимита или дорезки.
                Оба вида нужны для замеров, но в остаток не входят.

Режим разработчика — переключатель DEV в шапке плюс разрешение сервера
(unlimited ниже): переключатель виден любому посетителю, и сам по себе лимиты
не снимает.

Проверок две, и они разные намеренно (5.2):

    API       — дешёвая, до очереди: остаток кончился, клипов или качества
                больше, чем даёт тариф. Длительности записи API не знает и
                узнавать не должен: это сетевой запрос к площадке внутри
                обработчика формы.
    воркер    — точная, в момент, когда длительность стала известна
                (progress.set_vod), до скана чата. Не влезло — прогон
                заканчивается ошибкой и ничего не списывает.
"""
import math
from contextlib import nullcontext
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select

# Высота кадра по значению поля resolution формы.
HEIGHTS = {"480p": 480, "720p": 720, "1080p": 1080}
# Тариф, на который падает аккаунт, если его тарифа почему-то нет в таблице.
FALLBACK_PLAN = "free"
# Стадии, после которых запись уже прочитана целиком: отмена на них списывает
# всё, что было занято.
_AFTER_SCAN = ("scoring", "refining", "moments", "cutting", "done")
# Заголовок, которым интерфейс говорит «у меня включён DEV». Заголовок, а не
# поле формы: поле JobRequest ушло бы в параметры прогона и выглядело бы как
# настройка нарезки, а это вопрос к правам, и решает его сервер.
DEV_HEADER = "X-Peakclip-Dev"


def unlimited(user, request):
    """Сняты ли лимиты для этого запроса.

    Нужны оба условия: DEV включён в браузере (заголовок) и сервер разрешает
    это человеку — администратору всегда, остальным только при
    PEAKCLIP_DEV_UNLIMITED. Одного переключателя мало: он у любого посетителя.
    """
    from settings import settings
    if user is None or request is None:
        return False
    if request.headers.get(DEV_HEADER) != "1":
        return False
    return getattr(user, "role", "") == "admin" or settings.dev_unlimited


def dev_options(user, request):
    """Можно ли этому запросу служебное в параметрах прогона — сейчас это
    экспериментальная модель умного отбора (JobRequest.model_track).

    Замок тот же, что у снятия лимитов: DEV включён в браузере, и сервер
    разрешает его этому человеку. У локального инструмента аккаунтов нет, а
    значит, нет и посторонних — там хватает включённого DEV.
    """
    from settings import settings
    if request is None or request.headers.get(DEV_HEADER) != "1":
        return False
    if not settings.database_url:
        return True
    return unlimited(user, request)


class QuotaError(Exception):
    """Отказ по тарифу. `details` — числа для интерфейса, `code` — что именно."""

    def __init__(self, code, **details):
        super().__init__(code)
        self.code = code
        self.details = details

    def payload(self):
        return {"code": self.code, **self.details}


def _session():
    from db import session_factory
    return session_factory()()


def _now():
    from auth.sessions import now
    return now()


def period_of(moment=None):
    """Календарный месяц UTC строкой «2026-09»."""
    moment = (moment or _now()).astimezone(timezone.utc)
    return f"{moment.year:04d}-{moment.month:02d}"


def resets_at(period):
    """Когда месяц кончится: полночь UTC первого числа следующего."""
    year, month = (int(part) for part in period.split("-"))
    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return datetime(year, month, 1, tzinfo=timezone.utc)


def human_minutes(minutes):
    """«4 ч 10 мин» — так остаток читается без калькулятора."""
    minutes = max(0, int(round(minutes)))
    hours, rest = divmod(minutes, 60)
    if hours and rest:
        return f"{hours} ч {rest} мин"
    if hours:
        return f"{hours} ч"
    return f"{rest} мин"


class SourceWindowEmpty(ValueError):
    """Источник стал короче пропусков; резервировать минуты нельзя."""


def billable_minutes(duration_seconds, params):
    """Сколько минут записи уйдёт в работу.

    Пропущенные начало и конец не считаются: их не сканируют. Округление —
    вверх до минуты: доли минуты в остатке человеку ничего не говорят, а
    пустое окно нельзя принять как минутный прогон.
    """
    params = params or {}
    # В sequential режиме ignore_start/end не применяются: клипы задаются
    # seq_start. Вычитать эти поля означало бы дарить минуты, которые клиент
    # не пропускал и которые при определении лимита VOD всё равно учитываются.
    skipped = 0 if params.get("mode") in ("sequential", "clip") else (
        float(params.get("ignore_start") or 0) + float(params.get("ignore_end") or 0))
    seconds = float(duration_seconds or 0) - skipped
    if seconds <= 0:
        raise SourceWindowEmpty("source_window_empty")
    return max(1, math.ceil(seconds / 60))


def plan_of(db, user_or_plan):
    """Строка тарифа. Принимает пользователя или идентификатор тарифа."""
    from models import Plan
    plan_id = getattr(user_or_plan, "plan", user_or_plan) or FALLBACK_PLAN
    return db.get(Plan, plan_id) or db.get(Plan, FALLBACK_PLAN)


def _spent(db, user_id, period):
    """(потрачено, занято) минут за месяц."""
    from models import UsageEvent
    rows = db.execute(
        select(UsageEvent.kind, func.coalesce(func.sum(UsageEvent.source_minutes), 0.0))
        .where(UsageEvent.user_id == _uuid(user_id), UsageEvent.period == period,
               UsageEvent.kind.in_(("reserved", "final")))
        .group_by(UsageEvent.kind)
    ).all()
    totals = dict(rows)
    return float(totals.get("final", 0.0)), float(totals.get("reserved", 0.0))


def _uuid(value):
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def summary(user, unlimited=False):
    """Остаток для профиля и формы запуска.

    `unlimited` — лимиты сняты режимом разработчика: цифры тарифа остаются в
    ответе (их видно в профиле), но форма по ним ничего не запрещает.
    """
    period = period_of()
    with _session() as db:
        if reconcile_terminal_reservations(db, user.id, period):
            db.commit()
        plan = plan_of(db, user)
        spent, reserved = _spent(db, user.id, period)
    remaining = max(0.0, plan.monthly_minutes - spent - reserved)
    return {
        "unlimited": bool(unlimited),
        "plan": {
            "id": plan.id, "title": plan.title,
            "monthlyMinutes": plan.monthly_minutes,
            "maxVodMinutes": plan.max_vod_minutes,
            "maxClips": plan.max_clips,
            "maxHeight": plan.max_height,
            "retentionDays": plan.retention_days,
        },
        "period": period,
        "usedMinutes": round(spent, 1),
        "reservedMinutes": round(reserved, 1),
        "remainingMinutes": round(remaining, 1),
        "resetsAt": resets_at(period).isoformat(),
    }


def check_start(user, req, unlimited=False, db=None):
    """Проверка до очереди. Поднимает QuotaError, если запуск заведомо не пройдёт.

    Только то, что видно без площадки: число клипов, качество и исчерпанный
    остаток. Длину конкретной записи проверит воркер. В режиме разработчика
    не проверяется ничего.
    """
    if unlimited:
        return
    period = period_of()
    own_session = db is None
    with _session() if own_session else nullcontext(db) as session:
        if reconcile_terminal_reservations(session, user.id, period):
            session.flush()
            if own_session:
                session.commit()
        plan = plan_of(session, user)
        spent, reserved = _spent(session, user.id, period)
    common = {"plan": plan.id, "resetsAt": resets_at(period).isoformat()}

    # A/B comparison and the dual local-ML mode cut the union of two top-N
    # lists. Their worst case is 2*N outputs, even though the request says N.
    # Charge admission against actual render capacity, not just the form value.
    reranker = getattr(req, "reranker", "off")
    doubled = reranker == "local_ml" or (
        getattr(req, "comparison_mode", False) and reranker != "off")
    requested_clips = req.top * (2 if doubled else 1)
    if requested_clips > plan.max_clips:
        raise QuotaError("plan_clips", requested=requested_clips,
                         allowed=plan.max_clips, **common)
    height = HEIGHTS.get(req.resolution, 1080)
    if height > plan.max_height:
        raise QuotaError("plan_resolution", requested=req.resolution,
                         allowed=f"{plan.max_height}p", **common)
    remaining = plan.monthly_minutes - spent - reserved
    if remaining <= 0:
        raise QuotaError("quota_exhausted", remainingMinutes=0,
                         monthlyMinutes=plan.monthly_minutes, **common)


def check_clip_count(user, requested):
    """Bound a batch edit by the account's output clip limit before RQ."""
    with _session() as db:
        plan = plan_of(db, user)
    if requested > plan.max_clips:
        period = period_of()
        raise QuotaError("plan_clips", requested=requested,
                         allowed=plan.max_clips, plan=plan.id,
                         resetsAt=resets_at(period).isoformat())

def check_clip_ops(user, *, live, adding, ops_used, new_ops, unlimited=False):
    """Лимиты дорезки и замены клипов (план управления клипами, решение
    пользователя 2026-10-04): минуты не списываются — запись уже прочитана и
    оплачена, — но и бесконечно гонять видеокарту по одному прогону нельзя.

    live      — клипов в наборе плюс добавлений, которые уже режутся;
    adding    — сколько клипов добавит этот запрос (замена набор не растит);
    ops_used  — добавлений и замен за жизнь прогона, включая идущие;
    new_ops   — сколько операций добавит этот запрос.

    Оба потолка — max_clips тарифа. Поднимает QuotaError.
    """
    if unlimited:
        return
    with _session() as db:
        plan = plan_of(db, user)
    if live + adding > plan.max_clips:
        raise QuotaError("plan_clips", requested=live + adding, allowed=plan.max_clips,
                         plan=plan.id)
    if ops_used + new_ops > plan.max_clips:
        raise QuotaError("plan_clip_ops", requested=ops_used + new_ops,
                         allowed=plan.max_clips, plan=plan.id)


def record_unmetered(job_id, user_id, clips=0, seconds=0.0):
    """Строка расхода дорезки: минут ноль, но клипы и время видеокарты
    записаны — по ним видно, во что дорезка обходится (сверка цены)."""
    from models import UsageEvent
    with _session() as db:
        exists = db.execute(
            select(UsageEvent).where(UsageEvent.job_id == _uuid(job_id))).scalars().first()
        if exists is not None:
            exists.clips = int(clips or 0)
            exists.gpu_seconds = float(seconds or 0)
        else:
            db.add(UsageEvent(user_id=_uuid(user_id), job_id=_uuid(job_id), source_minutes=0.0,
                              clips=int(clips or 0), gpu_seconds=float(seconds or 0),
                              period=period_of(), kind="unmetered_final"))
        db.commit()


def reserve(job_id, user_id, duration_seconds, params, *, require_running=False):
    """Занять минуты под прогон. None — занято; иначе текст отказа.

    Зовётся воркером, когда длительность записи стала известна. Повторный
    вызов для того же прогона (воркер перезапустили посреди задачи) ничего не
    занимает второй раз: строка на прогон одна.
    """
    from models import Job, UsageEvent, User

    needed = billable_minutes(duration_seconds, params)
    period = period_of()
    with _session() as db:
        # Serialize the read/charge transaction for this account. The unique
        # job index prevents double rows for one job, but cannot stop two
        # different jobs from reading the same remaining balance.
        user = db.execute(
            select(User).where(User.id == _uuid(user_id)).with_for_update()
        ).scalar_one_or_none()
        if user is None or user.deleted_at is not None:
            return "Аккаунт недоступен. Минуты не списаны."

        if require_running:
            # The sweeper changes the job to WorkerLost while holding this
            # row. A resumed worker must not reserve again after that change.
            job = db.execute(
                select(Job).where(Job.id == _uuid(job_id)).with_for_update()
            ).scalar_one_or_none()
            if job is None or job.user_id != _uuid(user_id) or job.status != "running":
                return "Прогон уже завершён. Минуты не списаны."

        existing = db.execute(
            select(UsageEvent).where(UsageEvent.job_id == _uuid(job_id))
        ).scalars().first()
        if existing is not None:
            return None

        if (params or {}).get("unmetered"):
            # Режим разработчика: ни потолков, ни остатка. Строка всё равно
            # пишется — по ней видно, сколько такие прогоны стоят.
            db.add(UsageEvent(user_id=_uuid(user_id), job_id=_uuid(job_id),
                              source_minutes=float(needed), period=period,
                              kind="unmetered"))
            db.commit()
            return None

        plan = plan_of(db, user)
        spent, reserved = _spent(db, user_id, period)
        remaining = plan.monthly_minutes - spent - reserved
        record_minutes = float(duration_seconds or 0) / 60

        if record_minutes > plan.max_vod_minutes:
            return (f"Запись длится {human_minutes(record_minutes)}, а тариф берёт записи "
                    f"до {human_minutes(plan.max_vod_minutes)}. Минуты не списаны.")
        if needed > remaining:
            return (f"Нужно {human_minutes(needed)} видео, а в остатке "
                    f"{human_minutes(max(0, remaining))}. Остаток обновится "
                    f"{_day_label(resets_at(period))}. Минуты не списаны.")

        db.add(UsageEvent(user_id=_uuid(user_id), job_id=_uuid(job_id),
                          source_minutes=float(needed), period=period, kind="reserved"))
        db.commit()
    return None


def _day_label(moment):
    months = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля",
              "августа", "сентября", "октября", "ноября", "декабря")
    return f"{moment.day} {months[moment.month - 1]}"


def scanned_fraction(snapshot):
    """Какую долю записи прогон успел прочитать — по снимку прогресса.

    Минута записи считается потраченной, когда её отсканировали: это и есть
    работа, за которую берём. Отмена после скана списывает всё, отмена
    посреди — прочитанную часть, отмена до скана — ничего.
    """
    snapshot = snapshot or {}
    source_scan = snapshot.get("source_scan") or {}
    if source_scan.get("total"):
        return max(0.0, min(1.0, source_scan["confirmed"] / source_scan["total"]))
    stage = snapshot.get("stage")
    if stage in _AFTER_SCAN:
        return 1.0
    scan = snapshot.get("scan") or {}
    if stage == "scanning" and scan.get("total"):
        return max(0.0, min(1.0, float(scan.get("done") or 0) / float(scan["total"])))
    return 0.0


def settle(job_id, status, snapshot=None, clips=0, seconds=0.0):
    """Заменить резерв фактом по итогу прогона.

    done       — списывается занятое, для неполного скана — подтверждённая доля;
                 без единого клипа — возврат;
    cancelled  — прочитанная доля: иначе «запустить, дождаться клипов и
                 отменить» было бы бесплатным режимом (5.3);
    error      — возврат целиком: человек не платит за аварию сервиса.

    `seconds` — сколько прогон держал слот видеокарты; идёт в gpu_seconds для
    сверки цены с затратами, в остаток не входит.
    """
    with _session() as db:
        settle_in_session(db, job_id, status, snapshot, clips, seconds)
        db.commit()


def settle_in_session(db, job_id, status, snapshot=None, clips=0, seconds=0.0):
    """Settle a usage row using a caller's transaction."""
    from models import UsageEvent
    row = db.execute(
        select(UsageEvent).where(UsageEvent.job_id == _uuid(job_id)).with_for_update()
    ).scalars().first()
    if row is None or row.kind not in ("reserved", "unmetered"):
        return False
    prorate = status == "cancelled" or (status == "done" and (snapshot or {}).get("source_scan"))
    if row.kind == "unmetered":
        row.kind = "unmetered_final"
        if prorate:
            row.source_minutes = round(row.source_minutes * scanned_fraction(snapshot), 1)
    elif status == "done" and not clips:
        row.kind = "released"
        row.source_minutes = 0.0
    elif status in ("done", "cancelled"):
        row.kind = "final"
        if prorate:
            row.source_minutes = round(row.source_minutes * scanned_fraction(snapshot), 1)
    else:
        row.kind = "released"
        row.source_minutes = 0.0
    row.clips = int(clips or 0)
    row.gpu_seconds = float(seconds or 0)
    return True


def reconcile_terminal(db, job):
    """Settle a stranded reservation from the terminal job record."""
    result = job.result or {}
    clips = len(result.get("clips") or [])
    seconds = 0.0
    if job.render_seconds is not None:
        seconds = max(0.0, float(job.render_seconds))
    elif job.started_at is not None and job.finished_at is not None:
        seconds = max(0.0, (job.finished_at - job.started_at).total_seconds())
    return settle_in_session(db, job.id, job.status, job.progress,
                             clips=clips, seconds=seconds)


def reconcile_terminal_reservations(db, user_id=None, period=None):
    """Repair committed terminal jobs whose usage transaction failed."""
    from models import Job, UsageEvent
    query = select(Job).join(UsageEvent, UsageEvent.job_id == Job.id).where(
        Job.kind == "run",
        Job.status.in_(("done", "error", "cancelled")),
        Job.finished_at.is_not(None),
        UsageEvent.kind.in_(("reserved", "unmetered")),
    )
    if user_id is not None:
        query = query.where(UsageEvent.user_id == _uuid(user_id))
    if period is not None:
        query = query.where(UsageEvent.period == period)
    jobs = db.execute(query).scalars().all()
    return sum(bool(reconcile_terminal(db, job)) for job in jobs)


def release(db, job_id):
    """Вернуть резерв прогона, закрытого сборщиком (воркер умер).

    Принимает открытую сессию: сборщик закрывает прогоны пачкой в своей.
    """
    from models import UsageEvent
    row = db.execute(
        select(UsageEvent).where(UsageEvent.job_id == _uuid(job_id))
    ).scalars().first()
    if row is not None and row.kind == "reserved":
        row.kind = "released"
        row.source_minutes = 0.0


def retention_days(db, user_id):
    """Срок хранения файлов по тарифу владельца."""
    from models import User
    user = db.get(User, _uuid(user_id))
    return plan_of(db, user).retention_days


def longest_retention(db):
    """Самый долгий срок хранения среди тарифов — для правила бакета."""
    from models import Plan
    return db.execute(select(func.max(Plan.retention_days))).scalar()
