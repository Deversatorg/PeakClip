"""Integration contracts shared by main's cutter and the ML/timing workflow."""
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import analyzer
import local_mode; local_mode.enable()
import app as webapp
import config
import pipeline
import progress
from candidate_media import CandidateMediaCache
from cutter import _normalize_moment
from storage import PeakclipStore
from fastapi.testclient import TestClient


class IntegrationTests(unittest.TestCase):
    def test_default_transcriber_unpacks_main_asr_response(self):
        segments = [{"start": 1.0, "end": 3.0, "text": "hello"}]
        with mock.patch("candidate_media.speech.get_speech_segments", return_value=(segments, "en", 1.0)):
            self.assertEqual(CandidateMediaCache("url", "123")._transcribe("audio.wav"), segments)

    def test_cache_preserves_legacy_data_in_nested_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            legacy = root / "phase0" / "cache"
            legacy.mkdir(parents=True)
            (root / "app" / "cache").mkdir(parents=True)
            with mock.patch.object(config, "BASE_DIR", str(root / ".worktrees" / "ml" / "app")):
                self.assertEqual(Path(config._default_cache_dir()), legacy)
            legacy.rmdir()
            with mock.patch.object(config, "BASE_DIR", str(root / ".worktrees" / "ml" / "app")):
                self.assertEqual(Path(config._default_cache_dir()), root / "app" / "cache")

    def test_chat_and_models_use_the_same_cache(self):
        self.assertEqual(analyzer.CACHE_DIR, config.CACHE_DIR)

    def test_cutter_preserves_ml_identity_and_youtube_fields(self):
        item = _normalize_moment({"candidate_id": "candidate-1", "time": "0:01:00",
                                  "event_seconds": 60, "clip_start": 45, "clip_end": 75,
                                  "mode": "sequential", "part_number": 2})
        self.assertEqual(item["candidate_id"], "candidate-1")
        self.assertEqual(item["mode"], "sequential")
        self.assertEqual(item["part_number"], 2)

    def test_youtube_sequential_reaches_cutter_with_new_options(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
            for name, value in [("missing_tools", []), ("get_output_dir", tmp),
                                ("PeakclipStore", store), ("acquire_run_lock", "lock")]:
                stack.enter_context(mock.patch.object(pipeline, name, return_value=value))
            stack.enter_context(mock.patch("utils.get_vod_info", return_value=("Video", 2000)))
            release = stack.enter_context(mock.patch.object(pipeline, "release_run_lock"))
            twitch = stack.enter_context(mock.patch.object(pipeline, "analyze_twitch_vod"))
            cut = stack.enter_context(mock.patch.object(pipeline, "create_clips", return_value=[]))
            # Нарезка ничего не вернула — прогон обязан упасть, а не
            # рапортовать «готово» с пустой папкой.
            with self.assertRaises(RuntimeError):
                pipeline.run_pipeline("https://youtube.com/watch?v=abcdefghijk",
                    platform="youtube", mode="sequential", top=21, candidate_count=20,
                    seq_start=60, max_duration=40, dynamic_duration=True,
                    audio_filter="raw", resolution="720p", use_asr=False)
            moments = cut.call_args.args[1]
            self.assertEqual(len(moments), 21)
            self.assertEqual(moments[0]["clip_start"], 60)
            self.assertEqual(moments[1]["clip_start"], 100)
            self.assertEqual(len({m["candidate_id"] for m in moments}), 21)
            self.assertTrue(cut.call_args.kwargs["dynamic_duration"])
            self.assertEqual(cut.call_args.kwargs["resolution"], "720p")
            self.assertEqual(cut.call_args.kwargs["audio_filter"], "raw")
            twitch.assert_not_called()
            release.assert_called_once_with("lock")

    def test_youtube_sequential_requires_known_duration_and_quota_gate(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
            for name, value in [("missing_tools", []), ("get_output_dir", tmp),
                                ("PeakclipStore", store), ("acquire_run_lock", "lock")]:
                stack.enter_context(mock.patch.object(pipeline, name, return_value=value))
            metadata = stack.enter_context(mock.patch("utils.get_vod_info",
                                                     return_value=("Video", 2000)))
            cut = stack.enter_context(mock.patch.object(pipeline, "create_clips", return_value=[]))
            stack.enter_context(mock.patch.object(pipeline, "release_run_lock"))
            seen = []

            def deny(_title, duration):
                seen.append(duration)
                progress.request_cancel()

            progress.reset()
            progress.bind(vod_gate=deny)
            try:
                with self.assertRaises(InterruptedError):
                    pipeline.run_pipeline("https://youtube.com/watch?v=abcdefghijk",
                                          platform="youtube", mode="sequential", top=1,
                                          candidate_count=5, seq_start=60, max_duration=40)
                self.assertEqual(seen, [2000])
                cut.assert_not_called()
            finally:
                progress.bind(None, None)
                progress.reset()

            metadata.return_value = ("Video", None)
            cut.reset_mock()
            with self.assertRaisesRegex(RuntimeError, "длительность"):
                pipeline.run_pipeline("https://youtube.com/watch?v=abcdefghijk",
                                      platform="youtube", mode="sequential", top=1,
                                      candidate_count=5, seq_start=60, max_duration=40)
            cut.assert_not_called()

    def test_api_serves_main_and_ml_pages(self):
        # A stand-in for `npm run build`: the test must not depend on node.
        with tempfile.TemporaryDirectory() as dist:
            os.makedirs(os.path.join(dist, "assets"))
            for name, body in [("index.html", "<div id=root></div>"), ("i18n.js", "//"),
                               ("assets/index-abc.js", "//")]:
                Path(dist, name).write_text(body, encoding="utf-8")
            with mock.patch("api.routers.spa._DIST_DIR", dist), TestClient(webapp.app) as client:
                # React routes all get the SPA shell; the router picks the page.
                for path in ["/", "/training", "/compare", "/training.html", "/comparison.html"]:
                    response = client.get(path)
                    self.assertEqual(response.status_code, 200, path)
                    self.assertIn("id=root", response.text, path)
                    self.assertEqual(response.headers["cache-control"], "no-cache", path)
                self.assertEqual(client.get("/i18n.js").text, "//")
                self.assertIn("immutable", client.get("/assets/index-abc.js").headers["cache-control"])
                # An unknown API path is an error, not the page shell.
                self.assertEqual(client.get("/api/no-such-endpoint").status_code, 404)
                # Real API routes still win over the catch-all (400 = the handler ran).
                self.assertEqual(client.get("/api/youtube/info?url=nope").status_code, 400)
                # A path escaping dist/ never reaches the file: it gets the shell.
                self.assertIn("id=root", client.get("/..%2F..%2Fapp.py").text)
            with mock.patch("api.routers.spa._DIST_DIR", None), TestClient(webapp.app) as client:
                response = client.get("/")
                self.assertEqual(response.status_code, 503)
                self.assertIn("npm run build", response.text)
        req = webapp.JobRequest(url="https://youtu.be/abcdefghijk", platform="youtube",
                                signal_mode="early", dynamic_duration=True)
        self.assertTrue(req.dynamic_duration)
        self.assertEqual(req.signal_mode, "early")


if __name__ == "__main__":
    unittest.main()
