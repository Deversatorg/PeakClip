"""Remote media must release the worker and discard incomplete cache files."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import media_timing
import progress
import kick_vod
from candidate_media import CandidateMediaCache


class ExactMediaDeadlineTests(unittest.TestCase):
    def tearDown(self):
        progress.bind()
        progress.reset()

    def test_real_process_timeout_reaps_and_unregisters(self):
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            progress.run_cancellable(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                capture_output=True, timeout=.15)
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(progress._active_procs)

    def test_external_cancel_is_polled_while_waiting(self):
        started = time.monotonic()
        progress.bind(cancel_checker=lambda: time.monotonic() - started > .1)
        with self.assertRaises(InterruptedError):
            progress.run_cancellable(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                capture_output=True)
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(progress._active_procs)

    def test_decode_timeout_discards_partial_output_and_keeps_url_private(self):
        secret = "https://media.test/stream?token=private"
        def runner(cmd, **kwargs):
            if cmd[0] != media_timing.FFMPEG:
                return subprocess.CompletedProcess(cmd, 0, secret + "\n", "")
            script = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).write_bytes(b'partial'); time.sleep(30)"
            return progress.run_cancellable([sys.executable, "-c", script, cmd[-1]], **kwargs)
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "audio.wav"
            with self.assertRaises(TimeoutError) as caught:
                media_timing.download_exact_media(
                    "https://example.test/vod", 0, 1, destination,
                    runner=runner, timeout=.2)
            self.assertNotIn("private", str(caught.exception))
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertFalse(progress._active_procs)

    def test_resolution_and_decode_share_one_budget(self):
        clock = [0.0]
        timeouts = []
        def runner(cmd, **kwargs):
            timeouts.append(kwargs["timeout"])
            if len(timeouts) == 1:
                clock[0] += .6
                return subprocess.CompletedProcess(cmd, 0, "https://media.test/stream\n", "")
            clock[0] += .5
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(media_timing.time, "monotonic", side_effect=lambda: clock[0]):
            with self.assertRaises(TimeoutError):
                media_timing.download_exact_media(
                    "https://example.test/vod", 0, 1, Path(folder) / "audio.wav",
                    runner=runner, timeout=1)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual(len(timeouts), 2)
        self.assertAlmostEqual(timeouts[0], 1)
        self.assertAlmostEqual(timeouts[1], .4)

    def test_candidate_timeout_does_not_reach_asr(self):
        with tempfile.TemporaryDirectory() as folder:
            transcriber = mock.Mock()
            cache = CandidateMediaCache("https://example.test/vod", "123", cache_root=folder,
                downloader=mock.Mock(side_effect=TimeoutError("Exact media operation timed out")),
                transcriber=transcriber)
            result = cache.enrich({"candidate_id": "a", "event_seconds": 20}, bounds=(10, 30))
            self.assertEqual(result["media_status"], "audio_error")
            self.assertEqual(result["media_error_type"], "TimeoutError")
            transcriber.assert_not_called()

    def test_kick_fallback_metadata_receives_the_operation_budget(self):
        url = "https://kick.com/channel/videos/a15a5db2-1319-4c7a-a185-6b1a3968ef9a"
        budget = media_timing._MediaBudget(1)
        with mock.patch.object(kick_vod, "_get", side_effect=TimeoutError("expired")) as get:
            with self.assertRaises(TimeoutError):
                kick_vod.metadata(url, use_cache=False, budget=budget)
        self.assertIs(get.call_args.kwargs["budget"], budget)

    def test_kick_metadata_checks_time_for_each_received_byte(self):
        budget = media_timing._MediaBudget(1)
        response = mock.Mock(headers={})
        response.iter_content.return_value = [b"{}"]
        self.assertEqual(kick_vod._response_body(response, budget=budget), b"{}")
        response.iter_content.assert_called_once_with(chunk_size=1)


if __name__ == "__main__":
    unittest.main()
