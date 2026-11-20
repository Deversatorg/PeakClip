"""Reproduce tuning split, candidate admission and missed-reference diagnostics."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from stream_tune import acceptance_summary, admit, diagnostic_losses, fixed_split, main_moment_counts, split_metadata
from stream_record_peak import RecordAdmission, RecordRule, paired_positions
from stream.detector import DetectorConfig, PeakAdmission, StreamDetector


def peak(identity, event, confirmed, rank=10):
    return {"candidate_id": identity, "event_seconds": event, "confirmed_at": confirmed,
            "rank_score": rank, "clip_start": event - 2, "clip_end": event + 2}


class StreamTuneTests(unittest.TestCase):
    def test_split_is_independent_of_input_order(self):
        identities = [str(index) for index in range(67)]
        first = fixed_split(identities)
        second = fixed_split(reversed(identities))
        self.assertEqual(first, second)
        self.assertEqual(split_metadata(first), split_metadata(second))
        self.assertEqual((len(first["train"]), len(first["control"])), (45, 22))
        self.assertFalse(set(first["train"]) & set(first["control"]))

    def test_stronger_peak_gets_token_within_hold(self):
        selector = PeakAdmission(DetectorConfig(hold_seconds=30))
        self.assertEqual(selector.offer(peak("first", 280, 300)), [])
        self.assertEqual(selector.offer(peak("strong", 310, 320, rank=20)), [])
        self.assertEqual(selector.release(329), [])
        hit = selector.release(330)
        self.assertEqual([(item["candidate_id"], item["confirmed_at"]) for item in hit], [("strong", 330)])
        self.assertEqual(selector.pending, [])

    def test_candidate_after_deadline_cannot_replace_the_first(self):
        config = DetectorConfig(hold_seconds=30)
        chosen = admit([peak("first", 280, 300), peak("future", 315, 331, rank=20)], config, 400)
        self.assertEqual([(item["candidate_id"], item["confirmed_at"]) for item in chosen], [("first", 330)])

    def test_budget_shortens_long_hold_without_leaking_future_peak(self):
        config = DetectorConfig(hold_seconds=90, decision_budget_seconds=120)
        chosen = admit([peak("first", 250, 330), peak("future", 335, 371, rank=20)], config, 500)
        self.assertEqual([(item["candidate_id"], item["confirmed_at"]) for item in chosen], [("first", 370)])

    def test_initial_balance_only_admits_its_configured_burst(self):
        selector = PeakAdmission(DetectorConfig(token_capacity=3, starting_tokens=3))
        counts = [len(selector.offer(peak(str(i), 280 + i * 5, 300 + i * 5))) for i in range(4)]
        self.assertEqual(counts, [1, 1, 1, 0])

    def test_rate_gate_uses_recent_arrival_rate_and_keeps_rejected_ranks(self):
        selector = PeakAdmission(DetectorConfig(percentile_basis="peak_rate", token_capacity=None))
        self.assertTrue(selector.offer(peak("first", 300, 315, rank=20)))
        self.assertEqual(selector.offer(peak("low", 335, 350, rank=3)), [])
        self.assertEqual(len(selector.recent_ranks), 2)
        self.assertTrue(selector.offer(peak("later", 4200, 4250, rank=2)))
        self.assertEqual(len(selector.recent_ranks), 1)

    def test_sliding_windows_and_pending_admissions_survive_checkpoint(self):
        config = DetectorConfig(sliding_window=True, scale_model="std", hold_seconds=30)
        source = StreamDetector("public-test", config, connected=True)
        for i, at in enumerate((305, 307, 309, 311)):
            source.weighted_message(str(i), str(i if i < 3 else 0), 4, at, at)
        source.advance(360)
        self.assertTrue(source.admission.pending)
        resumed = StreamDetector.restore(json.loads(json.dumps(source.snapshot())))
        choices = source.advance(405)
        self.assertEqual(choices, resumed.advance(405))
        self.assertEqual(len(choices), 1)
        self.assertEqual(choices[0]["unique_chatters"], 3)

    def test_attribution_counts_each_reference_once(self):
        examples = [peak(str(i), i * 100, i * 100 + 30) for i in range(5)]
        actual = examples[:1]
        only_gap = examples[:2]
        only_cap = [examples[0], examples[2]]
        both = examples[:4]
        self.assertEqual(diagnostic_losses(examples, actual, only_gap, only_cap, both), {
            "matched": 1, "gap_or_last_end": 1, "peak_cap": 1,
            "requires_both_relaxations": 1, "no_matching_peak_after_relaxation": 1,
        })

    def test_main_moment_attribution_keeps_live_matches_and_counts_shared_peaks(self):
        chosen = [peak("live", 105, 130)]
        candidates = chosen + [peak("withheld", 215, 240)]
        reference = [peak(f"ref-{event}", event, 0) for event in (100, 116, 208, 224, 300)]
        self.assertEqual(main_moment_counts(chosen, candidates, reference), {
            "target": 5, "matched": 1, "withheld_peak": 1, "shared_peak": 2,
            "no_matching_peak": 1,
        })

    def test_acceptance_uses_unrounded_ratios(self):
        counts = {
            "precision": {"matched": 799999, "reference": 1200000},
            "top1": {"matched": 9, "target": 10},
            "top2": {"matched": 18, "target": 20},
        }
        replay = {"clips": 1000000, "clips_per_hour": 5, "feasible": True,
                  "event_to_confirmation_s": {"p95": 120}}
        result = acceptance_summary(counts, replay)
        self.assertEqual(result["precision"]["value"], 0.8)
        self.assertFalse(result["passes"])
        counts["precision"]["matched"] += 1
        self.assertTrue(acceptance_summary(counts, replay)["passes"])

    def test_records_use_debt_and_ordinary_clips_wait_for_refill(self):
        config = DetectorConfig(warmup=0, density=10, percentile_basis="off")
        selector = RecordAdmission(config, RecordRule("max", 30, 1))
        for at, rank, emitted in (
                (0, 20, 1), (1, 19, 0), (2, 20, 0), (3, 21, 1), (4, 22, 0),
                (365, 2, 0), (721, 2, 1)):
            self.assertEqual(len(selector.offer(peak(str(at), at, at, rank))), emitted)
            self.assertGreaterEqual(selector.tokens, -1)
        self.assertEqual(selector.borrowed, 1)

    def test_debt_two_is_capped_at_two(self):
        config = DetectorConfig(warmup=0, density=10, percentile_basis="off")
        selector = RecordAdmission(config, RecordRule("max", 30, 2))
        chosen = [selector.offer(peak(str(at), at, at, rank=at + 1)) for at in range(4)]
        self.assertEqual([len(clips) for clips in chosen], [1, 1, 1, 0])
        self.assertEqual(selector.borrowed, 2)
        self.assertGreaterEqual(selector.tokens, -2)

    def test_record_spends_only_at_the_original_decision_time(self):
        config = DetectorConfig(warmup=0, density=10, percentile_basis="off", hold_seconds=30)
        selector = RecordAdmission(config, RecordRule("max", 30, 1))
        chosen = admit([peak("ordinary", 0, 0, rank=20),
                        peak("record", 35, 40, rank=21)], config, 100, selector=selector)
        self.assertEqual([(item["candidate_id"], item["confirmed_at"]) for item in chosen],
                         [("ordinary", 30), ("record", 70)])
        self.assertEqual(selector.borrowed, 1)

    def test_record_horizon_and_percentile_use_only_prior_peaks(self):
        config = DetectorConfig(warmup=0, token_capacity=None, percentile_basis="off")
        short, long = (RecordAdmission(config, RecordRule("max", length, 1))
                       for length in (30, 60))
        percentile = RecordAdmission(config, RecordRule("p98", 60, 1))
        for selector in (short, long, percentile):
            self.assertFalse(selector.offer(peak("first", 0, 0, 100))[0]["record_peak"])
            for at in range(1, 50):
                selector.offer(peak(str(at), at * 38, at * 38, rank=10))
        other = peak("other", 2000, 2000, rank=11)
        self.assertTrue(short.offer(other)[0]["record_peak"])
        self.assertFalse(long.offer(other)[0]["record_peak"])
        self.assertTrue(percentile.offer(other)[0]["record_peak"])

    def test_paired_top_misses_count_swaps_even_when_total_is_unchanged(self):
        baseline = {"matched": {0}, "withheld_peak": {1}}
        changed = {"matched": {1}}
        self.assertEqual(paired_positions(baseline, changed), {
            "recovered_withheld": 1, "recovered_other": 0, "new_misses": 1,
        })


if __name__ == "__main__":
    unittest.main()
