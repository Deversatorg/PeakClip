"""Прогон через очередь: режим сервиса.

Задача — строка в базе, работа — в воркере, состояние на время ожидания — в
Redis. Веб-процесс здесь только записывает и читает: он не считает ничего и
переживает перезапуск, не унося с собой чужой прогон.

Пара с local.py: тот же набор функций, но для одного человека без базы.
Выбирает между ними store.py — по наличию адреса базы.
"""
import uuid
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

import blobs
from jobs import bus, clip_feedback, clip_files, links, queue
from jobs.sweeper import sweep_stale
from obs import failures
from settings import settings

ACTIVE = ("queued", "running", "publishing")
IDEMPOTENCY_WINDOW = timedelta(hours=24)


def _session():
    from db import session_factory
    return session_factory()()


def _job_or_none(db, job_id, user, *, for_update=False):
    """Задача этого человека; при необходимости блокирует строку до commit."""
    from models import Job
    try:
        key = uuid.UUID(str(job_id))
    except (ValueError, AttributeError, TypeError):
        return None
    job = db.get(Job, key, with_for_update=for_update)
    if job is None:
        return None
    if user is not None and str(job.user_id) != str(user.id):
        return None
    return job


def _active_launch_conflict(db, user_id):
    from models import Job

    active = db.scalar(select(Job).where(Job.user_id == user_id, Job.status.in_(ACTIVE)))
    if active is None:
        return None
    return HTTPException(409, {"code": "active_job", "job_id": str(active.id),
                               "kind": active.kind, "message": "Уже выполняется другой запуск."})


def _idempotency_row(db, user_id, key_hash):
    from models import Job
    return db.execute(select(Job).where(
        Job.user_id == user_id, Job.idempotency_key_hash == key_hash
    )).scalar_one_or_none()


def _idempotency_result(job, request_hash, moment):
    if (job is None or job.idempotency_expires_at is None
            or job.idempotency_expires_at <= moment):
        return None
    if job.idempotency_request_hash != request_hash:
        raise HTTPException(409, "idempotency_conflict")
    # Enqueue failed before the worker accepted the job. The browser retains
    # the key on 503, so replay must try a new launch after Redis recovers.
    if job.status == "error" and job.error_kind == "QueueUnavailable":
        return None
    return str(job.id)


def idempotent_job(user, key_hash, request_hash):
    """Return an already accepted launch before pause/rate/quota admission."""
    from auth.sessions import now
    with _session() as db:
        return _idempotency_result(
            _idempotency_row(db, user.id, key_hash), request_hash, now())


