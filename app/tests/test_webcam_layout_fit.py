"""The webcam fills the upper zone without geometric distortion."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import vertical  # noqa: E402
import webcam  # noqa: E402


class WebcamLayoutFitTests(unittest.TestCase):
    def test_tall_webcam_preserves_width_and_keeps_streamer_in_frame(self):
        geom = vertical.Geometry(1920, 1080, 60, 40)
        crop = vertical.crop_geometry(geom)
        detected = webcam.Webcam((1464, 108, 456, 592), "right-center", 1.0)
        layout = vertical.layout_geometry(crop, detected, geom, face_centre=(1736, 362))
        self.assertEqual(layout.pane_crop, (1464, 180, 456, 406))
        self.assertEqual(layout.top_h, 960)
        self.assertEqual(layout.bottom_h, 960)

        graph = vertical.build_layout_filter(layout)
        self.assertIn("crop=456:406:1464:180", graph)
        self.assertIn("scale=1080:960:flags=lanczos[top]", graph)
        self.assertNotIn("pad=", graph)
        self.assertNotIn("[panebg]", graph)

    def test_wide_webcam_preserves_height(self):
        geom = vertical.Geometry(1920, 1080, 60, 40)
        crop = vertical.crop_geometry(geom)
        detected = webcam.Webcam((0, 0, 840, 360), "top-left", .9)
        layout = vertical.layout_geometry(crop, detected, geom)
        self.assertEqual(layout.pane_crop, (218, 0, 404, 360))
        self.assertEqual(layout.top_h, 960)


if __name__ == "__main__":
    unittest.main()
