"""The live-source seam, using real TS/fMP4 and real FFmpeg in an offline fixture."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "src"))

import cutter
import progress
from config import FFMPEG, FFPROBE
from stream.hls import parse_media_playlist
from stream.segments import SegmentKey, SegmentStore

SOURCE = {"title": "Synthetic broadcast", "platform": "twitch", "broadcast_id": "test-broadcast"}


def fixed(start, end, event, **extra):
    return {"event_seconds": event, "candidate_id": f"event-{event}",
            "final_window": {"start": start, "end": end}, **extra}


def duration(path):
    info = subprocess.run([FFPROBE, "-v", "error", "-show_format", "-of", "json", str(path)],
                          check=True, capture_output=True, text=True, timeout=15)
    return float(json.loads(info.stdout)["format"]["duration"])


class StreamCutterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.fixtures = Path(tmp.name)
        cls.source = cls.fixtures / "source.mp4"
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc=size=192x108:rate=12", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=48000", "-t", "50",
                        "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p",
                        "-g", "60", "-keyint_min", "60", "-sc_threshold", "0", "-c:a", "aac",
                        str(cls.source)], capture_output=True, check=True, timeout=40)
        for format_name, ext in (("mpegts", "ts"), ("fmp4", "m4s")):
            cmd = [FFMPEG, "-nostdin", "-v", "error", "-y", "-i", str(cls.source),
                   "-c", "copy", "-f", "hls", "-hls_time", "5", "-hls_list_size", "0",
                   "-hls_flags", "independent_segments", "-hls_segment_type", format_name,
                   "-hls_segment_filename", f"{format_name}%02d.{ext}"]
            if format_name == "fmp4":
                cmd += ["-hls_fmp4_init_filename", "init.mp4"]
            subprocess.run(cmd + [f"{format_name}.m3u8"], cwd=cls.fixtures,
                           capture_output=True, check=True, timeout=30)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        progress.reset()
        progress.bind()
        self.addCleanup(progress.reset)

    def source_store(self, name, indices, format_name="mpegts"):
        path = self.fixtures / f"{format_name}.m3u8"
        # Use a POSIX-form URL; only the generated relative basenames are opened.
        playlist = parse_media_playlist(path.read_text(), path.as_uri())
        store = SegmentStore(self.root / f"ring-{name}", SOURCE["broadcast_id"])
        cursor = 0
        for i, segment in enumerate(playlist.segments):
            end = cursor + segment.duration
            if i in indices:
                data = (self.fixtures / segment.url.rsplit("/", 1)[-1]).read_bytes()
                init = ((self.fixtures / segment.init.rsplit("/", 1)[-1]).read_bytes()
                        if segment.init else None)
                with store.stage(len(data)) as staged:
                    staged.write(data)
                    store.commit(staged, SegmentKey(store.broadcast_id, 0, segment.seq),
                                 cursor, end, segment.discontinuity, init=init)
                store.advance(end)
            cursor = end
        return store

    def cut(self, name, provider, moments, **overrides):
        output = self.root / name
        output.mkdir()
        default = {"max_duration": 45, "use_asr": False, "auto_title": False,
                   "subtitles": False, "vertical_mode": "off"}
        with ExitStack() as stack:
            for attribute in ("get_vod_title", "get_output_dir", "_download_once"):
                stack.enter_context(patch.object(cutter, attribute, side_effect=AssertionError(attribute)))
            stack.enter_context(patch.object(cutter.youtube_captions, "fetch_info",
                                             side_effect=AssertionError("fetch_info")))
            stack.enter_context(patch.object(cutter, "YT_DLP", str(self.root / "missing-yt-dlp")))
            records = cutter.create_clips(None, moments, output_dir=str(output),
                                          source_provider=provider, source_metadata=SOURCE,
                                          **(default | overrides))
        self.assertFalse(list(output.glob("buffer_*")))
        return output, records

    def assert_clip(self, output, record, expected):
        start, end = expected
        self.assertEqual(record["clip_version"]["render_window"], {"start": start, "end": end})
        measured = duration(output / record["clip"])
        self.assertEqual(record["duration_s"], round(measured, 3))
        self.assertEqual(record["clip_version"]["measured_duration"], record["duration_s"])
        self.assertAlmostEqual(measured, end - start, delta=.18)

    def test_normal_ts_requests_existing_buffer_and_uses_source_metadata(self):
        store = self.source_store("normal", range(8))
        requests = []

        def provider(start, end, dest):
            actual = store.provide(start, end, dest)
            requests.append((start, end, actual))
            return actual

        with patch.object(cutter.speech, "pick_title", return_value="Synthetic highlight") as pick:
            output, records = self.cut("normal", provider, [fixed(12, 32, 20)], auto_title=True)
        self.assertEqual(requests, [(0, 80, (0, 40))])
        self.assertEqual(pick.call_args.kwargs["vod_title"], SOURCE["title"])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["clip_version"]["moment"]["source_id"], SOURCE["broadcast_id"])
        self.assertEqual(records[0]["clip_version"]["moment"]["platform"], SOURCE["platform"])
        self.assert_clip(output, records[0], (12, 32))

    def test_exact_minimum_and_shorter_angles_left_and_right(self):
        cases = [
            ("left-min", range(2, 8), (5, 25), 12, (10, 25), None),
            ("right-min", range(4), (5, 27), 18, (5, 20), None),
            ("left-short", range(2, 8), (5, 24), 12, (10, 24), "window_too_short"),
            ("right-short", range(4), (6, 27), 18, (6, 20), "window_too_short"),
        ]
        for name, indices, requested, event, actual, reason in cases:
            with self.subTest(name):
                store = self.source_store(name, indices)
                output, records = self.cut(name, store.provide, [fixed(*requested, event)])
                self.assertEqual(len(records), 1)
                record = records[0]
                if reason:
                    self.assertEqual((record["status"], record["reason"]), ("skipped", reason))
                    self.assertEqual(record["candidate_window"], dict(zip(("start", "end"), actual)))
                    self.assertEqual(list(output.iterdir()), [])
                else:
                    self.assert_clip(output, record, actual)

    def test_events_outside_buffer_or_final_window_return_ordered_skips(self):
        store = self.source_store("mixed", range(2, 4))
        published = []
        output, records = self.cut("mixed", store.provide, [
            fixed(5, 15, 9),
            fixed(12, 18, 13, mode="sequential", part_number=3),
            fixed(15, 25, 20),
            fixed(10, 16, 17),
        ], on_clip=published.append, min_stream_clip_seconds=5)
        expected = "event_outside_window"
        self.assertEqual([item.get("reason") for item in records], [expected, None, expected, expected])
        self.assertEqual(records[0]["buffer_window"], {"start": 10, "end": 20})
        self.assertEqual(records[-1]["candidate_window"], {"start": 10, "end": 16})
        self.assertEqual(records[1]["title"], "Часть 3. Synthetic broadcast")
        self.assertEqual(published, [records[1]])
        with (output / "clips.csv").open(encoding="utf-8-sig", newline="") as handle:
            self.assertEqual([row["candidate_id"] for row in csv.DictReader(handle)], ["event-13"])
        self.assert_clip(output, records[1], (12, 18))

    def test_short_live_highlight_is_not_extended_into_surrounding_buffer(self):
        store = self.source_store("short-unlocked", range(2, 8))
        candidate = {"event_seconds": 12, "clip_start": 5, "clip_end": 13}
        with patch.object(cutter, "measure_silences", return_value=[]):
            output, records = self.cut("short-unlocked", store.provide, [candidate])
        self.assertEqual(records[0]["reason"], "window_too_short")
        self.assertEqual(records[0]["candidate_window"]["start"], 10)
        self.assertAlmostEqual(records[0]["candidate_window"]["end"], 13.3)
        self.assertEqual(list(output.iterdir()), [])

    def test_after_asr_snapping_clamp_both_borders_and_use_actual_offset(self):
        store = self.source_store("snapped", range(4, 6))
        candidate = {"event_seconds": 24, "clip_start": 21, "clip_end": 37}
        phrases = [{"start": 0, "end": 10, "text": "test phrase"}]
        with (patch.object(cutter.speech, "is_available", return_value=True),
              patch.object(cutter.speech, "preload"),
              patch.object(cutter.speech, "get_speech_segments",
                           return_value=(phrases, "en", 1.0)) as asr,
              patch.object(cutter.speech, "snap_to_phrases", return_value=(-3, 99)) as snap):
            output, records = self.cut("snapped", store.provide, [candidate], use_asr=True,
                                       min_stream_clip_seconds=10)
        self.assertEqual(asr.call_args.kwargs["window"], (0, 10))
        self.assertEqual(snap.call_args.args[1:], (0, 10))
        self.assert_clip(output, records[0], (20, 30))

    def test_fragmented_mp4_keeps_initialization_and_nonzero_input_origin(self):
        store = self.source_store("fmp4", range(1, 8), "fmp4")
        output, records = self.cut("fmp4", store.provide, [fixed(12, 27, 18)])
        self.assertEqual(len(records), 1)
        self.assert_clip(output, records[0], (12, 27))

    def test_local_vod_and_provider_have_equivalent_absolute_bounds_and_duration(self):
        vod_dir = self.root / "vod"
        vod_dir.mkdir()
        marker = fixed(30, 40, 35)
        options = {"max_duration": 10, "use_asr": False, "auto_title": False,
                   "subtitles": False, "vertical_mode": "off"}
        with patch.object(cutter, "PREFETCH_NEXT_BUFFER", False), \
                patch.object(cutter, "_render_wide", wraps=cutter._render_wide) as render:
            vod = cutter.create_clips("offline-source", [marker], output_dir=str(vod_dir),
                                      local_source=str(self.source), **options)
            self.assertEqual(render.call_args.args[3:5], (20, 30))

        def provider(start, end, dest):
            self.assertEqual((start, end), (10, 60))
            cutter._cut_local(str(self.source), dest, 20, 48)
            return 20, 48

        with patch.object(cutter, "_render_wide", wraps=cutter._render_wide) as render:
            live_dir, live = self.cut("parity", provider, [marker], **options)
            self.assertEqual(render.call_args.args[3:5], (10, 20))
        self.assert_clip(vod_dir, vod[0], (30, 40))
        self.assert_clip(live_dir, live[0], (30, 40))
        self.assertAlmostEqual(duration(vod_dir / vod[0]["clip"]),
                               duration(live_dir / live[0]["clip"]), delta=.084)

    def test_vod_ending_early_reports_the_file_duration(self):
        output = self.root / "early-eof"
        output.mkdir()
        records = cutter.create_clips(
            "offline-source", [fixed(46, 58, 48)], max_duration=15, output_dir=str(output),
            local_source=str(self.source), use_asr=False, auto_title=False, subtitles=False)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["clip_version"]["render_window"], {"start": 46, "end": 58})
        self.assertEqual(record["duration_s"], round(duration(output / record["clip"]), 3))
        self.assertAlmostEqual(record["duration_s"], 4.0, delta=.12)

    def test_missing_empty_or_broken_encode_is_never_announced(self):
        store = self.source_store("invalid-encode", range(8))
        published = []
        for payload in (None, b"", b"not a media container"):
            with self.subTest(payload=payload):
                name = f"invalid-{len(payload)}" if payload is not None else "missing"

                def invalid_render(_buffer, clean_path, *_args, **_kwargs):
                    if payload is not None:
                        Path(clean_path).write_bytes(payload)

                with (patch.object(cutter, "_render_wide", side_effect=invalid_render),
                      self.assertRaisesRegex(RuntimeError, "повреждён или не содержит видео")):
                    self.cut(name, store.provide, [fixed(12, 32, 20)], on_clip=published.append)
                self.assertEqual(list((self.root / name).iterdir()), [])
        self.assertEqual(published, [])

    def test_cancel_during_actual_render_removes_partial_clip_and_buffer(self):
        store = self.source_store("cancel", range(8))
        started = threading.Event()
        processes, published = [], []
        spawn = progress.start_cancellable
        run_quiet = cutter._run_quiet

        def start(*args, **kwargs):
            process = spawn(*args, **kwargs)
            processes.append(process)
            started.set()
            return process

        def slow_render(cmd, *, cwd):
            cmd = cmd[:]
            cmd.insert(cmd.index("-i"), "-re")
            return run_quiet(cmd, cwd=cwd)

        def cancel():
            if started.wait(7):
                progress.request_cancel()

        thread = threading.Thread(target=cancel)
        thread.start()
        try:
            with (patch.object(progress, "start_cancellable", side_effect=start),
                  patch.object(cutter, "_run_quiet", side_effect=slow_render),
                  self.assertRaises(InterruptedError)):
                self.cut("cancel", store.provide, [fixed(10, 30, 24)], on_clip=published.append)
        finally:
            thread.join(8)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].poll())
        self.assertEqual(published, [])
        self.assertEqual(list((self.root / "cancel").iterdir()), [])
        self.assertTrue(store.records)


if __name__ == "__main__":
    unittest.main()
