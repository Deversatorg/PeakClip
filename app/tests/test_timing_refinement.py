import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from analyzer import TIMING_TRACE_VERSION
from media_timing import TIMING_VERSION
from candidate_media import attach_timing_diagnostic
from timing_refinement import refine_timing, timing_context_bounds


def context(segments=(), start=0, end=90, status="ok"):
    return {"analysis_window": {"start": start, "end": end}, "media_status": status,
            "media_timing": {"version": TIMING_VERSION, "kind": "audio", "duration": end-start,
                             "requested_start": start, "requested_end": end},
            "transcript": [{"start": a-start, "end": b-start, "text": text}
                           for a, b, text in segments]}


def trace(points):
    return {"version": TIMING_TRACE_VERSION, "clock": "chat", "stride_seconds": 5,
            "source_delay_seconds": 15, "chat_start": min(p[0] for p in points),
            "chat_end": max(p[0] for p in points)+5,
            "points": [{"chat_start": t, "chat_end": t+5, "ranking": score,
                        "coverage": 1, "known": True, "local_peak": peak}
                       for t, score, peak in points]}


class TimingRefinementTests(unittest.TestCase):
    def test_context_covers_chat_region_not_whole_vod(self):
        self.assertEqual(timing_context_bounds({"event_seconds": 465, "clip_start": 465,
                                                "clip_end": 525, "vod_duration": 10000}, 40),
                         (453, 543))
        start, end = timing_context_bounds({"event_seconds": 500, "clip_start": 300,
                                            "clip_end": 700}, 40)
        self.assertLessEqual(end-start, 100)

    def test_guest_like_late_peak_can_shift_window(self):
        candidate = {"event_seconds": 465, "clip_start": 465, "clip_end": 525,
                     "preview_start": 485, "preview_end": 525,
                     "timing_trace": trace([(480, 8, True), (500, 2, False), (515, 16, True)])}
        media = context([(455, 472, "они сейчас зайдут"), (509, 511, "Ааа!")], 453, 543)
        result = refine_timing(candidate, media, 40)
        self.assertTrue(result["selected"])
        self.assertGreaterEqual(result["start"], 485)
        self.assertLessEqual(result["start"], 500)
        self.assertGreater(result["end"], 515)
        self.assertIn(result["timing_confidence"], {"medium", "high"})

    def test_ambiguous_chat_peaks_fall_back(self):
        candidate = {"event_seconds": 30, "clip_start": 20, "clip_end": 70,
                     "preview_start": 20, "preview_end": 60,
                     "timing_trace": trace([(30, 10, True), (60, 10, True)])}
        result = refine_timing(candidate, context([(5, 80, "talk")]), 40)
        self.assertFalse(result["selected"])
        self.assertEqual((result["start"], result["end"]), (20, 60))

    def test_nearly_disjoint_window_falls_back_even_with_audio_resume(self):
        candidate = {"event_seconds": 40, "clip_start": 20, "clip_end": 60,
                     "preview_start": 20, "preview_end": 60,
                     "timing_trace": trace([(80, 20, True)])}
        media = context([(0, 40, "setup"), (70, 80, "reaction")], 0, 110)
        result = refine_timing(candidate, media, 40)
        self.assertFalse(result["selected"])
        self.assertEqual((result["start"], result["end"]), (20, 60))
        self.assertIn("insufficient_baseline_overlap", result["reason_codes"])

    def test_small_right_shift_cannot_delete_spoken_setup(self):
        candidate = {"event_seconds": 35, "clip_start": 20, "clip_end": 60,
                     "preview_start": 20, "preview_end": 60,
                     "timing_trace": trace([(45, 20, True)])}
        media = context([(20, 26, "who we mean"), (37, 40, "reaction")], 0, 90)
        result = refine_timing(candidate, media, 40)
        self.assertFalse(result["selected"])
        self.assertEqual((result["start"], result["end"]), (20, 60))
        self.assertIn("spoken_setup_would_be_lost", result["reason_codes"])

    def test_medium_signal_is_diagnostic_only(self):
        candidate = {"event_seconds": 35, "clip_start": 20, "clip_end": 60,
                     "preview_start": 20, "preview_end": 60,
                     "timing_trace": trace([(45, 20, True)])}
        result = refine_timing(candidate, context([(30, 50, "continuous talk")]), 40)
        self.assertFalse(result["selected"])
        self.assertEqual(result["safety"]["signal_confidence"], "medium")
        self.assertIn("automatic_shift_requires_high_confidence", result["reason_codes"])

    def test_high_signal_shift_over_eight_seconds_is_diagnostic_only(self):
        candidate = {"event_seconds": 40, "clip_start": 20, "clip_end": 60,
                     "preview_start": 20, "preview_end": 60,
                     "timing_trace": trace([(65, 20, True)])}
        media = context([(0, 35, "setup"), (55, 65, "reaction")], 0, 100)
        result = refine_timing(candidate, media, 40)
        self.assertFalse(result["selected"])
        self.assertGreater(result["safety"]["absolute_shift_seconds"], 8)
        self.assertEqual(result["safety"]["signal_confidence"], "high")
        self.assertIn("automatic_shift_exceeds_limit", result["reason_codes"])

    def test_missing_trace_is_explicit_safe_fallback(self):
        candidate = {"event_seconds": 30, "clip_start": 20, "clip_end": 60}
        result = refine_timing(candidate, context([(10, 50, "talk")]), 40)
        self.assertEqual(result["timing_confidence"], "low")
        self.assertIn("missing_reliable_chat_trace", result["reason_codes"])

    def test_unknown_chat_coverage_cannot_win(self):
        item = trace([(30, 4, True)])
        item["points"][0]["known"] = False
        candidate = {"event_seconds": 30, "clip_start": 20, "clip_end": 60,
                     "timing_trace": item}
        self.assertFalse(refine_timing(candidate, context(), 40)["selected"])

    def test_failed_asr_is_not_silence(self):
        candidate = {"event_seconds": 30, "clip_start": 20, "clip_end": 60,
                     "timing_trace": trace([(30, 4, True)])}
        with self.assertRaises(ValueError):
            refine_timing(candidate, context(status="asr_error"), 40)

    def test_user_limit_is_respected(self):
        candidate = {"event_seconds": 40, "clip_start": 20, "clip_end": 90,
                     "timing_trace": trace([(50, 4, True)])}
        for limit in (20, 40, 60, 120, 180):
            result = refine_timing(candidate, context([(5, 85, "talk")], 0, 140), limit)
            self.assertLessEqual(result["end"]-result["start"], limit+.001)

    def test_labels_and_reference_times_do_not_change_proposal(self):
        candidate = {"event_seconds": 30, "clip_start": 20, "clip_end": 70,
                     "timing_trace": trace([(45, 9, True)])}
        media = context([(10, 25, "setup"), (38, 42, "wow!")])
        first = refine_timing(candidate, media, 40)
        candidate.update(candidate_id="known", grade=3, reference_start=50, preferred="B")
        self.assertEqual(first, refine_timing(candidate, media, 40))

    def test_short_preview_records_missing_context_without_changing_bounds(self):
        candidate = {"event_seconds": 30, "clip_start": 20, "clip_end": 70,
                     "preview_start": 20, "preview_end": 60,
                     "timing_trace": trace([(45, 9, True)]),
                     **context([(25, 35, "setup")], 20, 60)}
        result = attach_timing_diagnostic(candidate, 40)
        self.assertEqual((result["preview_start"], result["preview_end"]), (20, 60))
        self.assertEqual(result["timing_confidence"], "low")
        self.assertEqual(result["timing_proposal"]["reason_codes"],
                         ["timing_context_not_loaded"])

    def test_wide_local_context_attaches_inert_proposal(self):
        candidate = {"event_seconds": 30, "clip_start": 20, "clip_end": 70,
                     "preview_start": 20, "preview_end": 60,
                     "timing_trace": trace([(45, 9, True)]),
                     **context([(10, 25, "setup"), (38, 42, "wow!")], 0, 90)}
        result = attach_timing_diagnostic(candidate, 40)
        self.assertIn("timing_proposal", result)
        self.assertFalse(result["timing_proposal"]["activated"])
        self.assertEqual((result["preview_start"], result["preview_end"]), (20, 60))


if __name__ == "__main__":
    unittest.main()
