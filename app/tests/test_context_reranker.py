"""Regression coverage for contextual reranking and local persistence."""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import unittest
import wave
from datetime import datetime, timedelta, timezone
from unittest import mock

import numpy as np
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

# Разметка обучения — лабораторная часть: просим её явно, до импорта приложения.
os.environ.setdefault("PEAKCLIP_LAB", "true")

import analyzer
import local_mode; local_mode.enable()
import app as webapp
from api import state as api_state
from fastapi.testclient import TestClient
from jobs import local as local_jobs
import ml_inference
import ml_training
import model_comparison
import pipeline
import training
from candidate_media import CandidateMediaCache, acoustic_features
from lore import LoreService, parse_telegram_html
from reranker import (
    HeuristicReranker,
    OffReranker,
    OllamaReranker,
    RerankContext,
    validate_editorial,
)
from storage import PeakclipStore, utc_now


def candidate(index, **overrides):
    item = {
        "candidate_id": f"candidate-{index}", "vod_id": "123", "vod_duration": 1000,
        "time": f"0:01:{index:02d}", "event_seconds": 60 + index,
        "peak_seconds": 75 + index, "clip_start": 50 + index, "clip_end": 90 + index,
        "raw_score": 10 + index, "z_score": 2 + index / 10, "z": 2 + index / 10,
        "rank_score": 20 - index, "rank_percentile": 1 - index / 30,
        "coverage": 0.6, "local_baseline": 3, "unique_chatters": 8,
        "reaction_users": 4, "reaction_share": 0.5,
    }
    item.update(overrides)
    return item


class FakeUnavailableOllama:
    def health(self):
        return {"reachable": False, "model_available": False}


class FakeOllama:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def health(self):
        return {"reachable": True, "model_available": True}

    def generate(self, *args, **kwargs):
        self.calls += 1
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


VALID_EDITORIAL = {
    "hook": .8, "payoff": .9, "standalone_clarity": .7,
    "emotional_intensity": .6, "novelty": .5, "lore_relevance": .4,
    "context_dependency": .2, "suggested_start": 55, "suggested_end": 88,
    "moment_type": "joke", "reason": "Clear setup and payoff", "title": "The mug",
}


class AnalyzerRegressionTests(unittest.TestCase):
    def test_failed_offset_is_not_marked_complete(self):
        attempted = set()
        with mock.patch.object(analyzer, "_fetch_page", return_value=None):
            analyzer._scan_offsets("1", [15], workers=1, attempted=attempted, abort_after=2)
        self.assertNotIn(15, attempted)

        with mock.patch.object(analyzer, "_fetch_page", return_value=[]):
            analyzer._scan_offsets("1", [15], workers=1, attempted=attempted, abort_after=2)
        self.assertIn(15, attempted)

    def test_non_aligned_ignore_start_keeps_real_window(self):
        raw = [
            {"t": 308, "uid": "a", "text": "KEKW"},
            {"t": 311, "uid": "b", "text": "обычный текст"},
        ]
        scored = analyzer.score_windows(raw, [(307, 322)], 360, 307, window_seconds=15)
        first = scored["scored"].iloc[0]
        self.assertGreater(first, 0)
        self.assertEqual(scored["unique_chatters"].iloc[0], 2)

    def test_candidate_id_is_stable_and_parameter_sensitive(self):
        self.assertEqual(analyzer._candidate_id("1", 90, 15),
                         analyzer._candidate_id("1", 90.0, 15))
        self.assertNotEqual(analyzer._candidate_id("1", 90, 15),
                            analyzer._candidate_id("1", 105, 15))

    def test_timing_trace_keeps_five_second_shape_and_unknown_coverage(self):
        index = analyzer.pd.to_timedelta([0, 5, 10], unit="s")
        values = [1.0, 4.0, 2.0]
        scores = {
            key: analyzer.pd.Series(values, index=index)
            for key in (
                "scored", "z_scores", "ranking", "coverage",
                "unique_chatters", "reaction_users", "reaction_share",
            )
        }
        scores["known"] = analyzer.pd.Series([True, True, False], index=index)

        trace = analyzer._timing_trace(scores, 0, 15, source_delay=15)

        self.assertEqual(trace["stride_seconds"], 5)
        self.assertEqual([point["chat_start"] for point in trace["points"]], [0, 5, 10])
        self.assertEqual([point["local_peak"] for point in trace["points"]],
                         [False, True, False])
        self.assertFalse(trace["points"][2]["known"])

    def test_legacy_candidate_trace_is_rebuilt_from_frozen_chat(self):
        raw = [
            {"t": 310, "uid": "a", "text": "обычный текст"},
            {"t": 315, "uid": "b", "text": "хахахаха"},
            {"t": 316, "uid": "c", "text": "KEKW"},
        ]
        item = candidate(
            1, event_seconds=300, peak_seconds=315,
            clip_start=295, clip_end=325, vod_duration=360,
        )
        trace = analyzer.rebuild_timing_trace(
            item, raw, [(300, 330)], duration=360, ignore_start=300,
        )
        self.assertEqual(trace["source_delay_seconds"], 15)
        self.assertEqual((trace["chat_start"], trace["chat_end"]), (310, 340))
        self.assertTrue(trace["points"])

    def test_old_cache_preserves_intervals_without_claiming_confirmed_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "chat.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"messages": [], "intervals": [[15, 20]],
                           "attempted": [15, 30]}, handle)
            cache = analyzer.ChatCache("1")
            cache.path = path
            cache.load()
            self.assertEqual(cache.intervals, [(15, 20)])
            self.assertEqual(cache.attempted, set())


