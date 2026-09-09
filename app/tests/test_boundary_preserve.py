import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from boundary_preserve import propose
from media_timing import TIMING_VERSION


def context(segments=()):
    return {"analysis_window": {"start": 0, "end": 90}, "media_status": "ok",
            "media_timing": {"version": TIMING_VERSION, "kind": "audio", "duration": 90,
                             "requested_start": 0, "requested_end": 90},
            "transcript": [{"start": a, "end": b} for a, b in segments]}


class PreserveTests(unittest.TestCase):
    def test_finishes_run_without_deleting_start(self):
        result = propose({}, context([(35, 43), (43.2, 45)]), (10, 40))
        self.assertEqual((result["start"], result["end"]), (10, 45.2))

    def test_long_clip_abstains_instead_of_sliding(self):
        result = propose({}, context([(39, 44)]), (0, 40))
        self.assertEqual((result["start"], result["end"]), (0, 40))
        self.assertIn("tail_length_conflict", result["risks"])

    def test_start_can_only_move_back(self):
        result = propose({}, context([(9, 12)]), (10, 35))
        self.assertEqual(result["start"], 8.9)

    def test_silence_does_not_authorize_later_conversation(self):
        result = propose({}, context([(10, 12), (50, 65)]), (10, 35))
        self.assertFalse(result["changed"])

    def test_short_nonverbal_tail_is_flagged(self):
        result = propose({"clip_end": 30}, context([(20, 29.9), (33, 36)]), (10, 30))
        self.assertEqual(result["end"], 36.2)
        self.assertIn("nonverbal_tail_needs_review", result["risks"])

    def test_excessively_long_run_is_not_cut_arbitrarily(self):
        result = propose({}, context([(20, 60)]), (10, 30))
        self.assertEqual(result["end"], 30)
        self.assertIn("tail_length_conflict", result["risks"])

    def test_no_speech_and_missing_asr_are_different(self):
        data = context()
        data["media_status"] = "no_speech"
        self.assertIn("no_speech_cannot_locate_visual_event", propose({}, data, (10, 30))["risks"])
        data["media_status"] = "asr_error"
        with self.assertRaises(ValueError):
            propose({}, data, (10, 30))

    def test_labels_and_ids_do_not_select_bounds(self):
        data = context([(20, 35)])
        self.assertEqual(propose({}, data, (10, 30)),
                         propose({"candidate_id": "031", "grade": 3, "preferred_variant": "baseline"}, data, (10, 30)))

    def test_invalid_measured_context_is_rejected(self):
        for duration in (100, float("nan")):
            data = context()
            data["media_timing"]["duration"] = duration
            with self.assertRaises(ValueError):
                propose({}, data, (10, 30))


if __name__ == "__main__":
    unittest.main()
