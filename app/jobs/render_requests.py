"""PostgreSQL state for clip renders, independent of RQ result expiry."""
import uuid
from datetime import timedelta

from sqlalchemy import delete, select, update


KEY_WINDOW = timedelta(hours=24)
ERROR_MESSAGE = "Перерисовка не завершилась. Попробуйте ещё раз."


def _session():
    from db import session_factory
    return session_factory()()


def existing(db, user_id, key_hash, request_hash, moment):
    """Return the same request ID or reject key reuse with different content."""
    from models import RenderRequest

    row = db.execute(select(RenderRequest).where(
        RenderRequest.user_id == uuid.UUID(str(user_id)),
        RenderRequest.key_hash == key_hash,
    )).scalar_one_or_none()
    if row is None:
        return None
    if row.key_expires_at is not None and row.key_expires_at <= moment and row.status in (
            "done", "error"):
        row.key_hash = None
        row.request_hash = None
        row.key_expires_at = None
        db.flush()
        return None
    if row.request_hash != request_hash:
        from fastapi import HTTPException
        raise HTTPException(409, "idempotency_conflict")
    return row


def lookup(user_id, key_hash, request_hash):
    """Read-only replay lookup before quota, rate and file prevalidation."""
    from auth.sessions import now
    from models import RenderRequest

    with _session() as db:
        row = db.execute(select(RenderRequest).where(
            RenderRequest.user_id == uuid.UUID(str(user_id)),
            RenderRequest.key_hash == key_hash,
        )).scalar_one_or_none()
        if row is None or (row.status in ("done", "error")
                           and row.key_expires_at is not None
                           and row.key_expires_at <= now()):
            return None
        if row.request_hash != request_hash:
            from fastapi import HTTPException
            raise HTTPException(409, "idempotency_conflict")
        return str(row.id), row.status


def begin(render_id):
    """Only one delivery may write files. Old RQ entries have no row yet."""
    from auth.sessions import now
    from models import RenderRequest

    with _session() as db:
        row = db.get(RenderRequest, uuid.UUID(str(render_id)), with_for_update=True)
        if row is None:
            return True
        if row.status not in ("pending", "queued"):
            return False
        row.status = "running"
        row.started_at = now()
        db.commit()
        return True


def finish(render_id, result):
    from auth.sessions import now
    from models import RenderRequest

    with _session() as db:
        row = db.get(RenderRequest, uuid.UUID(str(render_id)), with_for_update=True)
        if row is not None and row.status == "running":
            row.status = "done"
            row.result = result
            row.finished_at = now()
            if row.key_hash is not None:
                row.key_expires_at = max(row.key_expires_at or row.finished_at,
                                         row.finished_at + KEY_WINDOW)
            db.commit()


def fail(render_id):
    from auth.sessions import now
    from models import RenderRequest

    with _session() as db:
        row = db.get(RenderRequest, uuid.UUID(str(render_id)), with_for_update=True)
        if row is not None and row.status in ("pending", "queued", "running"):
            row.status = "error"
            row.result = {"error": ERROR_MESSAGE}
            row.finished_at = now()
            if row.key_hash is not None:
                row.key_expires_at = max(row.key_expires_at or row.finished_at,
                                         row.finished_at + KEY_WINDOW)
            db.commit()


def settle_terminal(render_id, user_id, rq_status):
    """Release an edit once RQ confirms its worker can no longer write it."""
    from auth.sessions import now
    from models import RenderRequest, RunEditClaim
    from rq.job import JobStatus

    if rq_status not in (JobStatus.FAILED, JobStatus.STOPPED, JobStatus.CANCELED):
        return False
    with _session() as db:
        row = db.get(RenderRequest, uuid.UUID(str(render_id)), with_for_update=True)
        if row is None or str(row.user_id) != str(user_id) or row.status not in (
                "pending", "queued", "running"):
            return False
        # A failed job whose worker never began is recoverable with the same
        # ID. Its claim must stay in place until that replay finishes.
        if rq_status == JobStatus.FAILED and row.status in ("pending", "queued"):
            return False
        moment = now()
        row.status = "error"
        row.result = {"error": ERROR_MESSAGE}
        row.finished_at = moment
        if row.key_hash is not None:
            row.key_expires_at = max(row.key_expires_at or moment,
                                     moment + KEY_WINDOW)
        db.execute(delete(RunEditClaim).where(RunEditClaim.render_id == row.id))
        db.commit()
        return True


