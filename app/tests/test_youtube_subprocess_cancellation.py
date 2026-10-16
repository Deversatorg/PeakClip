import os
import sys
import unittest
from contextlib import nullcontext
from unittest.mock import patch

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import youtube_analyzer
import youtube_captions


class TestYouTubeSubprocessCancellation(unittest.TestCase):
    def test_metadata_subprocess_uses_cancellable_runner(self):
        with patch("youtube_analyzer.progress.run_cancellable",
                   side_effect=InterruptedError("cancelled")) as run:
            with self.assertRaises(InterruptedError):
                youtube_analyzer.fetch_youtube_metadata(
                    "https://youtu.be/dQw4w9WgXcQ", use_cache=False)
        self.assertEqual(run.call_args.kwargs["timeout"], 120)

    def test_heatmap_metadata_cancellation_is_not_an_empty_result(self):
        with patch.object(youtube_analyzer, "fetch_youtube_metadata",
                          side_effect=InterruptedError("cancelled")):
            with self.assertRaises(InterruptedError):
                youtube_analyzer.get_heatmap_moments(
                    "https://youtu.be/dQw4w9WgXcQ")

    def test_cancellation_propagates_from_caption_info_fetch(self):
        with patch("youtube_captions.progress.run_cancellable",
                   side_effect=InterruptedError("cancelled")) as run:
            with self.assertRaises(InterruptedError):
                youtube_captions.fetch_info("https://youtu.be/dQw4w9WgXcQ")
        self.assertEqual(run.call_args.kwargs["timeout"], 60)

    def test_cancellation_propagates_from_caption_listing(self):
        with patch("youtube_captions.progress.run_cancellable",
                   side_effect=InterruptedError("cancelled")):
            with self.assertRaises(InterruptedError):
                youtube_captions.fetch_captions("https://youtu.be/dQw4w9WgXcQ")

    def test_cancellation_propagates_from_caption_download_fallback(self):
        info = {"language": "en", "subtitles": {},
                "automatic_captions": {"en": [{"url": "https://example.test/captions"}]}}
        with patch("youtube_captions._fetch_json3", side_effect=OSError("429")), \
                patch("youtube_captions.tempfile.TemporaryDirectory",
                      return_value=nullcontext("temporary")), \
                patch("youtube_captions.progress.run_cancellable",
                      side_effect=InterruptedError("cancelled")):
            with self.assertRaises(InterruptedError):
                youtube_captions.fetch_captions(
                    "https://youtu.be/dQw4w9WgXcQ", info=info)


if __name__ == "__main__":
    unittest.main()
