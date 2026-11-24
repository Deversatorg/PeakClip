import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

# Ensure app/src is on sys.path
SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from utils import extract_vod_id
from youtube_analyzer import (
    fetch_youtube_metadata,
    get_sequential_moments,
    _extract_chapter_moments,
    _extract_uniform_moments,
    get_heatmap_moments,
)


class TestYouTubeAnalyzer(unittest.TestCase):
    @patch("youtube_analyzer.subprocess.run")
    def test_metadata_fetch_has_network_deadline(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            stdout='{"id":"dQw4w9WgXcQ","duration":120}')
        fetched = fetch_youtube_metadata("https://youtu.be/dQw4w9WgXcQ",
                                         use_cache=False)
        self.assertEqual(fetched["duration"], 120)
        self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 120)

    @patch("youtube_analyzer.fetch_youtube_metadata")
    def test_heatmap_without_duration_stops_before_candidates(self, mock_fetch):
        mock_fetch.return_value = {
            "title": "No duration", "duration": None,
            "heatmap": [{"start_time": 0, "end_time": 10, "value": 1}],
        }
        with self.assertRaisesRegex(RuntimeError, "длительность"):
            get_heatmap_moments("https://youtube.com/watch?v=abcdefghijk")

    @patch("youtube_analyzer.fetch_youtube_metadata")
    def test_peak_at_window_end_keeps_full_clip(self, mock_fetch):
        heatmap = [{"start_time": second, "end_time": second + 10,
                    "value": 10 if second == 60 else 1}
                   for second in (40, 50, 60, 80)]
        mock_fetch.return_value = {"duration": 90, "heatmap": heatmap}
        clipped = get_heatmap_moments("https://youtube.com/watch?v=abcdefghijk",
                                      top_k=1, max_duration=30,
                                      ignore_start=10, ignore_end=20)
        self.assertEqual((clipped[0]["clip_start"], clipped[0]["clip_end"]), (40, 70))

        heatmap[-1]["value"] = 20
        mock_fetch.return_value = {"duration": 90, "heatmap": heatmap}
        whole = get_heatmap_moments("https://youtube.com/watch?v=abcdefghijk",
                                    top_k=1, max_duration=30,
                                    ignore_start=0, ignore_end=0)
        self.assertEqual((whole[0]["clip_start"], whole[0]["clip_end"]), (60, 90))

    @patch("youtube_analyzer.fetch_youtube_metadata")
    def test_zero_duration_heatmap_has_no_end_bound(self, mock_fetch):
        mock_fetch.return_value = {"duration": 0, "heatmap": [
            {"start_time": 80, "end_time": 90, "value": 10}]}
        moments = get_heatmap_moments("https://youtube.com/watch?v=abcdefghijk",
                                      top_k=1, max_duration=30,
                                      ignore_start=10, ignore_end=0)
        self.assertEqual((moments[0]["clip_start"], moments[0]["clip_end"]), (79, 109))

    @patch("youtube_analyzer.fetch_youtube_metadata")
    def test_flat_heatmap_gives_finite_json(self, mock_fetch):
        # Плоская карта: разброс нулевой, прежде z был 0/0 = NaN, и такой
        # результат не принимали ни JSONResponse, ни JSONB.
        mock_fetch.return_value = {"duration": 600, "heatmap": [
            {"start_time": second, "end_time": second + 60, "value": 0.5}
            for second in range(0, 600, 60)]}
        moments = get_heatmap_moments("https://youtube.com/watch?v=abcdefghijk",
                                      top_k=3, max_duration=30, pool_size=6)
        self.assertTrue(moments)
        json.dumps(moments, allow_nan=False)
        self.assertTrue(all(moment["z"] == 0.0 for moment in moments))

        # Без длительности доля позиции не определена: None, а не NaN.
        mock_fetch.return_value = {"duration": 0, "heatmap": [
            {"start_time": 80, "end_time": 90, "value": 10}]}
        moments = get_heatmap_moments("https://youtube.com/watch?v=abcdefghijk",
                                      top_k=1, max_duration=30, ignore_start=10)
        json.dumps(moments, allow_nan=False)
        self.assertIsNone(moments[0]["replay"]["position_ratio"])

    def test_extract_vod_id_youtube_formats(self):
        cases = [
            ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://youtube.com/watch?v=dQw4w9WgXcQ&t=42s", "dQw4w9WgXcQ"),
            ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://youtu.be/dQw4w9WgXcQ?t=10", "dQw4w9WgXcQ"),
            ("https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://www.twitch.tv/videos/123456789", "123456789"),
        ]
        for url, expected in cases:
            with self.subTest(url=url):
                self.assertEqual(extract_vod_id(url), expected)

    def test_get_sequential_moments_bounded(self):
        # 3 clips of 30s starting at 10s on a 75s video:
        # Clip 1: [10, 40]
        # Clip 2: [40, 70]
        # Clip 3: [70, 75] (capped at total_duration=75)
        # Clip 4 would start at 75 -> omitted
        moments = get_sequential_moments(start_time_seconds=10, clip_duration_seconds=30, num_clips=4, total_duration=75)
        self.assertEqual(len(moments), 3)
        self.assertEqual(moments[0]['clip_start'], 10)
        self.assertEqual(moments[0]['clip_end'], 40)
        self.assertEqual(moments[1]['clip_start'], 40)
        self.assertEqual(moments[1]['clip_end'], 70)
        self.assertEqual(moments[2]['clip_start'], 70)
        self.assertEqual(moments[2]['clip_end'], 75)

    def test_chapter_fallback(self):
        chapters = [
            {"start_time": 0, "end_time": 60, "title": "Intro"},
            {"start_time": 60, "end_time": 180, "title": "Main Fight"},
            {"start_time": 180, "end_time": 300, "title": "Climax"},
            {"start_time": 300, "end_time": 360, "title": "Outro"},
        ]
        moments = _extract_chapter_moments(
            chapters, duration=360, top_k=2, max_duration=45, ignore_start=30, ignore_end=30
        )
        self.assertLessEqual(len(moments), 2)
        # Verify intro (< 30s) and outro (> 330s) are filtered out
        for m in moments:
            self.assertGreaterEqual(m['clip_start'], 30)
            self.assertLessEqual(m['clip_end'], 330)
            self.assertIn('chapter_title', m)

    def test_chapters_outside_requested_window_are_not_used(self):
        chapters = [{"start_time": 0, "end_time": 60, "title": "Intro"},
                    {"start_time": 240, "end_time": 300, "title": "Outro"}]
        moments = _extract_chapter_moments(
            chapters, duration=300, top_k=2, max_duration=30,
            ignore_start=100, ignore_end=100)
        self.assertEqual(moments, [])

    def test_uniform_fallback(self):
        moments = _extract_uniform_moments(
            duration=300, top_k=5, max_duration=30, ignore_start=20, ignore_end=20
        )
        self.assertEqual(len(moments), 5)
        for i, m in enumerate(moments):
            self.assertGreaterEqual(m['clip_start'], 20)
            self.assertLessEqual(m['clip_end'], 280)
            if i > 0:
                self.assertGreater(m['clip_start'], moments[i-1]['clip_start'])

    @patch("youtube_analyzer.fetch_youtube_metadata")
    def test_heatmap_peak_detection_and_plots(self, mock_fetch):
        # Create synthetic heatmap:
        # Spike at 0s (should be ignored due to effective_ignore_start)
        # Real peak at 120s
        # Real peak at 300s
        # Outro spike at 580s (duration 600)
        heatmap_data = []
        for t in range(0, 600, 10):
            val = 0.1
            if t == 0 or t == 10:
                val = 0.9  # Initial intro spike
            elif t == 120:
                val = 0.8  # Peak 1
            elif t == 300:
                val = 0.85 # Peak 2
            elif t == 590:
                val = 0.7  # Outro
            heatmap_data.append({
                "start_time": t,
                "end_time": t + 10,
                "value": val
            })

        mock_fetch.return_value = {
            "id": "test_video",
            "title": "Synthetic Test Video",
            "duration": 600,
            "heatmap": heatmap_data,
            "chapters": [
                {"start_time": 100, "end_time": 200, "title": "Boss Battle"},
                {"start_time": 250, "end_time": 350, "title": "Epic Escape"}
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            moments = get_heatmap_moments(
                url="https://www.youtube.com/watch?v=test_video",
                top_k=2,
                max_duration=30,
                ignore_start=20,
                ignore_end=30,
                output_dir=tmpdir,
                use_cache=False
            )

            self.assertEqual(len(moments), 2)
            # The initial spike at t=0, 10 must NOT be selected
            for m in moments:
                self.assertGreaterEqual(m['event_seconds'], 20)

            # Both output plots should be generated
            engagement_plot = os.path.join(tmpdir, "engagement_plot.png")
            heatmap_plot = os.path.join(tmpdir, "heatmap_plot.png")
            self.assertTrue(os.path.exists(engagement_plot), "engagement_plot.png must exist for web UI")
            self.assertTrue(os.path.exists(heatmap_plot), "heatmap_plot.png must exist for compatibility")

            # Verify chapter matching
            chapter_titles = [m.get('chapter_title') for m in moments if m.get('chapter_title')]
            self.assertTrue(any("Boss Battle" in t or "Epic Escape" in t for t in chapter_titles))


if __name__ == "__main__":
    unittest.main()
