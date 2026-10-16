"""Cancellation reaches metadata children, retry waits, and active chat scans."""
import os
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import analyzer
import progress
import utils

TEST_TEMP = tempfile.gettempdir()

class TwitchCancellationTests(unittest.TestCase):
    def setUp(self):
        progress.reset()
        progress.bind()
        utils._META_CACHE.clear()

    def tearDown(self):
        progress.reset()
        progress.bind()
        utils._META_CACHE.clear()

    def test_metadata_cancellation_propagates_without_caching_failure(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as tmp, mock.patch.object(utils, "BASE_DIR", tmp), \
                mock.patch.object(progress, "run_cancellable", side_effect=InterruptedError("cancelled")), \
                mock.patch.object(utils.subprocess, "run", side_effect=InterruptedError("cancelled")):
            with self.assertRaises(InterruptedError):
                utils.get_vod_info("https://www.twitch.tv/videos/123")
            self.assertNotIn("123", utils._META_CACHE)
            self.assertFalse(os.path.exists(os.path.join(tmp, "cache", "meta_123.json")))

    def test_metadata_real_child_stops_on_external_cancellation(self):
        cancelled = threading.Event()
        progress.bind(cancel_checker=cancelled.is_set)
        timer = threading.Timer(0.2, cancelled.set)
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as tmp, mock.patch.object(utils, "BASE_DIR", tmp), \
                mock.patch.object(utils, "yt_dlp_cmd", return_value=[
                    sys.executable, "-c", "import time; time.sleep(10)"]):
            timer.start()
            start = time.monotonic()
            try:
                with self.assertRaises(InterruptedError):
                    utils.get_vod_info("https://www.twitch.tv/videos/123")
                self.assertLess(time.monotonic() - start, 3)
                self.assertFalse(progress._active_procs)
            finally:
                timer.cancel()

    def test_retry_backoff_checks_cancellation_before_next_request(self):
        calls = []
        def post(*args, **kwargs):
            calls.append(1)
            progress.request_cancel()
            return SimpleNamespace(status_code=503)
        with mock.patch.object(analyzer, "_session", return_value=SimpleNamespace(post=post)), \
                mock.patch.object(analyzer.time, "sleep") as sleep:
            self.assertIs(analyzer._fetch_page("123", 0), analyzer._SKIPPED)
        self.assertEqual(len(calls), 1)
        sleep.assert_not_called()

    def test_cancellation_interrupts_an_active_retry_backoff(self):
        session = SimpleNamespace(post=mock.Mock(return_value=SimpleNamespace(status_code=503)))
        timer = threading.Timer(0.05, progress.request_cancel)
        with mock.patch.object(analyzer, "_session", return_value=session):
            start = time.monotonic()
            timer.start()
            try:
                self.assertIs(analyzer._fetch_page("123", 0), analyzer._SKIPPED)
                self.assertLess(time.monotonic() - start, 0.75)
                self.assertEqual(session.post.call_count, 1)
                self.assertEqual(session.post.call_args.kwargs["timeout"], (5, 5))
            finally:
                timer.cancel()

    def test_scan_returns_while_request_is_blocked_and_keeps_checkpoint(self):
        for adaptive in (True, False):
            with self.subTest(adaptive=adaptive):
                progress.reset()
                started, release, finished = threading.Event(), threading.Event(), threading.Event()
                outcome, checkpoints, calls = [], [], []
                def post(*args, **kwargs):
                    calls.append(1)
                    started.set()
                    release.wait(5)
                    finished.set()
                    return SimpleNamespace(status_code=503)
                messages = {(0, "u", "saved"): {"t": 0, "uid": "u", "text": "saved"}}
                attempted = {0}
                def scan():
                    try:
                        analyzer._scan_offsets("123", [10, 20], workers=1,
                            messages=messages, attempted=attempted,
                            save=lambda: checkpoints.append(set(attempted)))
                    except InterruptedError:
                        outcome.append("cancelled")
                with mock.patch.object(analyzer, "ADAPTIVE_SCAN_CONCURRENCY", adaptive), \
                        mock.patch.object(analyzer, "_session", return_value=SimpleNamespace(post=post)):
                    thread = threading.Thread(target=scan)
                    thread.start()
                    try:
                        self.assertTrue(started.wait(2))
                        progress.request_cancel()
                        thread.join(1)
                        self.assertFalse(thread.is_alive(), "scan waited for an active HTTP request")
                        self.assertEqual(outcome, ["cancelled"])
                        self.assertEqual(checkpoints, [{0}])
                        self.assertEqual(attempted, {0})
                        # The next job can clear global cancellation before the old HTTP call returns.
                        progress.reset()
                    finally:
                        release.set()
                        thread.join(5)
                        self.assertTrue(finished.wait(2))
                    time.sleep(0.15)
                    self.assertEqual(len(calls), 1, "cancelled worker retried after job reset")


if __name__ == "__main__":
    unittest.main()
