"""Offline HLS integration with real ffmpeg fragments and a loopback server."""

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "src"))

from stream.hls import HlsError, HlsHttp, HlsRecorder, checked_url, parse_media_playlist, select_variant
from stream.segments import SegmentError, SegmentKey, SegmentStore

ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc)
STREAM = '#EXT-X-STREAM-INF:BANDWIDTH={rate},RESOLUTION={resolution},CODECS="{codec}",FRAME-RATE=60\n'


def date(second):
    return (ORIGIN + timedelta(seconds=second)).isoformat()


def master(uri="/media", *, height="1920x1080", bitrate=9_500_000, codec="avc1.64002a,mp4a.40.2"):
    return "#EXTM3U\n" + STREAM.format(rate=bitrate, resolution=height, codec=codec) + uri + "\n"


def playlist(sequence, entries, *, end=False, ranges=(), disc=None):
    lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{sequence}"]
    if disc is not None:
        lines.append(f"#EXT-X-DISCONTINUITY-SEQUENCE:{disc}")
    lines.extend(ranges)
    for url, second, flags, title in entries:
        lines.extend(flags)
        if second is not None:
            lines.append(f"#EXT-X-PROGRAM-DATE-TIME:{date(second)}")
        lines.extend((f"#EXTINF:2,{title}", url))
    if end:
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def clip(url, second=None, *, flags=(), title=""):
    return url, second, flags, title


def tool(name):
    path = shutil.which(name)
    if path is None and sys.platform == "win32":
        executable = APP / "bin" / f"{name}.exe"
        if executable.is_file():
            path = str(executable)
    if path is None:
        raise RuntimeError(f"{name} must be installed for the HLS integration tests")
    return path


def fragments(directory, stem, mode, size="128x72", *, duration=8):
    ext = "ts" if mode == "mpegts" else "m4s"
    args = [tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc=size={size}:rate=12",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", str(duration), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "1",
            "-g", "24", "-keyint_min", "24", "-sc_threshold", "0",
            "-c:a", "aac", "-b:a", "64k", "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
            "-hls_flags", "independent_segments+program_date_time", "-hls_segment_type", mode,
            "-hls_segment_filename", f"{stem}%d.{ext}"]
    if mode == "fmp4":
        args += ["-hls_fmp4_init_filename", f"{stem}-init.mp4"]
    subprocess.run(args + [f"{stem}.m3u8"], cwd=directory, check=True, capture_output=True, timeout=45)


def times(path):
    response = subprocess.run([tool("ffprobe"), "-v", "error", "-select_streams", "v:0",
                               "-show_packets", "-show_entries", "packet=pts_time,duration_time",
                               "-of", "json", str(path)], check=True, capture_output=True, timeout=15)
    packets = json.loads(response.stdout)["packets"]
    start = min(float(row["pts_time"]) for row in packets)
    end = max(float(row["pts_time"]) + float(row["duration_time"]) for row in packets)
    return start, end - start


