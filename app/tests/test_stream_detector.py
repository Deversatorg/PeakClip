"""Synthetic causal timing and coverage regressions."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from stream.detector import DetectorConfig, StreamDetector


def detector(**settings):
    return StreamDetector("test-broadcast", DetectorConfig(**settings), connected=True)


def spike(target, at, count=5, *, text="KEKW 😂", received_at=None):
    moments = []
    for index in range(count):
        moments.extend(target.message(
            f"{at}-{index}", f"user-{index}", text, at,
            received_at if received_at is not None else at))
    return moments


class StreamDetectorTests(unittest.TestCase):
    def test_warmup_and_delay_compensation(self):
        target = detector()
        emitted = spike(target, 100) + target.advance(170)
        self.assertEqual(emitted, [])
        emitted = spike(target, 305) + target.advance(345)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["event_seconds"], 290)
        self.assertEqual(emitted[0]["unique_chatters"], 5)
        self.assertEqual(emitted[0]["confirmed_at"], 345)

    def test_silence_confirms_but_a_disconnect_drops_the_pending_peak(self):
        silent, disconnected = detector(), detector()
        spike(silent, 305)
        spike(disconnected, 305)
        disconnected.set_connected(False, 310)
        self.assertEqual(len(silent.advance(355)), 1)
        self.assertEqual(disconnected.advance(355), [])
        disconnected.set_connected(True, 355)
        self.assertEqual(disconnected.advance(400), [])
        self.assertGreater(disconnected.next_bin, 0)

    def test_raid_suppression_does_not_pollute_baseline(self):
        target = detector()
        target.suppress(305)
        spike(target, 310, count=12)
        self.assertEqual(target.advance(390), [])
        self.assertFalse(any(n * 5 >= 305 for n, _, _ in target.history))
        emitted = spike(target, 415) + target.advance(460)
        self.assertEqual(len(emitted), 1)

    def test_mad_floor_and_unique_authors(self):
        target = detector()
        for i in range(30):
            target.message(f"spam{i}", "single", "KEKW 😂", 305, 305)
        self.assertEqual(target.advance(355), [])
        emitted = spike(target, 360, count=3, text="wow") + target.advance(410)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["z"], 3)

    def test_deduplication_uses_message_id_not_timestamp(self):
        target = detector()
        for index in range(3):
            target.message(f"id-{index}", f"user-{index}", "", 305, 305)
        target.message("id-0", "duplicate-must-not-count", "KEKW 😂", 305, 305.5)
        emitted = target.advance(345)
        self.assertEqual(emitted[0]["raw_score"], 3)
        self.assertEqual(emitted[0]["unique_chatters"], 3)

    def test_late_messages_within_watermark_are_reordered(self):
        target = detector()
        target.message("future-bin", "user", "", 310.5, 310.5)
        spike(target, 309, count=3, received_at=311)
        target.advance(312)
        target.message("past-watermark", "new-user", "KEKW 😂", 309, 313)
        emitted = target.advance(350)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["peak_seconds"], 305)
        self.assertEqual(emitted[0]["unique_chatters"], 3)

    def test_close_peaks_merge_and_keep_the_stronger_event(self):
        target = detector()
        emitted = spike(target, 305) + spike(target, 325, count=10) + target.advance(370)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["peak_seconds"], 325)
        self.assertLess(emitted[0]["clip_start"], emitted[0]["event_seconds"])

    def test_long_peak_is_confirmed_without_waiting_for_silence(self):
        target = detector()
        emitted = []
        for at in range(305, 435, 5):
            emitted.extend(spike(target, at))
        self.assertEqual(len(emitted), 1)
        self.assertLessEqual(emitted[0]["confirmed_at"] - 305, 125)

    def test_token_budget_bounds_a_busy_hour(self):
        counts = []
        for density in (2, 5, 10):
            target = detector(density=density)
            emitted = []
            for at in range(305, 3900, 60):
                emitted.extend(spike(target, at))
                emitted.extend(target.advance(at + 45))
            counts.append(len(emitted))
            self.assertLessEqual(len(emitted), density + 1)
        self.assertEqual(counts, sorted(set(counts)))

    def test_json_checkpoint_preserves_pending_peak_and_late_deduplication(self):
        original = detector()
        self.assertEqual(spike(original, 305), [])
        original.advance(313)
        self.assertEqual(spike(original, 325), [])
        restored = StreamDetector.restore(json.loads(json.dumps(original.snapshot(), allow_nan=False)))
        for target in original, restored:
            target.message("325-0", "duplicate-not-an-author", "KEKW 😂", 325, 326)
        self.assertEqual(original.advance(370), restored.advance(370))
        self.assertEqual(original.snapshot(), restored.snapshot())


if __name__ == "__main__":
    unittest.main()
