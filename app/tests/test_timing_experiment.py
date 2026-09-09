import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from timing_experiment import (
    parse_hls_media_playlist, resolve_review_choices, review_metrics,
    same_duration_bounds, select_blind_candidates,
    select_blind_candidates_from_db, select_hls_fragments,
)


class TimingExperimentTests(unittest.TestCase):
    def test_hls_selection_downloads_only_requested_fragments_with_guards(self):
        playlist = """#EXTM3U
#EXT-X-TARGETDURATION:10
#EXT-X-MAP:URI="init.mp4"
#EXTINF:10.0,
segment-0.ts
#EXTINF:9.5,
segment-1.ts
#EXTINF:10.5,
segment-2.ts
#EXTINF:10.0,
segment-3.ts
#EXTINF:10.0,
segment-4.ts
"""
        segments = parse_hls_media_playlist(
            playlist, "https://media.example/vod/index.m3u8",
        )
        chosen, source_start, source_end = select_hls_fragments(segments, 21, 33)
        self.assertEqual([item["url"].rsplit("/", 1)[-1] for item in chosen], [
            "segment-1.ts", "segment-2.ts", "segment-3.ts", "segment-4.ts",
        ])
        self.assertTrue(all(item["init_url"].endswith("/init.mp4") for item in chosen))
        self.assertEqual((source_start, source_end), (10.0, 50.0))

    def test_equal_duration_is_preserved_when_proposal_is_shorter(self):
        baseline, proposal = same_duration_bounds((20, 60), (30, 55), (0, 90))
        self.assertEqual(baseline, (20, 60))
        self.assertEqual(proposal, (30, 70))

    def test_selection_is_deterministic_diverse_and_excludes_known(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for vod in ("1", "2", "3"):
                target = root/"vods"/vod
                target.mkdir(parents=True)
                values = [{"candidate_id": f"{vod}-{i}", "clip_start": i, "clip_end": i+10}
                          for i in range(4)]
                (target/"enriched_40.json").write_text(json.dumps(values))
            first = select_blind_candidates(root, 6, {"1-0"})
            second = select_blind_candidates(root, 6, {"1-0"})
            self.assertEqual(first, second)
            self.assertEqual({item["vod_id"] for item in first}, {"1", "2", "3"})
            self.assertNotIn("1-0", {item["candidate_id"] for item in first})

    def test_acceptance_gate_uses_only_changed_cases(self):
        cases = [{"case_id": str(i), "status": "ready_for_review", "changed": True}
                 for i in range(10)]
        cases.append({"case_id": "same-window", "status": "ready_for_review", "changed": False})
        reviews = [
            {"case_id": str(i), "preferred": "new" if i < 7 else "baseline" if i == 7 else "same"}
            for i in range(10)
        ]
        self.assertTrue(review_metrics(cases, reviews)["accepted"])
        reviews[0].update(cohort="known_control", important_event_lost=True)
        self.assertFalse(review_metrics(cases, reviews)["accepted"])

    def test_blind_letters_are_resolved_only_for_summary(self):
        cases = [{"case_id": "x", "cohort": "blind_new",
                  "review_mapping": {"A": "new", "B": "baseline"}}]
        resolved = resolve_review_choices(cases, [{"case_id": "x", "choice": "A"}])
        self.assertEqual(resolved[0]["preferred"], "new")

    def test_db_selection_uses_latest_run_and_prior_exclusions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"candidates.sqlite3"
            connection = sqlite3.connect(path)
            connection.executescript("""
                CREATE TABLE candidate_runs (
                    run_id TEXT PRIMARY KEY, vod_id TEXT, started_at TEXT, status TEXT
                );
                CREATE TABLE candidates (
                    run_id TEXT, candidate_id TEXT, features_json TEXT
                );
            """)
            runs = [
                ("old", "vod-1", "2026-01-01", "ok"),
                ("new-1", "vod-1", "2026-01-02", "ok"),
                ("new-2", "vod-2", "2026-01-02", "ok"),
            ]
            connection.executemany(
                "INSERT INTO candidate_runs VALUES (?, ?, ?, ?)", runs,
            )
            for run_id, candidate_id in (
                    ("old", "old-only"), ("new-1", "skip-me"),
                    ("new-1", "fresh-1"), ("new-2", "fresh-2")):
                features = {"candidate_id": candidate_id, "clip_start": 10,
                            "clip_end": 30, "event_seconds": 20}
                connection.execute(
                    "INSERT INTO candidates VALUES (?, ?, ?)",
                    (run_id, candidate_id, json.dumps(features)),
                )
            connection.commit()
            connection.close()
            selected = select_blind_candidates_from_db(
                path, count=2, excluded_ids={"skip-me"},
                vod_ids={"vod-1", "vod-2"},
            )
            self.assertEqual({item["candidate_id"] for item in selected},
                             {"fresh-1", "fresh-2"})


if __name__ == "__main__":
    unittest.main()
