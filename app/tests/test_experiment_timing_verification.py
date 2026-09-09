import sys
from pathlib import Path
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_experiment_timing import align, RATE


class AlignmentTests(unittest.TestCase):
    def test_known_offset_with_gain_and_dc_change(self):
        source = np.random.default_rng(123).normal(size=RATE*5)
        offset = 12345
        sample = source[offset:offset+RATE*2]*3+17
        seconds, similarity = align(source, sample)
        self.assertAlmostEqual(seconds, offset/RATE)
        self.assertGreater(similarity, .9999)

    def test_silence_or_oversize_is_not_evidence(self):
        with self.assertRaises(ValueError):
            align(np.ones(RATE*3), np.zeros(RATE))
        with self.assertRaises(ValueError):
            align(np.ones(RATE), np.ones(RATE*2))


if __name__ == "__main__":
    unittest.main()
