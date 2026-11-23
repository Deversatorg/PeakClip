"""Exercise the watcher with loopback media and IRC, and fenced lifecycle fixtures."""
import asyncio
import json
import os
import signal
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_stream_hls import ORIGIN, clip, fragments, master, playlist

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import stream_watcher as watcher
from stream.chat import ChatMessage, LiveSource
from stream.detector import DetectorConfig, StreamDetector
from stream.hls import HlsHttp
from stream.segments import SegmentStore
from stream.twitch_live import TwitchChat


class Store:
    def __init__(self):
        self.rows = {}
        self.boundary = self.end_reason = None
        self.stop_requested = self.lost = self.released = False
        self.ready = asyncio.Event()

    async def call(self, operation, *args, **values):
        name = operation.__name__
        if name == "renew_session":
            return None if self.lost else SimpleNamespace(stop_requested=self.stop_requested)
        if name == "add_moment":
            values.pop("max_age")
            return self.rows.setdefault(values["candidate_id"],
                SimpleNamespace(id=uuid.uuid4(), status="detected", **values))
        if name == "watcher_state":
            if self.lost:
                return None, []
            return SimpleNamespace(stop_requested=self.stop_requested), list(self.rows.values())
        if name == "_pending":
            return {str(row.id): watcher.stream_store.moment_buffer(row, args[-1])
                    for row in self.rows.values()}
        if name == "mark_ready":
            row = next(row for row in self.rows.values() if row.id == args[-1])
            assert values["record_head_s"] >= watcher.stream_store.moment_buffer(
                row, values["max_duration"])[1]
            row.status = "ready"
            self.ready.set()
            return True
        if name == "finish_recording":
            self.boundary, self.end_reason = values["record_head_s"], values["reason"]
            return True
        if name == "release_session":
            self.released = True
            return True
        raise AssertionError(name)


async def unused():
    await asyncio.Future()


class WatcherTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.db = Store()
        self.shutdown = asyncio.Event()
        self.now = time.time()
        self.rec = watcher.Recording(uuid.uuid4(), uuid.uuid4(), self.now, {"max_duration": 5},
                                     self.folder, self.shutdown, db=self.db.call)

    async def test_loopback_hls_irc_peak_through_ready_and_endlist(self):
        await self.exercise_loopback()

    async def exercise_loopback(self, *, when_ready=None, stop_requested=False,
                                resolution="1920x1080", archive_url=None):
        with tempfile.TemporaryDirectory() as fixtures:
            source_folder = Path(fixtures)
            await asyncio.to_thread(fragments, source_folder, "ts", "mpegts", duration=56)
            segments = {f"/{path.name}": path.read_bytes() for path in source_folder.glob("ts*.ts")}
        paths = [clip(f"/ts{i}.ts", i * 2, title="Amazon Ad" if i == 24 else "")
                 for i in range(28)]
        ready, hits = threading.Event(), []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                hits.append(self.path)
                if self.path == "/master":
                    data = master(height=resolution).encode()
                elif self.path == "/media":
                    first = hits.count("/media") == 1
                    data = playlist(0 if first else 4, paths[:8] if first else paths[4:],
                                    end=ready.is_set()).encode()
                elif self.path in segments:
                    data = segments[self.path]
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        logical = 1
        t0 = ORIGIN.timestamp()
        self.rec.t0 = t0
        self.rec.elapsed = lambda: logical
        seen = 0
        default_emit = self.rec.emit

        def emit(event):
            nonlocal logical, seen
            if isinstance(event, ChatMessage):
                logical = 22
            default_emit(event)
            if isinstance(event, ChatMessage):
                seen += 1
                if seen == 6:
                    logical = 32

        self.rec.emit = emit
        async def irc(reader, writer):
            try:
                for _ in range(3):
                    await reader.readline()
                writer.write(b":srv 366 guest #demo :joined\r\n")
                for i in range(6):
                    line = (f"@id=msg-{i};user-id={i + 1};tmi-sent-ts={int((t0 + 21) * 1000)} "
                            f":human{i}!host PRIVMSG #demo :KEKW wow\r\n")
                    writer.write(line.encode())
                await writer.drain()
                await reader.read()
            finally:
                writer.close()
                await writer.wait_closed()

        irc_server = await asyncio.start_server(irc, "127.0.0.1", 0)
        port = irc_server.sockets[0].getsockname()[1]

        async def opener():
            return await asyncio.open_connection("127.0.0.1", port)

        source = LiveSource("broadcast", f"http://127.0.0.1:{server.server_port}/master",
                            started_at=t0 - 60, archive_url=archive_url)
        lookup = AsyncMock(return_value=source)
        config = DetectorConfig(warmup=0, allowed_lateness=0, window_seconds=5, max_peak_seconds=5,
                                delay_compensation=0, hold_seconds=0, scale_model="mad",
                                percentile_basis="off")
        async with irc_server, HlsHttp("twitch", validate=lambda _: None) as http:
            self.rec._load_detector = lambda source_id: StreamDetector(source_id, config)
            task = asyncio.create_task(self.rec.run(lookup, lambda _: TwitchChat("demo", opener=opener), http))
            try:
                await asyncio.wait_for(self.db.ready.wait(), 90)
                self.assertEqual(seen, 6)
                self.assertEqual(list(self.db.rows.values())[0].status, "ready")
                if when_ready is not None:
                    await when_ready()
                if not stop_requested:
                    ready.set()
                reason = await asyncio.wait_for(task, 30)
                expected = "user_stop" if stop_requested else "endlist"
                self.assertEqual(reason, expected)
                self.assertTrue(any(row.gap == "advertisement" for row in self.rec.store.records))
                await self.rec.close(reason)
                self.assertEqual(self.db.end_reason, expected)
                self.assertTrue(self.db.released)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_sigterm_path_saves_detector_then_restore_marks_gap(self):
        rec = self.rec
        rec.t0 = self.now - 60
        rec.detector = StreamDetector("broadcast", connected=True)
        rec.detector.advance(20)
        self.shutdown.set()
        await rec.close("shutdown")
        data = json.loads(rec.snapshot_path.read_text())
        self.assertTrue(data["detector"]["connected"])
        self.assertTrue(self.db.released)
        restored = rec._load_detector("broadcast")
        self.assertFalse(restored.connected)
        self.assertGreaterEqual(restored.clock, 60)
        self.assertFalse(any(covered for number, _, covered in restored.history
                             if number * restored.config.window_seconds >= 25))

    async def test_user_stop_cleans_unpinned_and_lease_loss_does_not_write(self):
        self.rec.store = SegmentStore(self.folder / "ring", "broadcast")
        from stream.segments import SegmentKey

        with self.rec.store.stage(2048) as output:
            output.write(b"fixture")
            self.rec.store.commit(output, SegmentKey("broadcast", 0, 1), 0, 2, 0)
        self.db.stop_requested = True
        self.assertEqual(await self.rec.renew(), "user_stop")
        snapshot = self.rec.store.durable_head
        await self.rec.close("user_stop")
        self.assertEqual((self.db.end_reason, self.db.boundary), ("user_stop", snapshot))
        self.assertEqual(self.rec.store.bytes_used, 0)
        self.db.end_reason = None
        self.db.lost = True
        self.assertEqual(await self.rec.renew(), "lease_lost")
        await self.rec.close("lease_lost")
        self.assertIsNone(self.db.end_reason)

    async def test_offline_not_live_broadcast_change_and_max_hours(self):
        old = LiveSource("old", "https://test.example/master")
        new = LiveSource("new", "https://test.example/master")
        self.assertEqual(await self.rec.run(AsyncMock(return_value=None), None, None), "not_live")
        with patch.object(watcher, "CHECK_SOURCE", .001), patch.object(watcher, "OFFLINE_LIMIT", .002):
            self.assertEqual(await self.rec.watch_source(AsyncMock(return_value=None), old.broadcast_id),
                             "offline")
            self.assertEqual(await self.rec.watch_source(AsyncMock(return_value=new), old.broadcast_id),
                             "broadcast_changed")
        self.rec.started_at -= 13 * 3600
        self.assertEqual(await self.rec.run(AsyncMock(return_value=new), None, None), "max_hours")

    async def test_disk_pause_recovers_and_confirmed_playlist_404_ends(self):
        self.rec.store = SegmentStore(self.folder / "ring", "broadcast")
        await self.rec.renew()
        poll = AsyncMock(return_value=SimpleNamespace(endlist=False, error="http_404"))
        recorder = SimpleNamespace(poll_once=poll)
        denied = watcher.DiskCapacityError(self.folder, 10, 1)
        original_sleep = asyncio.sleep

        async def fast_sleep(seconds):
            await original_sleep(min(seconds, .01))

        with (patch.object(watcher, "require_free_disk", side_effect=[denied, None]),
              patch.object(watcher.asyncio, "sleep", fast_sleep)):
            self.assertEqual(await self.rec.capture(recorder), "playlist_404")
        poll.assert_awaited_once()

    async def test_bad_candidate_does_not_stop_recording(self):
        original = self.rec.db

        async def db(operation, *args, **kwargs):
            if operation.__name__ == "add_moment" and kwargs["candidate_id"] == "bad":
                raise ValueError("bad candidate")
            return await original(operation, *args, **kwargs)

        self.rec.db = db
        fixture = {"event_seconds": 5, "clip_start": 1, "clip_end": 9, "rank_score": 1}
        self.rec.candidates.extend([{**fixture, "candidate_id": "bad"},
                                    {**fixture, "candidate_id": "good"}])
        await self.rec.save_candidates()
        self.assertEqual(list(self.db.rows), ["good"])
        self.assertFalse(self.rec.candidates)

    async def test_maintain_observes_stop_without_heartbeat(self):
        self.db.stop_requested = True
        self.assertEqual(await asyncio.wait_for(self.rec.maintain(), .5), "user_stop")

    async def test_heartbeat_retries_database_failure_before_lease_expires(self):
        from sqlalchemy.exc import SQLAlchemyError

        await self.rec.renew()
        self.rec.renew = AsyncMock(side_effect=[SQLAlchemyError(), "user_stop"])
        with patch.object(watcher, "HEARTBEAT", .001):
            self.assertEqual(await asyncio.wait_for(self.rec.heartbeat(), 8), "user_stop")
        self.assertEqual(self.rec.renew.await_count, 2)

    async def test_local_lease_expiry_prevents_the_next_poll(self):
        await self.rec.renew()
        self.rec.lease_deadline = asyncio.get_running_loop().time() - 1
        recorder = SimpleNamespace(poll_once=AsyncMock())
        self.assertEqual(await self.rec.capture(recorder), "lease_lost")
        recorder.poll_once.assert_not_awaited()

    @unittest.skipUnless(sys.platform.startswith("linux"), "uses POSIX SIGTERM")
    async def test_main_sigterm_signals_shutdown(self):
        code = (
            "import asyncio,stream_watcher as w\n"
            "async def replacement(host, shutdown):\n"
            " print('ready', flush=True); await shutdown.wait()\n"
            "w.run = replacement; asyncio.run(w._main())\n"
        )
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", code,
                     stdout=asyncio.subprocess.PIPE, cwd=APP)
        try:
            self.assertEqual((await asyncio.wait_for(proc.stdout.readline(), 25)).strip(), b"ready")
            proc.terminate()
            self.assertEqual(await asyncio.wait_for(proc.wait(), 25), 0)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()

    @unittest.skipUnless(sys.platform.startswith("linux"), "uses POSIX SIGKILL")
    async def test_kill9_releases_process_ownership_lock(self):
        code = ("import sys,time; from pathlib import Path; from stream_watcher import _local_owner\n"
                "with _local_owner(Path(sys.argv[1])) as own:\n"
                " print(own, flush=True); time.sleep(90)\n")
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", code, str(self.folder),
                     stdout=asyncio.subprocess.PIPE, cwd=APP)
        try:
            self.assertEqual((await asyncio.wait_for(proc.stdout.readline(), 25)).strip(), b"True")
            with watcher._local_owner(self.folder) as acquired:
                self.assertFalse(acquired)
            proc.send_signal(signal.SIGKILL)
            await proc.wait()
            with watcher._local_owner(self.folder) as acquired:
                self.assertTrue(acquired)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


if __name__ == "__main__":
    unittest.main(verbosity=2)
