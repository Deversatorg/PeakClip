"""Disk quota, pin lifetime, crash recovery, and window assembly."""

import sys
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "src"))

from stream import segments
from stream.segments import SegmentError, SegmentKey, SegmentStore


class SegmentStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def store(self, **kw):
        return SegmentStore(self.root / "ring", "b", **kw)

    @staticmethod
    def emit(store, seq, data=b"seg!", *, init=None):
        store.advance(seq + 1)
        with store.stage(20) as output:
            output.write(data)
            return store.commit(output, SegmentKey("b", 0, seq), seq, seq + 1, 0, init=init)

    def test_overlapping_pins_count_bytes_once_survive_restart_and_release_separately(self):
        store = self.store(ring_seconds=1, byte_budget=12)
        store.pin("first", 0, 2)
        store.pin("second", 1, 3)
        for seq in range(3):
            self.emit(store, seq)
        self.assertEqual(store.bytes_used, 12)
        self.assertEqual(store.peak_bytes, 12)
        store = self.store(ring_seconds=1, byte_budget=12)
        with self.assertRaisesRegex(SegmentError, "budget_exceeded"):
            self.emit(store, 3)
        self.assertEqual(len(store.records), 3)
        self.assertEqual(store.bytes_used, 12)
        store.release("first")
        self.assertEqual(store.bytes_used, 8)
        self.emit(store, 3)
        store.release("second")
        self.assertEqual(store.bytes_used, 4)
        self.assertEqual([item.key.seq for item in store.records], [3])

    def test_budget_prunes_only_expired_unpinned_segments(self):
        store = self.store(ring_seconds=2, byte_budget=8)
        for seq in range(3):
            self.emit(store, seq)
        self.assertEqual([item.key.seq for item in store.records], [1, 2])
        self.assertFalse(store.wanted(0, 1))
        with self.assertRaisesRegex(SegmentError, "budget_exceeded"):
            with store.stage(20) as pending:
                pending.write(b"+")
        self.assertEqual(store.bytes_used, 8)

    def test_publishing_a_batch_keeps_last_durable_segments_until_index_switch(self):
        store = self.store(ring_seconds=2)
        first = self.emit(store, 0)
        committed = store.index.read_bytes()
        with store.batch_index():
            self.emit(store, 1)
            self.emit(store, 2)
            self.assertEqual(store.index.read_bytes(), committed)
            self.assertTrue((store.data / first.file).is_file())
            self.assertEqual(len(store.index_writes_ms), 1)
        self.assertEqual(len(store.index_writes_ms), 2)
        self.assertFalse((store.data / first.file).exists())
        self.assertEqual([item.key.seq for item in self.store().records], [1, 2])

    def test_batch_can_checkpoint_before_reclaiming_budget_and_pins_are_durable(self):
        store = self.store(ring_seconds=2, byte_budget=8)
        old = self.emit(store, 0)
        self.emit(store, 1)
        with store.batch_index():
            self.emit(store, 2)
            self.assertFalse((store.data / old.file).exists())
            self.assertEqual(store.bytes_used, 8)
            store.pin("moment", 1, 3)
            self.assertEqual(json.loads(store.index.read_text())["pins"], {"moment": [1, 3]})
        self.assertEqual([item.key.seq for item in store.records], [1, 2])
        self.assertEqual(store.peak_bytes, 8)

    def test_failed_batch_publish_leaves_a_valid_previous_checkpoint(self):
        store = self.store(ring_seconds=1)
        old = self.emit(store, 0)
        write = store._atomic_write

        def fail_index(path, data):
            if path == store.index:
                raise OSError("simulated batch failure")
            write(path, data)

        with patch.object(store, "_atomic_write", side_effect=fail_index):
            with self.assertRaisesRegex(OSError, "batch failure"):
                with store.batch_index():
                    self.emit(store, 1)
        self.assertTrue((store.data / old.file).exists())
        resumed = self.store(ring_seconds=1)
        self.assertEqual(resumed.records, (old,))
        self.assertEqual({item.name for item in resumed.data.iterdir()}, {old.file})

    def test_unfinished_or_missing_files_are_reconciled_on_restart(self):
        store = self.store()
        first, missing, last = (self.emit(store, seq) for seq in range(3))
        tmp = store.data / "ingest-dead.part"
        tmp.write_bytes(b"interrupted")
        orphan = store.data / ("seg-" + "0" * 64 + ".bin")
        orphan.write_bytes(b"unindexed")
        (store.data / missing.file).unlink()
        store = self.store()
        self.assertFalse(tmp.exists())
        self.assertFalse(orphan.exists())
        self.assertEqual(store.bytes_used, first.size + last.size)
        self.assertEqual(store.get(missing.key).gap, "missing_segment")
        with self.assertRaisesRegex(SegmentError, "window_gap: missing_segment"):
            store.assemble(0, 3, self.root / "discard.ts")
        destination = self.root / "trimmed.ts"
        result = store.assemble(1.2, 3, destination)
        self.assertEqual((result.start, result.end), (2, 3))
        self.assertEqual(destination.read_bytes(), b"seg!")

    def test_index_write_failure_rolls_back_data_and_temporary_file(self):
        store = self.store()
        original = self.emit(store, 0)
        with patch.object(store, "_persist", side_effect=OSError("simulated index failure")):
            with self.assertRaisesRegex(OSError, "index failure"):
                self.emit(store, 1, init=b"init")
        self.assertEqual(store.records, (original,))
        self.assertEqual(store.bytes_used, original.size)
        self.assertEqual({path.name for path in store.data.iterdir()}, {original.file})
        self.assertEqual(self.store().records, (original,))

    def test_partial_payload_obeys_both_actual_budget_and_per_segment_limit(self):
        store = self.store(byte_budget=8)
        with self.assertRaisesRegex(SegmentError, "segment_too_large"):
            with store.stage(6) as pending:
                pending.write(b"1234")
                self.assertEqual(store.bytes_used, 4)
                pending.write(b"5678")
        self.assertEqual(store.bytes_used, 0)
        self.assertEqual(list(store.data.iterdir()), [])

    def test_read_in_progress_keeps_segments_alive_during_pruning(self):
        store = self.store(ring_seconds=2)
        segment = self.emit(store, 0)
        entered, resume = threading.Event(), threading.Event()
        output = self.root / "read.ts"
        original = segments.shutil.copyfileobj
        failures = []

        def wait_for_release(source, target, length):
            entered.set()
            if not resume.wait(5):
                raise TimeoutError("test assembly did not resume")
            original(source, target, length)

        def assemble():
            try:
                store.assemble(0, 1, output)
            except Exception as error:
                failures.append(error)

        with patch.object(segments.shutil, "copyfileobj", wait_for_release):
            reader = threading.Thread(target=assemble)
            reader.start()
            try:
                self.assertTrue(entered.wait(5))
                store.advance(4)
                self.assertTrue((store.data / segment.file).exists())
            finally:
                resume.set()
                reader.join(5)
        self.assertEqual(failures, [])
        self.assertEqual(output.read_bytes(), b"seg!")
        store.release("none")
        self.assertFalse((store.data / segment.file).exists())


    def test_read_only_snapshot_assembles_while_watcher_prunes(self):
        store = self.store(ring_seconds=2)
        first = self.emit(store, 0, b"first")
        self.emit(store, 1, b"second")
        store.pin("active-cut", 0, 2)
        unfinished = store.data / "ingest-ongoing.part"
        unfinished.write_bytes(b"not a published segment")
        reader = SegmentStore(store.root, read_only=True)
        self.assertTrue(unfinished.exists())
        with self.assertRaisesRegex(SegmentError, "read_only"):
            reader.release("active-cut")

        active, continue_copy = threading.Event(), threading.Event()
        original = segments.shutil.copyfileobj

        def pause_copy(source, target, length):
            active.set()
            if not continue_copy.wait(5):
                raise TimeoutError("copy fixture timed out")
            original(source, target, length)

        dest = self.root / "snapshot.ts"
        with patch.object(segments.shutil, "copyfileobj", pause_copy):
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=1) as pool:
                done = pool.submit(reader.assemble, 0, 2, dest)
                try:
                    self.assertTrue(active.wait(5))
                    self.emit(store, 2, b"third")
                    store.advance(30)
                    self.assertTrue((store.data / first.file).exists())
                finally:
                    continue_copy.set()
                self.assertEqual(done.result(5).end, 2)
        self.assertEqual(dest.read_bytes(), b"firstsecond")
        self.assertTrue(unfinished.exists())
        store.release("active-cut")
        self.assertFalse((store.data / first.file).exists())


if __name__ == "__main__":
    unittest.main()
