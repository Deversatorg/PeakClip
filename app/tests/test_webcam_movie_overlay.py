"""A bordered streamer camera can coexist with faces in the watched video."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import webcam  # noqa: E402
from vertical import Geometry  # noqa: E402


def movie_with_camera(*, pane_frames=24):
    rng = np.random.default_rng(170)
    frames = rng.integers(90, 110, (24, 270, 480), dtype=np.uint8)
    faces = []
    for i in range(24):
        if i < pane_frames:
            frames[i, 67:, 379:] = 35
            y = 88 + int(38 * np.sin(i / 4))
            frames[i, y:y + 20, 424:444] = 180
        else:
            y = 88 + int(38 * np.sin(i / 4))
        faces.append([(175, 70, 130, 130, .99), (424, y, 20, 20, .99)])
    return frames, faces


class MovieOverlayTests(unittest.TestCase):
    def test_bottom_right_camera_with_movie_face(self):
        frames, faces = movie_with_camera()
        found, why = webcam.find_pane_detailed(frames, faces, Geometry(480, 270, 30, 12))
        self.assertIsNotNone(found, why)
        self.assertTrue(all(abs(a - b) <= 3 for a, b in zip(found.box, (379, 67, 101, 203))))

    def test_missing_or_transient_seams_do_not_confirm_camera(self):
        for count in (0, 4):
            with self.subTest(pane_frames=count):
                frames, faces = movie_with_camera(pane_frames=count)
                found, _ = webcam.find_pane_detailed(frames, faces, Geometry(480, 270, 30, 12))
                self.assertIsNone(found)


if __name__ == "__main__":
    unittest.main()
