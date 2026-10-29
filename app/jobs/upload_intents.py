"""Reconcile durable reservations for object storage uploads.

An intent is committed before the S3 PUT and removed with its Clip row. If a
process dies between those operations, the cleaner uses the intent to decide
whether the object is already represented in history or should be removed.
"""
from datetime import timedelta

from sqlalchemy import func, select

import blobs
from settings import settings


def _session_factory():
    # Keep database engine creation lazy, like the rest of the application.
    from db import session_factory
    return session_factory()


def recover_batch(batch_id):
    """Reconcile the intents in one upload batch.

    Locks are acquired owner -> job -> intents, matching publication and
    deletion. ``skip_locked`` lets an active PUT keep its reservation until it
    either commits the Clip or exits. Storage failures leave the intent in
    place, preserving its byte reservation for a later retry.

    Returns counts useful to the periodic cleaner and callers doing immediate
    compensation after an upload failure.
    """
    from models import Clip, Job, UploadIntent, User
    from auth.sessions import now

    counts = {"attempted": 0, "deleted": 0, "recorded": 0,
              "active": 0, "errors": 0, "remaining": 0}
    with _session_factory()() as db:
        # This first read only discovers the lock identities. It is deliberately
        # unlocked; all rows are re-read after the ordered locks are held.
        first = db.scalars(select(UploadIntent).where(
            UploadIntent.batch_id == batch_id).order_by(
                UploadIntent.created_at, UploadIntent.id)).first()
        if first is None:
            return counts
        user_id, job_id = first.user_id, first.job_id

        owner = db.execute(select(User).where(User.id == user_id).with_for_update(
            skip_locked=True)).scalar_one_or_none()
        if owner is None:
            # A missing owner is expected after completed account deletion.
            # Distinguish that from a locked owner so stale intents can still
            # be reconciled after the account's prefix cleanup.
            owner_exists = db.scalar(select(User.id).where(User.id == user_id)) is not None
            if owner_exists:
                counts["active"] = 1
                db.rollback()
                return counts

        job = db.execute(select(Job).where(Job.id == job_id).with_for_update(
            skip_locked=True)).scalar_one_or_none()
        if job is None:
            job_exists = db.scalar(select(Job.id).where(Job.id == job_id)) is not None
            if job_exists:
                counts["active"] = 1
                db.rollback()
                return counts
        elif job.user_id != user_id:
            # An inconsistent reservation must not authorize deletion under a
            # different owner's lock.
            db.rollback()
            counts["errors"] = 1
            return counts

        rows = list(db.scalars(select(UploadIntent).where(
            UploadIntent.batch_id == batch_id,
            UploadIntent.user_id == user_id,
            UploadIntent.job_id == job_id,
        ).order_by(UploadIntent.created_at, UploadIntent.id).with_for_update(
            skip_locked=True)))
        counts["attempted"] = len(rows)
        if not rows:
            # Another worker owns them, or the uploader still holds its locks.
            counts["active"] = 1
            db.rollback()
            return counts

        keys = [row.storage_key for row in rows]
        recorded = set(db.scalars(select(Clip.storage_key).where(
            Clip.storage_key.in_(keys)))) if keys else set()
        for row in rows:
            # A failed old batch should move behind other pending batches on
            # the next bounded cleaner pass without changing its creation age.
            row.last_attempt_at = now()
            # Do this before treating a matching Clip key as recorded: that
            # key may now exist in a different provider with the same bucket
            # name. Legacy non-local intents have no provable endpoint.
            if row.bucket and (row.bucket != (settings.storage_bucket or "")
                               or row.target_id != blobs.target_id()):
                counts["errors"] += 1
                print(f"Upload intent {row.id} retained: configured storage target changed",
                      flush=True)
                continue
            if row.storage_key in recorded:
                db.delete(row)
                counts["recorded"] += 1
                continue

            try:
                if row.bucket:
                    blobs.delete_keys([row.storage_key])
                # Empty bucket means local storage was configured when the
                # reservation was created, so there is no S3 object to delete.
            except Exception as exc:  # noqa: BLE001 — retain target and charge
                counts["errors"] += 1
                print(f"Upload intent {row.id} could not be deleted "
                      f"({type(exc).__name__}: {exc})", flush=True)
                continue
            db.delete(row)
            counts["deleted"] += 1

        try:
            db.flush()
            counts["remaining"] = db.scalar(select(UploadIntent.id).where(
                UploadIntent.batch_id == batch_id).limit(1)) is not None
            db.commit()
        except Exception:
            db.rollback()
            # A commit error is ambiguous. The durable rows will be retried;
            # do not tell the caller that this batch was fully recovered.
            counts["errors"] += 1
            counts["remaining"] = 1
            raise
    return counts


def retry_pending(limit=100, older_than=timedelta(minutes=3)):
    """Retry old upload batches, bounded so other maintenance can run."""
    from auth.sessions import now
    from models import UploadIntent

    cutoff = now() - older_than
    with _session_factory()() as db:
        batch_ids = list(db.scalars(select(UploadIntent.batch_id).where(
            UploadIntent.created_at < cutoff).group_by(
                UploadIntent.batch_id).order_by(
                    func.coalesce(func.max(UploadIntent.last_attempt_at),
                                  func.min(UploadIntent.created_at)),
                    func.min(UploadIntent.created_at),
                    UploadIntent.batch_id).limit(limit)))

    completed = 0
    deleted = 0
    recorded = 0
    active = 0
    errors = 0
    for batch_id in batch_ids:
        try:
            result = recover_batch(batch_id)
        except Exception as exc:  # noqa: BLE001 — continue with other batches
            errors += 1
            print(f"Upload batch {batch_id} recovery failed "
                  f"({type(exc).__name__}: {exc})", flush=True)
            continue
        deleted += result["deleted"]
        recorded += result["recorded"]
        active += result["active"]
        errors += result["errors"]
        if not result["remaining"] and not result["errors"] and not result["active"]:
            completed += 1
    return {"attempted": len(batch_ids), "completed": completed,
            "deleted": deleted, "recorded": recorded,
            "active": active, "errors": errors}