def create(req, user, unmetered=False, *, idempotency=None, admit=None, stream_source=None):
    """Строка в базе плюс задача в очереди. Возвращает идентификатор.

    `unmetered` — лимиты сняты режимом разработчика. Флаг едет к воркеру в
    параметрах прогона, но полем JobRequest не является: его ставит сервер
    после проверки прав, а не присылает браузер.
    """
    from models import Job, User

    params = req.launch_params()
    stream = stream_source is not None
    if unmetered:
        params["unmetered"] = True

    with _session() as db:
        # Перед постановкой — уборка призраков: прогон умершего воркера иначе
        # навсегда займёт место единственного активного и человек больше
        # ничего не запустит.
        sweep_stale(db)

        # Один замок на короткую транзакцию постановки. Без него два API-процесса
        # могут одновременно увидеть свободное последнее место и переполнить
        # очередь. Воркеры и чтение состояния этот замок не задерживает.
        db.execute(text("SELECT pg_advisory_xact_lock(806049271)"))
        owner = db.execute(
            select(User).where(User.id == user.id).with_for_update()
        ).scalar_one_or_none()
        if owner is None or owner.deleted_at is not None:
            raise HTTPException(401, "Нужно войти")

        moment = None
        if idempotency is not None:
            from auth.sessions import now
            key_hash, request_hash = idempotency
            moment = now()
            prior = _idempotency_row(db, user.id, key_hash)
            replay = _idempotency_result(prior, request_hash, moment)
            if replay is not None:
                return replay
            if prior is not None:
                # A key may be reused after 24 hours. Release its unique claim
                # while retaining the original job in the 90-day history.
                prior.idempotency_key_hash = None
                prior.idempotency_request_hash = None
                prior.idempotency_expires_at = None
                db.flush()

        if stream:
            if owner.role != "admin":
                raise HTTPException(403, "stream_admin_required")
            if conflict := _active_launch_conflict(db, owner.id):
                raise conflict
        else:
            if not queue.available():
                raise HTTPException(503, "queue_unavailable")
            queued_count = db.scalar(select(func.count()).select_from(Job).where(
                Job.status == "queued", Job.kind != "stream")) or 0
            if queued_count >= settings.queue_max_waiting:
                raise HTTPException(503, "queue_full", headers={"Retry-After": "30"})

        if req.source_stream_job_id is not None:
            from jobs.stream_archive import source_job

            if source_job(db, req.source_stream_job_id, owner.id, req.platform, req.url) is None:
                raise HTTPException(404, "stream_archive_not_found")
        if admit is not None:
            admit(db)

        from utils import get_cached_vod_title
        title = (req.url.rsplit("/", 1)[-1] if stream else get_cached_vod_title(req.url)) or ""

        job = Job(
            user_id=user.id,
            status="queued",
            kind="stream" if stream else "run",
            platform=req.platform,
            source_url=req.url,
            vod_id="" if stream else _vod_id(req.url),
            title=title,
            params=params,
            idempotency_key_hash=idempotency[0] if idempotency else None,
            idempotency_request_hash=idempotency[1] if idempotency else None,
            idempotency_expires_at=moment + IDEMPOTENCY_WINDOW if idempotency else None,
        )
        try:
            if stream:
                from jobs import stream_store

                stream_store.admit_session(db, job, stream_source, settings.stream_host_id)
            else:
                db.add(job)
            db.commit()
        except IntegrityError:
            db.rollback()
            conflict = _active_launch_conflict(db, user.id)
            if conflict is not None and (stream or conflict.detail["kind"] == "stream"):
                raise conflict from None
            # Уникальный частичный индекс: один активный прогон на человека.
            # Два запроса в одну секунду проверку в коде обошли бы, а его — нет.
            raise HTTPException(409, "Уже выполняется другой запуск. "
                                     "Дождитесь его завершения.") from None
        job_id = str(job.id)

    if stream:
        return job_id
    try:
        enqueued = queue.enqueue(job_id)
    except Exception as exc:  # noqa: BLE001 — Redis may fail after DB commit
        # The command might have reached Redis even if its reply was lost.
        # Reconcile against the DB below instead of leaving a queued ghost.
        print(f"queue_enqueue_failed error_kind={type(exc).__name__}", flush=True)
        enqueued = False
    if not enqueued:
        with _session() as db:
            job = db.execute(select(Job).where(Job.id == uuid.UUID(job_id))
                             .with_for_update()).scalar_one_or_none()
            if job is not None and job.status == "queued":
                from auth.sessions import now
                job.status = "error"
                job.error = "Очередь недоступна: задача не поставлена"
                # Причиной в метриках: это поломка самого сервиса, а не
                # прогона, и разбирается она отдельно от падений пайплайна.
                job.error_kind = "QueueUnavailable"
                job.finished_at = now()
                db.commit()
            elif job is not None:
                # A worker already picked it up before the Redis reply failed.
                return job_id
        raise HTTPException(503, "queue_unavailable")
    return job_id


def _vod_id(url):
    from utils import extract_vod_id
    try:
        return (extract_vod_id(url) or "")[:64]
    except Exception:
        return ""


def _iso(moment):
    return moment.isoformat() if moment else None


