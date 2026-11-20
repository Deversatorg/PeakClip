"""The bounded GPU drain for ready live-stream moments."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from redis.exceptions import RedisError, WatchError
from rq import Queue, get_current_job
from rq.timeouts import JobTimeoutException
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from config import FFMPEG, OUTPUT_DIR
from db import session_factory
from disk_capacity import DiskCapacityError, require_free_disk
from jobs import bus, queue, stream_store
from models import Job, PublicationItem, StreamSession
from settings import settings
from stream.segments import SegmentError, SegmentStore, local_owner

LOG = logging.getLogger(__name__)
MIB = 1024 ** 2
LEASE_POLL = 1
RENEW_EVERY = 25
SIGNAL_TTL = queue.JOB_TIMEOUT + 120
CUT_FUNC = "jobs.stream_cut.run_drain"
ATTEMPT_LOCK = ".cut.lock"
ATTEMPT_DIR = re.compile(r"cut-[0-9a-f]{32}-[a-z0-9_]+\Z")


def _signal_key(host_id):
    return "peakclip:stream-drain:" + hashlib.sha256(host_id.encode()).hexdigest()


def _queue(connection, name):
    return Queue(name, connection=connection)


def signal_drain(host_id):
    """Atomically enqueue one wakeup and claim its expiring flag."""
    connection = bus.raw_client()
    if connection is None:
        return False
    key = _signal_key(host_id)
    job_id = "stream-" + uuid.uuid4().hex
    target = _queue(connection, queue.STREAM_QUEUE)
    try:
        with connection.pipeline() as pipe:
            pipe.watch(key)
            queued = pipe.get(key)
            if queued is not None and pipe.lpos(target.key, queued) is not None:
                return False
            pipe.multi()
            if queued is not None:
                # Recover a lost queue entry even if its signal key survived.
                pipe.delete(key)
            pipe.set(key, job_id, nx=True, ex=SIGNAL_TTL)
            target.enqueue_call(CUT_FUNC, args=(host_id,), job_id=job_id,
                                timeout=settings.stream_drain_timeout_seconds,
                                ttl=SIGNAL_TTL, result_ttl=0, failure_ttl=queue.RESULT_TTL,
                                pipeline=pipe)
            pipe.execute()
        return True
    except WatchError:
        return False
    except RedisError as error:
        LOG.warning("stream_signal_unavailable error=%s", type(error).__name__)
        return False


def _consume_signal(host_id, job_id, connection):
    if connection is not None and job_id is not None:
        # A duplicate or delayed job must not clear a newer job's flag.
        connection.eval(
            "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end",
            1, _signal_key(host_id), job_id)


def _db(operation, *args, **kwargs):
    with session_factory().begin() as db:
        db.execute(text("SET LOCAL lock_timeout = '2s'"))
        db.execute(text("SET LOCAL statement_timeout = '6s'"))
        return operation(db, *args, **kwargs)


@dataclass(frozen=True)
class Cut:
    moment_id: uuid.UUID
    token: uuid.UUID
    job_id: uuid.UUID
    moment: dict
    params: dict
    language: str | None
    titles: list
    platform: str
    title: str
    record_end_s: float | None = None


def _claim(db, host_id, reserve_bytes, available_bytes, excluded):
    row = stream_store.claim_moment(db, host_id, reserve_bytes=reserve_bytes,
                                    available_bytes=available_bytes, excluded=excluded)
    if row is None:
        return None
    job = db.get(Job, row.job_id)
    records = list(db.scalars(select(PublicationItem.record).where(
        PublicationItem.job_id == job.id, PublicationItem.kind == "clip",
        PublicationItem.state.not_in(("failed", "skipped")))
        .order_by(PublicationItem.ordinal)))
    language = ((job.facts or {}).get("asr_language") or (job.facts or {}).get("language")
                or job.params.get("language")
                or next((record["language"] for record in records if record.get("language")), None))
    moment = {"candidate_id": row.candidate_id, "event_seconds": row.event_s,
              "clip_start": row.clip_start_s, "clip_end": row.clip_end_s,
              "file_token": "s" + row.claim_token.hex}
    session = db.get(StreamSession, job.id)
    return Cut(row.id, row.claim_token, job.id, moment, dict(job.params), language,
               [record["title"] for record in records if record.get("title")],
               job.platform, job.title, session.record_end_s)


def _available_bytes(reserve):
    floor = int(settings.min_free_disk_gib * 1024 ** 3)
    try:
        require_free_disk(paths=(OUTPUT_DIR,), min_free_bytes=floor + reserve)
        return max(0, shutil.disk_usage(OUTPUT_DIR).free - floor)
    except (DiskCapacityError, OSError):
        return 0


def _competing_jobs(connection):
    if connection is None:
        return True
    try:
        return any(_queue(connection, name).count for name in (queue.RENDER_QUEUE, queue.QUEUE_NAME))
    except RedisError:
        return True


class CutLease:
    """Monitor one cut; progress callbacks only read an in-memory event."""
    def __init__(self, cut, claimed_at):
        self.cut = cut
        self.deadline = claimed_at + stream_store.LEASE.total_seconds()
        self.stop = threading.Event()
        self.cancelled = threading.Event()
        self.thread = threading.Thread(target=self._monitor, daemon=True, name="stream-cut-lease")

    def _monitor(self):
        import progress

        next_renew = time.monotonic() + RENEW_EVERY
        while not self.stop.wait(LEASE_POLL):
            started = time.monotonic()
            if started >= self.deadline:
                break
            try:
                if started >= next_renew:
                    if not _db(stream_store.renew_moment, self.cut.moment_id, self.cut.token):
                        # A moment row can be busy during staging without having lost its token.
                        if not _db(stream_store.cut_is_live, self.cut.moment_id, self.cut.token):
                            break
                        continue
                    self.deadline = started + stream_store.LEASE.total_seconds()
                    next_renew = started + RENEW_EVERY
                elif not _db(stream_store.cut_is_live, self.cut.moment_id, self.cut.token):
                    break
            except SQLAlchemyError:
                continue
        if not self.stop.is_set():
            self.cancelled.set()
            progress.request_cancel()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()


def _remux_ts(sources, dest):
    """Stream-copy the TS segments to an MP4 with frame-accurate input seeking."""
    import progress

    cmd = [FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "mpegts", "-i", "pipe:0",
           "-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-f", "mp4", str(dest)]
    proc = progress.start_cancellable(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        try:
            for segment in sources:
                progress.check_cancelled()
                with segment.open("rb") as source:
                    shutil.copyfileobj(source, proc.stdin, 256 * 1024)
            proc.stdin.close()
        except BrokenPipeError:
            progress.check_cancelled()
            raise RuntimeError("stream_remux_broken_pipe") from None
        if proc.wait(timeout=60) != 0:
            progress.check_cancelled()
            raise RuntimeError("stream_remux_failed")
    finally:
        progress.cleanup_cancellable(proc)
        progress.remove_active_process(proc)
        with suppress(BrokenPipeError):
            proc.stdin.close()


def _provider(cut, store):
    def provide(start, end, dest):
        if cut.record_end_s is not None:
            end = min(end, cut.record_end_s)
        if end <= start:
            raise SegmentError("window_unavailable", "event_outside_window")
        actual = store.assemble(start, end, dest, remux_ts=_remux_ts)
        right = min(actual.end, cut.record_end_s) if cut.record_end_s is not None else actual.end
        return actual.start, right

    return provide


def _render(cut, folder, store):
    import cutter

    params = cut.params
    source = {"title": cut.title, "platform": cut.platform, "broadcast_id": store.broadcast_id}
    records = cutter.create_clips(
        None, [cut.moment], output_dir=str(folder), max_duration=int(params.get("max_duration") or 45),
        use_asr=params.get("use_asr", True), asr_model=params.get("asr_model") or "large-v3-turbo",
        language=cut.language, subtitles=params.get("subtitles", True),
        burn_subs=bool(params.get("burn_subs")), auto_title=params.get("auto_title", True),
        vertical_mode=params.get("vertical") or "off", subtitle_style=params.get("subtitle_style"),
        audio_filter=params.get("audio_filter") or "clean",
        resolution=params.get("resolution") or "1080p",
        dynamic_duration=bool(params.get("dynamic_duration")),
        used_titles=cut.titles, write_index=False, source_provider=_provider(cut, store),
        source_metadata=source, min_stream_clip_seconds=params.get("min_stream_clip_seconds"),
    )
    if len(records) != 1:
        raise RuntimeError("stream_cut_no_result")
    return records[0]


def _install(folder, record, destination):
    """Install the complete output under the Job and moment locks."""
    from jobs.publication import normalize_record

    normalize_record(record, folder)
    moved = []
    try:
        for path in sorted(folder.iterdir()):
            if path.name != ATTEMPT_LOCK and not path.is_symlink() and path.is_file():
                target = Path(destination) / path.name
                os.replace(path, target)
                moved.append((target, path))
    except OSError:
        for target, original in reversed(moved):
            with suppress(OSError):
                os.replace(target, original)
        raise


def _stage(cut, record, folder, lease):
    deadline = time.monotonic() + stream_store.LEASE.total_seconds()
    while time.monotonic() < deadline and not lease.cancelled.is_set():
        try:
            return _db(stream_store.stage_moment, cut.moment_id, cut.token, record,
                       prepare=lambda destination: _install(folder, record, destination))
        except stream_store.StageBusy:
            lease.cancelled.wait(.2)
    raise InterruptedError("stream_stage_deadline")


def _finish(cut, outcome, reason):
    _db(stream_store.finish_moment, cut.moment_id, cut.token, outcome=outcome, reason=reason)


def _run_cut(cut, claimed_at):
    import cutter
    import progress

    root = stream_store.stream_directory(cut.job_id)
    progress.reset()
    try:
        with CutLease(cut, claimed_at) as lease:
            progress.bind(cancel_checker=lease.cancelled.is_set)
            root.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=f"cut-{cut.token.hex}-", dir=root) as attempt:
                folder = Path(attempt)
                with local_owner(folder, ATTEMPT_LOCK) as acquired:
                    if not acquired:
                        raise RuntimeError("stream_cut_directory_busy")
                    store = SegmentStore(root / "ring", read_only=True)
                    try:
                        record = _render(cut, folder, store)
                    finally:
                        cutter.sweep_work_files(attempt)
                    progress.check_cancelled()
                    if record.get("status") == "skipped":
                        _finish(cut, "skipped", record["reason"])
                    elif _stage(cut, record, folder, lease) is None:
                        _finish(cut, "retry", "stage_rejected")
    except SegmentError as error:
        _finish(cut, "skipped" if error.code.startswith("window_") else "retry",
                error.reason or error.code)
    except JobTimeoutException:
        _finish(cut, "retry", "cut_timeout")
        raise
    except InterruptedError:
        # finish_moment chooses the precise abort or stop-deadline reason.
        _finish(cut, "retry", "cut_interrupted")
    except Exception as error:
        LOG.warning("stream_cut_failed moment=%s error=%s", cut.moment_id, type(error).__name__)
        _finish(cut, "retry", type(error).__name__)
    finally:
        progress.bind()
        progress.reset()


def reap_attempts(root):
    """Remove work left by a dead drain after checking its local lock."""
    root = root.resolve()
    cutoff = time.time() - stream_store.LEASE.total_seconds()
    for path in root.iterdir() if root.is_dir() else ():
        try:
            if (not ATTEMPT_DIR.fullmatch(path.name) or path.is_symlink() or not path.is_dir()
                    or path.resolve().parent != root or path.stat().st_mtime > cutoff):
                continue
            with local_owner(path, ATTEMPT_LOCK) as acquired:
                pass
            # This attempt cannot be reopened by a new cut. Its directory is unique.
            if acquired:
                shutil.rmtree(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            LOG.warning("stream_attempt_cleanup_retry error=%s", type(error).__name__)


def run_drain(host_id):
    """Run up to two cuts, yielding after one when another queue has work."""
    job = get_current_job()
    connection = job.connection if job is not None else bus.raw_client()
    _consume_signal(host_id, job.id if job is not None else None, connection)
    if host_id != settings.stream_host_id:
        LOG.warning("stream_drain_wrong_host")
        return 0
    tried = []
    disk_low = False
    reserve = settings.stream_cut_reserve_mib * MIB
    try:
        while len(tried) < 2:
            if tried and _competing_jobs(connection):
                break
            if not _db(stream_store.has_ready, host_id):
                break
            free = _available_bytes(reserve)
            if free < reserve:
                disk_low = True
                LOG.warning("stream_drain_paused reason=disk_low host=%s", host_id)
                break
            started = time.monotonic()
            cut = _db(_claim, host_id, reserve, free, tried)
            if cut is None:
                break
            tried.append(cut.moment_id)
            _run_cut(cut, started)
    finally:
        # A low disk must not turn one signal into a tight retry loop.
        # Watcher recovery performs the next check even if Redis lost the signal.
        if not disk_low and _db(stream_store.has_ready, host_id):
            signal_drain(host_id)
    return len(tried)
