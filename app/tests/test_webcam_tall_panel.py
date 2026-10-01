"""A tall bounded webcam stays separate from people shown on the screen."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import webcam  # noqa: E402
from vertical import Geometry  # noqa: E402


class TallPanelTests(unittest.TestCase):
    def test_complete_right_panel_with_large_screen_face(self):
        rng = np.random.default_rng(119)
        frames = rng.integers(80, 100, (24, 180, 320), dtype=np.uint8)
        faces = []
        for i in range(24):
            frames[i, 18:160, 224:] = 35
            frames[i, 66:90, 258:274] = 175
            frames[i, 45:95, 125:170] = 150
            faces.append([(258, 66, 16, 24, .99), (125, 45, 45, 50, .99)])

        found, why = webcam.find_pane_detailed(frames, faces, Geometry(320, 180, 30, 6))
        self.assertIsNotNone(found, why)
        self.assertTrue(all(abs(a - b) <= 3 for a, b in zip(found.box, (224, 18, 96, 142))), found)


if __name__ == "__main__":
    unittest.main()
