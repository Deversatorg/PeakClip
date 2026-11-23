"""История в профиле: закрепление, избранное, удаление нарезки, очистка.

План 2026-10-05. Решения пользователя:

- закрепление — у нарезки (прогона): закреплённые стоят наверху списка;
  избранное — у клипа: звезда и фильтр «Избранное». Разные объекты и разный
  смысл — порядок против отбора, — поэтому одно не дублирует другое;
- удаление убирает и запись, и файлы: видео, субтитры, превью и версии в
  хранилище и на диске. Обычно место освобождается сразу, а при отказе
  хранилища удаление доводит до конца часовая уборка;
- «Очистить всю историю» удаляет всё, включая закреплённое и избранное.

Удаление, как и у клипа (jobs/clip_manage), — навсегда. «Отменить» живёт на
странице: запрос уходит через 5 секунд после нажатия. Очистка всей истории
спрашивает подтверждение окном.

Удаление создаёт в той же транзакции долговечную задачу очистки. После
коммита стираются объекты и папки; часовая уборка повторит сбой.

Минуты тарифа удаление не возвращает: у usage_events ключ на прогон
ondelete=SET NULL, расход за месяц остаётся каким был.
"""
from sqlalchemy import select

import blobs
from jobs.clip_manage import ClipManageError, active_extension, find_clip, lock_owner, locked_job
from jobs.history import ACTIVE, FINISHED


def _session():
    from db import session_factory
    return session_factory()()


def _now():
    from auth.sessions import now
    return now()


def _run(db, job_id, user, live=False):
    """Нарезка из истории этого человека под блокировкой строки.

    Дорезка, чужой и кривой идентификатор отвечают одинаково: в истории
    такой нарезки нет. Для `live=True` доступны и активные прогоны.
    """
    allowed = FINISHED + ACTIVE if live else FINISHED
    job = locked_job(db, job_id, user)
    if job is None or job.kind not in ("run", "stream") or job.status not in allowed:
        raise ClipManageError(404, "not_found", "Нарезка не найдена")
    return job


def set_pinned(job_id, user, pinned):
    """Закрепить нарезку наверху истории или открепить."""
    with _session() as db:
        job = _run(db, job_id, user)
        if not pinned:
            job.pinned_at = None
        elif job.pinned_at is None:
            # Повторное «закрепить» не двигает её в блоке закреплённых.
            job.pinned_at = _now()
        db.commit()
        return {"pinned": job.pinned_at is not None,
                "pinnedAt": job.pinned_at.isoformat() if job.pinned_at else None}


def set_favorite(job_id, user, key, favorite):
    """Отметить клип звездой или снять отметку. Ключ — jobs/clip_files.clip_key."""
    # Звезда у идущего прогона безопасна: отметки живут в своей колонке, а
    # раннер переписывает только `result`, и ключ клипа (uid) в частичном и
    # итоговом списке один и тот же (runner._run_pipeline).
    with _session() as db:
        job = _run(db, job_id, user, live=True)
        from jobs import clip_visibility
        if not clip_visibility.available(job):
            raise ClipManageError(404, "not_found", "Нарезка не найдена")
        if find_clip((job.result or {}).get("clips") or [], key) is None:
            raise ClipManageError(404, "clip_not_found",
                                  "Клип не найден — возможно, он уже удалён")
        # Новый список, а не правка старого: изменение внутри JSON-колонки
        # SQLAlchemy не замечает и в базу не пишет.
        keys = [k for k in job.favorite_clips or [] if k != key]
        if favorite:
            keys.append(key)
        job.favorite_clips = keys
        db.commit()
        return {"favorite": bool(favorite)}


def _busy(db, job):
    """Почему нарезку сейчас удалять нельзя — или None.

    Дорезка режет в папку и хранилище нарезки и дописывает её запись;
    перерисовка пишет новые версии клипов туда же. Удалённая под ними
    нарезка получила бы файлы, которые никто никогда не уберёт.
    """
    from jobs import queue, run_edit_claims
    if job.retention_state == "deleting":
        return ClipManageError(409, "run_expired",
                               "Файлы прогона удаляются — попробуйте позже")
    if active_extension(db, job.id) is not None:
        return ClipManageError(409, "extension_active",
                               "По нарезке ещё режутся клипы — дождитесь конца")
    if run_edit_claims.held(db, job.id):
        return ClipManageError(409, "render_pending",
                               "Клип нарезки сейчас перерисовывается — дождитесь конца")
    try:
        touches = queue.render_touches(job.id, None, job.user_id)
    except queue.RenderQueueUnavailable:
        return ClipManageError(503, "render_queue_unavailable",
                               "Не удалось проверить очередь перерисовок — попробуйте позже")
    if touches:
        return ClipManageError(409, "render_pending",
                               "Клип нарезки сейчас перерисовывается — дождитесь конца")
    return None


