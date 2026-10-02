"""Уборка: файлы с истёкшим сроком и файлы удалённых аккаунтов.

Срок хранения — `retention_days` (7 дней по умолчанию). Уборка удаляет сразу
три вещи, и порознь их удалять нельзя:

    объекты в бакете  — иначе растёт счёт за хранение;
    строки clips      — иначе история показывает ссылки на пустоту;
    локальную папку   — иначе на машине воркера кончится диск.

Правило жизненного цикла в самом бакете стоит на сутки дольше и служит
страховкой (см. blobs.ensure_bucket). Основной механизм — этот: только он знает
про базу.

    py cli.py cleanup-expired
"""
import os
import shutil
import uuid

from sqlalchemy import delete, select

import blobs
from config import OUTPUT_DIR


def _session():
    from db import session_factory
    return session_factory()()


def _remove_folder(job_id):
    """Локальная рабочая копия прогона. Путь сверяется с разделителем."""
    root = os.path.abspath(OUTPUT_DIR)
    folder = os.path.abspath(os.path.join(root, str(job_id)))
    if not folder.startswith(root + os.sep) or not os.path.isdir(folder):
        return False
    shutil.rmtree(folder, ignore_errors=True)
    return True


def cleanup_expired():
    """Убрать прогоны, у которых истёк срок. Возвращает сводку."""
    from auth.sessions import now
    from models import Clip, Job

    removed_objects = 0
    removed_folders = 0
    with _session() as db:
        expired_jobs = db.execute(
            select(Clip.job_id, Job.user_id)
            .join(Job, Job.id == Clip.job_id)
            .where(Clip.expires_at < now())
            .group_by(Clip.job_id, Job.user_id)
        ).all()

    for job_id, user_id in expired_jobs:
        # Файлы прогона уходят целиком, одним префиксом: срок у всех файлов
        # прогона один, а удалять по одному — значит однажды забыть превью.
        if blobs.enabled():
            try:
                removed_objects += blobs.delete_prefix(
                    f"users/{user_id}/runs/{job_id}/")
            except Exception as exc:  # noqa: BLE001 — уборка следующего не должна вставать
                print(f"Уборка: объекты прогона {job_id} не удалены ({exc})", flush=True)
                continue
        if _remove_folder(job_id):
            removed_folders += 1
        with _session() as db:
            db.execute(delete(Clip).where(Clip.job_id == job_id))
            job = db.get(Job, job_id)
            if job is not None:
                # Прогон остаётся в истории — пропадают только файлы. Человек
                # должен видеть, что прогон был и что его клипы отслужили срок,
                # а не удивляться исчезнувшей строке.
                payload = dict(job.result or {})
                payload["clips"] = []
                payload["expired"] = True
                payload.pop("plot_id", None)
                job.result = payload
            db.commit()

    return {"jobs": len(expired_jobs), "objects": removed_objects,
            "folders": removed_folders}


def remove_user_files(user_id):
    """Всё, что осталось от человека: объекты, строки, локальные папки.

    Зовётся при удалении аккаунта. Интерфейс обещает «готовые клипы удаляются
    вместе с аккаунтом», и обещание обязано быть правдой в ту же секунду, а не
    через неделю, когда до них дойдёт уборка по сроку.
    """
    from models import Clip, Job

    key = uuid.UUID(str(user_id))
    removed = 0
    if blobs.enabled():
        removed = blobs.delete_prefix(blobs.user_prefix(key))
    with _session() as db:
        job_ids = [row for row in db.execute(
            select(Job.id).where(Job.user_id == key)).scalars()]
        db.execute(delete(Clip).where(Clip.user_id == key))
        db.commit()
    for job_id in job_ids:
        _remove_folder(job_id)
    # Свой footage лежит в общем cache, а не в бакете клипов. Без этой строки
    # удалённый аккаунт оставлял рабочие копии чужого видео на диске сервера.
    import footage
    footage.remove_owner(key)
    return removed
