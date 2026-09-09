"""Focused tests for automatic context signals and model bundles."""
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from storage import PeakclipStore
from twitch_clips import TwitchClipCollector, annotate_candidates, resolve_signal_mode
from candidate_media import CandidateMediaCache, analysis_bounds, suggest_candidate_bounds
import ml_training
from ml_features import ContextPreprocessor, feature_names, value_from_payload
from ml_inference import LocalCandidateRanker
from weak_supervision import derive_twitch_weak_labels
import model_comparison


def candidate(index, **overrides):
    value = {
        "candidate_id": f"candidate-{index}", "vod_id": "123",
        "event_seconds": 60 + index, "clip_start": 50 + index,
        "time": f"0:01:{index:02d}",
        "clip_end": 90 + index, "raw_score": 10 + index,
        "z_score": 2.0, "rank_score": 5.0, "rank_percentile": 0.8,
        "coverage": 0.7, "local_baseline": 2.0, "unique_chatters": 8,
        "reaction_users": 4, "reaction_share": 0.5,
    }
    value.update(overrides)
    return value


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        return None

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.calls = []

    def post(self, _url, **kwargs):
        self.calls.append({"url": _url, "payload": kwargs.get("json"),
                           "headers": kwargs.get("headers", {})})
        value = self.bodies.pop(0)
        if isinstance(value, Exception):
            raise value
        return FakeResponse(value)


def gql_page(edges, has_next, created="2026-08-31T00:00:00Z"):
    return {"data": {"video": {
        "id": "123", "createdAt": created,
        "clips": {"edges": edges, "pageInfo": {"hasNextPage": has_next}},
    }}}


def clip_edge(clip_id, offset, cursor, views=10, curator="viewer"):
    return {"cursor": cursor, "node": {
        "id": clip_id, "slug": clip_id, "title": clip_id,
        "viewCount": views, "createdAt": "2026-08-31T01:00:00Z",
        "durationSeconds": 20, "videoOffsetSeconds": offset,
        "curator": {"login": curator},
    }}