class RerankerTests(unittest.TestCase):
    def test_off_preserves_order(self):
        items = [candidate(3), candidate(1), candidate(2)]
        result = OffReranker().rerank(items, RerankContext("123"))
        self.assertEqual([x["candidate_id"] for x in result],
                         [x["candidate_id"] for x in items])

    def test_heuristic_uses_documented_formula(self):
        item = candidate(1, rank_percentile=.8, reaction_share=.5, coverage=.4)
        result = HeuristicReranker().rerank([item], RerankContext("123"))[0]
        self.assertAlmostEqual(result["rerank"]["final_score"], .65 * .8 + .2 * .5 + .15 * .4)

    def test_ollama_unavailable_degrades_to_baseline(self):
        provider = OllamaReranker(FakeUnavailableOllama())
        items = [candidate(1), candidate(2)]
        result = provider.rerank(items, RerankContext("123"))
        self.assertTrue(provider.degraded)
        self.assertEqual([x["candidate_id"] for x in result],
                         [x["candidate_id"] for x in items])

    def test_invalid_json_shape_is_retried_once(self):
        client = FakeOllama([{"hook": .5}, VALID_EDITORIAL])
        item = candidate(1, analysis_window={"start": 20, "end": 100},
                         acoustic={"event_loudness_delta": 2, "energy_variance": 3,
                                   "speech_ratio": .5})
        result = OllamaReranker(client).rerank([item], RerankContext("123"))[0]
        self.assertEqual(client.calls, 2)
        self.assertEqual(result["rerank"]["provider"], "ollama")
        self.assertNotIn("fallback", result["rerank"])

    def test_numeric_scores_are_clamped(self):
        payload = dict(VALID_EDITORIAL, hook=5, payoff=-2)
        validated = validate_editorial(payload, candidate(1))
        self.assertEqual(validated["hook"], 1)
        self.assertEqual(validated["payoff"], 0)

    def test_connection_loss_during_all_candidates_degrades_to_baseline(self):
        client = FakeOllama([requests.ConnectionError("down"),
                             requests.ConnectionError("still down")])
        provider = OllamaReranker(client)
        result = provider.rerank([candidate(1)], RerankContext("123"))
        self.assertTrue(provider.degraded)
        self.assertEqual(result[0]["rerank"]["fallback"],
                         "baseline:ollama_connection_lost")

    def test_partial_ollama_failure_does_not_publish_endpoint_secret(self):
        secret_url = "https://ollama.example/api/generate?token=private-key"
        failure = requests.HTTPError(f"401 Client Error for url: {secret_url}")
        client = FakeOllama([failure, failure, VALID_EDITORIAL])
        items = [candidate(index, analysis_window={"start": 20, "end": 100})
                 for index in (1, 2)]

        result = OllamaReranker(client).rerank(items, RerankContext("123"))

        self.assertEqual(client.calls, 3)
        self.assertNotIn(secret_url, json.dumps(result))
        failed = next(item for item in result if item["candidate_id"] == "candidate-1")
        self.assertEqual(failed["rerank"]["fallback"], "heuristic")
        self.assertEqual(failed["rerank"]["error"], "ollama_request_failed")
        previous_job = dict(local_jobs._job)
        try:
            local_jobs._job.update(
                id="job-ollama-secret", status="done", lines=[], error=None,
                clips=[], result={"status": "ok", "candidates": items,
                                  "reranked": result}, feedback_submitted=True,
            )
            with TestClient(webapp.app) as browser:
                public = browser.get("/api/jobs/job-ollama-secret")
            self.assertEqual(public.status_code, 200)
            self.assertNotIn(secret_url, public.text)
        finally:
            local_jobs._job.clear()
            local_jobs._job.update(previous_job)


