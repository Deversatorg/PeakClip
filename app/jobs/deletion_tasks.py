"""Retry explicit file deletion after the corresponding database row is gone.

The intent is committed with the history change. A failed S3 or disk operation
therefore leaves a durable target for the hourly cleaner, independent of the
bucket's optional lifecycle support.
"""
import os
import uuid

from sqlalchemy import func, select

import blobs
from config import OUTPUT_DIR
from jobs import clip_files
from models import DeletionTask
from settings import settings


def schedule_clip(db, job, keys, record, bytes_pending=0):
    version_id = clip_files._version_id(record)
    task = DeletionTask(
        kind="clip", user_id=job.user_id, job_id=job.id,
        payload={
            "bucket": settings.storage_bucket or "",
            "target_id": blobs.target_id(),
            "keys": list(dict.fromkeys(keys)),
            "bytes": int(bytes_pending),
            # Only file identity is needed to retry; omit title/transcript.
            "record": {**{name: record[name] for name in
                          ("clip", "vertical_file") if name in record},
                       "clip_version": {"version_id": version_id} if version_id else {}},
        },
    )
    db.add(task)
    db.flush()
    return task.id


def schedule_run(db, job, children, bytes_pending=0, *, immediate=False):
    task = DeletionTask(kind="run", user_id=job.user_id, job_id=job.id,
                        payload={"bucket": settings.storage_bucket or "",
                                 "target_id": blobs.target_id(),
                                 "children": [str(child) for child in children],
                                 **({"immediate": True} if immediate else {}),
                                 "bytes": int(bytes_pending)})
    db.add(task)
    db.flush()
    return task.id


def _remove(task):
    from jobs.cleanup import remove_run_folder

    removed_objects = 0
    removed_folder = False
    removed_files = 0
    if task.kind == "redis":
        from jobs import bus

        if not bus.clear(str(task.job_id)):
            raise RuntimeError("Redis job cache could not be cleared")
        return {"removed_objects": 0, "removed_folder": False,
                "removed_files": 0}
    bucket = task.payload.get("bucket") or ""
    if bucket and bucket != settings.storage_bucket:
        raise RuntimeError("Storage bucket changed before cleanup completed")
    if bucket:
        target = task.payload.get("target_id")
        if not target:
            raise RuntimeError(
                "Deletion task has no storage target identity; verify the original "
                "storage endpoint and region before backfilling payload.target_id")
        if target != blobs.target_id():
            raise RuntimeError(
                "Storage target changed before cleanup completed; restore the "
                "original storage endpoint and region to retry this deletion")
    if task.kind == "run":
        if bucket:
            removed_objects = blobs.delete_prefix(
                f"users/{task.user_id}/runs/{task.job_id}/")
        removed_folder = remove_run_folder(task.job_id)
        for child in task.payload.get("children") or []:
            remove_run_folder(child)
    elif task.kind in ("clip", "objects"):
        keys = task.payload.get("keys") or []
        if keys and bucket:
            removed_objects = blobs.delete_keys(keys)
        if task.kind == "clip":
            folder = os.path.join(OUTPUT_DIR, str(task.job_id))
            removed_files = clip_files.remove_clip_files(
                folder, task.payload.get("record") or {}, strict=True)
    else:
        raise ValueError(f"Unknown deletion task kind: {task.kind}")
    return {"removed_objects": removed_objects,
            "removed_folder": removed_folder, "removed_files": removed_files}


def process_one(task_id):
    """Try once; return None on failure, preserving the committed task."""
    from db import session_factory

    with session_factory()() as db:
        task = db.execute(select(DeletionTask).where(
            DeletionTask.id == uuid.UUID(str(task_id))
        ).with_for_update(skip_locked=True)).scalar_one_or_none()
        if task is None:
            return None
        try:
            result = _remove(task)
        except Exception as exc:  # noqa: BLE001 — hourly cleaner retries
            from auth.sessions import now

            task.last_attempt_at = now()
            db.commit()
            print(f"Очистка удалённого {task.kind} {task.id} не завершена "
                  f"({type(exc).__name__}: {exc})", flush=True)
            return None
        db.delete(task)
        db.commit()
        return result


def delete_stopped_stream(db, job):
    """Queue removal atomically with the terminal transition of a deleted stream."""
    from models import Clip
    from jobs.stream_status import deletion_requested

    if not deletion_requested(job):
        return
    db.flush()
    byte_count = db.scalar(select(func.coalesce(func.sum(Clip.bytes), 0)).where(Clip.job_id == job.id))
    schedule_run(db, job, (), bytes_pending=byte_count, immediate=True)
    db.delete(job)


def process_new_stream_deletion():
    """The publisher handles new intents; the hourly cleaner handles retries."""
    from db import session_factory

    with session_factory()() as db:
        task = db.scalar(select(DeletionTask.id).where(
            DeletionTask.kind == "run", DeletionTask.last_attempt_at.is_(None),
            DeletionTask.payload["immediate"].as_boolean().is_(True),
        ).order_by(DeletionTask.created_at, DeletionTask.id).limit(1))
    return task is not None and process_one(task) is not None


def retry_pending(limit=100):
    """Run from the hourly cleaner; bounded so other maintenance still runs."""
    from db import session_factory

    with session_factory()() as db:
        ids = list(db.scalars(select(DeletionTask.id).order_by(
            func.coalesce(DeletionTask.last_attempt_at, DeletionTask.created_at),
            DeletionTask.created_at, DeletionTask.id).limit(limit)))
    completed = 0
    for task_id in ids:
        if process_one(task_id) is not None:
            completed += 1
    return {"attempted": len(ids), "completed": completed}
