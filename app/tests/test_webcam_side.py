"""Regression coverage for bordered side webcams, independent of head motion."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
import webcam
from vertical import Geometry


def scene(right=False, still=False, extra=False):
    rng = np.random.default_rng(82)
    frames = rng.integers(65, 175, (24, 180, 320), dtype=np.uint8)
    if still:
        frames[:] = frames[0]
    x = 224 if right else 0
    faces = []
    for i in range(len(frames)):
        frames[i, 55:115, x:x + 96] = 30
        fx = x + 15 + int(18 * (1 + np.sin(i / 3)))
        frames[i, 73:91, fx:fx + 16] = 180
        boxes = [(fx, 73, 16, 18, .99)] if i % 7 else []
        if extra:
            boxes.append((x + 73, 70, 12, 16, .99))
        faces.append(boxes)
    return frames, faces


class SideWebcamTests(unittest.TestCase):
    def test_side_panel_with_moving_faces_and_paused_game(self):
        for right in (False, True):
            for still in (False, True):
                for extra in (False, True):
                    with self.subTest(right=right, still=still, extra=extra):
                        frames, faces = scene(right, still, extra)
                        found, why = webcam.find_pane_detailed(frames, faces, Geometry(320, 180, 30, 6))
                        self.assertIsNotNone(found, why)
                        expected = (224 if right else 0, 55, 96, 60)
                        self.assertTrue(all(abs(a-b) <= 3 for a, b in zip(found.box, expected)), found)

    def test_continuous_scene_is_not_a_panel(self):
        frames, faces = scene()
        frames[:] = np.random.default_rng(3).integers(60, 180, frames.shape, dtype=np.uint8)
        found, _ = webcam.find_pane_detailed(frames, faces, Geometry(320, 180, 30, 6))
        self.assertIsNone(found)

    def test_transient_edges_do_not_confirm_panel(self):
        frames, faces = scene()
        frames[:18] = np.random.default_rng(11).integers(60, 180, frames[:18].shape, dtype=np.uint8)
        found, _ = webcam.find_pane_detailed(frames, faces, Geometry(320, 180, 30, 6))
        self.assertIsNone(found)

    def test_unrelated_person_outside_panel_is_rejected(self):
        frames, faces = scene()
        for boxes in faces:
            boxes.append((190, 90, 22, 25, .99))
        found, _ = webcam.find_pane_detailed(frames, faces, Geometry(320, 180, 30, 6))
        self.assertIsNone(found)


if __name__ == '__main__':
    unittest.main()
