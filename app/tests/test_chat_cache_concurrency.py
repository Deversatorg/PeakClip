"""Stale workers must not discard each other's Twitch chat checkpoints."""
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

import analyzer  # noqa: E402
import progress  # noqa: E402


with tempfile.TemporaryDirectory(prefix="peakclip-chat-cache-") as folder:
    with patch.object(analyzer, "CACHE_DIR", folder):
        first = analyzer.ChatCache("123")
        second = analyzer.ChatCache("123")
        left = {"t": 10, "uid": "left", "text": "first sample"}
        right = {"t": 20, "uid": "right", "text": "second sample"}
        first.messages[(left["t"], left["uid"], left["text"])] = left
        first.attempted.add(10)
        second.messages[(right["t"], right["uid"], right["text"])] = right
        second.attempted.add(20)
        first.save()
        second.save()  # This worker started before the first checkpoint.

        restored = analyzer.ChatCache("123")
        assert restored.load()
        assert set(restored.messages) == {
            (10, "left", "first sample"),
            (20, "right", "second sample"),
        }, "a stale checkpoint discarded another worker's chat"
        assert restored.attempted == {10, 20}

        # Production uses Linux flock. Windows' local tool has no shared
        # cache lease, so this parallel assertion belongs only to POSIX.
        if os.name == "posix":
            barrier = Barrier(2)

            def concurrent_save(uid, offset):
                cache = analyzer.ChatCache("456")
                row = {"t": offset, "uid": uid, "text": "parallel sample"}
                cache.messages[(offset, uid, row["text"])] = row
                cache.attempted.add(offset)
                barrier.wait(timeout=5)
                cache.save()

            with ThreadPoolExecutor(max_workers=2) as pool:
                left_done = pool.submit(concurrent_save, "left", 30)
                right_done = pool.submit(concurrent_save, "right", 40)
                left_done.result(timeout=10)
                right_done.result(timeout=10)
            parallel = analyzer.ChatCache("456")
            assert parallel.load()
            assert parallel.attempted == {30, 40}
            assert len(parallel.messages) == 2

        # The CLI's --no-cache mode deliberately replaces old evidence.
        fresh = analyzer.ChatCache("123", merge_existing=False)
        fresh.messages[(50, "fresh", "replacement")] = {
            "t": 50, "uid": "fresh", "text": "replacement"}
        fresh.attempted.add(50)
        fresh.save()
        replaced = analyzer.ChatCache("123")
        assert replaced.load()
        assert replaced.attempted == {50}
        assert len(replaced.messages) == 1

        # The scan holds cache.intervals and appends to it between checkpoints
        # (load_or_fetch_chat -> _scan_offsets). A checkpoint that rebinds the
        # list cut every interval after the first one (~minute 20) out of
        # scoring and out of the file: chat coverage ~10% on long streams.
        live = analyzer.ChatCache("789")
        held = live.intervals
        held.append((0, 100))
        live.save()
        held.append((1200, 1300))
        live.save()
        assert live.intervals is held, "a checkpoint rebound the scan's interval list"
        assert (1200, 1300) in live.intervals
        reread = analyzer.ChatCache("789")
        assert reread.load()
        assert (1200, 1300) in reread.intervals

        # Legacy files do not prove which page responses were valid. Keep
        # already observed intervals but fetch their offsets again.
        import json
        poisoned = os.path.join(folder, "chat_901.json")
        with open(poisoned, "w", encoding="utf-8") as f:
            json.dump({"cache_version": 2, "messages": [],
                       "intervals": [[0, 1170]], "attempted": [0, 600, 1170, 4000, 7650]}, f)
        migrated = analyzer.ChatCache("901")
        assert migrated.load()
        assert migrated.attempted == set()
        assert migrated.intervals == [(0, 1170)]
        migrated.save()
        with open(poisoned, encoding="utf-8") as f:
            assert json.load(f)["cache_version"] == analyzer.CHAT_CACHE_VERSION

        # Recheck an offset recorded by v3 with no corresponding interval.
        quiet = os.path.join(folder, "chat_902.json")
        with open(quiet, "w", encoding="utf-8") as f:
            json.dump({"cache_version": 3, "messages": [],
                       "intervals": [[0, 1170]], "attempted": [0, 1170, 4000]}, f)
        progress.reset()
        with patch.object(analyzer, "_fetch_page", side_effect=lambda _video_id, offset:
                          [] if offset == 0 else None) as fetch:
            partial = analyzer.load_or_fetch_chat("902", 30, 15, 0, workers=1)
        assert fetch.call_count == 2
        assert partial.attempted == {0}
        assert progress.snapshot()["source_scan"] == {"confirmed": 1, "total": 2}

        with patch.object(analyzer, "_fetch_page", return_value=[]) as fetch:
            complete = analyzer.load_or_fetch_chat("902", 30, 15, 0, workers=1)
        fetch.assert_called_once_with("902", 15)
        assert complete.attempted == {0, 15}
        assert progress.snapshot()["source_scan"] == {"confirmed": 2, "total": 2}

        with patch.object(analyzer, "_fetch_page") as fetch:
            analyzer.load_or_fetch_chat("902", 30, 15, 0, workers=1)
        fetch.assert_not_called()

print("chat cache: stale checkpoint preserves both workers' samples")
