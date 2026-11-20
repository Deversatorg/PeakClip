"""Synthetic causal timing and coverage regressions."""

import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from stream_replay import observed_bins, replay_bins
from stream.detector import STAGE0_CONFIG, DetectorConfig, StreamDetector


def detector(**settings):
    return StreamDetector("test-broadcast", replace(STAGE0_CONFIG, **settings), connected=True)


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

    def test_pilot_std_floor_works_after_constant_silence(self):
        target = StreamDetector("pilot", connected=True)
        self.assertEqual(spike(target, 305, count=3, text="plain"), [])
        self.assertEqual(target.advance(317), [])
        self.assertEqual(target.advance(332), [])
        emitted = target.advance(405)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["raw_score"], 3)
        self.assertEqual(emitted[0]["z"], 10)
        self.assertEqual(emitted[0]["confirmed_at"] - emitted[0]["event_seconds"], 120)

    def test_pilot_restore_during_hold_and_debt_preserves_the_next_decisions(self):
        config = DetectorConfig(warmup=0, starting_tokens=1)
        original = StreamDetector("pilot", config, connected=True)
        original.weighted_message("earlier", "one", 5, 36, 36)
        original.weighted_message("other", "two", 2, 36, 36)

        def offer(target, identity, now, rank):
            self.assertEqual(target.advance(now), [])
            return target.admission.offer({
                "candidate_id": identity, "rank_score": rank,
                "event_seconds": now - 15, "confirmed_at": now,
            })

        self.assertEqual(offer(original, "first", 100, 10), [])
        restored = StreamDetector.restore(json.loads(json.dumps(original.snapshot(), allow_nan=False)))
        self.assertEqual(original.admission.deadline, 190)
        self.assertEqual(original.advance(190), restored.advance(190))
        for target in original, restored:
            self.assertEqual(offer(target, "record", 200, 20), [])
        self.assertEqual(original.advance(290), restored.advance(290))
        self.assertLess(original.admission.tokens, 0)
        self.assertEqual(original.admission.borrowed, 1)
        self.assertEqual(original.snapshot(), restored.snapshot())

        self.assertEqual(offer(original, "next-record", 570, 30), [])
        self.assertLess(original.admission.tokens, 0)
        snapshot = original.snapshot()
        self.assertGreater(snapshot["score_moments"][0], 0)
        self.assertGreater(snapshot["score_moments"][1], 0)
        self.assertGreater(snapshot["score_moments"][2], 0)
        self.assertEqual(len(snapshot["record_ranks"]), 3)
        self.assertTrue(snapshot["pending_admission"][0][2])
        resumed = StreamDetector.restore(json.loads(json.dumps(snapshot, allow_nan=False)))
        chosen = original.advance(660)
        self.assertEqual(chosen, resumed.advance(660))
        self.assertEqual([item["candidate_id"] for item in chosen], ["next-record"])
        self.assertEqual(resumed.admission.borrowed, 2)
        self.assertEqual(original.snapshot(), resumed.snapshot())

    def test_v1_checkpoint_preserves_legacy_defaults_and_a_pending_decision(self):
        config = replace(STAGE0_CONFIG, hold_seconds=30)
        original = StreamDetector("legacy", config, connected=True)
        spike(original, 305)
        self.assertEqual(original.advance(345), [])
        old = original.snapshot()
        self.assertTrue(old["pending_admission"])
        old["version"] = 1
        old["config"] = {"hold_seconds": 30}
        old["pending_admission"] = [(at, candidate) for at, candidate, _ in old["pending_admission"]]
        old.pop("record_ranks")
        old.pop("borrowed")
        restored = StreamDetector.restore(json.loads(json.dumps(old, allow_nan=False)))
        self.assertEqual(restored.config, config)
        self.assertEqual(original.advance(375), restored.advance(375))
        self.assertEqual(original.snapshot(), restored.snapshot())

    def test_fifteen_second_windows_take_the_best_vote_per_author(self):
        target = detector(window_seconds=15)
        target.message("a", "one", "", 300, 300)
        target.message("b", "two", "", 305, 305)
        target.message("c", "one", "KEKW 😂", 309, 309)
        target.message("d", "three", "", 314, 314)
        emitted = target.advance(350)
        self.assertEqual(emitted[0]["peak_seconds"], 300)
        self.assertEqual(emitted[0]["unique_chatters"], 3)
        self.assertEqual(emitted[0]["raw_score"], 7)

    def test_confirmed_peak_percentile_uses_only_previous_peaks(self):
        target = detector(percentile_basis="peaks", token_capacity=None)
        emitted = spike(target, 305, count=8) + target.advance(355)
        emitted += spike(target, 365, count=5) + target.advance(415)
        emitted += spike(target, 430, count=10) + target.advance(480)
        self.assertEqual([moment["peak_seconds"] for moment in emitted], [305, 430])
        self.assertEqual(len(target.confirmed_ranks), 3)

    def test_longer_rank_warmup_applies_the_higher_z_threshold(self):
        target = detector(percentile_history_seconds=1200)
        emitted = spike(target, 305, count=3, text="plain") + target.advance(350)
        self.assertEqual(emitted, [])
        emitted = spike(target, 1205, count=3, text="plain") + target.advance(1250)
        self.assertEqual([moment["peak_seconds"] for moment in emitted], [1205])

    def test_larger_bucket_allows_a_burst_after_quiet_period(self):
        counts = []
        for capacity in (2, 3, 4, None):
            target = detector(token_capacity=capacity)
            emitted = []
            for at in (4800, 4860, 4920, 4980, 5040):
                emitted.extend(spike(target, at) + target.advance(at + 50))
            counts.append(len(emitted))
        self.assertEqual(counts, [2, 3, 4, 5])

    def test_prepared_bins_match_streaming_clock_with_partial_coverage(self):
        intervals = [(0, 321.5), (342.5, 413)]
        messages = [
            {"t": float(at), "id": f"{at}-{index}", "uid": f"user{index}", "weight": 5}
            for at in (305, 375, 395)
            for index in range(4)
        ]
        for width in (5, 15):
            with self.subTest(width=width):
                config = replace(STAGE0_CONFIG, window_seconds=width, token_capacity=None)
                online = StreamDetector("safe", config)
                events = [(start, 0, None) for start, _ in intervals]
                events += [(end, 1, None) for _, end in intervals]
                events += [(row["t"], 2, row) for row in messages]
                events += [(at + config.allowed_lateness, 3, None)
                           for at in range(width, 412, width)]
                emitted = []
                for at, kind, row in sorted(events, key=lambda event: event[:2]):
                    if kind <= 1:
                        emitted.extend(online.set_connected(kind == 0, at))
                    elif kind == 2:
                        emitted.extend(online.weighted_message(
                            row["id"], row["uid"], row["weight"], at, at))
                    else:
                        emitted.extend(online.advance(at))
                emitted.extend(online.finish(413))
                offline = replay_bins("safe", 413, observed_bins(413, intervals, messages, width), config)
                self.assertTrue(emitted)
                self.assertEqual(offline, emitted)


if __name__ == "__main__":
    unittest.main()
