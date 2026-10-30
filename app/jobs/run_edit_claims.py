"""Durable per-run ownership of queued and running clip renders.

RQ can lose its state while a worker is still encoding. PostgreSQL claims keep
retention from deleting a run until every accepted edit has finished or been
reconciled after a confirmed worker timeout.
"""
import time
import uuid
from contextlib import contextmanager
from datetime import timedelta

from sqlalchemy import delete, select


def target_run_ids(items):
    """Return every run touched by a title batch or framing render."""
    from jobs.rerender import relative_clip_path

    ids = set()
    for item in items if isinstance(items, list) else [items]:
        if not isinstance(item, dict):
            continue
        for field in ("clip_url", "vertical_url"):
            url = item.get(field)
            if not url:
                continue
            folder, slash, name = relative_clip_path(str(url)).partition("/")
            if not slash or not name:
                raise ValueError("invalid_render_target")
            ids.add(uuid.UUID(folder))
    return sorted(ids)


def reserve(db, items, render_id, user_id, *, kind="render"):
    """Lock each parent and register claims in the caller's admission tx.

    The caller already holds the User row, matching manual deletion, storage
    upload and retention lock order. Sorting run IDs avoids batch deadlocks.
    """
    from models import Job, RunEditClaim

    run_ids = target_run_ids(items)
    for run_id in run_ids:
        job = db.execute(select(Job).where(Job.id == run_id).with_for_update()
                         .execution_options(populate_existing=True)).scalar_one_or_none()
        if (job is None or job.kind != "run" or str(job.user_id) != str(user_id)
                or job.retention_state != "live"):
            return False
    for run_id in run_ids:
        db.add(RunEditClaim(run_id=run_id, render_id=uuid.UUID(str(render_id)),
                            kind=kind))
    db.flush()
    return True


def await_claims(render_id, items, user_id, seconds=10):
    """Wait for API's DB commit after RQ starts; never render without a claim."""
    from db import session_factory
    from models import Job, RunEditClaim

    run_ids = set(target_run_ids(items))
    if not run_ids:
        return
    key = uuid.UUID(str(render_id))
    deadline = time.monotonic() + seconds
    while True:
        with session_factory()() as db:
            claimed = set(db.scalars(select(RunEditClaim.run_id).where(
                RunEditClaim.render_id == key)))
            if claimed == run_ids:
                jobs = db.scalars(select(Job).where(Job.id.in_(run_ids))).all()
                if (len(jobs) == len(run_ids) and all(
                        str(job.user_id) == str(user_id)
                        and job.retention_state == "live" for job in jobs)):
                    return
                raise RuntimeError("render_target_expired")
        if time.monotonic() >= deadline:
            raise RuntimeError("render_admission_not_committed")
        time.sleep(0.05)


def release(render_id):
    from db import session_factory
    from models import RunEditClaim

    with session_factory()() as db:
        db.execute(delete(RunEditClaim).where(
            RunEditClaim.render_id == uuid.UUID(str(render_id))))
        db.commit()


def held(db, run_id):
    """Fail-closed check for manual deletion and synchronous version edits."""
    from models import RunEditClaim

    return bool(db.execute(select(RunEditClaim.run_id).where(
        RunEditClaim.run_id == uuid.UUID(str(run_id))).limit(1)).first())


@contextmanager
def direct_edit(item, user_id):
    """Hold a synchronous version switch against retention cleanup."""
    from db import session_factory
    from models import User

    render_id = uuid.uuid4()
    with session_factory()() as db:
        owner = db.get(User, uuid.UUID(str(user_id)), with_for_update=True)
        if owner is None or owner.deleted_at is not None:
            raise RuntimeError("account_deleted")
        if not reserve(db, item, render_id, user_id, kind="direct"):
            raise RuntimeError("run_expired")
        db.commit()
    try:
        yield
    finally:
        release(render_id)


def reconcile_for_run(db, run_id, moment):
    """Release only claims whose RQ work is conclusively no longer active.

    A Redis outage is unknown, not permission to delete files. A vanished RQ
    record is safe only after two hours: four times the render worker timeout.
    The caller holds the owner and parent rows, so no new claim can enter.
    """
    from models import RenderRequest, RunEditClaim

    claims = db.scalars(select(RunEditClaim).where(
        RunEditClaim.run_id == run_id)).all()
    if not claims:
        return False
    for claim in claims:
        if claim.kind == "direct" and claim.created_at < moment - timedelta(days=1):
            db.delete(claim)
    db.flush()
    claims = [claim for claim in claims if claim.kind != "direct"]
    if not claims:
        return bool(db.execute(select(RunEditClaim.run_id).where(
            RunEditClaim.run_id == run_id).limit(1)).first())
    try:
        from jobs.queue import render_queue
        from rq.exceptions import NoSuchJobError
        from rq.job import Job as RQJob, JobStatus

        target = render_queue()
        if target is None:
            return True
        terminal = {JobStatus.FINISHED, JobStatus.FAILED,
                    JobStatus.STOPPED, JobStatus.CANCELED}
        for claim in claims:
            try:
                job = RQJob.fetch(str(claim.render_id), connection=target.connection)
            except NoSuchJobError:
                request = db.get(RenderRequest, claim.render_id)
                last_activity = (request.started_at if request is not None and
                                 request.status == "running" and request.started_at
                                 else claim.created_at)
                if last_activity < moment - timedelta(hours=2):
                    db.delete(claim)
                continue
            if job.get_status() in terminal:
                db.delete(claim)
    except Exception as exc:  # noqa: BLE001 — Redis failure must fail closed
        print(f"Уборка: статус перерисовки прогона {run_id} не проверен "
              f"({type(exc).__name__}: {exc})", flush=True)
        return True
    db.flush()
    return bool(db.execute(select(RunEditClaim.run_id).where(
        RunEditClaim.run_id == run_id).limit(1)).first())
