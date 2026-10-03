"""История прогонов и занятое место — для вкладок профиля.

Форма ответа повторяет бывший мок профиля поле в поле: экраны были написаны на
нём заранее, и подключение было заменой источника, а не переделкой страницы.
Имена в camelCase — по той же причине. Мок удалён; за совпадением формы с тем,
что показывает профиль, следит tests/test_history_contract.py.
"""
from sqlalchemy import func, select

from jobs import links

# Прогон в истории — только законченный. Идущий или стоящий в очереди ещё не
# дал ни клипов, ни длительности, а место для него — на главной, где виден
# прогресс.
FINISHED = ("done", "error", "cancelled")
# Статус прогона глазами человека. Пайплайн различает хороший результат,
# результат без переранжирования и частичный; задача — только «сделано / нет».
KNOWN_RUN_STATUSES = ("ok", "degraded", "partial", "empty")


def _session():
    from db import session_factory
    return session_factory()()


def _seconds(value):
    """«1:25:45» или «25:45» — в секунды. Время момента пайплайн пишет строкой."""
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return float(value)
    total = 0.0
    try:
        for part in str(value).split(":"):
            total = total * 60 + float(part)
    except ValueError:
        return 0.0
    return total


def _run_status(job):
    if job.status == "error":
        return "error"
    if job.status == "cancelled":
        return "cancelled"
    status = (job.result or {}).get("status")
    return status if status in KNOWN_RUN_STATUSES else "ok"


def _run(job, clips):
    params = job.params or {}
    progress = job.progress or {}
    vod = progress.get("vod") or {}
    elapsed = 0
    if job.started_at and job.finished_at:
        elapsed = round((job.finished_at - job.started_at).total_seconds())
    # Длительность записи — знаменатель в отрезке «где в эфире нашёлся
    # момент». Её пишет анализатор, но у отменённого на раннем шаге прогона её
    # нет, и деление на ноль нарисовало бы в профиле NaN вместо отрезка.
    duration = float(vod.get("duration") or 0)
    if duration <= 0:
        duration = max([_seconds(clip.get("event_time")) + float(clip.get("duration_s") or 0)
                        for clip in clips] or [1.0])
    # Пайплайн записывает одну и ту же подпись автора в каждый готовый клип.
    # В частичном результате первый клип может её не содержать.
    source_credit = ""
    for clip in clips:
        source_credit = (clip.get("description") or "").strip()
        if source_credit:
            break
    return {
        "runId": str(job.id),
        "vodId": job.vod_id,
        "platform": job.platform,
        "title": job.title or vod.get("title") or job.source_url,
        "sourceCredit": source_credit,
        "startedAt": (job.started_at or job.queued_at).isoformat(),
        "vodDurationSec": duration,
        "status": _run_status(job),
        "reranker": params.get("reranker", "off"),
        "elapsedSec": elapsed,
        "expiresAt": None,
        "clips": [{
            "candidateId": clip.get("candidate_id") or clip.get("clip"),
            "atSec": _seconds(clip.get("event_time")),
            "durationSec": float(clip.get("duration_s") or 0),
            "title": clip.get("title") or "",
            "vertical": clip.get("vertical_mode") or params.get("vertical", "off"),
            "subtitleStyle": clip.get("subtitle_style") or params.get("subtitle_style", ""),
            "resolution": params.get("resolution", "1080p"),
            "burnSubs": bool(params.get("burn_subs")),
            "thumb": clip.get("thumb_url"),
            "url": clip.get("url"),
            "verticalUrl": clip.get("vertical_url"),
            "mainUrl": (clip.get("vertical_url")
                        if (clip.get("vertical_mode") or params.get("vertical", "off")) != "off"
                        and clip.get("vertical_url") else clip.get("url")),
            "downloadUrl": (clip.get("vertical_url_download")
                            if (clip.get("vertical_mode") or params.get("vertical", "off")) != "off"
                            and clip.get("vertical_url_download")
                            else (clip.get("url_download") or clip.get("vertical_url") or clip.get("url"))),
            "clipIds": clip.get("files") or {},
        } for clip in clips],
    }


def runs_for(user, limit=50, job_id=None):
    """Законченные прогоны человека, свежие сверху, со свежими ссылками."""
    from models import Clip, Job, PilotFeedback

    query = select(Job).where(Job.user_id == user.id, Job.status.in_(FINISHED))
    expiry_query = select(Clip.job_id, func.min(Clip.expires_at)).where(Clip.user_id == user.id)
    if job_id is not None:
        query = query.where(Job.id == job_id)
        expiry_query = expiry_query.where(Clip.job_id == job_id)
    with _session() as db:
        jobs = db.execute(query.order_by(Job.queued_at.desc()).limit(limit)).scalars().all()
        expiry = dict(db.execute(expiry_query.group_by(Clip.job_id)).all())
        feedback = {row.job_id: row for row in db.execute(
            select(PilotFeedback).where(
                PilotFeedback.user_id == user.id,
                PilotFeedback.job_id.in_([job.id for job in jobs]))
        ).scalars().all()} if jobs else {}
        # Строки отвязываются от сессии: ссылки подписываются уже после неё.
        snapshot = [(job, list((job.result or {}).get("clips", [])), feedback.get(job.id))
                    for job in jobs]

    runs = []
    for job, clips, submitted_feedback in snapshot:
        signed, _plot = links.sign(clips, None, user.id)
        run = _run(job, signed)
        moment = expiry.get(job.id)
        run["expiresAt"] = moment.isoformat() if moment else None
        run["feedback"] = _feedback(submitted_feedback)
        runs.append(run)
    return runs


def _feedback(row):
    if row is None:
        return None
    return {"rating": row.rating, "note": row.note,
            "updatedAt": row.updated_at.isoformat() if row.updated_at else None}


def run_for(job_id, user):
    """Один прогон. Кривой идентификатор отвечает так же, как чужой: None."""
    import uuid
    try:
        key = uuid.UUID(str(job_id))
    except ValueError:
        return None
    runs = runs_for(user, limit=1, job_id=key)
    return runs[0] if runs else None


def usage_for(user):
    """Сколько места занимают файлы человека.

    Считается по таблице, а не обходом бакета: обход — это запросы к хранилищу
    на каждый показ вкладки, а размеры и так записаны при заливке.
    """
    from jobs import quota
    from models import Clip

    with _session() as db:
        total = db.execute(
            select(func.coalesce(func.sum(Clip.bytes), 0))
            .where(Clip.user_id == user.id)
        ).scalar_one()
        # Срок — по тарифу человека: у платного он дольше (этап 5).
        days = quota.retention_days(db, user.id)
    return {"outputBytes": int(total), "cacheBytes": 0, "freeBytes": 0,
            "retentionDays": days}
