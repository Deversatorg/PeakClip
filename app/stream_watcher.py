"""One asynchronous live recorder per PeakClip host."""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import signal
import sys
import time
import uuid
from collections import deque
from datetime import timedelta
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from config import OUTPUT_DIR
from db import session_factory
from disk_capacity import DiskCapacityError, require_free_disk
from jobs import stream_status, stream_store
from models import Job, StreamSession
from settings import settings
from stream import kick_live, twitch_live
from stream.chat import ChatError, ChatMessage, Coverage, Raid, refresh_master
from stream.detector import StreamDetector
from stream.hls import HlsError, HlsHttp, HlsRecorder
from stream.segments import SegmentError, SegmentStore, local_owner as _local_owner, on_disk

LOG = logging.getLogger(__name__)
HEARTBEAT = 30
RECOVERY = 15
CHECK_SOURCE = 30
OFFLINE_LIMIT = 300
SNAPSHOT = 60
PENDING_LIMIT = 256


def _safe_code(error):
    return getattr(error, "code", type(error).__name__)


def _identity(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _json_write(path, value):
    SegmentStore._atomic_write(path, json.dumps(value, allow_nan=False,
                                               separators=(",", ":")).encode())


def _db_call(operation, *args, **kwargs):
    with session_factory().begin() as db:
        db.execute(text("SET LOCAL lock_timeout = '2s'"))
        db.execute(text("SET LOCAL statement_timeout = '6s'"))
        return operation(db, *args, **kwargs)


async def db_call(operation, *args, **kwargs):
    return await on_disk(_db_call, operation, *args, **kwargs)


def _claim(db, host_id):
    for job_id in stream_store.claimable_jobs(db, host_id):
        token = stream_store.claim_session(db, job_id, host_id)
        if token is not None:
            job = db.get(Job, job_id)
            params = dict(job.params)
            params["_expected_broadcast_id"] = ((job.facts or {}).get("stream") or {}).get("broadcast_id")
            last = job.progress or {}
            params["_chat_gaps"] = stream_status.chat_gap_count(last.get("chat_gaps"))
            if last.get("chat") == "ok":
                # A previous watcher lost its lease while chat was connected.
                params["_chat_gaps"] += 1
            return job_id, token, job.platform, job.source_url, job.started_at.timestamp(), params
    return None


def _pending(db, job_id, max_duration):
    return {str(row.id): stream_store.moment_buffer(row, max_duration)
            for row in stream_store.pending_moments(db, job_id)}


def _local_spools():
    ids = []
    for folder in Path(OUTPUT_DIR).glob("*/stream"):
        if not ((folder / "recording.json").is_file() or next(folder.glob("cut-*-*"), None)):
            continue
        try:
            ids.append(uuid.UUID(folder.parent.name))
        except ValueError:
            continue
    return ids


def _closed(db, host_id, ids):
    return list(db.execute(select(Job.id, Job.params).join(StreamSession).where(
        Job.id.in_(ids), StreamSession.host_id == host_id, StreamSession.owner_token.is_(None),
        StreamSession.record_end_s.is_not(None), Job.retention_state == "live",
    )).all())


async def _enqueue_drain(host_id):
    from jobs.stream_cut import signal_drain

    await on_disk(signal_drain, host_id)


async def _notify(callback, host_id):
    result = callback(host_id)
    if inspect.isawaitable(result):
        await result


class Recording:
    def __init__(self, job_id, token, started_at, params, folder, shutdown, *,
                 db=db_call, on_ready=None):
        self.job_id, self.token, self.started_at = job_id, token, started_at
        self.max_duration = int(params.get("max_duration", 45))
        self.expected_broadcast_id = params.get("_expected_broadcast_id")
        self.source = None
        self.source_state = self.chat_state = "reconnecting"
        self.capture_pause_reason = None
        self.chat_gaps = stream_status.chat_gap_count(params.get("_chat_gaps"))
        self._closing_chat = False
        self.quality = None
        self.message_times = deque(maxlen=100_000)
        self.folder, self.shutdown, self.db = folder, shutdown, db
        self.on_ready = on_ready
        self.state_path = folder / "recording.json"
        self.snapshot_path = folder / "detector.json"
        self.spool_path = folder / "ring"
        self.store = self.detector = None
        self.candidates = deque(maxlen=PENDING_LIMIT)
        self.lease_deadline = 0.0
        self.t0 = started_at

    def elapsed(self):
        return max(0.0, time.time() - self.t0,
                   self.detector.clock if self.detector is not None else 0.0)

    def telemetry(self):
        edge = time.monotonic() - 60
        while self.message_times and self.message_times[0] <= edge:
            self.message_times.popleft()
        started = self.source.started_at if self.source else None
        elapsed = self.elapsed()
        return {"elapsed_s": round(elapsed, 1),
                "broadcast_elapsed_s": round(max(0, self.t0 + elapsed - started), 1)
                if started is not None else None,
                "messages_per_minute": len(self.message_times), "source": self.source_state,
                "chat": self.chat_state, "disk_low": self.capture_pause_reason is not None,
                "capture_pause_reason": self.capture_pause_reason, "chat_gaps": self.chat_gaps,
                "quality": self.quality}

    async def renew(self):
        began = asyncio.get_running_loop().time()
        head = await on_disk(lambda: self.store.durable_head) if self.store else 0.0
        result = await self.db(stream_store.renew_session, self.job_id, self.token,
                               record_head_s=head, snapshot=self.telemetry(),
                               source=self.source, origin=self.t0)
        if result is None:
            return "lease_lost"
        self.lease_deadline = began + stream_store.LEASE.total_seconds()
        return "user_stop" if result.stop_requested else None

    def emit(self, event):
        now = self.elapsed()
        if isinstance(event, Coverage):
            if self.chat_state == "ok" and not event.connected and not self._closing_chat:
                self.chat_gaps += 1
            self.chat_state = "ok" if event.connected else "reconnecting"
            moments = self.detector.set_connected(event.connected, now)
        elif isinstance(event, ChatMessage):
            self.message_times.append(time.monotonic())
            moments = self.detector.message(_identity(event.id), _identity(event.uid),
                                            event.text, event.t_server - self.t0, now)
        elif isinstance(event, Raid):
            moments = self.detector.suppress(now)
        else:
            return
        self.candidates.extend(moments)

    def _load_detector(self, broadcast):
        try:
            state = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
            detector = StreamDetector.restore(state["detector"])
            if detector.source_id != broadcast:
                raise ValueError("broadcast mismatch")
        except FileNotFoundError:
            return StreamDetector(broadcast)
        except (ValueError, TypeError, KeyError):
            LOG.warning("stream_detector_snapshot_invalid job=%s", self.job_id)
            return StreamDetector(broadcast)
        self.candidates.extend(state.get("candidates", ()))
        self.candidates.extend(detector.set_connected(False, detector.clock))
        self.candidates.extend(detector.advance(max(detector.clock, time.time() - self.t0)))
        return detector

    async def snapshot(self):
        if self.detector is not None:
            state = {"detector": self.detector.snapshot(), "candidates": list(self.candidates)}
            await on_disk(_json_write, self.snapshot_path, state)

    async def save_candidates(self):
        while self.candidates:
            candidate = self.candidates[0]
            try:
                event = candidate["event_seconds"]
                await self.db(stream_store.add_moment, self.job_id, self.token,
                              candidate_id=candidate["candidate_id"], event_s=event,
                              clip_start_s=candidate["clip_start"],
                              clip_end_s=max(event + .001, candidate["clip_end"]),
                              score=candidate["rank_score"],
                              max_age=timedelta(seconds=settings.stream_moment_max_age_seconds))
            except (ValueError, KeyError, TypeError) as error:
                LOG.warning("stream_candidate_discarded job=%s reason=%s",
                            self.job_id, _safe_code(error))
            if self.candidates and self.candidates[0] is candidate:
                self.candidates.popleft()

    async def maintain(self):
        while True:
            try:
                control, rows = await self.db(stream_store.watcher_state, self.job_id, self.token)
                if control is None:
                    return "lease_lost"
                if control.stop_requested:
                    return "user_stop"
                self.candidates.extend(self.detector.advance(self.elapsed()))
                await self.save_candidates()
                pins = {str(row.id): stream_store.moment_buffer(row, self.max_duration) for row in rows}
                await on_disk(self.store.sync_pins, pins)
                head = await on_disk(lambda: self.store.durable_head)
                for row in rows:
                    if row.status == "detected" and pins[str(row.id)][1] <= head:
                        ready = await self.db(stream_store.mark_ready, self.job_id, self.token, row.id,
                                              max_duration=self.max_duration, record_head_s=head)
                        if ready and self.on_ready is not None:
                            await self.on_ready()
            except SQLAlchemyError:
                # The heartbeat owns the lease deadline. Preserve pending candidates.
                pass
            await asyncio.sleep(1)

    async def capture(self, recorder):
        paused = None
        while True:
            if asyncio.get_running_loop().time() >= self.lease_deadline:
                return "lease_lost"
            try:
                await on_disk(require_free_disk, paths=(self.spool_path,))
                result = await recorder.poll_once()
            except ChatError as error:
                self.source_state = "reconnecting"
                if error.code == "broadcast_changed":
                    return "broadcast_changed"
                # Refresh may briefly disagree with playback while metadata catches up.
                await asyncio.sleep(5)
                continue
            except (DiskCapacityError, SegmentError) as error:
                reason = "disk_low" if isinstance(error, DiskCapacityError) else error.code
                if reason not in ("disk_low", "budget_exceeded"):
                    raise
                if paused != reason:
                    LOG.warning("stream_capture_paused job=%s reason=%s", self.job_id, reason)
                paused = reason
                self.capture_pause_reason = reason
                await asyncio.sleep(5)
                continue
            if paused is not None:
                LOG.info("stream_capture_resumed job=%s", self.job_id)
                paused = None
            self.capture_pause_reason = None
            self.source_state = ("offline" if result.endlist or result.error == "http_404"
                                 else "reconnecting" if result.error else "ok")
            if variant := getattr(recorder, "variant", None):
                self.quality = {"width": variant.width, "height": variant.height, "fps": variant.fps,
                                "bitrate": variant.bitrate, "reason": recorder.selection_reason}
            if result.endlist:
                return "endlist"
            if result.error == "http_404":
                return "playlist_404"  # HlsHttp already confirmed the 404.
            await asyncio.sleep(result.next_delay)

    async def watch_source(self, lookup, broadcast):
        offline_since = None
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(CHECK_SOURCE)
            try:
                source = await lookup()
            except (ChatError, HlsError):
                offline_since = None
                continue
            if source is not None:
                if source.broadcast_id != broadcast:
                    return "broadcast_changed"
                if source.archive_url or self.source is None or not self.source.archive_url:
                    self.source = source
                offline_since = None
            else:
                self.source_state = "offline"
                offline_since = loop.time() if offline_since is None else offline_since
                if loop.time() - offline_since >= OFFLINE_LIMIT:
                    return "offline"

    async def heartbeat(self):
        delay = HEARTBEAT
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(min(delay, max(0, self.lease_deadline - loop.time())))
            if loop.time() >= self.lease_deadline:
                return "lease_lost"
            try:
                reason = await self.renew()
            except SQLAlchemyError:
                delay = 2
                continue
            if reason:
                return reason
            delay = HEARTBEAT

    async def lease_timer(self):
        loop = asyncio.get_running_loop()
        while self.lease_deadline > loop.time():
            await asyncio.sleep(self.lease_deadline - loop.time())
        return "lease_lost"

    async def checkpoint(self):
        while True:
            await asyncio.sleep(SNAPSHOT)
            await self.snapshot()

    async def listen(self, chat):
        try:
            await chat.run(self.emit)
        except ChatError as error:
            self.chat_state = "offline"
            LOG.warning("stream_chat_stopped job=%s reason=%s", self.job_id, error.code)
            await asyncio.Future()

    async def _run_media(self, source, lookup, chat, http):
        recorder = HlsRecorder(self.store, http, source.master_url, t0=self.t0,
                               refresh=partial(refresh_master, lookup, source.broadcast_id),
                               max_bitrate=10_000_000)
        stopped = asyncio.create_task(self.shutdown.wait())
        remaining = max(0, self.started_at + settings.stream_max_hours * 3600 - time.time())
        workers = [asyncio.create_task(work) for work in (
            self.capture(recorder), self.listen(chat), self.maintain(), self.heartbeat(),
            self.lease_timer(), self.checkpoint(), self.watch_source(lookup, source.broadcast_id),
        )]
        try:
            done, _ = await asyncio.wait([stopped, *workers], timeout=remaining,
                                         return_when=asyncio.FIRST_COMPLETED)
            if stopped in done:
                return "shutdown"
            self._closing_chat = True
            outcomes = [task.result() for task in workers if task in done]
            if "lease_lost" in outcomes:
                return "lease_lost"
            return next((value for value in outcomes if value), "max_hours")
        finally:
            for task in [stopped, *workers]:
                task.cancel()
            await asyncio.gather(stopped, *workers, return_exceptions=True)
            variant = recorder.variant
            if variant is not None:
                LOG.info("stream_variant job=%s width=%s height=%s fps=%s bitrate=%s reason=%s",
                         self.job_id, variant.width, variant.height, variant.fps, variant.bitrate,
                         recorder.selection_reason)

    async def run(self, lookup, make_chat, http):
        value = await self.renew()
        if value == "lease_lost":
            return value
        identity = await on_disk(lambda: json.loads(self.state_path.read_text(encoding="utf-8"))
                                 if self.state_path.exists() else None)
        if identity:
            self.t0 = identity["t0"]
            self.store = await on_disk(SegmentStore, self.spool_path, identity["broadcast_id"])
        if value:
            return value
        if self.store and self.store.timeline.get("endlist"):
            return "endlist"
        offline_since = None
        while not self.shutdown.is_set():
            if time.time() >= self.started_at + settings.stream_max_hours * 3600:
                return "max_hours"
            source = await lookup()
            if source:
                break
            if not identity:
                return "not_live"
            now = asyncio.get_running_loop().time()
            offline_since = now if offline_since is None else offline_since
            if now - offline_since >= OFFLINE_LIMIT:
                return "offline"
            try:
                await asyncio.wait_for(self.shutdown.wait(), CHECK_SOURCE)
                return "shutdown"
            except TimeoutError:
                if result := await self.renew():
                    return result
        else:
            return "shutdown"
        expected = identity["broadcast_id"] if identity else self.expected_broadcast_id
        if expected and expected != source.broadcast_id:
            return "broadcast_changed"
        self.source = source
        if not self.store:
            await on_disk(_json_write, self.state_path,
                          {"broadcast_id": source.broadcast_id, "t0": self.t0})
            self.store = await on_disk(SegmentStore, self.spool_path, source.broadcast_id)
        self.detector = await on_disk(self._load_detector, source.broadcast_id)
        return await self._run_media(source, lookup, make_chat(source), http)

    async def close(self, reason):
        if reason == "lease_lost":
            return
        if reason == "shutdown":
            renewed = await self.renew()
            if renewed == "lease_lost":
                return
            await self.snapshot()
            if renewed is None:
                await self.db(stream_store.release_session, self.job_id, self.token)
                return
            reason = renewed
        elif reason != "user_stop":
            await self.save_candidates()
        head = await on_disk(lambda: self.store.durable_head) if self.store else 0.0
        if await self.db(stream_store.finish_recording, self.job_id, self.token,
                         record_head_s=head, reason=reason, snapshot=self.telemetry(),
                         source=self.source, origin=self.t0) and self.store:
            pins = await self.db(_pending, self.job_id, self.max_duration)
            await on_disk(self.store.sync_pins, pins, discard_unpinned=True)
        await self.db(stream_store.release_session, self.job_id, self.token)


async def _session(claim, shutdown, on_ready):
    job_id, token, platform, url, started_at, params = claim
    folder = stream_store.stream_directory(job_id)
    with _local_owner(folder) as acquired:
        if not acquired:
            await db_call(stream_store.release_session, job_id, token)
            return
        recording = Recording(job_id, token, started_at, params, folder, shutdown, on_ready=on_ready)
        channel = urlsplit(url).path.strip("/").split("/", 1)[0]
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=8) as bootstrap:
                async with HlsHttp(platform) as media:
                    if platform == "twitch":
                        lookup = partial(twitch_live.get_source, bootstrap, channel, with_archive=True)
                        chat = lambda source: twitch_live.TwitchChat(
                            channel, login=os.getenv("PEAKCLIP_TWITCH_IRC_LOGIN"),
                            oauth_token=os.getenv("PEAKCLIP_TWITCH_IRC_TOKEN"))
                    else:
                        lookup = partial(kick_live.get_source, channel)
                        chat = lambda source: kick_live.KickChat(source.channel_id, source.room_id,
                                                                client=bootstrap)
                    reason = await recording.run(lookup, chat, media)
        except (ChatError, HlsError, SegmentError, SQLAlchemyError, OSError, ValueError) as error:
            reason = _safe_code(error)
            LOG.warning("stream_recording_interrupted job=%s reason=%s", job_id, reason)
            # Temporary bootstrap failures and DB outages may be retried by a later owner.
            if isinstance(error, (SQLAlchemyError, ChatError)):
                await recording.close("shutdown")
                return
        LOG.info("stream_recording_stopped job=%s reason=%s", job_id, reason)
        await recording.close(reason)
        broadcast = (recording.source.broadcast_id if recording.source else recording.expected_broadcast_id)
        if (platform == "kick" and broadcast and reason in
                ("endlist", "playlist_404", "offline", "broadcast_changed")
                and (recording.source is None or not recording.source.archive_url)):
            try:
                archive = await kick_live.get_archive(channel, broadcast)
                if archive:
                    await db_call(stream_store.archive_seen, job_id, broadcast, archive)
            except (ChatError, HlsError, SQLAlchemyError):
                LOG.warning("stream_archive_unavailable job=%s", job_id)


