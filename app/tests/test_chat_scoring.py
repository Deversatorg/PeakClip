"""Stage 0 packet-scoring signatures for synthetic chat with coverage gaps."""

import hashlib
import json
import math
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

os.environ.setdefault("MPLBACKEND", "Agg")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import analyzer

FIXTURE = Path(__file__).with_name("fixtures") / "chat_scoring_stage0.json"


def synthetic_chat():
    messages = []
    for at in range(7, 411, 5):
        for author in range(2 + at % 3):
            messages.append({"t": at + 0.125, "uid": f"user{author}", "text": "plain"})
    for start, size, reaction in ((43, 9, "KEKW 😂"), (161, 7, "OMG"), (321, 13, "ахаха")):
        for step in range(6):
            for author in range(size):
                uid = f"burst{author}"
                at = start + step * 2 + author / 100
                messages.append({"t": at, "uid": uid, "text": "plain"})
                messages.append({"t": at + 0.01, "uid": uid, "text": reaction})
                messages.append({"t": at + 0.02, "uid": uid, "text": "plain"})
    messages.append({"t": 43.0, "uid": None, "text": "KEKW 😂"})
    return messages


def normalize(value):
    if isinstance(value, float):
        return (round(value, 8) or 0.0) if math.isfinite(value) else None
    if isinstance(value, list):
        return [normalize(item) for item in value]
    if isinstance(value, dict):
        return {name: normalize(item) for name, item in value.items()}
    return value


def fingerprint(value):
    payload = json.dumps(normalize(value), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def scoring_signatures(directory):
    rows = synthetic_chat()
    intervals = [(0, 86.5), (102, 181.25), (192.5, 226), (304, 420)]
    cache = SimpleNamespace(messages={}, intervals=intervals)
    signatures = {}
    for width in (5, 15):
        scores = analyzer.score_windows(rows, intervals, 420, 7, window_seconds=width,
                                        reaction_weight=3.75)
        timing = analyzer.score_windows(rows, intervals, 420, 7, window_seconds=5,
                                        reaction_weight=3.75)
        try:
            peaks = analyzer.finish_chat_analysis("synthetic", 420, cache, scores, timing, 4,
                                                  width, 15, 180, "spike", directory, 0)
        finally:
            analyzer.plt.close("all")
        signatures[str(width)] = {
            "grid": fingerprint(scores["coverage"].index.total_seconds().tolist()),
            "scores": {name: fingerprint(series.tolist()) for name, series in scores.items()},
            "candidate_count": len(peaks),
            "candidates": fingerprint(peaks),
        }
    return signatures


class ChatScoringTests(unittest.TestCase):
    def test_vod_window_scores_and_candidates_match_stage0(self):
        expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
        with TemporaryDirectory() as directory:
            actual = scoring_signatures(directory)
        self.assertTrue(all(case["candidate_count"] >= 2 for case in actual.values()))
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
