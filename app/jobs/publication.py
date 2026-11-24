"""Database-backed publication queue. GPU callbacks only commit local file plans.

The output volume is the durable source of bytes. Network I/O happens outside
claims and the Job transaction; upload intents provide the object-store fence.
"""
import os
import stat
import threading
import uuid
from datetime import timedelta, timezone

from sqlalchemy import func, or_, select, update

from auth.sessions import now
from config import OUTPUT_DIR
from db import session_factory
from models import Clip, Job, PublicationItem, StreamMoment, User

CLAIM_SECONDS = 120
PUBLICATION_SECONDS = 30 * 60
RETRY_SECONDS = 5
ACTIVE = ("running", "publishing")


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def _name(value):
    if (not isinstance(value, str) or not value or value in (".", "..")
            or "/" in value or "\\" in value or ":" in value
            or os.path.basename(value) != value):
        raise ValueError("invalid_publication_filename")
    return value


def output_directory(job_id):
    folder = os.path.join(OUTPUT_DIR, str(uuid.UUID(str(job_id))))
    expected = os.path.join(os.path.realpath(OUTPUT_DIR), os.path.basename(folder))
    if os.path.realpath(folder) != expected:
        raise ValueError("invalid_publication_directory")
    return folder


def _regular_file(folder, name):
    path = os.path.join(folder, _name(name))
    # lstat rejects symlinks, including links which resolve inside the folder.
    entry = os.lstat(path)
    if not stat.S_ISREG(entry.st_mode) or entry.st_size <= 0:
        raise ValueError("invalid_publication_file")
    if os.path.realpath(os.path.dirname(path)) != os.path.realpath(folder):
        raise ValueError("invalid_publication_file")
    return path


def normalize_record(record, folder):
    clean = {key: value for key, value in dict(record).items()
             if key not in ("url", "vertical_url", "subtitle_url", "files", "output_dir", "_required")}
    required = {"horizontal": _name(clean.get("clip"))}
    if clean.get("vertical_file"):
        required["vertical"] = _name(clean["vertical_file"])
    base = os.path.splitext(required["horizontal"])[0]
    for ext in (".ass", ".srt"):
        if os.path.lexists(os.path.join(folder, base + ext)):
            required["subtitle"] = base + ext
            break
    for name in required.values():
        _regular_file(folder, name)
    clean["_required"] = required
    return clean


def _stage(db, job, record, folder):
    clean = normalize_record(record, folder)
    source = clean["clip"]
    item = db.scalar(select(PublicationItem).where(
        PublicationItem.job_id == job.id, PublicationItem.kind == "clip",
        PublicationItem.source_name == source))
    if item is not None:
        # File identity is immutable after its callback, including subtitles.
        if item.record.get("_required") != clean["_required"]:
            raise ValueError("publication_file_set_changed")
        item.record = clean
        return item
    ordinal = db.scalar(select(func.max(PublicationItem.ordinal)).where(
        PublicationItem.job_id == job.id, PublicationItem.kind == "clip"))
    item = PublicationItem(job_id=job.id, kind="clip", ordinal=(ordinal or 0) + 1,
                           source_name=source, uid=uuid.uuid4().hex, record=clean)
    db.add(item)
    db.flush()
    return item


def stage_clip(job_id, record, output_dir=None):
    """Commit the callback plan; final handoff also reconciles swallowed callbacks."""
    job_id = uuid.UUID(str(job_id))
    with session_factory()() as db:
        job = db.get(Job, job_id, with_for_update=True)
        if job is None or job.status != "running" or job.retention_state != "live":
            raise RuntimeError("publication_job_no_longer_running")
        item = _stage(db, job, record, output_directory(job_id))
        identity = item.uid
        db.commit()
        return identity


def handoff_in_session(db, job, status, failure, result, snapshot, seconds, params=None):
    """Caller holds Job lock; persist render outcome, returning whether queued."""
    folder = output_directory(job.id)
    if result is not None:
        for record in result.get("clips") or []:
            _stage(db, job, record, folder)
    items = list(db.scalars(select(PublicationItem).where(
        PublicationItem.job_id == job.id, PublicationItem.kind == "clip")
        .order_by(PublicationItem.ordinal)))
    if not items:
        return False
    if result is None:
        result = {"clips": [{k: v for k, v in item.record.items() if k != "_required"}
                            for item in items]}
    else:
        result = dict(result)
    # Keep local paths private; derive public URLs only after confirmed Clip rows.
    result.pop("plot_url", None)
    result.pop("output_dir", None)
    job.render_finished_at = now()
    job.render_seconds = max(0.0, float(seconds or 0))
    job.progress = snapshot
    job.publication_data = {"status": status, "failure": dict(failure), "result": result}
    job.status = "publishing"
    job.finished_at = None
    plot = os.path.join(folder, "engagement_plot.png")
    if os.path.lexists(plot) and not db.scalar(select(PublicationItem.id).where(
            PublicationItem.job_id == job.id, PublicationItem.kind == "plot")):
        _regular_file(folder, "engagement_plot.png")
        db.add(PublicationItem(job_id=job.id, kind="plot", ordinal=0,
                               source_name="engagement_plot.png", record={}))
    return True


