"""Grid skips need a confirmed page or an observed interval in the cache."""

import json
from pathlib import Path
import sys
import tempfile
from threading import get_ident
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "src")]

import analyzer
import progress


def rows(*timestamps):
    return [{"t": t, "uid": f"user-{t}", "text": "test"} for t in timestamps]


class TwitchChatSkipTests(unittest.TestCase):
    def setUp(self):
        progress.reset()
        self.addCleanup(progress.reset)
        self.enterContext(patch.object(analyzer, "ADAPTIVE_SCAN_CONCURRENCY", False))

    def test_only_page_interior_removes_later_requests(self):
        pages = {
            0: rows(0, 16, 30),
            30: None,
            45: [],
            60: None,
            75: rows(70, 80),
        }
        with patch.object(analyzer, "_fetch_page", side_effect=lambda _, offset: pages[offset]) as fetch:
            messages, spans, attempted = analyzer.fetch_chat_sampled("123", 90, workers=1)
        self.assertEqual([call.args[1] for call in fetch.call_args_list], [0, 30, 45, 60, 75])
        self.assertEqual(attempted, {0, 15, 45, 75})
        self.assertEqual(spans, [(0, 30), (70, 80)])
        self.assertEqual(len(messages), 5)
        self.assertEqual(progress.snapshot()["source_scan"], {"confirmed": 4, "total": 6})

    def test_cache_confirms_only_anchored_ranges_and_reuses_existing_format(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_path = Path(directory) / "chat_123.json"
            cache_path.write_text(json.dumps({
                "cache_version": 4,
                "messages": rows(None, 11, 30, 65, 80),
                "intervals": [[0, 30], [40, 70], [65, 80]],
                "attempted": [60],
            }), encoding="utf-8")
            with (patch.object(analyzer, "CACHE_DIR", directory),
                  patch.object(analyzer, "_fetch_page", return_value=None) as fetch):
                cache = analyzer.load_or_fetch_chat("123", 90, 15, 0, workers=1)
            self.assertEqual([call.args[1] for call in fetch.call_args_list], [0, 30, 45])
            self.assertEqual(cache.attempted, {15, 60, 75})
            persisted = json.loads(cache_path.read_text(encoding="utf-8"))
            self.assertEqual(set(persisted), {"cache_version", "messages", "intervals", "attempted"})
            self.assertEqual(persisted["cache_version"], 4)
            self.assertEqual(persisted["intervals"], [[0, 30], [40, 70], [65, 80]])
            self.assertEqual(progress.snapshot()["source_scan"], {"confirmed": 3, "total": 6})

    def test_short_pages_keep_the_grid_and_each_worker_walks_its_own_range(self):
        seen = []

        def fetch(_vod, offset):
            seen.append((get_ident(), offset))
            return rows(max(0, offset - 2), offset, offset + 11)

        grid = list(range(0, 180, 15))
        with patch.object(analyzer, "_fetch_page", side_effect=fetch):
            messages, spans, attempted = analyzer.fetch_chat_sampled("123", 180, workers=3)
        self.assertCountEqual([offset for _, offset in seen], grid)
        # The first request in each chunk is followed by its next three points.
        for left in (0, 60, 120):
            entries = [(worker, offset) for worker, offset in seen if left <= offset < left + 60]
            self.assertEqual([offset for _, offset in entries], grid[left // 15:left // 15 + 4])
            self.assertEqual(len({worker for worker, _ in entries}), 1)
        self.assertEqual(attempted, set(grid))
        self.assertEqual(len(spans), len(grid))
        self.assertEqual(len(messages), 35)

    def test_failed_requests_are_not_confirmed_by_an_empty_page(self):
        pages = {0: [], 15: None, 30: None}
        grid = range(0, 45, 15)
        with patch.object(analyzer, "_fetch_page", side_effect=lambda _, offset: pages[offset]):
            _, intervals, attempted = analyzer._scan_offsets(
                "123", grid, workers=1, source_grid=grid, skip_covered=True, abort_after=2)
        self.assertEqual(intervals, [])
        self.assertEqual(attempted, {0})
        self.assertEqual(progress.snapshot()["source_scan"], {"confirmed": 1, "total": 3})

    def test_refinement_reuses_first_pass_and_new_pages_but_probes_their_end(self):
        ranking = analyzer.pd.Series([1], index=analyzer.pd.to_timedelta([55], unit="s"))
        cache = analyzer.ChatCache("123")
        cache.messages = {row["t"]: row for row in rows(0, 65)}
        cache.intervals = [(0, 65)]
        pages = {50: rows(37, 95), 80: rows(79, 85), 85: rows(84, 87)}
        with (patch.object(cache, "save"),
              patch.object(analyzer, "_fetch_page", side_effect=lambda _, offset: pages[offset]) as fetch):
            self.assertTrue(analyzer.refine_candidates(
                "123", cache, ranking, None, 15, radius=35, workers=1,
                source_grid=range(0, 90, 15)))
        self.assertEqual([call.args[1] for call in fetch.call_args_list], [50, 80, 85])
        self.assertEqual(cache.attempted, set(range(20, 90, 5)))
        self.assertEqual(progress.snapshot()["source_scan"], {"confirmed": 4, "total": 6})


if __name__ == "__main__":
    unittest.main()
