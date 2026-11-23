"""История прогонов и занятое место — для вкладок профиля.

Форма ответа повторяет бывший мок профиля поле в поле: экраны были написаны на
нём заранее, и подключение было заменой источника, а не переделкой страницы.
Имена в camelCase — по той же причине. Мок удалён; за совпадением формы с тем,
что показывает профиль, следит tests/test_history_contract.py.
"""
import os

from sqlalchemy import func, select

from jobs import clip_feedback, clip_files, clip_versions, links
from obs import failures

# Прогон в истории — только законченный. Идущий или стоящий в очереди ещё не
# дал ни клипов, ни длительности, а место для него — на главной, где виден
# прогресс.
FINISHED = ("done", "error", "cancelled")
# Идущий прогон показывается отдельно от истории — полем `active` (план
# 2026-10-07): в счётчики, очистку и закрепление он не входит, а клипы его
# появляются в карточке по мере нарезки.
ACTIVE = ("queued", "running", "publishing")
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


def _resolve_title(job, clips, vod):
    """Человеческое название видео/стрима вместо сырой ссылки (source_url)."""
    import re

    # 1. Если в задаче уже сохранено валидное название (не URL и не заглушка)
    title = getattr(job, "title", None)
    if title and not title.startswith(("http://", "https://")) and title != "Unknown Title":
        return title

    # 2. Название из метаданных анализатора (progress.vod)
    vod_title = vod.get("title") if isinstance(vod, dict) else None
    if vod_title and not vod_title.startswith(("http://", "https://")) and vod_title != "Unknown Title":
        return vod_title

    # 3. Названия нарезанных клипов (в режиме «подряд» cutter формирует «Часть N. Название видео»)
    for clip in (clips or []):
        ctitle = clip.get("title") or ""
        m = re.match(r"^Часть\s+\d+[\.:\s\-]+(.+)$", ctitle, re.IGNORECASE)
        if m and m.group(1).strip():
            return m.group(1).strip()

    # 4. Локальный кэш метаданных (cache/meta_*.json, cache/yt_*.json)
    source_url = getattr(job, "source_url", "")
    if source_url:
        try:
            from utils import get_cached_vod_title
            cached = get_cached_vod_title(source_url)
            if cached and not cached.startswith(("http://", "https://")) and cached != "Unknown Title":
                return cached
        except Exception:
            pass

    # 5. Крайний fallback — что есть (title или source_url)
    return title or source_url or ""


def _decor(clip, job_id):
    """Что вшито в клип, нарезанный после переноса субтитров (у него есть
    слова, и оформление вшивается в окне клипа). bare — в файле пока ничего
    не вшито, и «Скачать» сначала предлагает вшить (план субтитров, этап 6).
    У старых клипов субтитры вшиты при нарезке — им ничего не предлагаем.
    """
    if not clip.get("words"):
        return {"words": False, "bare": False, "subtitlesBurned": None}
    burned = clip_versions.burned_subtitles(clip, job_id)
    return {"words": True, "bare": burned is None, "subtitlesBurned": burned}


def _subtitle_status(clip, job_id):
    """Show notices for the active clip version, not an older failed burn."""
    source = clip.get("subtitles")
    source = source if isinstance(source, dict) else {}
    warning = clip.get("subtitle_warning") or source.get("warning") or None
    error = clip.get("subtitle_error") or source.get("error") or None
    name = clip.get("clip") or clip.get("vertical_file")
    if name:
        from config import OUTPUT_DIR
        details = clip_versions.active_details(
            os.path.join(OUTPUT_DIR, os.path.basename(str(job_id))),
            clip_versions.clean_base_of(name),
        )
        if any(key in details for key in ("subtitles", "subtitle_warning", "subtitle_error")):
            active = details.get("subtitles")
            active = active if isinstance(active, dict) else {}
            warning = details.get("subtitle_warning") or active.get("warning") or None
            error = details.get("subtitle_error") or active.get("error") or None
    # Active version details may come from an older clip index, independently
    # of the sanitized clip record returned by links.sign().
    return {"subtitleWarning": failures.strip_paths(warning) if warning else warning,
            "subtitleError": failures.strip_paths(error) if error else error}