def recover_worker_lost(db, job, failure=None):
    """Sweeper hook, inside its fenced Job transaction. Does not commit."""
    failure = failure or {"kind": "WorkerLost", "human": "Обработка прервана. Попробуйте снова.", "detail": ""}
    seconds = max(0.0, (now() - _utc(job.started_at)).total_seconds()) if job.started_at else 0
    return handoff_in_session(db, job, "error", failure, None, job.progress, seconds)


def _entry(item):
    record = {key: value for key, value in item.record.items() if key != "_required"}
    record.update(uid=item.uid, files=item.files or {})
    prefix = f"/files/{item.job_id}/"
    record["url"] = prefix + item.source_name
    if record.get("vertical_file"):
        record["vertical_url"] = prefix + record["vertical_file"]
    subtitle = (item.record.get("_required") or {}).get("subtitle")
    if subtitle:
        record["subtitle_url"] = prefix + subtitle
    return record


def _ordered_items(job, items):
    final = ((job.publication_data or {}).get("result") or {}).get("clips")
    by_name = {item.source_name: item for item in items if item.kind == "clip"}
    if final is not None:
        return [by_name[r["clip"]] for r in final if r.get("clip") in by_name]
    return sorted(by_name.values(), key=lambda item: item.ordinal)


def _refresh_result(job, items, final=False):
    payload = dict(job.result or {})
    if final:
        from jobs.runner import _public_result
        payload.update(_public_result((job.publication_data or {}).get("result") or {}))
    payload["clips"] = [_entry(item) for item in _ordered_items(job, items)
                        if item.state == "published"]
    for item in items:
        if item.kind == "plot" and item.state == "published":
            payload["plot_id"] = (item.files or {}).get("plot")
    job.result = payload


def _claim():
    with session_factory()() as db:
        stamp = now()
        item = db.scalar(select(PublicationItem).join(Job, Job.id == PublicationItem.job_id)
            .where(Job.status.in_(ACTIVE), Job.retention_state == "live",
                   Job.publication_data["cancel_requested"].as_boolean().is_not(True),
                   PublicationItem.state.in_(("pending", "claimed")),
                   or_(PublicationItem.next_attempt_at.is_(None), PublicationItem.next_attempt_at <= stamp),
                   or_(PublicationItem.claim_until.is_(None), PublicationItem.claim_until <= stamp))
            .order_by(PublicationItem.created_at, PublicationItem.ordinal)
            .with_for_update(of=PublicationItem, skip_locked=True).limit(1))
        if item is None:
            return None
        token = uuid.uuid4()
        item.state, item.claim_token = "claimed", token
        item.claim_until = stamp + timedelta(seconds=CLAIM_SECONDS)
        item.attempts += 1
        data = (item.id, item.job_id, token, item.kind, dict(item.record))
        db.commit()
        return data


def _renew(item_id, token, stop):
    while not stop.wait(CLAIM_SECONDS / 3):
        try:
            with session_factory()() as db:
                item = db.get(PublicationItem, item_id, with_for_update=True)
                if item is None or item.claim_token != token or item.state != "claimed":
                    return
                item.claim_until = now() + timedelta(seconds=CLAIM_SECONDS)
                db.commit()
        except Exception:
            # A stale token cannot confirm. Upload intents still fence duplicate PUT.
            pass


def _item_names(kind, record):
    if kind == "plot":
        return {"plot": "engagement_plot.png"}
    names = dict(record.get("_required") or {})
    base = os.path.splitext(record["clip"])[0]
    names.update(words=base + ".words.json", thumb=base + ".jpg")
    return names


def _reconcile_intents(job_id, kind, record):
    """A dead process may have left PUT reservations before Clip commit."""
    import blobs
    from jobs.upload_intents import recover_batch
    from models import UploadIntent
    with session_factory()() as db:
        job = db.get(Job, job_id)
        if job is None:
            raise RuntimeError("run_expired")
        keys = [blobs.key_for(job.user_id, job.id, name)
                for name in _item_names(kind, record).values()]
        batches = list(db.scalars(select(UploadIntent.batch_id).where(
            UploadIntent.job_id == job_id, UploadIntent.storage_key.in_(keys)).distinct()))
    for batch in batches:
        result = recover_batch(batch)
        if result["active"] or result["remaining"] or result["errors"]:
            raise RuntimeError("publication_upload_recovery_pending")