class TwitchClipTests(unittest.TestCase):
    def test_paginated_collection_is_deduplicated_and_cached(self):
        session = FakeSession([
            gql_page([clip_edge("a", 50, "one")], True),
            gql_page([clip_edge("a", 50, "dup"), clip_edge("b", 200, "two")], False),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            collector = TwitchClipCollector(cache_root=tmp, session=session)
            snapshot = collector.get("123", force=True)
            cached = collector.get("123")
        self.assertTrue(snapshot["complete"])
        self.assertEqual([item["id"] for item in snapshot["clips"]], ["a", "b"])
        self.assertEqual(cached["status"], "cached")
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(session.calls[1]["payload"]["variables"]["after"], "one")

    def test_integrity_failure_fetches_anonymous_token_and_retries(self):
        session = FakeSession([
            {"errors": [{"message": "failed integrity check",
                         "extensions": {"code": "IntegrityCheckFailed"}}]},
            {"token": "anonymous-token", "expiration": 4_000_000_000_000},
            gql_page([clip_edge("a", 50, "one")], False),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = TwitchClipCollector(cache_root=tmp, session=session).get(
                "123", force=True,
            )
        self.assertTrue(snapshot["complete"])
        self.assertEqual(len(session.calls), 3)
        self.assertEqual(session.calls[1]["url"], "https://gql.twitch.tv/integrity")
        self.assertEqual(
            session.calls[2]["headers"]["Client-Integrity"], "anonymous-token",
        )

    def test_matching_and_auto_modes_keep_missing_distinct_from_zero(self):
        now = datetime(2026, 9, 1, 12, tzinfo=timezone.utc)
        snapshot = {
            "status": "ok", "complete": True,
            "vod_created_at": (now - timedelta(hours=8)).isoformat(),
            "fetched_at": now.isoformat(),
            "clips": [
                {"id": "a", "video_offset_seconds": 55, "duration_seconds": 20,
                 "view_count": 100, "curator": "one"},
                {"id": "b", "video_offset_seconds": 65, "duration_seconds": 20,
                 "view_count": 50, "curator": "two"},
            ],
        }
        items, status = annotate_candidates(
            [candidate(1), candidate(2, clip_start=200, clip_end=230)],
            snapshot, signal_mode="auto", now=now,
        )
        self.assertEqual(status["effective_mode"], "mature")
        self.assertEqual(items[0]["twitch"]["clip_count"], 2)
        self.assertEqual(items[0]["twitch"]["distinct_curators"], 2)
        self.assertTrue(items[0]["twitch"]["views_used"])
        self.assertEqual(items[1]["twitch"]["clip_count"], 0)

        incomplete = dict(snapshot, complete=False, status="partial")
        self.assertEqual(resolve_signal_mode("auto", incomplete, now=now), "early")
        incomplete_items, _status = annotate_candidates(
            [candidate(2, clip_start=200, clip_end=230)], incomplete, now=now,
        )
        self.assertFalse(incomplete_items[0]["twitch"]["collection_complete"])


class WeakLabelStorageTests(unittest.TestCase):
    def test_weak_labels_are_separate_and_exported_with_lower_weight(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "db.sqlite3"))
            store.start_run("r1", "j1", "123", {}, "v1")
            item = candidate(1)
            item["twitch"] = {"clip_count": 2, "distinct_curators": 2,
                              "collection_complete": True, "views_used": True}
            store.save_candidates("r1", [item], [item["candidate_id"]], [])
            store.save_weak_labels("123", [{
                "candidate_id": item["candidate_id"], "label": 1,
                "weight": 0.2, "signal_mode": "mature",
                "evidence": {"distinct_curators": 2},
            }])
            export = os.path.join(tmp, "dataset.csv")
            self.assertEqual(store.export_training_csv(export), 1)
            with open(export, encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle))
        self.assertEqual(row["label_source"], "twitch_clips")
        self.assertEqual(float(row["sample_weight"]), 0.2)
        self.assertEqual(json.loads(row["evidence_json"])["distinct_curators"], 2)

    def test_evaluation_role_is_persistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "db.sqlite3"))
            store.mark_vod_role("123", "evaluation", "locked test")
            self.assertEqual(store.vod_roles()[0]["role"], "evaluation")