def _reap(folder, pins):
    with _local_owner(folder) as acquired:
        if not acquired:
            return
        index = folder / "ring" / "index.json"
        if index.exists():
            identity = json.loads((folder / "recording.json").read_text(encoding="utf-8"))
            store = SegmentStore(folder / "ring", identity["broadcast_id"])
            store.sync_pins(pins, discard_unpinned=True)
            if store.bytes_used:
                return
        if not pins:
            index.unlink(missing_ok=True)
            (folder / "detector.json").unlink(missing_ok=True)
            (folder / "recording.json").unlink(missing_ok=True)


async def recovery(host_id, shutdown, notify):
    from jobs.stream_cut import reap_attempts

    while not shutdown.is_set():
        ready = await db_call(stream_store.recover, host_id)
        local_ids = await on_disk(_local_spools)
        for job_id in local_ids:
            await on_disk(reap_attempts, stream_store.stream_directory(job_id))
        if local_ids:
            for job_id, params in await db_call(_closed, host_id, local_ids):
                folder = stream_store.stream_directory(job_id)
                pins = await db_call(_pending, job_id, int(params.get("max_duration", 45)))
                try:
                    await on_disk(_reap, folder, pins)
                except (OSError, ValueError, SegmentError) as error:
                    LOG.warning("stream_cleanup_retry job=%s reason=%s", job_id, _safe_code(error))
        if ready:
            await _notify(notify, host_id)
        try:
            await asyncio.wait_for(shutdown.wait(), RECOVERY)
        except TimeoutError:
            pass


async def run(host_id, shutdown, *, notify=_enqueue_drain):
    if not host_id or host_id != host_id.strip():
        raise ValueError("Set a stable PEAKCLIP_STREAM_HOST_ID")
    while not shutdown.is_set():
        recovery_task = asyncio.create_task(recovery(host_id, shutdown, notify))
        try:
            while not shutdown.is_set():
                if recovery_task.done():
                    recovery_task.result()
                claim = await db_call(_claim, host_id)
                if claim:
                    await _session(claim, shutdown, partial(_notify, notify, host_id))
                try:
                    await asyncio.wait_for(shutdown.wait(), 3)
                except TimeoutError:
                    pass
        except (SQLAlchemyError, OSError) as error:
            LOG.warning("stream_watcher_retry reason=%s", _safe_code(error))
            try:
                await asyncio.wait_for(shutdown.wait(), 3)
            except TimeoutError:
                pass
        finally:
            recovery_task.cancel()
            await asyncio.gather(recovery_task, return_exceptions=True)


async def _main():
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: loop.call_soon_threadsafe(shutdown.set))
    await run(settings.stream_host_id, shutdown)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_main())
