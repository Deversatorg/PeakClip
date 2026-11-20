"""Short PostgreSQL transactions for live sessions and cuts.

Callers commit before touching the network, starting a render or notifying RQ.
The database owns queue membership and leases. All timestamps use PostgreSQL now().
"""
import math
import uuid
from datetime import timedelta

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from models import Job, PublicationItem, StreamDiskReservation, StreamMoment, StreamSession

ACTIVE_JOBS = ("queued", "running", "publishing")
WAITING = ("detected", "ready")
LEASE = timedelta(seconds=120)
UNOWNED_LIMIT = timedelta(minutes=30)
FINALIZE_LIMIT = timedelta(minutes=10)
MAX_ATTEMPTS = 3
MAX_WAITING = 2


def _now(db):
    return db.scalar(select(func.now()))


def _lock_session(db, job_id):
    db.flush()
    return db.get(StreamSession, job_id, with_for_update=True, populate_existing=True)


def _owns(session, token, now):
    return (session is not None and token is not None and session.owner_token == token
            and session.lease_until > now)


def _number(value, name):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return value


def create_session(db, job, host_id):
    """Add a new stream job and its state to the caller's launch transaction."""
    if job.kind != "stream" or job.status not in (None, "queued"):
        raise ValueError("Expected a new queued stream job")
    if not host_id or len(host_id) > 64:
        raise ValueError("Invalid stream host ID")
    # Serializes concurrent admissions even before the first session exists.
    db.execute(select(func.pg_advisory_xact_lock(
        func.hashtextextended("peakclip:stream:" + host_id, 0))))
    if db.scalar(select(exists().where(
        StreamSession.host_id == host_id, Job.id == StreamSession.job_id,
        Job.status.in_(ACTIVE_JOBS),
    ))):
        return None
    db.add(job)
    db.flush()
    session = StreamSession(job_id=job.id, host_id=host_id)
    db.add(session)
    db.flush()
    return session


def claim_session(db, job_id):
    job = db.get(Job, job_id, with_for_update={"skip_locked": True}, populate_existing=True)
    if job is None or job.kind != "stream" or job.status not in ("queued", "running"):
        return None
    session = _lock_session(db, job_id)
    now = _now(db)
    if (session is None or session.stop_requested_at is not None
            or (session.lease_until is not None and session.lease_until > now)
            or now - (session.lease_until or session.heartbeat_at or job.queued_at) >= UNOWNED_LIMIT):
        return None
    session.owner_token = uuid.uuid4()
    session.lease_until = now + LEASE
    session.heartbeat_at = now
    job.status = "running"
    job.started_at = job.started_at or now
    return session.owner_token


def renew_session(db, job_id, token, *, record_head_s=None):
    """Persist the durable media frontier after the segment index has been written."""
    session = _lock_session(db, job_id)
    now = _now(db)
    if not _owns(session, token, now) or session.record_end_s is not None:
        return False
    if record_head_s is not None:
        session.record_head_s = max(session.record_head_s, _number(record_head_s, "record_head_s"))
    session.heartbeat_at = now
    session.lease_until = now + LEASE
    return True


def release_session(db, job_id, token):
    session = _lock_session(db, job_id)
    now = _now(db)
    if not _owns(session, token, now):
        return False
    session.owner_token = session.lease_until = None
    session.heartbeat_at = now
    if session.stop_requested_at is not None:
        _freeze(db, session)
    return True


def _freeze(db, session):
    if session.record_end_s is None:
        session.record_end_s = session.record_head_s
        # Ready windows were already checked against the recorded frontier.
        # A detected window can still become ready if its event has media.
        db.execute(update(StreamMoment).where(
            StreamMoment.job_id == session.job_id, StreamMoment.status.in_(WAITING),
            StreamMoment.event_s >= session.record_end_s,
        ).values(status="skipped", reason="event_outside_window"))