class ContextMediaTests(unittest.TestCase):
    @staticmethod
    def write_wav(path, duration=1):
        samples = np.zeros(round(16000 * duration), dtype=np.int16)
        with wave.open(path, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(samples.tobytes())

    def test_bounds_version_invalidates_media_cache(self):
        calls = {"download": 0, "transcribe": 0}

        def download(_start, _end, path):
            calls["download"] += 1
            self.write_wav(path, _end-_start)

        def transcribe(_path):
            calls["transcribe"] += 1
            return [{"start": 0, "end": 1, "text": "Привет!", "words": []}]

        with tempfile.TemporaryDirectory() as tmp:
            cache = CandidateMediaCache(
                "https://twitch.tv/videos/123", "123", cache_root=tmp,
                downloader=download, transcriber=transcribe,
            )
            first = cache.enrich(candidate(1), bounds=(50, 80))
            cache.enrich(candidate(1), bounds=(50, 80))
            second_bounds = cache.enrich(candidate(1), bounds=(51, 81))
        self.assertEqual(calls, {"download": 2, "transcribe": 2})
        self.assertEqual(first["transcript_features"]["exclamation_count"], 1)
        self.assertNotEqual(first["audio_cache"], second_bounds["audio_cache"])

    def test_existing_preview_is_used_without_downloading_vod(self):
        with tempfile.TemporaryDirectory() as tmp:
            preview = os.path.join(tmp, "preview.mp4")
            from media_timing import save_timing, timing_record
            start, end = analysis_bounds(candidate(1))
            self.write_wav(preview, end-start)
            save_timing(preview, timing_record(preview, start, end, "audio"))
            cache = CandidateMediaCache(
                "https://twitch.tv/videos/123", "123",
                cache_root=os.path.join(tmp, "cache"),
                downloader=lambda *_args: self.fail("VOD downloader must not be called"),
                transcriber=lambda _path: [],
            )
            with mock.patch.object(
                CandidateMediaCache, "_audio_from_media",
                side_effect=lambda _source, target, duration: self.write_wav(target, duration),
            ) as extract:
                result = cache.enrich(candidate(1), media_path=preview)
        extract.assert_called_once()
        self.assertIn(result["media_status"], {"no_speech", "ok"})

    def test_suggested_bounds_are_readable_and_use_context_sources(self):
        item = candidate(
            1, event_seconds=61, clip_start=58, clip_end=65,
            analysis_window={"start": 50, "end": 90},
            transcript=[{"start": 6, "end": 18, "text": "setup"}],
            twitch={"matched_intervals": [{"start": 54, "end": 72}]},
        )
        bounds = suggest_candidate_bounds(item)
        self.assertGreaterEqual(bounds["end"] - bounds["start"], 12)
        self.assertLessEqual(bounds["end"] - bounds["start"], 40)
        self.assertTrue(bounds["sources"]["speech"])
        self.assertTrue(bounds["sources"]["twitch"])
        self.assertEqual(analysis_bounds(candidate(1, clip_start=0, clip_end=100))[1], 91.0)


class ContextModelTests(unittest.TestCase):
    def test_failed_twitch_collection_is_missing_not_zero(self):
        failed = {"twitch": {
            "collection_status": "error", "collection_complete": False,
            "clip_count": 0,
        }}
        observed_zero = {"twitch": {
            "collection_status": "ok", "collection_complete": True,
            "clip_count": 0,
        }}

        self.assertTrue(np.isnan(value_from_payload(failed, "twitch_clip_count")))
        self.assertEqual(value_from_payload(observed_zero, "twitch_clip_count"), 0.0)

    @staticmethod
    def rows():
        rows = []
        for vod in ("one", "two", "three"):
            for label in (0, 1):
                payload = candidate(label + 1)
                payload["transcript_text"] = f"secret phrase {vod} label {label}"
                rows.append({
                    "run_id": f"run-{vod}", "vod_id": vod,
                    "candidate_id": f"{vod}-{label}", "label": label,
                    "label_source": "training", "sample_weight": 1.0,
                    "baseline_rank": 2 - label, "feature_payload": payload,
                    "features": {name: float(label + 1) for name in ml_training.FEATURE_NAMES},
                    "transcript_text": payload["transcript_text"],
                })
        return rows

    def test_feature_sets_separate_early_and_mature_views(self):
        early = feature_names("combined", "early")
        mature = feature_names("combined", "mature")
        self.assertNotIn("twitch_views_sum_log", early)
        self.assertIn("twitch_views_sum_log", mature)
        self.assertIn("speech_ratio", early)

    def test_text_preprocessor_is_fit_without_held_out_vod(self):
        class FakeModel:
            @staticmethod
            def predict(matrix):
                return np.zeros(len(matrix))

        def fake_fit(rows, seed, numeric_names=None, include_text=False):
            prep = ContextPreprocessor(
                numeric_names or ml_training.FEATURE_NAMES,
                include_text=include_text, seed=seed,
            ).fit(rows)
            return FakeModel(), prep

        with mock.patch.object(ml_training, "_fit_ranker", side_effect=fake_fit):
            _predictions, folds = ml_training.leave_one_vod_out(
                self.rows(), include_text=True,
            )
        for fold in folds:
            self.assertNotIn(fold["held_out_vod"], fold["text_preprocessor_vods"])

    def test_weak_negatives_require_complete_mature_snapshot(self):
        positive = candidate(1, twitch={
            "collection_complete": True, "clip_count": 1,
            "distinct_curators": 1, "views_used": False,
        })
        empty = candidate(2, twitch={
            "collection_complete": True, "clip_count": 0,
            "distinct_curators": 0, "views_used": True,
        })
        early = derive_twitch_weak_labels([positive, empty], "early")
        mature = derive_twitch_weak_labels([positive, empty], "mature")
        self.assertEqual([row["label"] for row in early], [1])
        self.assertEqual([row["label"] for row in mature], [1, 0])

    def test_mode_registry_drives_inference_bundle(self):
        class FakeBooster:
            @staticmethod
            def feature_name():
                return ml_training.FEATURE_NAMES

            @staticmethod
            def predict(matrix):
                return np.arange(len(matrix), dtype=float)

        with tempfile.TemporaryDirectory() as tmp:
            entry = {
                "active_experiment_id": "mature-exp", "feature_set": "chat",
                "signal_mode": "mature", "model_path": "model.txt",
                "preprocessor_path": "prep.joblib", "binary_labels": 10,
                "trained_vod_ids": ["123"], "deployment_eligible": False,
            }
            with open(os.path.join(tmp, "model_registry.json"), "w", encoding="utf-8") as handle:
                json.dump({
                    "schema_version": 2, "models": {"mature": entry},
                    "evaluation_vod_ids": ["999"],
                }, handle)
            ranker = LocalCandidateRanker(
                ml_root=tmp, booster=FakeBooster(),
                preprocessor=ContextPreprocessor(ml_training.FEATURE_NAMES),
                signal_mode="mature",
            )
            ranked = ranker.rerank([candidate(1), candidate(2)])
        self.assertEqual(ranked[0]["candidate_id"], "candidate-2")
        self.assertEqual(ranked[0]["model_signal_mode"], "mature")
        self.assertTrue(ranker.has_seen("123"))
        self.assertTrue(ranker.is_evaluation_vod("999"))

    @unittest.skipIf(ml_training.lgb is None, "requirements-ml are not installed")
    def test_real_context_bundle_round_trip(self):
        """Train, register and load the complete model/preprocessor bundle."""
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "dataset.sqlite3"))
            inference_candidates = []
            for vod_index in range(5):
                vod_id = f"vod-{vod_index}"
                run_id = f"run-{vod_index}"
                store.start_run(run_id, run_id, vod_id, {}, "context-test-v1")
                items, ratings = [], []
                for label in (0, 1):
                    item = candidate(
                        vod_index * 2 + label,
                        candidate_id=f"{vod_id}-{label}", vod_id=vod_id,
                        rank_percentile=0.2 + 0.6 * label,
                        reaction_share=0.1 + 0.6 * label,
                    )
                    item["transcript_text"] = (
                        f"стрим {vod_index} "
                        + ("яркая смешная реакция" if label else "обычный разговор")
                    )
                    item["acoustic"] = {
                        name: float(label + 1) for name in ml_training.feature_names(
                            "media", "early"
                        ) if name not in ml_training.FEATURE_NAMES
                    }
                    item["twitch"] = {
                        "clip_count": label + 1,
                        "distinct_curators": label + 1,
                        "overlap_score": 0.5 + 0.4 * label,
                        "best_distance": float(1 - label),
                        "clip_count_percentile": 0.3 + 0.6 * label,
                        "distinct_curators_percentile": 0.3 + 0.6 * label,
                        "overlap_percentile": 0.3 + 0.6 * label,
                        "collection_complete": True,
                    }
                    items.append(item)
                    ratings.append({
                        "candidate_id": item["candidate_id"],
                        "verdict": "approve" if label else "reject",
                    })
                store.save_candidates(
                    run_id, items,
                    [item["candidate_id"] for item in items], [],
                )
                store.save_training_labels(run_id, ratings)
                inference_candidates.extend(items)

            output_root = os.path.join(tmp, "ml", "experiments")
            with mock.patch.object(ml_training, "EXPERIMENTAL_MIN_LABELS", 10):
                result = ml_training.run_experiment(
                    store=store, output_root=output_root, experimental=True,
                    feature_set="combined", signal_mode="early", register=True,
                )

            for artifact in (
                "model.txt", "preprocessor.joblib", "feature_schema.json",
                "dataset.csv", "oof_predictions.csv", "report.json",
            ):
                self.assertTrue(os.path.exists(os.path.join(result["experiment_dir"], artifact)))

            ranker = LocalCandidateRanker(
                ml_root=os.path.join(tmp, "ml"), signal_mode="early",
            )
            status = ranker.status()
            ranked = ranker.rerank(inference_candidates[:4])

        self.assertTrue(status["available"])
        self.assertEqual(status["feature_set"], "combined")
        self.assertEqual(status["signal_mode"], "early")
        self.assertEqual(len(ranked), 4)
        self.assertTrue(all("ml_score" in item for item in ranked))