class ParserTests(unittest.TestCase):
    def test_full_hd_priority_and_h264_fallback_under_cap(self):
        fallback = master("hd", height="1280x720", bitrate=5_000_000)
        hevc = master("hevc", codec="hvc1.2.4.L153.B0,mp4a.40.2")
        over = master("over", bitrate=10_000_001)
        bigger = master("larger", height="2560x1440", bitrate=9_000_000)
        def choose(*entries):
            return select_variant("#EXTM3U\n" + "".join(item[8:] for item in entries),
                                  "https://usher.ttvnw.net/path/master.m3u8")
        full, reason = choose(fallback, hevc, over, bigger, master("full"))
        self.assertEqual((full.height, full.bitrate, reason), (1080, 9_500_000, "full_hd"))
        best, reason = choose(fallback, hevc, over)
        self.assertEqual((best.height, reason), (720, "no_eligible_1080p"))
        with self.assertRaisesRegex(HlsError, "unsupported_codec"):
            choose(hevc)
        with self.assertRaisesRegex(HlsError, "bitrate_limit"):
            choose(over)

    def test_dates_backfill_only_in_the_discontinuity_domain(self):
        items = [clip("a"), clip("b", 2), clip("c"),
                 clip("d", flags=("#EXT-X-DISCONTINUITY",)), clip("e"),
                 clip("f", 10, flags=("#EXT-X-DISCONTINUITY",))]
        parsed = parse_media_playlist(playlist(50, items, end=True, disc=4), "https://foo.ttvnw.net/media")
        self.assertTrue(parsed.endlist)
        self.assertEqual([item.discontinuity for item in parsed.segments], [4, 4, 4, 5, 5, 6])
        self.assertEqual([item.seq for item in parsed.segments], list(range(50, 56)))
        self.assertEqual([None if item.pdt is None else item.pdt - ORIGIN.timestamp()
                          for item in parsed.segments], [0, 2, 4, None, None, 10])

    def test_unsupported_tags_and_resource_policy(self):
        for flag, code in [
            ("#EXT-X-BYTERANGE:300@0", "byterange_not_supported"),
            ('#EXT-X-MAP:URI="init",BYTERANGE="40@0"', "byterange_not_supported"),
            ('#EXT-X-KEY:METHOD=AES-128,URI="key"', "encrypted_hls"),
        ]:
            with self.subTest(flag=flag), self.assertRaisesRegex(HlsError, code):
                parse_media_playlist(playlist(0, [clip("a", flags=(flag,))]), "https://a.ttvnw.net")
        self.assertEqual(checked_url("https://usher.ttvnw.net/a", "twitch"), "https://usher.ttvnw.net/a")
        self.assertEqual(checked_url("https://eu.live-video.net/a", "kick"), "https://eu.live-video.net/a")
        for url in ("https://ttvnw.net.evil.test/a", "https://a.ttvnw.net:444/a",
                    "https://user@ttvnw.net/a", "https://a.ttvnw.net/a#fragment", "http://ttvnw.net/a"):
            with self.subTest(url=url), self.assertRaisesRegex(HlsError, "unexpected_hls_host"):
                checked_url(url, "twitch")


class CaptureTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.fixtures = Path(temp.name)
        fragments(cls.fixtures, "ts", "mpegts")
        fragments(cls.fixtures, "mp", "fmp4")
        fragments(cls.fixtures, "other", "fmp4", size="160x90")

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = SegmentStore(self.root / "ring", "broadcast")
        self.routes, self.hits = {"/master": master()}, Counter()
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                endpoint.hits[self.path] += 1
                route = endpoint.routes.get(self.path, (404, b"", {}))
                if callable(route):
                    route(self)
                    return
                if isinstance(route, list):
                    route = route.pop(0) if len(route) > 1 else route[0]
                status, data, headers = route if isinstance(route, tuple) else (200, route, {})
                if isinstance(data, str):
                    data = data.encode()
                self.send_response(status)
                if "Content-Length" not in headers:
                    self.send_header("Content-Length", str(len(data)))
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.port = server.server_port
        self.http = await self.enterAsyncContext(HlsHttp("twitch", validate=self.validate))

        for file in self.fixtures.iterdir():
            if file.suffix != ".m3u8":
                self.routes["/" + file.name] = file.read_bytes()

    def validate(self, url):
        parsed = urlsplit(url)
        if (parsed.scheme, parsed.hostname, parsed.port) != ("http", "127.0.0.1", self.port):
            raise HlsError("unexpected_hls_host")
        return url

    def recorder(self, **kwargs):
        return HlsRecorder(self.store, self.http, self.base + "/master", **kwargs)

    def check_media(self, assembled, file, source, *, source_t):
        measured_start, duration = times(file)
        base_start, _ = times(source)
        self.assertAlmostEqual(measured_start - base_start, assembled.start - source_t, delta=.20)
        self.assertAlmostEqual(duration, assembled.end - assembled.start, delta=.20)

    async def test_slow_commit_does_not_block_loop_and_cancellation_cleans_staging(self):
        self.routes["/media"] = playlist(0, [clip("/ts0.ts", 0)])
        started = asyncio.Event()
        resume = threading.Event()
        original = self.store.commit
        loop = asyncio.get_running_loop()
        threads = []

        def commit(*args, **kwargs):
            threads.append(threading.get_ident())
            loop.call_soon_threadsafe(started.set)
            if not resume.wait(5):
                raise RuntimeError("staging test timed out")
            return original(*args, **kwargs)

        with patch.object(self.store, "commit", side_effect=commit):
            task = asyncio.create_task(self.recorder().poll_once())
            try:
                async with asyncio.timeout(5):
                    await started.wait()
                self.assertNotEqual(threads, [threading.get_ident()])
                task.cancel()
                await asyncio.sleep(.02)
                self.assertFalse(task.done())
            finally:
                resume.set()
                outcome = await asyncio.gather(task, return_exceptions=True)
        self.assertIsInstance(outcome[0], asyncio.CancelledError)
        self.assertEqual(len(self.store.records), 1)
        self.assertFalse(list(self.store.data.glob("*.part")))
        self.assertTrue(self.store.index_writes_ms)

    async def test_twitch_ads_are_not_downloaded_and_clip_edges_trim(self):
        tag = f'#EXT-X-DATERANGE:ID="stitched-ad-1",CLASS="twitch-stitched-ad",START-DATE="{date(2)}",DURATION=2'
        self.routes["/media"] = playlist(41, [clip("/ts0.ts", 0), clip("/ts1.ts"),
                                             clip("/ts2.ts", title="Amazon Advertisement"),
                                             clip("/ts3.ts")], ranges=(tag,), end=True)
        recorder = self.recorder()
        result = await recorder.poll_once()
        self.assertEqual((result.written, result.ad_seconds, result.gaps, result.next_delay), (2, 4, 2, 0))
        self.assertTrue(result.endlist)
        self.assertEqual((self.hits["/ts1.ts"], self.hits["/ts2.ts"]), (0, 0))
        self.assertEqual([item.gap for item in self.store.records], [None, "advertisement", "advertisement", None])
        with self.assertRaisesRegex(SegmentError, "window_gap: advertisement"):
            self.store.assemble(0, 8, self.root / "broken.ts")
        output = self.root / "trimmed.ts"
        assembled = self.store.assemble(1, 5, output)
        self.assertEqual((assembled.start, assembled.end), (0, 2))
        self.check_media(assembled, output, self.fixtures / "ts0.ts", source_t=0)
        self.assertEqual((await recorder.poll_once()).written, 0)

    async def test_sliding_ts_retains_t0_and_genuine_sequence_reset_creates_generation(self):
        self.routes["/media"] = playlist(100, [clip("/ts0.ts", 0), clip("/ts1.ts")])
        recorder = self.recorder()
        first = await recorder.poll_once()
        self.assertEqual((first.next_delay, first.written), (1, 2))
        self.assertEqual(recorder.t0, ORIGIN.timestamp())
        self.routes["/media"] = playlist(101, [clip("/ts1.ts"), clip("/ts2.ts")])
        self.assertEqual((await recorder.poll_once()).written, 1)
        output = self.root / "joined.ts"
        assembled = self.store.assemble(2, 6, output)
        self.assertEqual((assembled.start, assembled.end, assembled.container), (2, 6, "ts"))
        self.check_media(assembled, output, self.fixtures / "ts0.ts", source_t=0)
        self.routes["/media"] = playlist(100, [clip("/ts0.ts", 0), clip("/ts1.ts")])
        self.assertEqual((await recorder.poll_once()).written, 0)
        self.store = SegmentStore(self.store.root, "broadcast")
        recorder = self.recorder()
        self.routes["/media"] = playlist(0, [clip("/ts0.ts", 6), clip("/ts1.ts")], end=True)
        self.assertEqual((await recorder.poll_once()).written, 2)
        self.assertEqual(recorder.t0, ORIGIN.timestamp())
        self.assertEqual(self.store.get(SegmentKey("broadcast", 1, 0)).start, 6)
        with self.assertRaisesRegex(SegmentError, "window_gap: discontinuity"):
            self.store.assemble(4, 10, self.root / "reset.ts")
        self.store = SegmentStore(self.store.root, "broadcast")
        self.assertTrue((await self.recorder().poll_once()).endlist)

    async def test_undated_discontinuity_is_skipped_and_empty_endlist_terminates(self):
        self.routes["/media"] = playlist(100, [clip("/ts0.ts", 0),
                                             clip("/ts1.ts", flags=("#EXT-X-DISCONTINUITY",))])
        recorder = self.recorder()
        first = await recorder.poll_once()
        self.assertEqual((first.written, first.undated, self.hits["/ts1.ts"]), (1, 1, 0))
        self.routes["/media"] = playlist(0, [], end=True)
        self.assertTrue((await recorder.poll_once()).endlist)

    async def test_an_unchanged_playlist_does_not_download_expired_segments_again(self):
        self.store = SegmentStore(self.store.root, "broadcast", ring_seconds=2)
        self.routes["/media"] = playlist(100, [clip("/ts0.ts", 0), clip("/ts1.ts"), clip("/ts2.ts")])
        recorder = self.recorder()
        self.assertEqual((await recorder.poll_once()).written, 3)
        self.assertEqual([item.key.seq for item in self.store.records], [102])
        self.assertEqual((await recorder.poll_once()).written, 0)
        self.assertEqual([self.hits[f"/ts{i}.ts"] for i in range(3)], [1, 1, 1])

    async def test_fmp4_map_changes_and_each_assembly_prepends_one_init(self):
        items = [
            clip("/mp0.m4s", 0, flags=('#EXT-X-MAP:URI="/mp-init.mp4"',)),
            clip("/mp1.m4s"),
            clip("/other0.m4s", 4, flags=("#EXT-X-DISCONTINUITY", '#EXT-X-MAP:URI="/other-init.mp4"')),
            clip("/other1.m4s"),
        ]
        self.routes["/media"] = playlist(0, items, end=True)
        self.assertEqual((await self.recorder().poll_once()).written, 4)
        with self.assertRaisesRegex(SegmentError, "window_gap: discontinuity"):
            self.store.assemble(2, 6, self.root / "broken.mp4")
        output = self.root / "joined.mp4"
        base = self.root / "base.mp4"
        init = self.routes["/other-init.mp4"]
        base.write_bytes(init + self.routes["/other0.m4s"])
        assembled = self.store.assemble(4, 8, output)
        self.assertEqual((assembled.start, assembled.end, assembled.container), (4, 8, "fmp4"))
        self.assertEqual(output.read_bytes(), init + self.routes["/other0.m4s"] + self.routes["/other1.m4s"])
        self.check_media(assembled, output, base, source_t=4)
        self.assertEqual((self.hits["/mp-init.mp4"], self.hits["/other-init.mp4"]), (1, 1))
        self.assertEqual(self.store.bytes_used, sum(len(self.routes[name]) for name in (
            "/mp0.m4s", "/mp1.m4s", "/other0.m4s", "/other1.m4s", "/mp-init.mp4", "/other-init.mp4")))

    async def test_single_404_retries_and_403_refreshes_credentials_once(self):
        self.routes["/media"] = playlist(0, [clip("/old-segment?signature=stale", 0)])
        self.routes["/old-segment?signature=stale"] = (403, b"", {})
        self.routes["/refresh?signature=fresh"] = master("/fresh")
        self.routes["/fresh"] = playlist(0, [clip("/transient", 0), clip("/missing"), clip("/ts2.ts")])
        self.routes["/transient"] = [(404, b"", {}), (200, self.routes["/ts0.ts"], {})]
        called = []

        async def refresh():
            called.append(True)
            return self.base + "/refresh?signature=fresh"

        result = await self.recorder(refresh=refresh).poll_once()
        self.assertEqual((len(called), self.hits["/transient"], self.hits["/missing"]), (1, 2, 2))
        self.assertEqual((result.written, result.gaps), (2, 1))
        self.assertNotIn("signature", self.store.index.read_text())
        with self.assertRaisesRegex(SegmentError, "window_gap: segment_missing"):
            self.store.assemble(0, 6, self.root / "missing.ts")

    async def test_backoff_resets_and_foreign_hosts_and_redirects_are_rejected(self):
        self.routes["/media"] = (503, b"", {})
        recorder = self.recorder()
        first = await recorder.poll_once()
        second = await recorder.poll_once()
        self.assertEqual(first.error, "http_503")
        self.assertGreater(second.next_delay, first.next_delay)
        self.routes["/media"] = playlist(1, [clip("/ts0.ts", 0)])
        self.assertEqual((await recorder.poll_once()).next_delay, 1)
        for entry in (clip(f"http://localhost:{self.port}/unapproved", 2),
                      clip("/ts1.ts", 2, flags=(f'#EXT-X-MAP:URI="http://localhost:{self.port}/unapproved"',))):
            self.routes["/media"] = playlist(2, [entry])
            with self.assertRaisesRegex(HlsError, "unexpected_hls_host"):
                await recorder.poll_once()
        self.assertEqual(self.hits["/unapproved"], 0)
        self.routes["/media"] = (302, b"", {"Location": "/unapproved"})
        with self.assertRaisesRegex(HlsError, "redirect_not_allowed"):
            await recorder.poll_once()
        self.assertEqual(self.hits["/unapproved"], 0)

    async def test_oversize_body_and_total_timeout_leave_no_partial_bytes(self):
        self.routes["/media"] = playlist(0, [clip("/ts0.ts", 0)])
        with self.assertRaisesRegex(HlsError, "response_too_large"):
            await self.recorder(segment_limit=100).poll_once()
        self.assertEqual(self.store.bytes_used, 0)
        self.assertEqual(list(self.store.data.iterdir()), [])

        def oversize(handler):
            handler.send_response(200)
            handler.end_headers()
            handler.wfile.write(b"x" * 500)

        self.routes["/oversize"] = oversize
        self.routes["/media"] = playlist(0, [clip("/oversize", 0)])
        with self.assertRaisesRegex(HlsError, "response_too_large"):
            await self.recorder(segment_limit=100).poll_once()
        self.assertEqual(self.store.bytes_used, 0)
        self.assertEqual(list(self.store.data.iterdir()), [])

        def drip(handler):
            handler.send_response(200)
            handler.end_headers()
            for _ in range(50):
                try:
                    handler.wfile.write(b"x")
                    handler.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    break
                time.sleep(.03)

        self.routes["/drip"] = drip
        async with HlsHttp("twitch", timeout=.20, validate=self.validate) as http:
            with self.assertRaisesRegex(HlsError, "http_timeout"):
                await http.read(self.base + "/drip", 5000)

    async def test_late_daterange_invalidates_existing_ad_without_deleting_pin(self):
        self.routes["/media"] = playlist(0, [clip("/ts0.ts", 0), clip("/ts1.ts")])
        recorder = self.recorder()
        self.assertEqual((await recorder.poll_once()).written, 2)
        self.store.pin("moment", 0, 4)
        tag = f'#EXT-X-DATERANGE:ID="stitched-ad-late",START-DATE="{date(2)}",DURATION=2'
        self.routes["/media"] = playlist(0, [clip("/ts0.ts", 0), clip("/ts1.ts"), clip("/ts2.ts")],
                                        ranges=(tag,))
        result = await recorder.poll_once()
        self.assertEqual((result.written, result.ad_seconds), (1, 2))
        item = self.store.get(SegmentKey("broadcast", 0, 1))
        self.assertEqual(item.gap, "advertisement")
        self.assertTrue((self.store.data / item.file).is_file())
        self.assertEqual(self.hits["/ts1.ts"], 1)
        with self.assertRaisesRegex(SegmentError, "window_gap: advertisement"):
            self.store.assemble(0, 6, self.root / "late.ts")


if __name__ == "__main__":
    unittest.main()
