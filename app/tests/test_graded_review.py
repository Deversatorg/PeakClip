"""Acceptance tests for blind full-pool review and graded v3 truth."""
from __future__ import annotations

import csv
import json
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
import ml_training
import model_comparison
from cache_consolidation import apply_consolidation, consolidation_plan
from graded_evaluation import build_review_report, ranking_metrics
from ml_inference import LocalCandidateRanker
from storage import PeakclipStore


def candidate(index):
    return {
        "candidate_id": f"candidate-{index}", "vod_id": "123",
        "time": f"0:01:{index:02d}", "event_seconds": 60 + index,
        "clip_start": 50 + index, "clip_end": 80 + index,
        "rank_percentile": 1 - index / 100, "reaction_share": index / 100,
        "coverage": 0.6, "rank_score": 100 - index,
        "acoustic": {"speech_ratio": 0.4}, "transcript_text": f"текст {index}",
        "media_status": "ok",
    }


def prepared_store(path, count=4, source="validation"):
    store = PeakclipStore(path)
    store.start_run("run-1", "job-1", "123", {
        "title": "Blind", "url": "https://twitch.tv/videos/123", "max_duration": 40,
    }, "v3")
    items = [candidate(index) for index in range(count)]
    store.save_candidates(
        "run-1", items,
        [item["candidate_id"] for item in items],
        [item["candidate_id"] for item in reversed(items)],
    )
    comparison = store.create_comparison(
        "run-1", [item["candidate_id"] for item in items[:2]],
        [item["candidate_id"] for item in reversed(items[-2:])],
    )
    ids = [item["candidate_id"] for item in items]
    store.create_review_session("run-1", comparison["comparison_id"], ids, list(reversed(ids)), label_source=source)
    for item in items:
        store.save_review_preview("run-1", item["candidate_id"], {
            "candidate_id": item["candidate_id"], "clip": f"{item['candidate_id']}.mp4",
            "event_time": item["time"], "duration_s": 30,
        })
    store.finish_run("run-1", "ok")
    return store