def _sync_moment(db, item):
    if item.moment_id is not None and item.state in ("published", "failed", "skipped"):
        reason = None if item.state == "published" else item.error_kind or "publication_skipped"
        # Keep the publication clock stable across reconciliation.
        db.execute(update(StreamMoment).where(StreamMoment.id == item.moment_id,
            StreamMoment.job_id == item.job_id, StreamMoment.status != item.state,
        ).values(status=item.state, reason=reason, updated_at=func.clock_timestamp()))


def _rehydrate(db, job, items):
    """Recover Clip commit whose response/item confirmation was lost.

    The owner lock held by the caller excludes an in-progress storage commit.
    No local file is required to recover an already committed publication.
    """
    import blobs
    rows = list(db.scalars(select(Clip).where(Clip.job_id == job.id, Clip.user_id == job.user_id)))
    by_key = {row.storage_key: row for row in rows}
    for item in items:
        if item.state in ("published", "skipped"):
            continue
        names = _item_names(item.kind, item.record)
        matched = {kind: by_key.get(blobs.key_for(job.user_id, job.id, name))
                   for kind, name in names.items()}
        required = ("plot",) if item.kind == "plot" else (item.record.get("_required") or {}).keys()
        if all(matched.get(kind) is not None and matched[kind].kind == kind for kind in required):
            item.files = {kind: str(row.id) for kind, row in matched.items() if row is not None and row.kind == kind}
            item.state = "published"
            item.claim_token = item.claim_until = None
            _sync_moment(db, item)


def _cleanup_unconfirmed(db, job, items):
    """Never strand committed partial rows outside the terminal public result."""
    import blobs
    from jobs.deletion_tasks import schedule_clip
    for item in items:
        if item.state in ("published", "skipped"):
            continue
        keys = [blobs.key_for(job.user_id, job.id, name)
                for name in _item_names(item.kind, item.record).values()]
        rows = list(db.scalars(select(Clip).where(Clip.job_id == job.id, Clip.storage_key.in_(keys))))
        if rows:
            schedule_clip(db, job, [row.storage_key for row in rows], item.record,
                          bytes_pending=sum(row.bytes or 0 for row in rows))
            for row in rows:
                db.delete(row)
        item.state = "skipped"
        item.claim_token = item.claim_until = None
        _sync_moment(db, item)


def _publish(claim):
    from jobs import uploads
    item_id, job_id, token, kind, record = claim
    folder = output_directory(job_id)
    stop = threading.Event()
    renewal = threading.Thread(target=_renew, args=(item_id, token, stop), daemon=True)
    renewal.start()
    files, error = None, None
    try:
        _reconcile_intents(job_id, kind, record)
        if kind == "clip":
            for name in (record.get("_required") or {}).values():
                _regular_file(folder, name)
            for name in _item_names(kind, record).values():
                if os.path.lexists(os.path.join(folder, name)):
                    _regular_file(folder, name)
            files = uploads.store_clip(job_id, record, folder, publisher=True)
            if not all(files.get(k) for k in record["_required"]):
                raise RuntimeError("publication_required_file_missing")
        else:
            _regular_file(folder, "engagement_plot.png")
            files = {"plot": uploads.store_plot(job_id, folder, publisher=True)}
            if not files["plot"]:
                raise RuntimeError("publication_plot_missing")
    except Exception as exc:
        error = exc
        from obs import failures, journal
        journal.event("publication_attempt_failed", job_id=str(job_id),
                      item_id=str(item_id), kind=kind,
                      error_kind=type(exc).__name__,
                      detail=failures.strip_paths(str(exc))[:300])
    finally:
        stop.set()
        renewal.join(timeout=1)
    with session_factory()() as db:
        # Match deletion/upload owner -> job lock order.
        current = db.get(Job, job_id)
        if current is None:
            return
        owner = db.get(User, current.user_id, with_for_update=True)
        job = db.get(Job, job_id, with_for_update=True, populate_existing=True)
        item = db.get(PublicationItem, item_id, with_for_update=True)
        if (item is None or item.claim_token != token or job is None
                or job.status not in ACTIVE or job.retention_state != "live"
                or owner is None or owner.deleted_at is not None):
            return
        if error is None:
            item.state, item.files = "published", files
        else:
            permanent = isinstance(error, (FileNotFoundError, ValueError))
            item.state = "failed" if permanent or (kind == "plot" and item.attempts >= 3) else "pending"
            item.error_kind = type(error).__name__[:64]
            item.next_attempt_at = now() + timedelta(seconds=min(60, RETRY_SECONDS * 2 ** min(item.attempts - 1, 4)))
        item.claim_token = item.claim_until = None
        _sync_moment(db, item)
        db.flush()
        items = list(db.scalars(select(PublicationItem).where(PublicationItem.job_id == job_id)))
        _refresh_result(job, items)
        db.commit()