class MediaTests(unittest.TestCase):
    def test_acoustic_features_from_synthetic_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.wav")
            rate = 16000
            quiet = np.zeros(rate * 4, dtype=np.int16)
            x = np.arange(rate * 4) / rate
            loud = (np.sin(2 * np.pi * 440 * x) * 24000).astype(np.int16)
            samples = np.concatenate([quiet, loud, quiet])
            with wave.open(path, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(rate)
                wav.writeframes(samples.tobytes())
            features = acoustic_features(path, event_offset=6.0)
            self.assertGreater(features["event_loudness_delta"], 0)
            self.assertGreater(features["silence_ratio"], .3)
            self.assertGreaterEqual(features["silence_count"], 1)

    def test_audio_and_transcript_are_cached_by_candidate(self):
        calls = {"download": 0, "transcribe": 0}
        with tempfile.TemporaryDirectory() as tmp:
            def download(_start, _end, path):
                calls["download"] += 1
                samples = np.zeros(round(16000 * (_end-_start)), dtype=np.int16)
                with wave.open(path, "wb") as wav:
                    wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
                    wav.writeframes(samples.tobytes())

            def transcribe(_path):
                calls["transcribe"] += 1
                return [{"start": 0, "end": 1, "text": "hello", "words": []}]

            cache = CandidateMediaCache("https://twitch.tv/videos/123", "123",
                                        downloader=download, transcriber=transcribe)
            cache.root = tmp
            item = candidate(1)
            first = cache.enrich(item)
            second = cache.enrich(item)
            self.assertEqual(calls, {"download": 1, "transcribe": 1})
            self.assertEqual(first["transcript"], second["transcript"])

    def test_audio_failure_is_candidate_local(self):
        def fail(*_args):
            raise RuntimeError("offline")
        with tempfile.TemporaryDirectory() as tmp:
            cache = CandidateMediaCache("https://twitch.tv/videos/123", "123", downloader=fail)
            cache.root = tmp
            result = cache.enrich(candidate(1))
            self.assertEqual(result["media_status"], "audio_error")
            self.assertEqual(result["acoustic"], {})


class LoreAndStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = PeakclipStore(os.path.join(self.tmp.name, "test.sqlite3"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_telegram_fixture_and_incremental_dedup(self):
        fixture = os.path.join(ROOT, "tests", "fixtures", "telegram_public.html")
        with open(fixture, encoding="utf-8") as handle:
            posts = parse_telegram_html(handle.read())
        self.assertEqual([post["message_id"] for post in posts], ["101", "102"])
        service = LoreService(store=self.store, ollama=FakeUnavailableOllama())
        service.add_source("https://t.me/s/peakclip_news")
        with self.store.connect() as db:
            source_id = db.execute("SELECT id FROM lore_sources").fetchone()[0]
        self.assertEqual(len(service._save_posts(source_id, posts)), 2)
        self.assertEqual(len(service._save_posts(source_id, posts)), 0)

    def test_exact_alias_retrieval_and_expired_filter(self):
        service = LoreService(store=self.store, ollama=FakeUnavailableOllama())
        fact_id = service.add_manual_fact("Красная кружка — старый мем", entities=["кружка"])
        hits = service.retrieve("Он опять взял КРУЖКА со стола")
        self.assertEqual(hits[0]["id"], fact_id)

        expired = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        with self.store.connect() as db:
            cursor = db.execute(
                """INSERT INTO lore_facts(fact_type, description, expires_at, pinned, created_at)
                   VALUES ('event', 'истёкшее событие', ?, 0, ?)""", (expired, utc_now()))
            db.execute("INSERT INTO lore_fact_entities(fact_id, entity, alias) VALUES (?, 'old', 'old')",
                       (cursor.lastrowid,))
        self.assertFalse(any(hit["description"] == "истёкшее событие"
                             for hit in service.retrieve("old")))

    def test_comparison_is_stable_and_feedback_roundtrips(self):
        self.store.start_run("r1", "j1", "123", {}, "v1")
        first = self.store.create_comparison("r1", ["a", "b"], ["c", "d"])
        second = self.store.create_comparison("r1", ["x"], ["y"])
        self.assertEqual(first, second)
        hidden = self.store.comparison(first["comparison_id"])
        self.assertNotIn("mapping", hidden)
        revealed = self.store.save_feedback(first["comparison_id"], "A", [
            {"candidate_id": "a", "verdict": "approve", "start_delta": -2,
             "end_delta": 1, "note": "ok"}
        ])
        self.assertIn("mapping", revealed)

    def test_training_export_is_flat_and_reports_gate_stats(self):
        self.store.start_run("r2", "j2", "456", {}, "v1")
        comparison = self.store.create_comparison("r2", ["candidate-1"], ["candidate-2"])
        labeled = candidate(1)
        labeled["rerank"] = {"final_score": .8, "editorial": dict(VALID_EDITORIAL)}
        self.store.save_candidates("r2", [labeled], ["candidate-1"], ["candidate-1"])
        self.store.save_feedback(comparison["comparison_id"], "B", [{
            "candidate_id": "candidate-1", "verdict": "reject",
            "start_delta": 0, "end_delta": 0, "note": "hard negative",
        }])
        path = os.path.join(self.tmp.name, "training.csv")
        self.assertEqual(self.store.export_training_csv(path), 1)
        with open(path, encoding="utf-8-sig") as handle:
            header = handle.readline()
        self.assertIn("rank_percentile", header)
        self.assertIn("context_dependency", header)
        self.assertEqual(self.store.training_stats(), {"labels": 1, "vods": 1,
                                                       "negatives": 1})

    def test_training_page_labels_roundtrip_and_export_metadata(self):
        self.store.start_run("train-1", "job-train", "789", {"preview_count": 2},
                             "training-baseline-v1")
        items = [candidate(1), candidate(2)]
        self.store.save_candidates(
            "train-1", items, [item["candidate_id"] for item in items], [],
        )
        ratings = [
            {"candidate_id": "candidate-1", "verdict": "approve",
             "start_delta": -2, "end_delta": 1, "note": "strong payoff"},
            {"candidate_id": "candidate-2", "verdict": "reject",
             "start_delta": 0, "end_delta": 0, "note": "only chat noise"},
        ]
        self.assertEqual(self.store.save_training_labels("train-1", ratings)["saved"], 2)
        self.assertEqual(
            [row["verdict"] for row in self.store.training_labels("train-1")],
            ["approve", "reject"],
        )
        with self.assertRaises(ValueError):
            self.store.save_training_labels("train-1", ratings[:1])

        path = os.path.join(self.tmp.name, "training-page.csv")
        self.assertEqual(self.store.export_training_csv(path), 2)
        with open(path, encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual({row["label_source"] for row in rows}, {"training"})
        self.assertEqual({row["run_id"] for row in rows}, {"train-1"})
        self.assertEqual({row["note"] for row in rows},
                         {"strong payoff", "only chat noise"})
        self.assertEqual(self.store.training_stats(), {"labels": 2, "vods": 1,
                                                       "negatives": 1})


class MlTrainingTests(unittest.TestCase):
    @staticmethod
    def rows(vod_count=5):
        rows = []
        for vod_index in range(vod_count):
            for label in (0, 1):
                features = {
                    name: float(vod_index + label + feature_index / 100)
                    for feature_index, name in enumerate(ml_training.FEATURE_NAMES)
                }
                rows.append({
                    "run_id": f"run-{vod_index}",
                    "vod_id": f"vod-{vod_index}",
                    "candidate_id": f"candidate-{vod_index}-{label}",
                    "time": "0:01:00",
                    "verdict": "approve" if label else "reject",
                    "label": label,
                    "label_source": "training",
                    "baseline_rank": 1 if label else 2,
                    "note": "must not become a feature",
                    "features": features,
                })
        return rows

    def test_snapshot_loader_excludes_skip_and_manual_text(self):
        fields = [
            "run_id", "vod_id", "candidate_id", "verdict", "label_source",
            "baseline_rank", "note", "features_json", *ml_training.FEATURE_NAMES,
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "snapshot.csv")
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for index, verdict in enumerate(("approve", "reject", "skip"), 1):
                    row = {
                        "run_id": "run-1", "vod_id": "vod-1",
                        "candidate_id": f"candidate-{index}", "verdict": verdict,
                        "label_source": "training", "baseline_rank": index,
                        "note": "human explanation", "features_json": "{}",
                    }
                    row.update({name: index for name in ml_training.FEATURE_NAMES})
                    writer.writerow(row)
            rows, audit = ml_training.load_labeled_rows(path)

        self.assertEqual([row["label"] for row in rows], [1, 0])
        self.assertEqual(audit["skipped"], 1)
        self.assertNotIn("note", ml_training.FEATURE_NAMES)
        self.assertNotIn("verdict", ml_training.FEATURE_NAMES)

    def test_latest_duplicate_label_replaces_earlier_answer(self):
        fields = [
            "run_id", "vod_id", "candidate_id", "verdict", "label_source",
            "baseline_rank", "features_json", *ml_training.FEATURE_NAMES,
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "duplicates.csv")
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for run_id, verdict in (("old", "approve"), ("new", "reject")):
                    row = {
                        "run_id": run_id, "vod_id": "vod-1",
                        "candidate_id": "same-candidate", "verdict": verdict,
                        "label_source": "training", "baseline_rank": 1,
                        "features_json": "{}",
                    }
                    row.update({name: 1 for name in ml_training.FEATURE_NAMES})
                    writer.writerow(row)
            rows, audit = ml_training.load_labeled_rows(path)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["run_id"], "new")
        self.assertEqual(rows[0]["label"], 0)
        self.assertEqual(audit["duplicate_labels_replaced"], 1)

    def test_grouped_folds_never_train_on_held_out_vod(self):
        class FakeModel:
            @staticmethod
            def predict(matrix):
                return np.arange(len(matrix), dtype=float)

        rows = self.rows()
        ml_training.validate_dataset(rows, min_labels=10, min_vods=5)
        with mock.patch.object(ml_training, "_fit_ranker", return_value=FakeModel()):
            predictions, folds = ml_training.leave_one_vod_out(rows)

        self.assertEqual(len(predictions), len(rows))
        self.assertEqual(len(folds), 5)
        for fold in folds:
            self.assertNotIn(fold["held_out_vod"], fold["train_vods"])

    def test_ranking_metrics_reward_good_top_order(self):
        rows = self.rows(vod_count=1)
        rows[0]["score"] = 0.0
        rows[1]["score"] = 1.0
        metrics = ml_training.ranking_metrics(rows, "score", k=1)
        self.assertEqual(metrics["precision_at_5"], 1.0)
        self.assertEqual(metrics["recall_at_5"], 1.0)
        self.assertEqual(metrics["ndcg_at_5"], 1.0)
        self.assertEqual(metrics["mrr"], 1.0)


class ModelComparisonTests(unittest.TestCase):
    def test_registered_model_tracks_training_vods_and_reranks(self):
        class FakeBooster:
            @staticmethod
            def feature_name():
                return ml_training.FEATURE_NAMES

            @staticmethod
            def predict(matrix):
                return np.asarray([0.1, 0.9])

        with tempfile.TemporaryDirectory() as tmp:
            registry = {
                "schema_version": 1,
                "active_experiment_id": "experiment-1",
                "created_at": "2026-09-01T00:00:00+00:00",
                "model_path": "experiments/experiment-1/model.txt",
                "dataset_sha256": "abc",
                "binary_labels": 10,
                "trained_vod_ids": ["123", "456"],
                "feature_names": ml_training.FEATURE_NAMES,
                "deployment_eligible": False,
            }
            with open(
                os.path.join(tmp, "model_registry.json"),
                "w",
                encoding="utf-8",
            ) as handle:
                json.dump(registry, handle)
            ranker = ml_inference.LocalCandidateRanker(
                ml_root=tmp,
                booster=FakeBooster(),
            )
            ranked = ranker.rerank([candidate(1), candidate(2)])

        self.assertTrue(ranker.has_seen("123"))
        self.assertFalse(ranker.has_seen("999"))
        self.assertEqual(ranked[0]["candidate_id"], "candidate-2")
        self.assertEqual(ranked[0]["ml_rank"], 1)

    def test_comparison_cuts_union_once_and_flags_seen_vod(self):
        class FakeModel:
            @staticmethod
            def status():
                return {"available": True, "experiment_id": "exp"}

            @staticmethod
            def has_seen(vod_id):
                return vod_id == "123"

            @staticmethod
            def rerank(items):
                ranked = []
                for ml_rank, item in enumerate(reversed(items), 1):
                    copy = dict(item)
                    copy["ml_rank"] = ml_rank
                    copy["ml_score"] = float(100 - ml_rank)
                    ranked.append(copy)
                return ranked

        candidates = [candidate(index) for index in range(20)]
        cut_ids = []

        def fake_previews(_url, items, _output_dir, max_duration):
            self.assertEqual(max_duration, 40)
            cut_ids.extend(item["candidate_id"] for item in items)
            return [{
                "candidate_id": item["candidate_id"],
                "clip": f"{item['candidate_id']}.mp4",
                "event_time": item["time"],
                "duration_s": 30,
            } for item in items]

        with tempfile.TemporaryDirectory() as tmp:
            patches = (
                mock.patch.object(model_comparison, "missing_tools", return_value=[]),
                mock.patch.object(
                    model_comparison, "comparison_output_dir", return_value=tmp,
                ),
                mock.patch.object(
                    model_comparison, "get_vod_info", return_value=("Test", 1000),
                ),
                mock.patch.object(
                    model_comparison, "analyze_twitch_vod", return_value=candidates,
                ),
                mock.patch.object(
                    model_comparison, "create_training_previews",
                    side_effect=fake_previews,
                ),
                mock.patch.object(
                    model_comparison, "acquire_run_lock", return_value="lock",
                ),
                mock.patch.object(model_comparison, "release_run_lock"),
            )
            with patches[0], patches[1], patches[2], patches[3], patches[4], \
                    patches[5], patches[6]:
                result = model_comparison.prepare_model_comparison(
                    "https://twitch.tv/videos/123",
                    output_count=5,
                    candidate_count=20,
                    model=FakeModel(),
                    store=PeakclipStore(os.path.join(tmp, "comparison.sqlite3")),
                    collect_twitch=False,
                    enrich_media=False,
                )

        self.assertTrue(result["seen_in_training"])
        self.assertEqual(
            [item["candidate_id"] for item in result["baseline"]],
            [f"candidate-{index}" for index in range(5)],
        )
        self.assertEqual(
            [item["candidate_id"] for item in result["model_top"]],
            [f"candidate-{index}" for index in range(19, 14, -1)],
        )
        self.assertEqual(len(cut_ids), 10)
        self.assertEqual(len(cut_ids), len(set(cut_ids)))

    def test_comparison_page_explains_shared_candidate_pool(self):
        from ui_sources import page_source
        page = page_source("comparison")
        self.assertIn("/api/model-comparison/jobs", page)
        self.assertIn("Модель не сканирует видео", page)
        self.assertIn("участвовал в обучении", page)


class TrainingCollectionTests(unittest.TestCase):
    def test_rating_controls_live_only_on_training_page(self):
        from ui_sources import page_source
        main_page = page_source("main")
        training_page = page_source("training")
        self.assertNotIn("/api/training/runs/", main_page)
        self.assertNotIn("value=\"approve\"", main_page)
        self.assertIn("/api/training/runs/", training_page)
        # Ступени шкалы переехали в общий clipGrades.js, поэтому проверяются
        # сами подписи, а не то, как записан массив. Тот же словарь подключён и
        # к карточке готового клипа: оценки ложатся в одну таблицу, и «2» на
        # обоих экранах обязано значить одно.
        self.assertIn("Мимо", training_page)
        self.assertIn("Очень сильный", training_page)
        self.assertIn("Мимо", main_page)
        self.assertIn("/annotations", training_page)
        self.assertRegex(training_page, r"aspect-ratio:\s*16/9")
        self.assertIn('id="candidateCount"', training_page)
        self.assertIn("Информативный отбор", training_page)
        self.assertIn("Расхождение алгоритмов", training_page)

    def test_preview_bounds_are_readable_and_bounded(self):
        start, end = training.preview_bounds(
            candidate(1, clip_start=10, clip_end=100, event_seconds=60),
            max_duration=40,
        )
        self.assertEqual(end - start, 40)
        self.assertLess(start, 60)
        self.assertGreater(end, 60)

    def test_720p_preview_is_cached_for_identical_bounds(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            from media_timing import TIMING_VERSION, file_sha256, save_timing
            def fake_builder(_url, start, end, output, **_kwargs):
                calls.append((start, end))
                with open(output, "wb") as handle:
                    handle.write(b"0" * 2048)
                receipt = {"version": TIMING_VERSION, "requested_start": start,
                           "requested_end": end, "duration": end-start, "kind": "video",
                           "size": 2048, "sha256": file_sha256(output)}
                save_timing(output, receipt)
                return receipt

            with mock.patch.object(training, "download_exact_media", side_effect=fake_builder):
                first = training.create_training_previews(
                    "https://twitch.tv/videos/123", [candidate(1)], tmp, max_duration=40,
                )
                second = training.create_training_previews(
                    "https://twitch.tv/videos/123", [candidate(1)], tmp, max_duration=40,
                )
        self.assertEqual(len(calls), 1)
        self.assertFalse(first[0]["cached"])
        self.assertTrue(second[0]["cached"])
        self.assertEqual(second[0]["quality_height"], 720)

    def test_informative_selection_combines_two_rankings_and_disagreements(self):
        class ReverseModel:
            @staticmethod
            def status(_mode):
                return {
                    "available": True, "feature_set": "chat",
                    "signal_mode": "early", "reason": "",
                }

            @staticmethod
            def rerank(items):
                return [dict(
                    item,
                    ml_rank=rank,
                    ml_score=float(len(items) - rank),
                    model_signal_mode="early",
                    model_feature_set="chat",
                ) for rank, item in enumerate(reversed(items), 1)]

        selected, metadata = training.select_training_candidates(
            [candidate(index) for index in range(20)],
            preview_count=10,
            vod_id="123",
            model=ReverseModel(),
        )

        ids = [item["candidate_id"] for item in selected]
        self.assertEqual(len(ids), 10)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids[:3], ["candidate-0", "candidate-1", "candidate-2"])
        self.assertEqual(ids[3:6], ["candidate-19", "candidate-18", "candidate-17"])
        self.assertEqual(metadata["pool_count"], 20)
        self.assertEqual(metadata["reason_counts"]["heuristic_top"], 3)
        self.assertEqual(metadata["reason_counts"]["model_top"], 3)
        self.assertEqual(metadata["reason_counts"]["rank_disagreement"], 4)

    def test_informative_selection_falls_back_without_model(self):
        class MissingModel:
            @staticmethod
            def status(_mode):
                return {"available": False, "reason": "not installed"}

        selected, metadata = training.select_training_candidates(
            [candidate(index) for index in range(20)],
            preview_count=8,
            model=MissingModel(),
        )

        self.assertEqual(len(selected), 8)
        self.assertFalse(metadata["model_available"])
        self.assertIn("middle_example", metadata["reason_counts"])
        self.assertTrue(all(item.get("training_selection_rank") for item in selected))

    def test_training_pipeline_keeps_only_successful_previews(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "training.sqlite3"))
            candidates = [candidate(i) for i in range(12)]
            clips = [{
                "candidate_id": item["candidate_id"],
                "clip": f"{item['candidate_id']}.mp4",
                "event_time": item["time"], "duration_s": 30,
                "preview_start": 0, "preview_end": 30,
                "quality_height": 720, "cached": False,
            } for item in candidates[:10]]
            patches = (
                mock.patch.object(training, "missing_tools", return_value=[]),
                mock.patch.object(training, "training_output_dir", return_value=tmp),
                mock.patch.object(training, "get_vod_info", return_value=("Test VOD", 1000)),
                mock.patch.object(training, "analyze_twitch_vod", return_value=candidates),
                mock.patch.object(training, "create_training_previews", return_value=clips),
                mock.patch.object(training, "acquire_run_lock", return_value="lock"),
                mock.patch.object(training, "release_run_lock"),
            )
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
                result = training.prepare_training_vod(
                    "https://twitch.tv/videos/123", preview_count=12, store=store,
                    collect_twitch=False, enrich_media=False,
                )
            self.assertEqual(result["status"], "partial")
            self.assertEqual(len(result["candidates"]), 10)
            with store.connect() as db:
                stored = db.execute(
                    "SELECT COUNT(*) FROM candidates WHERE run_id=?", (result["run_id"],)
                ).fetchone()[0]
            self.assertEqual(stored, 10)

    def test_training_pipeline_searches_larger_pool_than_it_cuts(self):
        seen = {}
        candidates = [candidate(index) for index in range(20)]

        def fake_analyze(_url, **kwargs):
            seen.update(kwargs)
            return candidates

        def fake_previews(_url, selected, _output_dir, max_duration):
            seen["cut_count"] = len(selected)
            return [{
                "candidate_id": item["candidate_id"],
                "clip": f"{item['candidate_id']}.mp4",
                "event_time": item["time"], "duration_s": 30,
            } for item in selected]

        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "pool.sqlite3"))
            patches = (
                mock.patch.object(training, "missing_tools", return_value=[]),
                mock.patch.object(training, "training_output_dir", return_value=tmp),
                mock.patch.object(training, "get_vod_info", return_value=("Test VOD", 1000)),
                mock.patch.object(training, "analyze_twitch_vod", side_effect=fake_analyze),
                mock.patch.object(training, "create_training_previews", side_effect=fake_previews),
                mock.patch.object(training, "acquire_run_lock", return_value="lock"),
                mock.patch.object(training, "release_run_lock"),
            )
            with patches[0], patches[1], patches[2], patches[3], patches[4], \
                    patches[5], patches[6]:
                result = training.prepare_training_vod(
                    "https://twitch.tv/videos/123",
                    preview_count=10,
                    candidate_count=20,
                    store=store,
                    collect_twitch=False,
                    enrich_media=False,
                )

            self.assertEqual(seen["top_k"], 20)
            self.assertEqual(seen["cut_count"], 10)
            self.assertEqual(result["selection"]["pool_count"], 20)
            with store.connect() as db:
                stored_ranks = dict(db.execute(
                    "SELECT candidate_id, baseline_rank FROM candidates",
                ).fetchall())
            expected = {
                item["candidate_id"]: rank
                for rank, item in enumerate(
                    sorted(
                        result["candidates"],
                        key=lambda row: row["training_baseline_rank"],
                    ),
                    1,
                )
            }
            self.assertEqual(stored_ranks, expected)

    def test_media_model_enriches_pool_before_informative_selection(self):
        media_calls = []

        class MediaModel:
            @staticmethod
            def status(_mode):
                return {
                    "available": True, "feature_set": "media",
                    "signal_mode": "early", "reason": "",
                }

            @staticmethod
            def rerank(items):
                self.assertTrue(all(item.get("acoustic") for item in items))
                return [dict(
                    item, ml_rank=rank, ml_score=float(len(items) - rank),
                    model_signal_mode="early", model_feature_set="media",
                ) for rank, item in enumerate(items, 1)]

        class MediaCache:
            @staticmethod
            def enrich_all(items, media_paths=None, max_duration=40):
                media_calls.append((len(items), bool(media_paths)))
                return [dict(item, acoustic={"speech_ratio": 0.5}) for item in items]

        items = [candidate(index) for index in range(20)]
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "media-pool.sqlite3"))
            clips = [{
                "candidate_id": item["candidate_id"],
                "clip": f"{item['candidate_id']}.mp4",
                "event_time": item["time"], "duration_s": 30,
            } for item in items[:10]]
            patches = (
                mock.patch.object(training, "missing_tools", return_value=[]),
                mock.patch.object(training, "training_output_dir", return_value=tmp),
                mock.patch.object(training, "get_vod_info", return_value=("Test VOD", 1000)),
                mock.patch.object(training, "analyze_twitch_vod", return_value=items),
                mock.patch.object(training, "create_training_previews", return_value=clips),
                mock.patch.object(training, "CandidateMediaCache", return_value=MediaCache()),
                mock.patch.object(training, "acquire_run_lock", return_value="lock"),
                mock.patch.object(training, "release_run_lock"),
            )
            with patches[0], patches[1], patches[2], patches[3], patches[4], \
                    patches[5], patches[6], patches[7]:
                training.prepare_training_vod(
                    "https://twitch.tv/videos/123",
                    preview_count=10,
                    candidate_count=20,
                    store=store,
                    collect_twitch=False,
                    enrich_media=True,
                    selection_model=MediaModel(),
                )

        self.assertEqual(media_calls, [(20, False), (10, True)])


