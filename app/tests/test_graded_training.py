"""Acceptance: fast selection must collect graded truth, not legacy 0/2 labels."""
import copy
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

# Слепое сравнение и разметка — лабораторная часть: просим её явно.
os.environ.setdefault("PEAKCLIP_LAB", "true")

import local_mode; local_mode.enable()
import app as webapp
from api import state as api_state
import ml_training
from pydantic import ValidationError
from storage import LABEL_SCHEMA_VERSION, PeakclipStore


class GradedTrainingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = PeakclipStore(os.path.join(self.tmp.name, "graded-training.sqlite3"))
        self.create_run("new", "123", modern=True)
        self.ratings = [{"candidate_id": f"c{index}", "relevance": index,
                         "review_status": "graded", "note": f"grade {index}"}
                        for index in range(4)]
        self.ratings.append({"candidate_id": "c4", "relevance": None,
                             "review_status": "invalid", "issue_tags": ["no_audio"]})

    def create_run(self, run_id, vod_id, modern=False):
        params = {"mode": "training"}
        if modern:
            params["label_schema_version"] = LABEL_SCHEMA_VERSION
        self.store.start_run(run_id, "job", vod_id, params, "training-active-selection-v1")
        items = [{"candidate_id": f"c{i}", "time": f"0:01:{i:02d}", "event_seconds": 60 + i}
                 for i in range(5)]
        self.store.save_candidates(run_id, items, [item["candidate_id"] for item in items], [])

    def test_save_all_levels_full_weight_and_exclude_invalid_from_training(self):
        result = self.store.save_training_annotations("new", self.ratings)
        self.assertEqual(result["saved"], 5)
        self.assertEqual(self.store.training_labels("new"), [])
        records = self.store.annotations("new")
        self.assertEqual([row["relevance"] for row in records], [0, 1, 2, 3, None])
        self.assertEqual({row["sample_weight"] for row in records}, {1.0})
        self.assertEqual({row["label_schema_version"] for row in records}, {LABEL_SCHEMA_VERSION})
        self.assertEqual(records[4]["issue_tags"], ["no_audio"])
        self.assertEqual(self.store.graded_training_stats(), {
            "labels": 4, "vods": 1, "negatives": 1, "invalid": 1,
            "grades": {str(value): 1 for value in range(4)},
        })
        path = os.path.join(self.tmp.name, "graded.csv")
        self.store.export_graded_csv(path)
        rows, audit = ml_training.load_labeled_rows(path)
        self.assertEqual([row["label"] for row in rows], [0, 1, 2, 3])
        self.assertEqual({row["sample_weight"] for row in rows}, {1.0})
        self.assertEqual(audit["invalid_excluded"], 1)

    def test_upsert_between_invalid_and_grade_does_not_duplicate(self):
        self.store.save_training_annotations("new", self.ratings)
        self.ratings[0].update(relevance=None, review_status="invalid")
        self.ratings[4].update(relevance=3, review_status="graded", issue_tags=[])
        self.store.save_training_annotations("new", self.ratings)
        rows = self.store.annotations("new")
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]["review_status"], "invalid")
        self.assertIsNone(rows[0]["relevance"])
        self.assertEqual(rows[4]["relevance"], 3)
        reopened = PeakclipStore(self.store.path)
        self.assertEqual(reopened.annotations("new"), rows)
        self.assertEqual(reopened.training_annotation_state("new")["labels"], rows)

    def test_old_binary_labels_are_preserved_not_prefilled_or_promoted(self):
        self.create_run("old", "456")
        legacy = [{"candidate_id": f"c{i}", "verdict": "approve"} for i in range(5)]
        self.store.save_training_labels("old", legacy)
        before = self.store.annotations("old")
        state = self.store.training_annotation_state("old")
        self.assertEqual(state["labels"], [])
        self.assertTrue(state["legacy_labels_present"])
        self.store.save_training_annotations("new", self.ratings)
        reopened = PeakclipStore(self.store.path)
        self.assertEqual(before, reopened.annotations("old"))
        self.assertEqual({row["sample_weight"] for row in before}, {0.5})
        # Only an explicit fresh grading can upgrade that run; the raw legacy audit remains.
        reopened.save_training_annotations("old", self.ratings)
        self.assertEqual(len(reopened.training_labels("old")), 5)
        self.assertEqual({row["sample_weight"] for row in reopened.annotations("old")}, {1.0})
        with self.assertRaises(ValueError):
            reopened.save_training_labels("old", legacy)

    def test_wrong_partial_duplicate_or_binary_batch_never_changes_existing_answers(self):
        self.store.save_training_annotations("new", self.ratings)
        before = self.store.annotations("new")
        invalid_batches = [self.ratings[:-1], self.ratings + [self.ratings[0]],
                           [dict(item, candidate_id="unknown") for item in self.ratings]]
        for value in (None, -1, 4, 1.5, True, "3"):
            batch = copy.deepcopy(self.ratings)
            batch[3]["relevance"] = value
            invalid_batches.append(batch)
        batch = copy.deepcopy(self.ratings)
        batch[4]["relevance"] = 0
        invalid_batches.append(batch)
        invalid_batches.append([dict(item, verdict="approve") for item in self.ratings])
        for batch in invalid_batches:
            with self.subTest(batch=batch):
                with self.assertRaises(ValueError):
                    self.store.save_training_annotations("new", batch)
                self.assertEqual(self.store.annotations("new"), before)
        with self.assertRaises(ValueError):
            self.store.save_training_labels("new", [{"candidate_id": f"c{i}", "verdict": "approve"}
                                                     for i in range(5)])

    def test_protected_roles_are_preserved_and_cannot_be_overridden_by_input(self):
        for role in ("validation", "test", "evaluation"):
            self.store.mark_vod_role("123", role)
            malicious = [dict(item, label_source="training", sample_weight=99,
                              label_schema_version="legacy-binary-v1") for item in self.ratings]
            self.store.save_training_annotations("new", malicious)
            self.assertEqual(self.store.vod_roles()[0]["role"], role)
            self.assertEqual({row["label_source"] for row in self.store.annotations("new")},
                             {"validation" if role == "evaluation" else role})
            self.assertEqual({row["sample_weight"] for row in self.store.annotations("new")}, {1.0})
            self.assertEqual(self.store.graded_training_stats()["labels"], 0)
            path = os.path.join(self.tmp.name, "protected.csv")
            self.store.export_graded_csv(path)
            self.assertEqual(ml_training.load_labeled_rows(path)[0], [])

    def test_api_saves_and_restores_grades_with_new_payload_not_binary_api(self):
        with mock.patch("api.state._store", self.store), mock.patch.object(
            api_state, "_training_job", {"vods": [{"run_id": "new"}]},
        ):
            payload = webapp.TrainingAnnotationsRequest(ratings=self.ratings)
            response = webapp.save_training_annotations("new", payload)
            self.assertEqual(response["saved"], 5)
            self.assertEqual(response["dataset"]["invalid"], 1)
            self.assertTrue(api_state._training_job["vods"][0]["labels_submitted"])
            self.assertEqual(api_state._training_job["vods"][0]["labels"][0]["relevance"], 0)
            result = {"run_id": "new", "vod_id": "123", "output_dir": webapp.OUTPUT_DIR,
                      "status": "ok", "clips": [{"clip": f"c{i}.mp4"} for i in range(5)]}
            public = webapp._training_public_vod(result)
            self.assertTrue(public["labels_submitted"])
            self.assertEqual([row["relevance"] for row in public["labels"]], [0, 1, 2, 3, None])
            with self.assertRaises(webapp.HTTPException) as error:
                webapp.save_training_annotations("missing", payload)
            self.assertEqual(error.exception.status_code, 404)
            with self.assertRaises(webapp.HTTPException) as error:
                webapp.save_training_annotations("new", webapp.TrainingAnnotationsRequest(ratings=self.ratings[:-1]))
            self.assertEqual(error.exception.status_code, 400)

    def test_api_schema_rejects_binary_weights_and_noninteger_grades(self):
        for invalid in ({"verdict": "approve"}, {"relevance": 10}, {"relevance": 1.5},
                        {"relevance": True}, {"relevance": 3, "sample_weight": 0.5}):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                webapp.TrainingAnnotationsRequest(ratings=[{"candidate_id": "c0", **invalid}])


if __name__ == "__main__":
    unittest.main()
