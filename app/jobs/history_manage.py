"""История в профиле: закрепление, избранное, удаление нарезки, очистка.

План 2026-10-05. Решения пользователя:

- закрепление — у нарезки (прогона): закреплённые стоят наверху списка;
  избранное — у клипа: звезда и фильтр «Избранное». Разные объекты и разный
  смысл — порядок против отбора, — поэтому одно не дублирует другое;
- удаление убирает и запись, и файлы: видео, субтитры, превью и версии в
  хранилище и на диске. Место освобождается сразу;
- «Очистить всю историю» удаляет всё, включая закреплённое и избранное.

Удаление, как и у клипа (jobs/clip_manage), — навсегда. «Отменить» живёт на
странице: запрос уходит через 5 секунд после нажатия. Очистка всей истории
спрашивает подтверждение окном.

Порядок — как у уборки (jobs/cleanup.py): сначала база, потом хранилище и
диск. Сбой хранилища после коммита оставит объекты без строк — их подберёт
правило жизненного цикла бакета. Обратный порядок оставил бы в истории
нарезку со ссылками в пустоту.

Минуты тарифа удаление не возвращает: у usage_events ключ на прогон
ondelete=SET NULL, расход за месяц остаётся каким был.
"""
from sqlalchemy import select

import blobs
from jobs.clip_manage import ClipManageError, active_extension, find_clip, locked_job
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
    такой нарезки нет. Идущий прогон — тоже, кроме `live=True`: звезду клипу
    можно поставить, пока нарезка ещё идёт (решение 2026-10-07), а закрепить
    или удалить — только законченную.
    """
    allowed = FINISHED + ACTIVE if live else FINISHED
    job = locked_job(db, job_id, user)
    if job is None or job.kind != "run" or job.status not in allowed:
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
    from jobs import queue
    if active_extension(db, job.id) is not None:
        return ClipManageError(409, "extension_active",
                               "По нарезке ещё режутся клипы — дождитесь конца")
    if queue.render_touches(job.id, None, job.user_id):
        return ClipManageError(409, "render_pending",
                               "Клип нарезки сейчас перерисовывается — дождитесь конца")
    return None


def delete_run(job_id, user):
    """Удалить нарезку из истории вместе со всеми её файлами.

    В базе уходит строка прогона, а за ней каскадом — строки его файлов и
    законченные дорезки. Возвращает {"removed_objects", "removed_folder"}.
    """
    with _session() as db:
        job = _run(db, job_id, user)
        refusal = _busy(db, job)
        if refusal is not None:
            raise refusal
        from models import Job
        children = list(db.execute(select(Job.id).where(Job.parent_id == job.id)).scalars())
        key, owner = job.id, job.user_id
        db.delete(job)
        db.commit()
    return _purge(key, owner, children)


def _purge(job_id, user_id, children=()):
    """Файлы нарезки в хранилище и на диске. После коммита."""
    from jobs.cleanup import remove_run_folder

    removed_objects = 0
    if blobs.enabled():
        try:
            # Одним префиксом: там и клипы, и версии (v<N>/), и дорезки —
            # дорезка кладёт файлы в прогон, а не к себе.
            removed_objects = blobs.delete_prefix(f"users/{user_id}/runs/{job_id}/")
        except Exception as exc:  # noqa: BLE001 — нарезка из истории уже убрана
            print(f"Хранилище: файлы удалённой нарезки {job_id} не стёрты ({exc}); "
                  f"их уберёт правило бакета", flush=True)
    removed_folder = remove_run_folder(job_id)
    for child in children:
        remove_run_folder(child)
    return {"removed_objects": removed_objects, "removed_folder": removed_folder}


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
            select(Job.id).where(Job.user_id == user.id, Job.kind == "run",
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
