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

    def test_missing_comments_and_invalid_pages_do_not_confirm_a_sample(self):
        replies = [
            {"data": {"video": None}},
            {"data": {"video": {"comments": None}}},
            {"data": {"video": {"comments": {"edges": [{"node": None}]}}}},
            {"errors": [{"message": "unavailable"}]},
        ]
        for reply in replies:
            with self.subTest(reply=reply):
                session = SimpleNamespace(post=lambda *_args, **_options:
                                          SimpleNamespace(status_code=200, json=lambda: reply))
                with mock.patch.object(analyzer, "_session", return_value=session):
                    self.assertIsNone(analyzer._fetch_page("123", 0, retries=1))

    def test_empty_page_requires_a_second_consecutive_empty_after_backoff(self):
        def response(comments):
            return SimpleNamespace(status_code=200, json=lambda: {"data": {"video": {"comments": comments}}})

        empty = response({"edges": [], "pageInfo": {"hasNextPage": False}})
        missing = response(None)
        data = response({"edges": [{"node": {"contentOffsetSeconds": 10}}]})
        cases = (
            ([empty], None),
            ([empty, empty], []),
            ([empty, missing], None),
            ([empty, missing, empty], None),
            ([empty, data], [{"t": 10, "uid": "unknown", "text": ""}]),
        )
        for replies, expected in cases:
            with self.subTest(expected=expected, attempts=len(replies)):
                now = 0.0
                requested_at = []
                responses = iter(replies)

                def sleep(seconds):
                    nonlocal now
                    now += seconds

                def post(*_args, **_kwargs):
                    requested_at.append(now)
                    return next(responses)

                clock = SimpleNamespace(monotonic=lambda: now, sleep=sleep)
                with (mock.patch.object(analyzer, "_session", return_value=SimpleNamespace(post=post)),
                      mock.patch.object(analyzer, "time", clock)):
                    self.assertEqual(analyzer._fetch_page("123", 0, retries=len(replies)), expected)
                self.assertEqual(len(requested_at), len(replies))
                if len(replies) > 1:
                    self.assertGreaterEqual(requested_at[1] - requested_at[0], 1.0)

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

if __name__ == "__main__":
    unittest.main()