def delete_run(job_id, user):
    """Удалить нарезку из истории вместе со всеми её файлами.

    В базе уходит строка прогона, а за ней каскадом — строки его файлов и
    законченные дорезки. Возвращает {"removed_objects", "removed_folder"}.
    """
    with _session() as db:
        from jobs.edit_lock import try_user_edit_lock
        if not try_user_edit_lock(db, user.id):
            raise ClipManageError(409, "version_active",
                                  "Клип сейчас переключает версию — попробуйте позже")
        lock_owner(db, user)
        job = _run(db, job_id, user, live=True)
        if job.status in ACTIVE:
            if job.kind != "stream":
                raise ClipManageError(404, "not_found", "Нарезка не найдена")
            from jobs.stream_store import request_stop
            request_stop(db, job.id, delete=True)
            db.commit()
            return {"status": "finishing"}
        refusal = _busy(db, job)
        if refusal is not None:
            raise refusal
        from models import Clip, Job
        children = list(db.execute(select(Job.id).where(Job.parent_id == job.id)).scalars())
        bytes_pending = sum(db.scalars(select(Clip.bytes).where(Clip.job_id == job.id)))
        from jobs.deletion_tasks import schedule_run
        task_id = schedule_run(db, job, children, bytes_pending=bytes_pending)
        if job.status == "error":
            # Ratings/events have no Job foreign key so successful runs keep
            # their training labels after deletion. Failed runs must not turn
            # into unidentifiable orphan labels when their Job row is removed.
            from sqlalchemy import delete
            from models import ClipEvent, ClipRating
            db.execute(delete(ClipRating).where(ClipRating.job_id == job.id))
            db.execute(delete(ClipEvent).where(ClipEvent.job_id == job.id))
        db.delete(job)
        db.commit()
    return _purge(task_id)


def _purge(task_id):
    """Try the committed cleanup now; the hourly cleaner retries failures."""
    from jobs.deletion_tasks import process_one

    return process_one(task_id) or {"removed_objects": 0, "removed_folder": False}


def purge_stopped_streams(limit=50):
    """Finish history deletions requested before a live run stopped."""
    from models import Job, User

    with _session() as db:
        rows = db.execute(select(Job.id, User).join(User).where(
            Job.kind == "stream", Job.status.in_(FINISHED),
            Job.facts["stream_delete_requested"].as_boolean().is_(True),
            User.deleted_at.is_(None),
        ).order_by(Job.finished_at).limit(limit)).all()
    removed = 0
    for job_id, owner in rows:
        try:
            delete_run(job_id, owner)
        except ClipManageError:
            # Concurrent deletion or editing. An outstanding row stays eligible.
            continue
        removed += 1
    return removed


def clear_all(user):
    """Удалить всю историю человека. Возвращает {"deleted", "skipped"}.

    Нарезки, которые сейчас дорезаются или перерисовываются, пропускаются и
    считаются в `skipped`: страница говорит о них прямо, а не делает вид, что
    история пуста. Идущий прогон в историю не входит и не трогается.

    По одной нарезке, каждая в своей транзакции: сбой на середине оставляет
    удалённое удалённым, а остальное — целым, без нарезок наполовину.
    """
    from models import Job

    with _session() as db:
        ids = list(db.execute(
            select(Job.id).where(Job.user_id == user.id, Job.kind.in_(("run", "stream")),
                                 Job.status.in_(FINISHED))
        ).scalars())
    deleted = skipped = 0
    for job_id in ids:
        try:
            delete_run(job_id, user)
        except ClipManageError as exc:
            if exc.status == 404:   # удалена параллельно — цель достигнута
                continue
            skipped += 1
        else:
            deleted += 1
    return {"deleted": deleted, "skipped": skipped}