def _run(job, clips, progress=None, ratings=None):
    """Строка истории с оценками клипов по их ключам."""
    params = job.params or {}
    ratings = ratings or {}
    # У идущего прогона снимок в базе пишется только в конце (runner._finish),
    # и длительность записи с названием берутся из живого снимка в Redis.
    progress = progress if progress is not None else (job.progress or {})
    vod = progress.get("vod") or {}
    elapsed = 0
    if job.started_at and job.finished_at:
        elapsed = round((job.finished_at - job.started_at).total_seconds())
    # Длительность записи — знаменатель в отрезке «где в эфире нашёлся
    # момент». Её пишет анализатора, но у отменённого на раннем шаге прогона её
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

    # Отметки человека (план 2026-10-05). getattr — у задачи до миграции и у
    # заглушек в тестах контракта этих полей нет.
    pinned_at = getattr(job, "pinned_at", None)
    favorites = set(getattr(job, "favorite_clips", None) or [])
    return {
        "runId": str(job.id),
        **({"kind": "stream", "endReason": (job.facts or {}).get("end_reason")}
           if getattr(job, "kind", "run") == "stream" else {}),
        "vodId": job.vod_id,
        "platform": job.platform,
        "title": _resolve_title(job, clips, vod),
        "sourceUrl": getattr(job, "source_url", ""),
        "sourceCredit": source_credit,
        "startedAt": (job.started_at or job.queued_at).isoformat(),
        "vodDurationSec": duration,
        "status": _run_status(job),
        # Worker stores only its short, sanitized human message here; the
        # diagnostic traceback remains in error_detail and never enters history.
        "errorMessage": failures.strip_paths(getattr(job, "error", None) or "") if job.status == "error" else "",
        "errorKind": (getattr(job, "error_kind", None) or "") if job.status == "error" else "",
        "reranker": params.get("reranker", "off"),
        "elapsedSec": elapsed,
        "expiresAt": None,
        "pinned": pinned_at is not None,
        "pinnedAt": pinned_at.isoformat() if pinned_at else None,
        "clips": [{
            # Ключ, по которому клип удаляют и отмечают звездой: uid, у
            # прогонов до него — имя файла (jobs/clip_files.clip_key).
            "key": clip_files.clip_key(clip),
            "favorite": clip_files.clip_key(clip) in favorites,
            # Оценка беты (jobs/clip_feedback) или null — ещё не оценён.
            "rating": ratings.get(clip_files.clip_key(clip)),
            "candidateId": clip.get("candidate_id") or clip.get("clip"),
            **({"alreadyFromLive": True} if clip.get("already_from_live") is True else {}),
            "atSec": _seconds(clip.get("event_time")),
            "durationSec": float(clip.get("duration_s") or 0),
            "title": clip.get("title") or "",
            "vertical": clip.get("vertical_mode") or params.get("vertical", "off"),
            "subtitleStyle": clip.get("subtitle_style") or params.get("subtitle_style", ""),
            "resolution": params.get("resolution", "1080p"),
            "burnSubs": bool(params.get("burn_subs")),
            **_subtitle_status(clip, job.id),
            **_decor(clip, job.id),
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


def _finished_runs(user):
    """Законченные прогоны человека — то, из чего состоит история.

    Прогоны записей и эфиров. Дорезка (kind='extend') кладёт клипы в свой прогон и
    отдельной строкой истории не бывает — человек нарезал одну запись.
    """
    from models import Job
    from jobs.stream_status import visible_job

    return select(Job).where(Job.user_id == user.id, Job.status.in_(FINISHED),
                             Job.kind.in_(("run", "stream")), visible_job())


def count_for(user):
    """Сколько нарезок в истории всего — и за пределами показанных свежих.

    Окно «Очистить всю историю» называет число того, что удалит, и оно
    обязано быть правдой, а не числом загруженных строк.
    """
    with _session() as db:
        return db.execute(
            select(func.count()).select_from(_finished_runs(user).subquery())
        ).scalar_one()


def runs_for(user, limit=50, job_id=None):
    """Законченные прогоны человека, свежие сверху, со свежими ссылками.

    Закреплённые приходят всегда, даже если старше `limit` свежих.
    """
    from models import Clip, Job, PilotFeedback
    from jobs import clip_visibility

    query = _finished_runs(user)
    expiry_query = select(Clip.job_id, func.min(Clip.expires_at)).where(Clip.user_id == user.id)
    if job_id is not None:
        query = query.where(Job.id == job_id)
        expiry_query = expiry_query.where(Clip.job_id == job_id)
    with _session() as db:
        jobs = db.execute(query.order_by(Job.queued_at.desc()).limit(limit)).scalars().all()
        if job_id is None:
            # Закреплённые — все, а не только попавшие в свежие: закрепляют
            # как раз то, что не должно уехать вниз, и старая закреплённая
            # нарезка не может пропасть из истории из-за лимита.
            seen = {job.id for job in jobs}
            jobs += [job for job in db.execute(
                query.where(Job.pinned_at.is_not(None)).order_by(Job.pinned_at.desc())
            ).scalars() if job.id not in seen]
        expiry = dict(db.execute(expiry_query.group_by(Clip.job_id)).all())
        ratings = clip_feedback.ratings_for(db, user.id, [job.id for job in jobs])
        feedback = {row.job_id: row for row in db.execute(
            select(PilotFeedback).where(
                PilotFeedback.user_id == user.id,
                PilotFeedback.job_id.in_([job.id for job in jobs]))
        ).scalars().all()} if jobs else {}
        # Строки отвязываются от сессии: ссылки подписываются уже после неё.
        updated = False
        snapshot = []
        for job in jobs:
            clips_list = clip_visibility.clips(job)
            progress = job.progress or {}
            vod = progress.get("vod") or {}
            resolved_title = _resolve_title(job, clips_list, vod)
            if (not job.title or job.title.startswith(("http://", "https://"))) and resolved_title and not resolved_title.startswith(("http://", "https://")):
                job.title = resolved_title
                updated = True
            snapshot.append((job, clips_list, feedback.get(job.id)))
        if updated:
            try:
                db.commit()
            except Exception:
                db.rollback()

    runs = []
    for job, clips, submitted_feedback in snapshot:
        signed, _plot = links.sign(clips, None, user.id)
        run = _run(job, signed, ratings=ratings.get(job.id))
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
def _live(job, progress):
    """Ход идущего прогона — для карточки «режется» в истории.

    `expected` — сколько клипов заказано: карточка ставит заготовки под ещё не
    нарезанные. `stale` — воркер давно не стучал: сборщик закроет прогон на
    следующем запросе, а пока карточка честно говорит, что он, похоже,
    прервался, а не рисует застывший процент.
    """
    from auth.sessions import now
    from jobs.sweeper import STALE_AFTER

    cutting = progress.get("cutting") or {}
    stale = bool(job.status == "running" and job.heartbeat_at is not None
                 and now() - job.heartbeat_at > STALE_AFTER)
    return {
        "stage": "queued" if job.status == "queued" else (progress.get("stage") or "resolving"),
        "percent": int(progress.get("percent") or 0),
        "cutting": ({"current": cutting.get("current"), "total": cutting.get("total")}
                    if cutting else None),
        "queued": job.status == "queued",
        "stale": stale,
        "expected": int((job.params or {}).get("top") or 0),
        "moments": len(progress.get("moments") or []),
    }


def active_run(user):
    """Идущий или ждущий очереди прогон в форме истории — или None.

    Сборщик призраков — перед поиском, как и перед постановкой задачи: прогон
    умершего воркера иначе висел бы в истории идущим, пока кто-нибудь не
    запустит новый. Активный прогон у человека один (уникальный индекс).
    Клипы — частичный список: раннер дописывает его после заливки каждого
    клипа (runner._save_partial).
    """
    from jobs import bus
    from jobs.sweeper import sweep_stale
    from models import Clip, Job
    from jobs.stream_status import visible_job

    with _session() as db:
        sweep_stale(db)
        job = db.execute(
            select(Job).where(Job.user_id == user.id, Job.kind.in_(("run", "stream")),
                              Job.status.in_(ACTIVE), visible_job())
            .order_by(Job.queued_at.desc()).limit(1)
        ).scalar_one_or_none()
        if job is None:
            return None
        clips = list((job.result or {}).get("clips", []))
        expires = db.execute(
            select(func.min(Clip.expires_at)).where(Clip.job_id == job.id)
        ).scalar()
        # Оценку, как и звезду, ставят и по ходу нарезки.
        ratings = clip_feedback.ratings_for(db, user.id, [job.id]).get(job.id)
        stream_progress = None
        if job.kind == "stream":
            from jobs.stream_status import public_progress

            stream_progress = public_progress(db, job)

    if stream_progress is not None:
        progress = stream_progress
    elif job.status == "publishing":
        progress = job.progress or {}
    else:
        progress = bus.read_progress(str(job.id)) or {}
    signed, _plot = links.sign(clips, None, user.id)
    run = _run(job, signed, progress=progress, ratings=ratings)
    run["status"] = job.status
    run["live"] = _live(job, progress)
    if stream_progress is not None:
        run["live"].update(stage=stream_progress["stage"], expected=None,
                           moments=stream_progress["moments"]["found"])
    run["expiresAt"] = expires.isoformat() if expires else None
    return run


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
    from jobs import output_budget, quota
    from models import Clip

    with _session() as db:
        total = db.execute(
            select(func.coalesce(func.sum(Clip.bytes), 0))
            .where(Clip.user_id == user.id)
        ).scalar_one()
        charged = output_budget.charged_bytes(db, user.id)
        # Срок — по тарифу человека: у платного он дольше (этап 5).
        days = quota.retention_days(db, user.id)
    return {"outputBytes": int(total), "outputChargedBytes": charged,
            "outputLimitBytes": output_budget.limit_bytes(),
            "cacheBytes": 0, "freeBytes": 0, "retentionDays": days}