def request_stop(db, job_id):
    """Repeated requests preserve the first time and boundary."""
    job = db.get(Job, job_id, with_for_update=True, populate_existing=True)
    if job is None or job.kind != "stream":
        return False
    session = _lock_session(db, job_id)
    if session is None:
        return False
    now = _now(db)
    if session.stop_requested_at is None:
        session.stop_requested_at = now
        session.end_reason = "user_stop"
    if session.lease_until is None or session.lease_until <= now:
        _freeze(db, session)
        if job.status == "queued" and job.started_at is None:
            job.status, job.finished_at = "cancelled", now
    return True


def finish_recording(db, job_id, token, *, record_head_s, reason="stream_ended"):
    session = _lock_session(db, job_id)
    now = _now(db)
    if not _owns(session, token, now):
        return False
    if session.record_end_s is None:
        session.record_head_s = max(session.record_head_s, _number(record_head_s, "record_head_s"))
        if session.stop_requested_at is None:
            session.stop_requested_at = now
            session.end_reason = reason
        _freeze(db, session)
    return True


def _stop_due(session, now):
    return (session.stop_requested_at is not None
            and session.stop_requested_at + FINALIZE_LIMIT <= now)


def _trim_waiting(db, session, now):
    rows = list(db.scalars(select(StreamMoment).where(
        StreamMoment.job_id == session.job_id, StreamMoment.status.in_(WAITING),
    ).order_by(StreamMoment.score.desc(), StreamMoment.created_at, StreamMoment.id)
        .with_for_update()))
    remaining = 0
    stop_due = _stop_due(session, now)
    for row in rows:
        if stop_due or row.expires_at <= now:
            row.status = "skipped"
            row.reason = "stop_deadline" if stop_due else "moment_expired"
        elif remaining >= MAX_WAITING:
            row.status, row.reason = "skipped", "queue_limit"
        else:
            remaining += 1


def add_moment(db, job_id, token, *, candidate_id, event_s, clip_start_s, clip_end_s,
               score, max_age):
    """Persist a confirmed candidate, deduplicating retries and bounding the backlog."""
    session = _lock_session(db, job_id)
    now = _now(db)
    if not _owns(session, token, now) or session.stop_requested_at is not None:
        return None
    existing = db.scalar(select(StreamMoment).where(
        StreamMoment.job_id == job_id, StreamMoment.candidate_id == candidate_id))
    if existing is not None:
        return existing
    start = _number(clip_start_s, "clip_start_s")
    event = _number(event_s, "event_s")
    end = _number(clip_end_s, "clip_end_s")
    if not 0 <= start <= event < end or max_age <= timedelta(0):
        raise ValueError("Invalid live moment window or lifetime")
    row = StreamMoment(job_id=job_id, candidate_id=candidate_id, event_s=event,
                       clip_start_s=start, clip_end_s=end, score=_number(score, "score"),
                       expires_at=now + max_age)
    db.add(row)
    db.flush()
    _trim_waiting(db, session, now)
    return row


def mark_ready(db, job_id, token, moment_id):
    session = _lock_session(db, job_id)
    now = _now(db)
    if not _owns(session, token, now):
        return False
    row = db.get(StreamMoment, moment_id, with_for_update=True, populate_existing=True)
    if row is None or row.job_id != job_id or row.status not in WAITING:
        return False
    stop_due = _stop_due(session, now)
    if stop_due or row.expires_at <= now:
        row.status = "skipped"
        row.reason = "stop_deadline" if stop_due else "moment_expired"
        return False
    if row.status == "ready":
        return True
    if session.record_end_s is None and row.clip_end_s > session.record_head_s:
        return False
    # The cutter clamps at the observed boundary and verifies minimum length.
    if session.record_end_s is not None and row.event_s >= session.record_end_s:
        row.status, row.reason = "skipped", "event_outside_window"
        return False
    row.status, row.ready_at = "ready", now
    return True


def _ready(now):
    return (StreamMoment.status == "ready", StreamMoment.expires_at > now,
            StreamMoment.abort.is_(False))


def _dispatchable(host_id, now):
    return (StreamSession.host_id == host_id, Job.status.in_(("running", "queued")),
            or_(StreamSession.stop_requested_at.is_(None),
                StreamSession.stop_requested_at > now - FINALIZE_LIMIT),
            exists().where(StreamMoment.job_id == StreamSession.job_id, *_ready(now)),
            ~exists().where(StreamDiskReservation.host_id == host_id,
                            StreamDiskReservation.lease_until > now))