def describe(job):
    """Прогон глазами страницы, которая открылась заново (план 2026-10-07).

    Время старта — серверное: часы прогона на странице идут от него, а не от
    момента, когда человек перезашёл. У дорезки есть родитель — восстанавливать
    страница будет его.
    """
    from jobs.store import public_params
    return {
        "job_id": str(job.id),
        "kind": job.kind,
        "parent_id": str(job.parent_id) if job.parent_id else None,
        "status": job.status,
        "title": job.title or "",
        "queued_at": _iso(job.queued_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
        "params": public_params(job.params),
    }


def resume_active_for(user):
    """Идущий или ждущий очереди прогон человека — или None.

    Уборка призраков — перед поиском, как и перед постановкой: прогон
    умершего воркера иначе числился бы идущим, и вернувшаяся страница
    показывала бы его вечно застывшим. Активный у человека один — это держит
    уникальный индекс, так что limit(1) ничего не прячет.
    """
    from models import Job
    if user is None:
        return None
    with _session() as db:
        sweep_stale(db)
        job = db.execute(
            select(Job).where(Job.user_id == user.id, Job.status.in_(ACTIVE))
            .order_by(Job.queued_at.desc()).limit(1)
        ).scalar_one_or_none()
        return describe(job) if job is not None else None


def view(job_id, user, log_from=0):
    with _session() as db:
        job = _job_or_none(db, job_id, user)
        if job is None:
            return None
        from jobs.stream_status import deletion_requested

        if deletion_requested(job):
            return None
        meta = describe(job)
        is_stream = job.kind == "stream"
        if is_stream:
            from jobs.stream_status import public_progress

            stream_progress = public_progress(db, job)
        if job.kind == "run" and job.status in ("done", "error", "cancelled"):
            from jobs.store import retry_params
            meta["retry_params"] = retry_params(job.params)
        result = dict(job.result or {})
        from jobs import clip_visibility
        result.pop("clips", None)
        clips = [dict(clip) for clip in clip_visibility.clips(job)]
        folder = str(job.id)
        status = job.status
        error = job.error
        error_kind = job.error_kind
        submitted = job.feedback_submitted
        stored_progress = job.progress
        extension = (latest_extension(db, job.id)
                     if job.kind == "run" and clip_visibility.available(job) else None)
        params = dict(job.params or {})
        # Оценки беты — окно клипа показывает выбранное слово сразу.
        ratings = clip_feedback.ratings_for(db, job.user_id, [job.id]).get(job.id, {})

    lines, total = ([], 0) if is_stream else bus.read_log(job_id, log_from)
    # Redis may still contain lines written before worker-side redaction (or
    # by another producer). Enforce the public boundary when reading too.
    lines = [failures.strip_paths(line) for line in lines]
    # Снимок из Redis — пока прогон идёт; после завершения он там ещё сутки, но
    # итоговый снимок лежит в базе и переживает их.
    # The GPU worker's Redis snapshot may still say "finished" while the
    # independent publisher is transferring files. The DB snapshot is the
    # authoritative state for this handoff.
    live = None if is_stream or status in ("publishing", "error") else bus.read_progress(job_id)
    from jobs.rerender import restore_available
    for clip in clips:
        clip["restorable"] = restore_available(folder, clip)
    # Ссылки на файлы подписываются при чтении: сохранённая ссылка протухла бы
    # через 15 минут у человека на глазах.
    clips, signed_plot = links.sign(clips, result.get("plot_id"),
                                    user.id if user is not None else None, job.id)
    clips = [{**clip, "rating": ratings.get(clip_files.clip_key(clip))} for clip in clips]
    return {
        "status": status,
        "error": failures.strip_paths(error) if error else error,
        "error_kind": error_kind,
        "clips": clips,
        "result": result,
        "plot_url": (None if status == "error" else
                     (signed_plot if blobs.enabled() else result.get("plot_url"))),
        "feedback_submitted": bool(submitted),
        "progress": stream_progress if is_stream else ({k: v for k, v in (stored_progress or {}).items()
                      if k not in ("clips", "partial", "plot_url")}
                     if status == "error" else live or stored_progress or {}),
        "log_lines": lines,
        "log_total": total,
        "extension": extension,
        # «Подряд» — части записи по порядку: их не заменяют, а дорезают
        # следующие; странице это надо знать до первого нажатия.
        "sequential": _sequential(result, params),
        # Готовый клип: удалить можно, дорезать и заменить — нечем.
        "single_clip": _single_clip(result, params),
        "job": meta,
    }


def _sequential(result, params):
    from jobs import moment_pool
    return moment_pool.is_sequential(result, params)


def _single_clip(result, params):
    from jobs import moment_pool
    return moment_pool.is_single_clip(result, params)


def latest_extension(db, job_id):
    """Активная или последняя дорезка прогона — для страницы, или None.

    Страница по ней узнаёт, какие клипы ещё режутся и какие операции не
    удались (план управления клипами, этап 6). Последняя по времени
    постановки: активная всегда новее законченных — две активные сразу не
    пускает уникальный индекс «один активный прогон на человека».
    """
    from models import Job
    row = db.execute(
        select(Job).where(Job.parent_id == job_id, Job.kind == "extend")
        .order_by(Job.queued_at.desc()).limit(1)
    ).scalar_one_or_none()
    if row is None:
        return None
    # Old rows may predate write-side sanitization. The parent job endpoint
    # returns this payload directly, so clean both levels at the read boundary.
    ops = []
    for op in (row.params or {}).get("ops") or []:
        if isinstance(op, dict):
            op = dict(op)
            op.pop("attempt", None)
            if op.get("error"):
                op["error"] = failures.strip_paths(op["error"])
        ops.append(op)
    return {"id": str(row.id), "status": row.status,
            "error": failures.strip_paths(row.error) if row.error else row.error,
            "ops": ops}


def owns_folder(folder, user):
    """Принадлежит ли папка результата этому человеку.

    Папка называется идентификатором задачи, так что вопрос сводится к «чья
    это задача». Старые папки с названиями стримов (до этапа 3) не принадлежат
    никому из пользователей сервиса — и не отдаются никому.
    """
    if user is None:
        return False
    with _session() as db:
        from models import User
        owner = db.get(User, user.id)
        if owner is None or owner.deleted_at is not None:
            return False
        from jobs import clip_visibility
        return clip_visibility.available(_job_or_none(db, folder, user))


def cancel(job_id, user):
    with _session() as db:
        # Worker pickup locks the same row until it commits "running". Wait
        # here so a concurrent cancel cannot act on stale "queued" and then
        # clear the Redis cancel flag from a worker that has already started.
        job = _job_or_none(db, job_id, user, for_update=True)
        if job is None:
            return None
        if job.status not in ACTIVE:
            return {"ok": False, "status": job.status}
        if job.kind == "stream":
            from jobs.stream_store import request_stop

            if not request_stop(db, job.id):
                raise HTTPException(409, "stream_session_missing")
            db.commit()
            return {"ok": True, "status": "finishing"}
        if job.status == "publishing":
            handoff = dict(job.publication_data or {})
            handoff["cancel_requested"] = True
            job.publication_data = handoff
            db.commit()
            return {"ok": True, "status": "publishing"}
        was_queued = job.status == "queued"
        if was_queued:
            # До воркера задача не дошла: закрываем сразу, ждать некого.
            job.status = "cancelled"
            job.error = "Задача отменена пользователем"
            from auth.sessions import now
            job.finished_at = now()
            db.commit()

    # Мягкая отмена: флаг видит пайплайн и выходит сам, прибрав за собой.
    recorded = bus.request_cancel(job_id)
    if not was_queued and not recorded:
        raise HTTPException(503, "cancel_unavailable",
                            headers={"Retry-After": "5"})
    if was_queued:
        queue.stop(job_id)
        bus.clear(job_id)
    return {"ok": True, "status": "cancelled"}


def force_stop(job_id, user):
    """Снять задачу грубо, если мягкая отмена не сработала.

    Отдельным действием, а не по таймеру внутри `cancel`: убийство процесса
    обрывает кодирование на середине и оставляет хвосты, поэтому такое решение
    принимает человек, а не секундомер.
    """
    with _session() as db:
        job = _job_or_none(db, job_id, user)
        if job is None:
            return None
        if job.status == "publishing":
            return cancel(job_id, user)
    return {"ok": queue.stop(job_id)}


def _apply_clip_update(job, filename, new_title, files=None):
    """Update one clip in the locked Job row without committing the session."""
    payload = dict(job.result or {})
    clips = [dict(clip) for clip in payload.get("clips", [])]
    touched = False
    for clip in clips:
        if clip.get("clip") == filename or clip.get("vertical_file") == filename:
            if new_title is not None:
                clip["title"] = new_title
            if files:
                clip["files"] = {**(clip.get("files") or {}), **files}
            touched = True
    if touched:
        payload["clips"] = clips
        job.result = payload
    return touched


def rename_clip(folder, filename, new_title, user, files=None):
    """Новое название клипа после перерисовки заголовка.

    Папка результата называется идентификатором задачи (см. runner), поэтому
    имя папки — это и есть job_id: искать по всем прогонам не нужно.

    `files` — строки clips новой версии файлов. Запись прогона начинает
    указывать на них: история в профиле и повторное открытие страницы должны
    показывать клип с новым заголовком, а не прежнюю версию.

    Под блокировкой строки — как и удаление клипа (jobs/clip_manage): обе
    правки читают весь список и пишут его целиком, и без очереди между ними
    удалённый клип вернулся бы в список.
    """
    from jobs.clip_manage import locked_job
    with _session() as db:
        job = locked_job(db, folder, user)
        if job is None or job.retention_state != "live":
            return False
        touched = _apply_clip_update(job, filename, new_title, files)
        if touched:
            db.commit()
        return touched


def mark_feedback(job_id, user):
    with _session() as db:
        job = _job_or_none(db, job_id, user)
        if job is None:
            return
        job.feedback_submitted = True
        db.commit()


def busy_moments(extension):
    """Моменты операций активной дорезки, которые ещё не дорезаны."""
    if not extension or extension.get("status") not in ACTIVE:
        return []
    return [op.get("candidate_id") for op in extension.get("ops") or []
            if op.get("state") in ("pending", "working") and op.get("candidate_id")]


def moments_for(job_id, user):
    """Свободные моменты прогона — для панели «Выбрать момент» (этап 4).

    Пул здесь не расширяется: расширение — пересчёт по чату или карте
    перемоток, ему место в воркере дорезки, а не в запросе страницы.
    """
    from jobs import moment_pool
    from jobs.clip_manage import ClipManageError
    with _session() as db:
        job = _job_or_none(db, job_id, user)
        from jobs import clip_visibility
        if job is None or job.kind != "run" or not clip_visibility.available(job):
            raise ClipManageError(404, "not_found", "Задача не найдена")
        if job.status not in ACTIVE and job.status != "done":
            raise ClipManageError(404, "not_found", "Задача не найдена")
        result = dict(job.result or {})
        params = dict(job.params or {})
        extension = latest_extension(db, job.id)
    if result.get("comparison"):
        raise ClipManageError(409, "comparison",
                              "В слепом сравнении набор клипов не меняется")
    if moment_pool.is_single_clip(result, params):
        return {"mode": "clip", "moments": []}
    sequential = moment_pool.is_sequential(result, params)
    return {"mode": "sequential" if sequential else "highlights",
            "moments": moment_pool.public_remaining(result, busy_moments(extension), params)}


def delete_clip(job_id, user, key):
    """Удалить клип из набора прогона (jobs/clip_manage)."""
    from jobs import clip_manage
    return clip_manage.delete_clip(job_id, user, key)


def recent(user, limit=20):
    """История прогонов человека — для вкладки профиля (этап 4)."""
    from models import Job
    from jobs import clip_visibility
    with _session() as db:
        rows = db.execute(
            select(Job).where(Job.user_id == user.id, Job.kind == "run")
            .order_by(Job.queued_at.desc()).limit(limit)
        ).scalars().all()
        return [{
            "runId": str(row.id),
            "vodId": row.vod_id,
            "platform": row.platform,
            "title": row.title,
            "startedAt": (row.started_at or row.queued_at).isoformat(),
            "status": row.status,
            "clips": clip_visibility.clips(row),
        } for row in rows]


def active_for(user):
    """Small owner-scoped status for a returning user's persistent job."""
    from models import Job
    with _session() as db:
        row = db.execute(
            select(Job).where(Job.user_id == user.id, Job.status.in_(ACTIVE))
            .order_by(Job.queued_at.desc()).limit(1)
        ).scalar_one_or_none()
        if row is None:
            return None
        job_id = str(row.id)
        status = row.status
        is_stream = row.kind == "stream"
        platform = row.platform
        title = row.title
        queued_at = row.queued_at.isoformat()
        stored_progress = row.progress or {}

    progress = stored_progress if is_stream else bus.read_progress(job_id) or stored_progress
    if not isinstance(progress, dict):
        progress = {}
    try:
        percent = max(0, min(100, int(progress.get("percent") or 0)))
    except (TypeError, ValueError):
        percent = 0
    vod = progress.get("vod") or {}
    if not isinstance(vod, dict):
        vod = {}
    return {
        "jobId": job_id,
        **({"kind": "stream"} if is_stream else {}),
        "status": status,
        "platform": platform,
        "title": title or vod.get("title") or "",
        "queuedAt": queued_at,
        "percent": percent,
    }
