"""Remove stored clip versions that the local history has already pruned.

The local manifest is the source of restorable versions. An object is detached
only when neither that manifest nor the current Job.result refers to its Clip
row. The row and a durable deletion task change in one database transaction;
S3 deletion can then fail and retry without hiding occupied bytes from quota.
"""
import os
import re
import uuid

from sqlalchemy import select

import blobs
from config import OUTPUT_DIR
from jobs import clip_files, clip_versions
from settings import settings


def _versioned_key(key, user_id, job_id, names):
    prefix = f"users/{user_id}/runs/{job_id}/"
    if not key.startswith(prefix):
        return False
    tail = key[len(prefix):]
    folder, separator, name = tail.partition("/")
    return bool(separator and re.fullmatch(r"v[0-9]+", folder)
                and name in names and "/" not in name)


def prune_clip(folder, cb):
    """Reconcile one clip while excluding a concurrent render or version switch."""
    if not blobs.enabled():
        return {"active": 0, "scheduled": 0, "deleted": 0}
    lock = clip_versions._acquire_render_update_lock(folder, cb, blocking=False)
    if lock is None:
        return {"active": 1, "scheduled": 0, "deleted": 0}
    try:
        # A dead renderer may have committed Job.result but not finished its
        # local journal. Resolve that state before deciding what is detached.
        clip_versions._recover_render_update_locked(folder, cb)
        data = clip_versions.load(folder, cb)
        versions = (data or {}).get("versions") or []
        if not versions or not clip_versions.entry_of(data, data.get("active")):
            return {"active": 0, "scheduled": 0, "deleted": 0}
        try:
            job_id = uuid.UUID(os.path.basename(folder))
        except ValueError:
            return {"active": 0, "scheduled": 0, "deleted": 0}

        from db import session_factory
        from models import Clip, DeletionTask, Job, User

        task_id = None
        scheduled = 0
        with session_factory()() as db:
            # Discover the lock identity without relying on this unlocked read.
            first = db.get(Job, job_id)
            if first is None:
                return {"active": 0, "scheduled": 0, "deleted": 0}
            user_id = first.user_id
            owner = db.execute(select(User).where(User.id == user_id)
                               .with_for_update(skip_locked=True)).scalar_one_or_none()
            if owner is None or owner.deleted_at is not None:
                return {"active": 1, "scheduled": 0, "deleted": 0}
            job = db.execute(select(Job).where(Job.id == job_id)
                             .with_for_update(skip_locked=True)
                             .execution_options(populate_existing=True)).scalar_one_or_none()
            if (job is None or job.user_id != owner.id or job.retention_state != "live"):
                return {"active": 1, "scheduled": 0, "deleted": 0}
            records = [record for record in (job.result or {}).get("clips") or []
                       if clip_files.base_of(record) == cb]
            if len(records) != 1:
                return {"active": 0, "scheduled": 0, "deleted": 0}
            record = records[0]
            names = clip_files.stored_names(record)
            retained = {str(clip_id) for entry in versions
                        for clip_id in (entry.get("blob") or {}).values() if clip_id}
            # A current result can point to a valid row even if the manifest
            # predates blob IDs. Preserve every current clip in the run.
            retained.update(str(clip_id) for item in (job.result or {}).get("clips") or []
                            for clip_id in (item.get("files") or {}).values() if clip_id)
            candidates = [row for row in db.scalars(select(Clip).where(
                Clip.job_id == job.id, Clip.user_id == owner.id))
                if _versioned_key(row.storage_key, owner.id, job.id, names)
                and str(row.id) not in retained]
            if not candidates:
                return {"active": 0, "scheduled": 0, "deleted": 0}
            keys = [row.storage_key for row in candidates]
            scheduled = len(keys)
            task = DeletionTask(kind="objects", user_id=owner.id, job_id=job.id,
                                payload={"bucket": settings.storage_bucket or "",
                                         "target_id": blobs.target_id(),
                                         "keys": keys,
                                         "bytes": sum(row.bytes or 0 for row in candidates)})
            db.add(task)
            for row in candidates:
                db.delete(row)
            db.commit()
            task_id = task.id
        from jobs.deletion_tasks import process_one
        deleted = scheduled if process_one(task_id) is not None else 0
        return {"active": 0, "scheduled": scheduled, "deleted": deleted}
    finally:
        clip_versions.release_render_update(folder, cb)


def sweep_pending():
    """Hourly reconciliation also covers a crash after local manifest pruning."""
    if not blobs.enabled() or not os.path.isdir(OUTPUT_DIR):
        return {"clips": 0, "scheduled": 0, "deleted": 0, "active": 0, "errors": 0}
    from db import session_factory
    from models import Clip, Job

    with session_factory()() as db:
        job_ids = list(db.scalars(select(Clip.job_id).join(Job, Job.id == Clip.job_id)
                                  .where(Job.retention_state == "live",
                                         Clip.storage_key.like("%/v%/%"))
                                  .distinct()))
    counts = {"clips": 0, "scheduled": 0, "deleted": 0, "active": 0, "errors": 0}
    for job_id in job_ids:
        folder = os.path.join(OUTPUT_DIR, str(job_id))
        try:
            manifests = [name for name in os.listdir(folder)
                         if name.endswith(".versions.json")]
        except FileNotFoundError:
            continue
        for name in manifests:
            cb = name[:-len(".versions.json")]
            counts["clips"] += 1
            try:
                result = prune_clip(folder, cb)
            except Exception as exc:  # noqa: BLE001 — another clip may be recoverable
                counts["errors"] += 1
                print(f"Version prune {job_id}/{cb} failed "
                      f"({type(exc).__name__}: {exc})", flush=True)
                continue
            for key in ("scheduled", "deleted", "active"):
                counts[key] += result[key]
    return counts
