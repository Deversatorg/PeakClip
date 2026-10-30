"""The pilot cache budget must never delete an active or locked VOD."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from candidate_cache_store import LEASE_SHARDS, prune_candidate_cache, vod_lease
from candidate_media import CandidateMediaCache


def vod(root, name, size, age):
    folder = root / name
    (folder / "candidate").mkdir(parents=True)
    audio = folder / "candidate" / "audio.wav"
    audio.write_bytes(b"x" * size)
    stamp = time.time() - age
    os.utime(audio, (stamp, stamp))
    os.utime(folder, (stamp, stamp))
    return folder


@unittest.skipUnless(os.name == "posix", "production pruner uses Linux flock")
class PruneTests(unittest.TestCase):
    def test_lease_namespace_is_bounded_for_distinct_vods(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "candidates"
            for index in range(LEASE_SHARDS + 44):
                with vod_lease(str(root), f"vod-{index}"):
                    pass

            lock_files = list((root / ".leases").glob("*.lock"))
            self.assertLessEqual(len(lock_files), LEASE_SHARDS)
            self.assertGreater(LEASE_SHARDS + 44, len(lock_files))

    def test_lru_budget_and_active_vod(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "candidates"
            vod(root, "old", 6, 300)
            vod(root, "middle", 6, 200)
            vod(root, "new", 6, 100)
            result = prune_candidate_cache(str(root), 12)
            self.assertEqual((result["before_bytes"], result["after_bytes"],
                              result["removed_vods"]), (18, 12, 1))
            self.assertFalse((root / "old").exists())
            self.assertTrue((root / "middle").exists())
            self.assertTrue((root / "new").exists())

            # Protect a queued/running Job.vod_id even when its cache is oldest.
            vod(root, "old", 6, 300)
            result = prune_candidate_cache(str(root), 6, {"old"})
            self.assertEqual(result["after_bytes"], 6)
            self.assertTrue((root / "old").exists())
            self.assertFalse((root / "middle").exists())
            self.assertFalse((root / "new").exists())

    def test_held_lease_blocks_eviction(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "candidates"
            held = vod(root, "held", 6, 300)
            vod(root, "other", 6, 200)
            cache = CandidateMediaCache("https://example.test", "held",
                                        cache_root=str(held))
            with cache.lease():
                result = prune_candidate_cache(str(root), 6)
                # The cache hit refreshed recency, so the other VOD is evicted
                # first. A second pass still cannot evict the held folder.
                self.assertTrue((root / "held").exists())
                self.assertFalse((root / "other").exists())
                blocked = prune_candidate_cache(str(root), 1)
                self.assertEqual(blocked["skipped_locked"], 1)
            result = prune_candidate_cache(str(root), 1)
            self.assertEqual(result["removed_vods"], 1)
            self.assertFalse((root / "held").exists())

    def test_touch_after_scan_and_links_are_not_deleted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "candidates"
            old = vod(root, "old", 6, 300)
            new = vod(root, "new", 6, 200)
            external = Path(temp) / "sentinel"
            external.write_text("safe")
            (new / "outside").symlink_to(external)
            from candidate_cache_store import vod_lease as real_lease

            def touch_before_lock(cache_root, vod_id, *, blocking=True):
                if vod_id == "old":
                    os.utime(old, None)
                return real_lease(cache_root, vod_id, blocking=blocking)

            with mock.patch("candidate_cache_store.vod_lease", touch_before_lock):
                result = prune_candidate_cache(str(root), 1)
            self.assertTrue(old.exists())
            self.assertTrue(new.exists())
            self.assertEqual(external.read_text(), "safe")
            self.assertGreaterEqual(result["skipped_unsafe"], 1)

    def test_growth_after_scan_uses_locked_size_for_freed_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "candidates"
            folder = vod(root, "growing", 6, 300)
            from candidate_cache_store import vod_lease as real_lease

            def grow_before_lock(cache_root, vod_id, *, blocking=True):
                if vod_id == "growing":
                    (folder / "candidate" / "audio.wav").write_bytes(b"x" * 10)
                return real_lease(cache_root, vod_id, blocking=blocking)

            with mock.patch("candidate_cache_store.vod_lease", grow_before_lock):
                result = prune_candidate_cache(str(root), 1)
            self.assertEqual(result["before_bytes"], 6)
            self.assertEqual(result["removed_bytes"], 10)
            self.assertEqual(result["after_bytes"], 0)
            self.assertFalse(folder.exists())

    def test_cache_hit_refreshes_vod_recency(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "candidates"
            folder = vod(root, "123", 1, 3600)
            before = folder.stat().st_mtime
            cache = CandidateMediaCache("https://example.test", "123",
                                        cache_root=str(folder))
            with cache.lease():
                pass
            self.assertGreater(folder.stat().st_mtime, before)

    def test_age_limit_removes_old_audio_under_byte_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "candidates"
            old = vod(root, "old", 6, 15 * 86400)
            fresh = vod(root, "fresh", 6, 86400)
            with CandidateMediaCache("https://example.test", "old",
                                     cache_root=str(old)).lease():
                pass  # A recent cache hit must not extend stored audio lifetime.
            protected = prune_candidate_cache(str(root), 100,
                                              {"old"}, max_age_seconds=14 * 86400)
            self.assertTrue(old.exists())
            self.assertEqual(protected["skipped_active"], 1)
            result = prune_candidate_cache(str(root), 100,
                                           max_age_seconds=14 * 86400)
            self.assertEqual(result["expired_vods"], 1)
            self.assertFalse(old.exists())
            self.assertTrue(fresh.exists())


if __name__ == "__main__":
    unittest.main()