def claim_moment(db, host_id, *, reserve_bytes, available_bytes):
    """Reserve scratch before marking exactly one ready moment as cutting.

    available_bytes is the caller's free-space estimate net of safety headroom.
    One unexpired allocation per host fences concurrent admissions.
    """
    if reserve_bytes <= 0:
        raise ValueError("The cut requires a positive disk reservation")
    if reserve_bytes > available_bytes:
        return None
    now = _now(db)
    session = db.scalar(select(StreamSession).join(Job, Job.id == StreamSession.job_id)
        .where(*_dispatchable(host_id, now))
        .order_by(StreamSession.last_claimed_at.asc().nulls_first(), Job.queued_at, Job.id)
        .limit(1).with_for_update(of=StreamSession, skip_locked=True))
    if session is None:
        return None
    row = db.scalar(select(StreamMoment).where(StreamMoment.job_id == session.job_id, *_ready(now))
        .order_by(StreamMoment.ready_at, StreamMoment.created_at, StreamMoment.id)
        .limit(1).with_for_update(skip_locked=True))
    if row is None:
        return None
    token = uuid.uuid4()
    reservation = dict(moment_id=row.id, claim_token=token, reserved_bytes=reserve_bytes,
                       lease_until=now + LEASE)
    saved = db.scalar(insert(StreamDiskReservation).values(host_id=host_id, **reservation)
        .on_conflict_do_update(index_elements=[StreamDiskReservation.host_id], set_=reservation,
                               where=StreamDiskReservation.lease_until <= now)
        .returning(StreamDiskReservation.host_id))
    if saved is None:
        return None
    row.status = "cutting"
    row.claim_token, row.claim_until = token, now + LEASE
    row.attempts += 1
    row.reason = None
    session.last_claimed_at = now
    return row


def _lock_cut(db, moment_id, token, now):
    return db.scalar(select(StreamMoment).where(
        StreamMoment.id == moment_id, StreamMoment.status == "cutting",
        StreamMoment.claim_token == token, StreamMoment.claim_until > now,
    ).with_for_update(skip_locked=True).execution_options(populate_existing=True))


def renew_moment(db, moment_id, token):
    now = _now(db)
    row = _lock_cut(db, moment_id, token, now)
    if row is None or row.abort:
        return False
    session = db.get(StreamSession, row.job_id, populate_existing=True)
    if _stop_due(session, now):
        return False
    reservation = db.execute(update(StreamDiskReservation).where(
        StreamDiskReservation.moment_id == moment_id, StreamDiskReservation.claim_token == token,
        StreamDiskReservation.lease_until > now,
    ).values(lease_until=now + LEASE))
    if not reservation.rowcount:
        return False
    row.claim_until = now + LEASE
    return True


def _settle_cut(db, row, status, reason=None):
    db.execute(delete(StreamDiskReservation).where(
        StreamDiskReservation.moment_id == row.id,
        StreamDiskReservation.claim_token == row.claim_token))
    row.claim_token = row.claim_until = None
    row.status, row.reason = status, reason


def _retry_status(row, now):
    if row.abort:
        return "skipped", "aborted"
    if row.attempts >= MAX_ATTEMPTS:
        return "failed", "attempts_exhausted"
    if row.expires_at <= now:
        return "skipped", "moment_expired"
    return "ready", None


def finish_moment(db, moment_id, token, *, outcome, reason=None):
    if outcome not in ("skipped", "failed", "retry"):
        raise ValueError("Expected a cut outcome of skipped, failed or retry")
    job_id = db.scalar(select(StreamMoment.job_id).where(StreamMoment.id == moment_id))
    session = _lock_session(db, job_id) if job_id is not None else None
    if session is None:
        return False
    now = _now(db)
    row = _lock_cut(db, moment_id, token, now)
    if row is None:
        return False
    if _stop_due(session, now):
        outcome, reason = "skipped", "stop_deadline"
    elif row.abort:
        outcome, reason = "skipped", "aborted"
    elif outcome == "retry":
        outcome, terminal_reason = _retry_status(row, now)
        reason = terminal_reason or reason
    _settle_cut(db, row, outcome, reason)
    if outcome == "ready":
        db.flush()
        _trim_waiting(db, session, now)
    return True