class PipelineHelpersTests(unittest.TestCase):
    def test_union_is_stable_and_bounded(self):
        baseline = [candidate(i) for i in range(5)]
        reranked = [candidate(i) for i in range(3, 8)]
        union = pipeline.unique_candidates(baseline, reranked)
        self.assertEqual(len(union), 8)
        self.assertLessEqual(len(union), 10)
        self.assertEqual(union[0]["candidate_id"], "candidate-0")

    def test_fake_end_to_end_creates_blind_union_and_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "pipeline.sqlite3"))
            candidates = [candidate(i) for i in range(20)]
            cut_batches = []

            def fake_cut(_url, moments, *_args, **_kwargs):
                cut_batches.append([moment["candidate_id"] for moment in moments])
                return [{"candidate_id": moment["candidate_id"],
                         "clip": f"{moment['candidate_id']}.mp4", "event_time": moment["time"],
                         "duration_s": 30, "title": "", "subtitle_lines": 0,
                         "vertical_file": ""} for moment in moments]

            patches = (
                mock.patch.object(pipeline, "missing_tools", return_value=[]),
                mock.patch.object(pipeline, "get_output_dir", return_value=tmp),
                mock.patch.object(pipeline, "PeakclipStore", return_value=store),
                mock.patch.object(pipeline, "analyze_twitch_vod", return_value=candidates),
                mock.patch.object(pipeline, "create_clips", side_effect=fake_cut),
                mock.patch.object(pipeline, "acquire_run_lock", return_value="lock"),
                mock.patch.object(pipeline, "release_run_lock"),
            )
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
                result = pipeline.run_pipeline(
                    "https://twitch.tv/videos/123", top=5, candidate_count=20,
                    reranker="heuristic", comparison_mode=True,
                )
                off_result = pipeline.run_pipeline(
                    "https://twitch.tv/videos/123", top=5, candidate_count=20,
                    reranker="off", comparison_mode=True,
                )
            self.assertEqual(len(result["baseline"]), 5)
            self.assertEqual(len(result["reranked"]), 5)
            self.assertLessEqual(len(cut_batches[0]), 10)
            self.assertEqual(len(cut_batches[0]), len(set(cut_batches[0])))
            for name in ("candidates.json", "rerank_bundle.json", "comparison.json"):
                self.assertTrue(os.path.exists(os.path.join(tmp, name)), name)
            hidden = store.comparison(result["comparison"]["comparison_id"])
            self.assertNotIn("mapping", hidden)
            self.assertIsNone(off_result["comparison"])
            self.assertEqual(cut_batches[1], [f"candidate-{i}" for i in range(5)])


