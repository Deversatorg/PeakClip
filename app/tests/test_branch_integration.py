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
import app as webapp
import config
import pipeline
from candidate_media import CandidateMediaCache
from cutter import _normalize_moment
from storage import PeakclipStore
from fastapi.testclient import TestClient


class IntegrationTests(unittest.TestCase):
    def test_default_transcriber_unpacks_main_asr_response(self):
        segments = [{"start": 1.0, "end": 3.0, "text": "hello"}]
        with mock.patch("candidate_media.speech.get_speech_segments", return_value=(segments, "en")):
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
            stack.enter_context(mock.patch("utils.get_vod_duration", return_value=2000))
            release = stack.enter_context(mock.patch.object(pipeline, "release_run_lock"))
            twitch = stack.enter_context(mock.patch.object(pipeline, "analyze_twitch_vod"))
            cut = stack.enter_context(mock.patch.object(pipeline, "create_clips", return_value=[]))
            result = pipeline.run_pipeline("https://youtube.com/watch?v=abcdefghijk",
                platform="youtube", mode="sequential", top=21, candidate_count=20,
                seq_start=60, max_duration=40, dynamic_duration=True,
                audio_filter="raw", resolution="720p", use_asr=False)
            self.assertEqual(len(result["moments"]), 21)
            self.assertEqual(result["moments"][0]["clip_start"], 60)
            self.assertEqual(result["moments"][1]["clip_start"], 100)
            self.assertEqual(len({m["candidate_id"] for m in result["moments"]}), 21)
            self.assertTrue(cut.call_args.kwargs["dynamic_duration"])
            self.assertEqual(cut.call_args.kwargs["resolution"], "720p")
            self.assertEqual(cut.call_args.kwargs["audio_filter"], "raw")
            twitch.assert_not_called()
            release.assert_called_once_with("lock")

    def test_api_serves_main_and_ml_pages(self):
        with TestClient(webapp.app) as client:
            for path in ["/", "/training", "/compare", "/assets/i18n.js",
                         "/assets/training-preview.js", "/assets/training-rating.js"]:
                self.assertEqual(client.get(path).status_code, 200, path)
        req = webapp.JobRequest(url="https://youtu.be/abcdefghijk", platform="youtube",
                                signal_mode="early", dynamic_duration=True)
        self.assertTrue(req.dynamic_duration)
        self.assertEqual(req.signal_mode, "early")


if __name__ == "__main__":
    unittest.main()