def _discard_excluded(db, job, items, selected):
    from jobs.deletion_tasks import schedule_clip
    selected_ids = {item.id for item in selected}
    for item in items:
        if item.kind != "clip" or item.id in selected_ids or item.state == "skipped":
            continue
        if item.state == "published":
            ids = [uuid.UUID(value) for value in (item.files or {}).values()]
            rows = list(db.scalars(select(Clip).where(Clip.id.in_(ids)))) if ids else []
            schedule_clip(db, job, [r.storage_key for r in rows], item.record,
                          bytes_pending=sum(r.bytes or 0 for r in rows))
            for row in rows:
                db.delete(row)
        item.state = "skipped"
        item.claim_token = item.claim_until = None
        _sync_moment(db, item)


def finalize(job_id):
    """Finalize only after every active PUT claim is released or expired."""
    from jobs import quota
    from jobs.stream_store import finalize_limit
    from models import StreamSession
    with session_factory()() as db:
        current = db.get(Job, job_id)
        if current is None:
            return False
        owner = db.get(User, current.user_id, with_for_update=True)
        job = db.get(Job, job_id, with_for_update=True, populate_existing=True)
        if (job is None or job.status != "publishing" or job.retention_state != "live"
                or owner is None or owner.deleted_at is not None):
            return False
        items = list(db.scalars(select(PublicationItem).where(PublicationItem.job_id == job.id)
                               .with_for_update()))
        stamp = now()
        _rehydrate(db, job, items)
        _refresh_result(job, items)
        if any(item.state == "claimed" and _utc(item.claim_until) > stamp
               for item in items if item.claim_until):
            db.commit()
            return False
        data = dict(job.publication_data or {})
        selected = _ordered_items(job, items)
        cancelled = data.get("cancel_requested", False)
        if job.kind == "stream":
            stream = db.get(StreamSession, job.id)
            expired = (stream is not None and stream.stop_requested_at is not None
                       and stamp - _utc(stream.stop_requested_at) >= finalize_limit())
        else:
            expired = (job.render_finished_at and
                       (stamp - _utc(job.render_finished_at)).total_seconds() >= PUBLICATION_SECONDS)
        failed = any(item.state == "failed" for item in selected)
        outstanding = any(item.state != "published" for item in selected)
        plot_pending = any(item.kind == "plot" and item.state not in ("published", "failed", "skipped") for item in items)
        if outstanding and not (cancelled or expired or failed):
            db.commit()
            return False
        if plot_pending and not (cancelled or expired or failed):
            db.commit()
            return False
        _discard_excluded(db, job, items, selected)
        status = data.get("status", "error")
        failure = data.get("failure") or {}
        if cancelled:
            status, failure = "cancelled", {"human": "Задача отменена пользователем", "kind": "", "detail": ""}
        elif (outstanding and (expired or failed) and status == "done"
              and (job.kind != "stream" or not any(item.state == "published" for item in selected))):
            status, failure = "error", {"kind": "PublicationFailed", "human": "Клипы не сохранились. Минуты возвращены. Запустите снова.", "detail": "publication deadline exceeded" if expired else "required local file unavailable"}
        _cleanup_unconfirmed(db, job, items)
        job.status, job.finished_at = status, stamp
        job.error = failure.get("human", "")
        job.error_kind = failure.get("kind", "")[:64]
        job.error_detail = failure.get("detail", "")
        _refresh_result(job, items, final=True)
        quota.settle_in_session(db, job.id, status, job.progress,
                                clips=len((job.result or {}).get("clips") or []),
                                seconds=job.render_seconds or 0)
        from jobs.deletion_tasks import delete_stopped_stream

        delete_stopped_stream(db, job)
        db.commit()
        return True


def run_once():
    """One CPU publication attempt plus terminal reconciliation; no Redis required."""
    with session_factory()() as db:
        jobs = list(db.scalars(select(Job.id).where(Job.status == "publishing")))
    # Enforce cancellation/deadline before admitting another network attempt.
    finished = sum(bool(finalize(job_id)) for job_id in jobs)
    claim = _claim()
    if claim:
        _publish(claim)
        finished += bool(finalize(claim[1]))
    from jobs.deletion_tasks import process_new_stream_deletion

    removed = process_new_stream_deletion()
    return bool(claim or finished or removed)