def stream_directory(job_id):
    """Path for the recording ring and temporary cut files."""
    from pathlib import Path
    from jobs.publication import output_directory

    folder = Path(output_directory(job_id)) / "stream"
    if folder.resolve() != folder.parent.resolve() / "stream":
        raise ValueError("invalid_stream_directory")
    return folder


def stage_moment(db, moment_id, token, record):
    """Make publication visible in the same commit as the staged transition."""
    from jobs.publication import normalize_record, output_directory

    job = db.scalar(select(Job).join(StreamMoment, StreamMoment.job_id == Job.id)
        .where(StreamMoment.id == moment_id, Job.kind == "stream", Job.status == "running",
               Job.retention_state == "live").with_for_update(of=Job, skip_locked=True))
    if job is None:
        return None
    now = _now(db)
    session = _lock_session(db, job.id)
    if session is None:
        return None
    row = _lock_cut(db, moment_id, token, now)
    if row is None or row.abort:
        return None
    if _stop_due(session, now):
        _settle_cut(db, row, "skipped", "stop_deadline")
        return None
    clean = normalize_record(record, output_directory(job.id))
    ordinal = db.scalar(select(func.max(PublicationItem.ordinal)).where(
        PublicationItem.job_id == job.id, PublicationItem.kind == "clip"))
    item = PublicationItem(job_id=job.id, moment_id=row.id, kind="clip",
                           ordinal=(ordinal or 0) + 1, source_name=clean["clip"],
                           uid=uuid.uuid4().hex, record=clean)
    db.add(item)
    _settle_cut(db, row, "staged")
    db.flush()
    return item


def recover(db, host_id):
    """Repair expired leases and report jobs that can be signaled to a drain."""
    now = _now(db)
    sessions = db.execute(select(Job, StreamSession).join(
        StreamSession, StreamSession.job_id == Job.id).where(
        StreamSession.host_id == host_id, Job.status.in_(("queued", "running")),
    ).with_for_update(of=(Job, StreamSession), skip_locked=True)).all()
    for job, session in sessions:
        lease_dead = session.lease_until is None or session.lease_until <= now
        stop_due = _stop_due(session, now)
        if (lease_dead and session.stop_requested_at is not None) or stop_due:
            _freeze(db, session)
        for row in db.scalars(select(StreamMoment).where(
            StreamMoment.job_id == job.id, StreamMoment.status == "cutting",
            StreamMoment.claim_until <= now,
        ).with_for_update(skip_locked=True)):
            status, reason = _retry_status(row, now)
            if status == "ready" and stop_due:
                status, reason = "skipped", "stop_deadline"
            _settle_cut(db, row, status, reason)
        db.flush()
        _trim_waiting(db, session, now)
        unowned_since = session.lease_until or session.heartbeat_at or job.queued_at
        if lease_dead and now - unowned_since >= UNOWNED_LIMIT:
            # Fence old watcher and drain state before releasing the user/host slot.
            session.stop_requested_at = session.stop_requested_at or now
            session.end_reason = session.end_reason or "watcher_lost"
            _freeze(db, session)
            session.owner_token = session.lease_until = None
            for row in db.scalars(select(StreamMoment).where(
                StreamMoment.job_id == job.id, StreamMoment.status.in_((*WAITING, "cutting")),
            ).with_for_update()):
                _settle_cut(db, row, "skipped", "watcher_lost")
            job.status, job.finished_at, job.error_kind = "error", now, "StreamWatcherLost"
            job.error = "Запись эфира прервалась: наблюдатель перестал отвечать."
    db.flush()
    return list(db.scalars(select(StreamSession.job_id).join(Job, Job.id == StreamSession.job_id)
        .where(*_dispatchable(host_id, now))
        .order_by(StreamSession.last_claimed_at.asc().nulls_first(), Job.queued_at, Job.id)))