class GradedStorageTests(unittest.TestCase):
    def test_draft_submit_invalid_and_reveal_are_reproducible(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(os.path.join(tmp, "db.sqlite3"))
            hidden = store.review_session("run-1")
            self.assertNotIn("mapping", hidden["comparison"])
            original_order = hidden["display_order"]
            store.save_review_draft("run-1", [{"candidate_id": "candidate-0", "relevance": 3}])
            self.assertEqual(store.review_session("run-1")["display_order"], original_order)
            with self.assertRaisesRegex(ValueError, "every available"):
                store.submit_review("run-1", "A", [{"candidate_id": "candidate-0", "relevance": 3}])
            ratings = [
                {"candidate_id": "candidate-0", "relevance": 3, "known_viral": True,
                 "moment_types": ["humor"]},
                {"candidate_id": "candidate-1", "relevance": 2},
                {"candidate_id": "candidate-2", "relevance": 1},
                {"candidate_id": "candidate-3", "review_status": "invalid",
                 "issue_tags": ["no_audio"]},
            ]
            submitted = store.submit_review("run-1", "A", ratings)
            self.assertIn("mapping", submitted["comparison"])
            annotations = {item["candidate_id"]: item for item in store.annotations("run-1")}
            self.assertEqual(annotations["candidate-0"]["relevance"], 3)
            self.assertIsNone(annotations["candidate-3"]["relevance"])
            self.assertEqual(annotations["candidate-3"]["issue_tags"], ["no_audio"])

    def test_failed_preview_cannot_become_negative_training_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(os.path.join(tmp, "db.sqlite3"))
            store.save_review_preview("run-1", "candidate-3", error="download failed")
            ratings = [
                {"candidate_id": f"candidate-{index}", "relevance": index}
                for index in range(4)
            ]
            with self.assertRaisesRegex(ValueError, "marked invalid"):
                store.submit_review("run-1", "tie", ratings)
            ratings[-1] = {
                "candidate_id": "candidate-3", "review_status": "invalid",
                "issue_tags": ["technical_error"],
            }
            store.submit_review("run-1", "tie", ratings)
            annotations = store.annotations("run-1")
        self.assertIsNone(annotations[-1]["relevance"])

    def test_manual_moment_distinguishes_candidate_and_ranking_miss(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(os.path.join(tmp, "db.sqlite3"))
            matched = store.save_manual_moment("run-1", {"event_seconds": 61, "relevance": 3})
            missing = store.save_manual_moment("run-1", {"event_seconds": 500, "relevance": 2})
        self.assertEqual(matched["kind"], "ranking_miss")
        self.assertEqual(missing["kind"], "candidate_miss")

    def test_graded_export_and_protected_loader(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(os.path.join(tmp, "db.sqlite3"))
            store.submit_review("run-1", "tie", [
                {"candidate_id": f"candidate-{index}", "relevance": index}
                for index in range(4)
            ])
            snapshot = os.path.join(tmp, "graded.csv")
            self.assertEqual(store.export_graded_csv(snapshot), 4)
            train_rows, audit = ml_training.load_labeled_rows(snapshot)
            protected, _ = ml_training.load_labeled_rows(snapshot, include_protected=True)
        self.assertEqual(train_rows, [])
        self.assertEqual(audit["protected_excluded"], 4)
        self.assertEqual([row["label"] for row in protected], [0, 1, 2, 3])
        self.assertTrue(all(row["label_source"] == "validation" for row in protected))

    def test_legacy_labels_migrate_to_half_weight(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "legacy.sqlite3")
            store = PeakclipStore(path)
            store.start_run("legacy", "job", "777", {}, "v1")
            items = [candidate(0), candidate(1), candidate(2)]
            store.save_candidates("legacy", items, [item["candidate_id"] for item in items], [])
            store.save_training_labels("legacy", [
                {"candidate_id": "candidate-0", "verdict": "reject"},
                {"candidate_id": "candidate-1", "verdict": "approve"},
                {"candidate_id": "candidate-2", "verdict": "skip"},
            ])
            annotations = store.annotations("legacy")
        self.assertEqual([item["relevance"] for item in annotations], [0, 2])
        self.assertTrue(all(item["sample_weight"] == 0.5 for item in annotations))


class GradedPrivacyTests(unittest.TestCase):
    def test_full_pool_request_accepts_training_role(self):
        request = webapp.ModelComparisonRequest(
            url="https://twitch.tv/videos/123", label_source="training",
        )
        self.assertEqual(request.label_source, "training")

    def test_comparison_ui_formats_structured_api_errors(self):
        from ui_sources import FRONTEND_SRC
        with open(os.path.join(FRONTEND_SRC, "comparison.js"), encoding="utf-8") as handle:
            script = handle.read()
        self.assertIn("Array.isArray(detail)", script)
        self.assertNotIn("new Error(body.detail", script)

    def test_public_api_hides_algorithms_until_submit(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(os.path.join(tmp, "db.sqlite3"))
            with mock.patch("api.state._store", store):
                hidden = webapp._review_public_payload("run-1", reveal=False)
                encoded = json.dumps(hidden)
                self.assertNotIn('"mapping"', encoded)
                self.assertNotIn('"baseline_rank"', encoded)
                self.assertNotIn('"ml_rank"', encoded)
                self.assertNotIn('"ml_score"', encoded)
                store.submit_review("run-1", "tie", [
                    {"candidate_id": f"candidate-{index}", "relevance": index}
                    for index in range(4)
                ])
                revealed = webapp._review_public_payload("run-1", reveal=True)
            self.assertIn("mapping", revealed)
            self.assertIn("baseline_rank", json.dumps(revealed))

    def test_v3_validation_reuses_previews_and_hides_mapping_until_vote(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(os.path.join(tmp, "db.sqlite3"))
            rankings = {
                f"candidate-{index}": {
                    "baseline_rank": index + 1,
                    "v3_rank": 4 - index,
                    "v3_score": index / 10,
                }
                for index in range(4)
            }
            comparison = store.create_v3_validation_comparison(
                "v3-test", "run-1", "123",
                ["candidate-0", "candidate-1"],
                ["candidate-3", "candidate-2"], rankings,
            )
            again = store.create_v3_validation_comparison(
                "v3-test", "run-1", "123",
                ["candidate-1"], ["candidate-2"], rankings,
            )
            self.assertEqual(comparison["comparison_id"], again["comparison_id"])
            hidden = store.v3_validation_comparisons("v3-test")[0]
            self.assertNotIn("mapping", hidden)
            self.assertNotIn("rankings", hidden)
            self.assertEqual(len(store.annotations()), 0)
            registry = {
                "staged_v3": {
                    "experiment_id": "v3-test", "status": "awaiting_blind_validation",
                    "numeric_gate_passed": True, "eligible_for_test": False,
                },
            }
            with mock.patch("api.state._store", store), \
                    mock.patch("api.routers.lab.read_registry", return_value=registry):
                public = webapp._v3_validation_public_payload()
            encoded = json.dumps(public)
            self.assertNotIn('"mapping"', encoded)
            self.assertNotIn('"v3_rank"', encoded)
            internal = store.v3_validation_comparisons("v3-test", reveal=True)[0]
            v3_letter = next(
                letter for letter, algorithm in internal["mapping"].items()
                if algorithm == "v3"
            )
            store.save_v3_validation_feedback(comparison["comparison_id"], v3_letter)
            revealed = store.v3_validation_comparisons("v3-test")[0]
            self.assertEqual(revealed["mapping"][v3_letter], "v3")
            self.assertIn("rankings", revealed)
            with self.assertRaisesRegex(ValueError, "already submitted"):
                store.save_v3_validation_feedback(comparison["comparison_id"], "tie")


class V3BlindGateTests(unittest.TestCase):
    @staticmethod
    def _add_comparison(store, experiment_id, vod_id):
        run_id = f"run-{vod_id}"
        store.start_run(run_id, run_id, vod_id, {"title": f"VOD {vod_id}"}, "v3")
        items = [dict(candidate(index), vod_id=vod_id) for index in range(4)]
        ids = [item["candidate_id"] for item in items]
        store.save_candidates(run_id, items, ids, list(reversed(ids)))
        old = store.create_comparison(run_id, ids[:2], ids[-2:])
        store.create_review_session(run_id, old["comparison_id"], ids, ids)
        for item in items:
            store.save_review_preview(run_id, item["candidate_id"], {
                "candidate_id": item["candidate_id"],
                "clip": f"{vod_id}-{item['candidate_id']}.mp4",
            })
        store.finish_run(run_id, "ok")
        rankings = {
            item["candidate_id"]: {
                "baseline_rank": index + 1, "v3_rank": 4 - index,
                "v3_score": index / 10,
            }
            for index, item in enumerate(items)
        }
        return store.create_v3_validation_comparison(
            experiment_id, run_id, vod_id, ids[:2], list(reversed(ids[-2:])), rankings,
        )

    def test_gate_waits_for_exact_new_votes_then_passes_two_wins_and_tie(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "db.sqlite3"))
            experiment_id = "v3-blind"
            comparisons = [
                self._add_comparison(store, experiment_id, str(100 + index))
                for index in range(3)
            ]
            model_dir = os.path.join(tmp, "ml", "graded-v3", experiment_id)
            os.makedirs(model_dir)
            with open(os.path.join(model_dir, "model.txt"), "w", encoding="utf-8") as handle:
                handle.write("model")
            with open(os.path.join(model_dir, "report.json"), "w", encoding="utf-8") as handle:
                json.dump({"status": "awaiting_blind_validation", "gate": {}}, handle)
            registry_path = os.path.join(tmp, "ml", "model_registry.json")
            with open(registry_path, "w", encoding="utf-8") as handle:
                json.dump({"staged_v3": {
                    "experiment_id": experiment_id,
                    "numeric_gate_passed": True,
                    "eligible_for_test": False,
                    "model_path": f"graded-v3/{experiment_id}/model.txt",
                }}, handle)
            for comparison in comparisons[:2]:
                internal = next(
                    item for item in store.v3_validation_comparisons(
                        experiment_id, reveal=True,
                    ) if item["comparison_id"] == comparison["comparison_id"]
                )
                v3_letter = next(
                    letter for letter, value in internal["mapping"].items()
                    if value == "v3"
                )
                store.save_v3_validation_feedback(comparison["comparison_id"], v3_letter)
            pending = ml_training.finalize_graded_v3_validation(
                store, registry_file=registry_path,
            )
            self.assertEqual(pending["status"], "awaiting_blind_validation")
            self.assertFalse(pending["eligible_for_test"])
            store.save_v3_validation_feedback(comparisons[2]["comparison_id"], "tie")
            passed = ml_training.finalize_graded_v3_validation(
                store, registry_file=registry_path,
            )
            with open(registry_path, encoding="utf-8") as handle:
                staged = json.load(handle)["staged_v3"]
        self.assertEqual(passed["status"], "ready_for_test")
        self.assertTrue(passed["eligible_for_test"])
        self.assertEqual(passed["blind_validation"]["v3_wins"], 2)
        self.assertTrue(staged["eligible_for_test"])


class FullPoolTests(unittest.TestCase):
    def test_staged_bundle_is_selected_and_one_shot_test_is_finalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(
                os.path.join(tmp, "db.sqlite3"), source="test",
            )
            with store.connect() as db:
                params = json.loads(db.execute(
                    "SELECT params_json FROM candidate_runs WHERE run_id='run-1'",
                ).fetchone()[0])
                params["model_track"] = "staged_v3"
                db.execute(
                    "UPDATE candidate_runs SET params_json=? WHERE run_id='run-1'",
                    (json.dumps(params),),
                )
            comparison = store.review_session("run-1", reveal=True)["comparison"]
            reranked_letter = next(
                letter for letter, algorithm in comparison["mapping"].items()
                if algorithm == "reranked"
            )
            store.submit_review("run-1", reranked_letter, [
                {
                    "candidate_id": f"candidate-{index}", "relevance": index,
                    "known_viral": index == 3,
                }
                for index in range(4)
            ])
            model_dir = os.path.join(tmp, "ml", "graded-v3", "experiment")
            os.makedirs(model_dir)
            model_path = os.path.join(model_dir, "model.txt")
            with open(model_path, "w", encoding="utf-8") as handle:
                handle.write("frozen")
            registry_path = os.path.join(tmp, "ml", "model_registry.json")
            registry = {
                "models": {"early": {"model_path": "active.txt"}},
                "staged_v3": {
                    "experiment_id": "v3-frozen", "eligible_for_test": True,
                    "model_path": "graded-v3/experiment/model.txt",
                    "preprocessor_path": "", "training_vod_ids": ["900"],
                    "validation_vod_ids": ml_training.DEFAULT_EVALUATION_VOD_IDS,
                    "test_vod_ids": [],
                },
            }
            with open(registry_path, "w", encoding="utf-8") as handle:
                json.dump(registry, handle)
            ranker = LocalCandidateRanker(
                ml_root=os.path.dirname(registry_path), model_track="staged_v3",
            )
            status = ranker.status("early")
            report = ml_training.finalize_graded_v3_test(
                store, "run-1", registry_file=registry_path,
            )
            with open(registry_path, encoding="utf-8") as handle:
                updated = json.load(handle)
        self.assertTrue(status["available"])
        self.assertEqual(status["experiment_id"], "v3-frozen")
        self.assertEqual(status["trained_vod_ids"], ["900"])
        self.assertTrue(report["passed"])
        self.assertEqual(updated["staged_v3"]["status"], "test_passed")
        self.assertEqual(updated["staged_v3"]["test_vod_ids"], ["123"])

    def test_v3_bundle_uses_training_text_only_and_stays_staged(self):
        class FakeBooster:
            @staticmethod
            def save_model(path):
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write("fake-lightgbm")

        class FakeModel:
            booster_ = FakeBooster()

            @staticmethod
            def predict(matrix):
                return matrix["rank_percentile"].fillna(0).to_numpy()

        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "db.sqlite3"))

            def add_vod(vod_id, source, count=4):
                run_id = f"run-{vod_id}"
                store.start_run(run_id, run_id, vod_id, {
                    "url": f"https://twitch.tv/videos/{vod_id}",
                }, "v3")
                items = []
                for index in range(count):
                    item = candidate(index)
                    item.update(vod_id=vod_id, transcript_text=f"vod {vod_id} phrase {index}")
                    items.append(item)
                store.save_candidates(
                    run_id, items, [item["candidate_id"] for item in items],
                    [item["candidate_id"] for item in reversed(items)],
                )
                comparison = store.create_comparison(
                    run_id, [item["candidate_id"] for item in items[:2]],
                    [item["candidate_id"] for item in reversed(items[-2:])],
                )
                ids = [item["candidate_id"] for item in items]
                store.create_review_session(
                    run_id, comparison["comparison_id"], ids, ids,
                    label_source=source,
                )
                revealed = store.comparison(comparison["comparison_id"], reveal=True)
                reranked_letter = next(
                    key for key, value in revealed["mapping"].items()
                    if value == "reranked"
                )
                store.submit_review(run_id, reranked_letter, [
                    {"candidate_id": item["candidate_id"], "relevance": index}
                    for index, item in enumerate(items)
                ])

            for index in range(5):
                add_vod(f"train-{index}", "training")
            for vod_id in ml_training.DEFAULT_EVALUATION_VOD_IDS:
                add_vod(vod_id, "validation")

            def fake_fit(rows, seed, numeric_names=None, include_text=False):
                preprocessor = ml_training.ContextPreprocessor(
                    numeric_names, include_text=include_text, seed=seed,
                ).fit(rows)
                return FakeModel(), preprocessor

            output = os.path.join(tmp, "graded-v3")
            registry = os.path.join(tmp, "ml", "model_registry.json")
            with mock.patch.object(ml_training, "feature_names", return_value=[
                "rank_percentile", "reaction_share", "coverage",
            ]), mock.patch.object(ml_training, "_fit_ranker", side_effect=fake_fit), \
                    mock.patch.object(ml_training, "EXPERIMENTAL_MIN_LABELS", 10):
                result = ml_training.run_graded_v3(
                    store=store, output_root=output, registry_file=registry,
                )
            with open(registry, encoding="utf-8") as handle:
                registered = json.load(handle)
            import joblib
            preprocessor = joblib.load(os.path.join(result["experiment_dir"], "preprocessor.joblib"))
        self.assertEqual(set(preprocessor.fitted_vod_ids), {f"train-{index}" for index in range(5)})
        self.assertIn("staged_v3", registered)
        self.assertNotIn("models", registered)
        self.assertEqual(result["report"]["dataset"]["validation_labels"], 12)
        self.assertEqual(result["report"]["ab"]["submitted"], 0)
        self.assertFalse(registered["staged_v3"]["eligible_for_test"])

    def test_interrupted_preview_run_resumes_only_missing_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(os.path.join(tmp, "db.sqlite3"))
            with store.connect() as db:
                db.execute(
                    "DELETE FROM review_previews WHERE run_id=? AND candidate_id=?",
                    ("run-1", "candidate-2"),
                )
            called = []

            def previews(_url, items, _folder, max_duration, on_result):
                called.extend(item["candidate_id"] for item in items)
                result = [{
                    "candidate_id": item["candidate_id"], "clip": "restored.mp4",
                    "event_time": item["time"], "duration_s": 30,
                } for item in items]
                for item, record in zip(items, result, strict=True):
                    on_result(item, record, None)
                return result

            with mock.patch.object(
                model_comparison, "create_training_previews", side_effect=previews,
            ), mock.patch.object(
                model_comparison, "acquire_run_lock", return_value="lock",
            ), mock.patch.object(model_comparison, "release_run_lock"):
                result = model_comparison.resume_model_comparison_previews(
                    "run-1", store=store,
                )
        self.assertEqual(called, ["candidate-2"])
        self.assertEqual(result["status"], "ok")

    def test_review_all_cuts_and_persists_every_candidate_once(self):
        class FakeModel:
            @staticmethod
            def status(*_args): return {"available": True, "experiment_id": "fake"}
            @staticmethod
            def has_seen(_vod): return False
            @staticmethod
            def is_evaluation_vod(_vod): return True
            @staticmethod
            def select_mode(*_args, **_kwargs): return "early"
            @staticmethod
            def rerank(items):
                return [dict(item, ml_rank=rank, ml_score=float(rank))
                        for rank, item in enumerate(reversed(items), 1)]

        def previews(_url, items, _folder, max_duration, on_result=None):
            output = []
            for item in items:
                record = {"candidate_id": item["candidate_id"], "clip": f"{item['candidate_id']}.mp4", "event_time": item["time"], "duration_s": 30}
                output.append(record)
                if on_result: on_result(item, record, None)
            return output

        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "db.sqlite3"))
            patches = [
                mock.patch.object(model_comparison, "missing_tools", return_value=[]),
                mock.patch.object(model_comparison, "comparison_output_dir", return_value=tmp),
                mock.patch.object(model_comparison, "get_vod_info", return_value=("Test", 1000)),
                mock.patch.object(model_comparison, "analyze_twitch_vod", return_value=[candidate(i) for i in range(40)]),
                mock.patch.object(model_comparison, "create_training_previews", side_effect=previews),
                mock.patch.object(model_comparison, "acquire_run_lock", return_value="lock"),
                mock.patch.object(model_comparison, "release_run_lock"),
            ]
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
                result = model_comparison.prepare_model_comparison(
                    "https://twitch.tv/videos/123", output_count=10, candidate_count=40,
                    model=FakeModel(), store=store, collect_twitch=False,
                    enrich_media=False, review_all=True, preview_callback=lambda _event: None,
                )
            session = store.review_session(result["run_id"])
        self.assertEqual(result["unique_preview_count"], 40)
        self.assertEqual(len(session["review_ids"]), 40)
        self.assertEqual(set(session["review_ids"]), set(session["display_order"]))

    def test_graded_metric_rewards_strong_order(self):
        annotations = {
            "weak": {"review_status": "graded", "relevance": 0},
            "good": {"review_status": "graded", "relevance": 2},
            "best": {"review_status": "graded", "relevance": 3, "known_viral": True},
        }
        good = ranking_metrics(annotations, ["best", "good", "weak"])
        bad = ranking_metrics(annotations, ["weak", "good", "best"])
        self.assertGreater(good["ndcg_at_5"], bad["ndcg_at_5"])
        self.assertEqual(good["recall_at_10_known_viral"], 1.0)

    def test_review_report_limits_key_disagreements(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = prepared_store(os.path.join(tmp, "db.sqlite3"), count=20)
            store.submit_review("run-1", "tie", [
                {"candidate_id": f"candidate-{index}", "relevance": index % 4}
                for index in range(20)
            ])
            report = build_review_report(store, "run-1")
        self.assertLessEqual(len(report["key_disagreements"]), 6)


class CacheConsolidationTests(unittest.TestCase):
    def test_dry_run_backup_apply_and_second_run_are_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            canonical = os.path.join(tmp, "canonical")
            secondary = os.path.join(tmp, "secondary")
            os.makedirs(canonical);os.makedirs(secondary)
            first = PeakclipStore(os.path.join(canonical, "peakclip.sqlite3"))
            second = PeakclipStore(os.path.join(secondary, "peakclip.sqlite3"))
            first.start_run("r1", "j1", "100", {}, "v1")
            second.start_run("r2", "j2", "200", {}, "v1")
            first.save_candidates("r1", [candidate(1)], ["candidate-1"], [])
            second.save_candidates("r2", [candidate(2)], ["candidate-2"], [])
            with open(os.path.join(secondary, "chat_200.json"), "w", encoding="utf-8") as handle:
                json.dump({"ok": True}, handle)
            dry = consolidation_plan(canonical, secondary)
            self.assertEqual(dry["mode"], "dry-run")
            self.assertFalse(os.path.exists(os.path.join(canonical, "backups")))
            applied = apply_consolidation(canonical, secondary)
            again = apply_consolidation(canonical, secondary)
            merged = PeakclipStore(os.path.join(canonical, "peakclip.sqlite3"))
            self.assertTrue(os.path.exists(os.path.join(applied["backup_root"], "canonical.sqlite3")))
            self.assertEqual(applied["final_counts"]["candidate_runs"], 2)
            self.assertEqual(again["final_counts"]["candidate_runs"], 2)
            self.assertEqual(len(merged.run_candidates("r2")), 1)


if __name__ == "__main__":
    unittest.main()