class ApiPrivacyTests(unittest.TestCase):
    def test_training_label_api_updates_saved_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "training-api.sqlite3"))
            store.start_run("train-api", "job-train", "123", {},
                            "training-baseline-v1")
            store.save_candidates("train-api", [candidate(1)], ["candidate-1"], [])
            previous_store = api_state._store
            previous_vods = api_state._training_job.get("vods", [])
            try:
                api_state._store = store
                api_state._training_job["vods"] = [{
                    "run_id": "train-api", "labels_submitted": False, "labels": [],
                }]
                payload = webapp.TrainingLabelsRequest(ratings=[
                    webapp.CandidateFeedback(candidate_id="candidate-1",
                                             verdict="approve", note="keep"),
                ])
                response = webapp.save_training_labels("train-api", payload)
                self.assertTrue(response["ok"])
                self.assertTrue(api_state._training_job["vods"][0]["labels_submitted"])
                self.assertEqual(api_state._training_job["vods"][0]["labels"][0]["note"],
                                 "keep")
            finally:
                api_state._store = previous_store
                api_state._training_job["vods"] = previous_vods

    def test_job_payload_hides_mapping_and_editorial_before_feedback(self):
        cid = "candidate-1"
        comparison = {"comparison_id": "cmp-r1", "run_id": "r1",
                      "set_a": [cid], "set_b": [cid],
                      "mapping": {"A": "baseline", "B": "reranked"}, "revealed": False}
        reranked = candidate(1)
        reranked["rerank"] = {"provider": "ollama", "final_score": .9,
                              "editorial": {"reason": "secret until label"}}
        local_jobs._job.update(
            id="job-1", status="done", lines=[], error=None,
            clips=[{"candidate_id": cid, "clip": "one.mp4", "url": "/files/one.mp4"}],
            result={"status": "ok", "comparison": comparison,
                    "candidates": [candidate(1)], "reranked": [reranked]},
            feedback_submitted=False,
        )
        with TestClient(webapp.app) as client:
            public = client.get("/api/jobs/job-1").json()
        self.assertNotIn("mapping", public["comparison"])
        self.assertNotIn("rerank", public["candidates"][cid])

    def test_feedback_persists_and_reveals_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "api.sqlite3"))
            store.start_run("r1", "job-2", "123", {}, "v1")
            comparison = store.create_comparison("r1", ["candidate-1"], ["candidate-2"])
            previous_store = api_state._store
            try:
                api_state._store = store
                local_jobs._job.update(
                    id="job-2", status="done", lines=[], error=None, clips=[],
                    result={"status": "ok", "comparison": comparison,
                            "candidates": [candidate(1), candidate(2)], "reranked": []},
                    feedback_submitted=False,
                )
                body = {"overall_choice": "A", "ratings": [
                    {"candidate_id": "candidate-1", "verdict": "approve"},
                    {"candidate_id": "candidate-2", "verdict": "skip"},
                ]}
                with TestClient(webapp.app) as client:
                    response = client.post("/api/jobs/job-2/feedback", json=body)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertTrue(response.json()["ok"])
                    self.assertTrue(local_jobs._job["feedback_submitted"])
                    public = client.get("/api/jobs/job-2").json()
                self.assertIn("mapping", public["comparison"])
            finally:
                api_state._store = previous_store

    def test_feedback_requires_every_unique_shown_candidate(self):
        comparison = {"comparison_id": "cmp-r3", "run_id": "r3",
                      "set_a": ["candidate-1"], "set_b": ["candidate-2"],
                      "mapping": {"A": "baseline", "B": "reranked"}, "revealed": False}
        local_jobs._job.update(
            id="job-3", status="done", lines=[], error=None, clips=[],
            result={"status": "ok", "comparison": comparison,
                    "candidates": [candidate(1), candidate(2)], "reranked": []},
            feedback_submitted=False,
        )
        body = {"overall_choice": "A", "ratings": [
            {"candidate_id": "candidate-1", "verdict": "approve"},
        ]}
        with TestClient(webapp.app) as client:
            response = client.post("/api/jobs/job-3/feedback", json=body)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("каждый", response.json()["detail"].lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