def _fresh_urls(result, user_id):
    """Renew object links and redact older persisted failure messages."""
    import copy
    from jobs import links
    from obs import failures

    result = copy.deepcopy(result)
    entries = result.get("results") if isinstance(result, dict) else None
    for entry in [result, *(entries if isinstance(entries, list) else [])]:
        if not isinstance(entry, dict):
            continue
        for field in ("error", "refusal"):
            if isinstance(entry.get(field), str):
                entry[field] = failures.describe(RuntimeError(entry[field]))["human"]
        if not entry.get("ok"):
            continue
        files = entry.get("files") or {}
        for field, kind in (("url", "horizontal"), ("vertical_url", "vertical"),
                            ("subtitle_url", "subtitle"), ("version_url", "vertical")):
            if files.get(kind):
                entry[field] = links.clip_url(files[kind], user_id)
    return result


def status(render_id, user_id):
    from models import RenderRequest

    with _session() as db:
        row = db.get(RenderRequest, uuid.UUID(str(render_id)))
        if row is None or str(row.user_id) != str(user_id):
            return None
        if row.status == "done":
            val = _fresh_urls(row.result or {}, user_id)
            inner_code = val.pop("status", None)
            answer = {"status": "done", **val}
            if inner_code is not None and inner_code != "done":
                answer["http_status"] = inner_code
            return answer
        if row.status == "error":
            return {"status": "error", "error": ERROR_MESSAGE}
        return {"status": row.status}


def cleanup(moment, history_days=90):
    """Release crashed pending/running edits and prune old result metadata."""
    from models import RenderRequest, RunEditClaim
    from rq.exceptions import NoSuchJobError
    from rq.job import Job as RQJob, JobStatus
    from jobs.queue import render_queue

    target = render_queue()
    failed = 0
    recovered = 0
    with _session() as db:
        # A running render may legitimately take 30 minutes; allow two hours
        # before concluding that an absent RQ record means a worker died.
        rows = db.scalars(select(RenderRequest).where(
            RenderRequest.status.in_(("pending", "queued", "running")),
            RenderRequest.created_at < moment - timedelta(hours=2))
            .with_for_update(skip_locked=True)).all()
        for row in rows:
            if row.status == "running" and (row.started_at is None or
                    row.started_at >= moment - timedelta(hours=2)):
                continue
            if target is None:
                continue
            try:
                rq_job = RQJob.fetch(str(row.id), connection=target.connection)
            except NoSuchJobError:
                rq_job = None
            state = rq_job.get_status() if rq_job is not None else None
            if state in (JobStatus.QUEUED, JobStatus.STARTED, JobStatus.DEFERRED):
                continue
            if state == JobStatus.FINISHED:
                row.status = "done"
                row.result = dict(rq_job.return_value() or {})
                recovered += 1
            else:
                row.status = "error"
                row.result = {"error": ERROR_MESSAGE}
                failed += 1
            row.finished_at = moment
            if row.key_hash is not None:
                row.key_expires_at = max(row.key_expires_at or moment,
                                         moment + KEY_WINDOW)
            db.execute(delete(RunEditClaim).where(RunEditClaim.render_id == row.id))
        keys = db.execute(update(RenderRequest).where(
            RenderRequest.key_expires_at < moment,
            RenderRequest.status.in_(("done", "error")),
            RenderRequest.key_hash.is_not(None),
        ).values(key_hash=None, request_hash=None, key_expires_at=None)).rowcount or 0
        pruned = db.execute(delete(RenderRequest).where(
            RenderRequest.status.in_(("done", "error")),
            RenderRequest.finished_at < moment - timedelta(days=history_days)
        )).rowcount or 0
        db.commit()
    return {"failed": failed, "recovered": recovered,
            "pruned": pruned, "keys": keys}
