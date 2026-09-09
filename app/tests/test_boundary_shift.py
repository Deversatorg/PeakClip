import sys
from pathlib import Path
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from boundary_shift import locate
from media_timing import TIMING_VERSION


class ShiftTests(unittest.TestCase):
    def fixture(self):
        context = {"analysis_window": {"start": 0, "end": 90}, "media_status": "ok",
                   "media_timing": {"version": TIMING_VERSION, "kind": "audio", "duration": 90,
                                    "requested_start": 0, "requested_end": 90},
                   "transcript": [{"start": 10, "end": 20}, {"start": 55, "end": 57}]}
        samples = np.ones(90*16000)
        samples[55*16000:57*16000] *= 4
        return {"clip_start": 10, "clip_end": 70}, context, samples

    def test_independent_late_anchor(self):
        candidate, context, audio = self.fixture()
        result = locate(candidate, context, (0, 40), audio)
        self.assertEqual(result["status"], "shift_for_review")
        self.assertEqual((result["shift"]["start"], result["shift"]["end"]), (43, 73))
        self.assertFalse(result["semantic_event_verified"])

    def test_speech_return_without_energy_change_is_not_enough(self):
        candidate, context, audio = self.fixture()
        audio[:] = 1
        self.assertEqual(locate(candidate, context, (0, 40), audio)["status"], "no_supported_late_anchor")

    def test_short_region_is_not_shifted(self):
        candidate, context, audio = self.fixture()
        candidate["clip_end"] = 40
        self.assertEqual(locate(candidate, context, (0, 40), audio)["status"], "not_eligible")

    def test_event_outside_region_is_not_borrowed(self):
        candidate, context, audio = self.fixture()
        candidate["clip_end"] = 52
        self.assertIsNone(locate(candidate, context, (0, 40), audio)["shift"])

    def test_corrupt_audio_rejected(self):
        candidate, context, audio = self.fixture()
        with self.assertRaises(ValueError):
            locate(candidate, context, (0, 40), audio[:-1])

    def test_quality_labels_cannot_choose_anchor(self):
        candidate, context, audio = self.fixture()
        first = locate(candidate, context, (0, 40), audio)
        candidate.update(candidate_id="043", reference_start=60, grade=3)
        self.assertEqual(first, locate(candidate, context, (0, 40), audio))


if __name__ == "__main__":
    unittest.main()