class ContextIntegrationTests(unittest.TestCase):
    def test_comparison_uses_effective_twitch_mode_and_persists_features(self):
        now = datetime.now(timezone.utc)
        snapshot = {
            "status": "ok", "complete": True,
            "vod_created_at": (now - timedelta(hours=8)).isoformat(),
            "fetched_at": now.isoformat(),
            "clips": [{
                "id": "clip-1", "video_offset_seconds": 50,
                "duration_seconds": 30, "view_count": 100, "curator": "viewer",
            }],
        }

        class Collector:
            @staticmethod
            def get(_vod_id, use_cache=True):
                return snapshot

        class Model:
            def __init__(self):
                self.selected = None

            @staticmethod
            def status(*_args):
                return {"available": True, "experiment_id": "context"}

            @staticmethod
            def has_seen(_vod_id):
                return False

            @staticmethod
            def is_evaluation_vod(_vod_id):
                return True

            def select_mode(self, mode, candidates=None):
                self.selected = mode

            @staticmethod
            def rerank(items):
                result = []
                for rank, item in enumerate(items, 1):
                    copy = dict(item)
                    copy.update(ml_rank=rank, ml_score=float(100 - rank))
                    result.append(copy)
                return result

        model = Model()
        items = [candidate(index) for index in range(10)]
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "db.sqlite3"))
            patches = (
                mock.patch.object(model_comparison, "missing_tools", return_value=[]),
                mock.patch.object(model_comparison, "comparison_output_dir", return_value=tmp),
                mock.patch.object(model_comparison, "get_vod_info", return_value=("Test", 1000)),
                mock.patch.object(model_comparison, "analyze_twitch_vod", return_value=items),
                mock.patch.object(model_comparison, "create_training_previews", side_effect=lambda _u, values, _o, max_duration: [{"candidate_id": value["candidate_id"], "clip": f"{value['candidate_id']}.mp4", "event_time": value["time"], "duration_s": 30} for value in values]),
                mock.patch.object(model_comparison, "acquire_run_lock", return_value="lock"),
                mock.patch.object(model_comparison, "release_run_lock"),
            )
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
                result = model_comparison.prepare_model_comparison(
                    "https://twitch.tv/videos/123", output_count=3,
                    candidate_count=10, model=model, store=store,
                    clip_collector=Collector(), enrich_media=False,
                    signal_mode="auto",
                )
            with store.connect() as db:
                payload = json.loads(db.execute(
                    "SELECT features_json FROM candidates LIMIT 1"
                ).fetchone()[0])
        self.assertEqual(model.selected, "mature")
        self.assertEqual(result["context"]["twitch"]["effective_mode"], "mature")
        self.assertTrue(result["evaluation_vod"])
        self.assertIn("twitch", payload)
        self.assertLessEqual(len(result["key_disagreement_ids"]), 6)

    def test_context_controls_are_visible_without_main_page_ratings(self):
        with open(os.path.join(ROOT, "web", "comparison.html"), encoding="utf-8") as handle:
            comparison_page = handle.read()
        with open(os.path.join(ROOT, "web", "training.html"), encoding="utf-8") as handle:
            training_page = handle.read()
        with open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8") as handle:
            main_page = handle.read()
        self.assertIn('id="signalMode"', comparison_page)
        self.assertIn('id="contextAvailability"', comparison_page)
        self.assertIn('id="signalMode"', training_page)
        self.assertNotIn('value="approve"', main_page)


if __name__ == "__main__":
    unittest.main()
