"""Active-12 selection, short previews, and the existing labeling pipeline."""
import copy
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

# Обучение — лабораторная часть, и в публичной сборке её маршрутов нет. Тест
# проверяет именно её, поэтому просит её явно, до импорта приложения.
os.environ.setdefault("PEAKCLIP_LAB", "true")

import local_mode; local_mode.enable()
import app as webapp
import training
from storage import PeakclipStore


def candidates(count=40):
    return [{
        "candidate_id": f"c{rank}", "vod_id": "123", "time": f"0:{rank:02d}:00",
        "event_seconds": rank * 60, "clip_start": rank * 60 - 10,
        "clip_end": rank * 60 + 20, "coverage": 0.6, "reaction_share": 0.5,
        "unique_chatters": 10 + rank, "rank_score": count - rank,
    } for rank in range(1, count + 1)]


class Model:
    def __init__(self, reverse=True):
        self.reverse = reverse

    def status(self, _mode):
        return {"available": True, "feature_set": "media", "signal_mode": "early"}

    def rerank(self, items):
        ordered = list(reversed(items)) if self.reverse else items
        return [dict(item, ml_rank=rank, ml_score=float(len(items) - rank))
                for rank, item in enumerate(ordered, 1)]


class ActiveSelectionTests(unittest.TestCase):
    def select(self, items=None, model=None, vod_id="123"):
        return training.select_training_candidates(
            candidates() if items is None else items, selection_mode="active12",
            model=model or Model(), vod_id=vod_id,
        )

    def test_exact_quotas_unique_ids_and_no_input_mutation(self):
        items = candidates()
        before = copy.deepcopy(items)
        selected, meta = self.select(items)
        self.assertEqual(len(selected), 12)
        self.assertEqual(len({item["candidate_id"] for item in selected}), 12)
        self.assertEqual(meta["reason_counts"], training.ACTIVE_QUOTAS)
        self.assertEqual(meta["unfilled_quotas"], {})
        self.assertEqual(items, before)
        groups = {reason: [item for item in selected if item["selection_reason"] == reason]
                  for reason in training.ACTIVE_QUOTAS}
        self.assertEqual({item["candidate_id"] for item in groups["chat_top"]}, {"c1", "c2", "c3"})
        self.assertEqual({item["candidate_id"] for item in groups["model_top"]}, {"c39", "c40"})
        self.assertTrue(all(item["training_baseline_rank"] > 20 for item in groups["random_tail"]))
        self.assertTrue(all(min(abs(item["ml_rank"] - 10.5),
                                abs(item["training_baseline_rank"] - 10.5)) <= 2.5
                            for item in groups["top10_boundary"]))
        for item in groups["rank_disagreement"]:
            self.assertEqual(item["selection_disagreement"],
                             abs(item["training_baseline_rank"] - item["ml_rank"]))

    def test_overlapping_rankings_still_fill_all_quotas(self):
        for size in (20, 30, 40, 60):
            for reverse in (False, True):
                with self.subTest(size=size, reverse=reverse):
                    selected, meta = self.select(candidates(size), Model(reverse))
                    self.assertEqual(len(selected), 12)
                    self.assertEqual(meta["reason_counts"], training.ACTIVE_QUOTAS)

    def test_seed_is_stable_per_vod_and_does_not_fix_every_tail_sample(self):
        self.assertEqual(self.select(), self.select())
        tail_ids = set()
        for vod in range(12):
            selected, _ = self.select(vod_id=str(vod))
            tail_ids.update(item["candidate_id"] for item in selected
                            if item["selection_reason"] == "random_tail")
        self.assertGreater(len(tail_ids), 1)

    def test_small_empty_duplicate_pools_are_bounded(self):
        for size in (0, 1, 5, 11, 12):
            items = candidates(size)
            selected, meta = self.select(items + items)
            self.assertEqual(len(selected), min(12, size))
            self.assertEqual(meta["pool_count"], size)
            self.assertEqual(len({item["candidate_id"] for item in selected}), len(selected))

    def test_unavailable_failed_and_incomplete_models_are_honest_fallbacks(self):
        unavailable = mock.Mock()
        unavailable.status.return_value = {"available": False, "reason": "not installed"}
        failed = mock.Mock()
        failed.status.side_effect = RuntimeError("cannot load")
        incomplete = mock.Mock()
        incomplete.status.return_value = {"available": True}
        incomplete.rerank.return_value = []
        for model in (unavailable, failed, incomplete):
            selected, meta = self.select(model=model)
            self.assertEqual(len(selected), 12)
            self.assertFalse(meta["model_available"])
            self.assertEqual(meta["reason_counts"]["model_top"], 0)
            self.assertEqual(meta["reason_counts"]["rank_disagreement"], 0)
            self.assertEqual(meta["reason_counts"]["diverse_fallback"], 5)
            self.assertTrue(meta["model_reason"])

    def test_unusual_slot_uses_signals_not_merely_low_rank(self):
        items = candidates()
        # This candidate is neither a leader nor in the boundary or tail slots.
        items[16]["acoustic"] = {"event_loudness_delta": 50}
        for item in items:
            item.setdefault("acoustic", {"event_loudness_delta": 1})
        selected, _ = self.select(items, Model(reverse=False))
        unusual = next(item for item in selected if item["selection_reason"] == "unusual")
        self.assertEqual(unusual["candidate_id"], "c17")

    def test_missing_signals_are_not_outliers(self):
        items = candidates(3)
        for item in items:
            item["unique_chatters"] = 10
        items[0]["acoustic"] = {"event_loudness_delta": 1}
        items[1]["acoustic"] = {"event_loudness_delta": 50}
        scores = training._novelty_scores(items)
        self.assertEqual(scores["c3"], 0)

    def test_identical_signals_do_not_claim_an_unusual_example(self):
        items = candidates()
        for item in items:
            item["unique_chatters"] = 10
        selected, meta = self.select(items)
        self.assertEqual(len(selected), 12)
        self.assertEqual(meta["reason_counts"]["unusual"], 0)
        self.assertEqual(meta["unfilled_quotas"], {"unusual": 1})


class QuickPreviewTests(unittest.TestCase):
    def test_relative_centering_and_edge_clamping(self):
        for event, start, end, expected in (
            (100, 90, 130, {"start": 4, "end": 16}),
            (2, 0, 30, {"start": 0, "end": 12}),
            (129, 100, 130, {"start": 18, "end": 30}),
            (101, 100, 105, {"start": 0, "end": 5}),
            (90, 100, 140, {"start": 0, "end": 12}),
            (200, 100, 140, {"start": 28, "end": 40}),
        ):
            with self.subTest(event=event, start=start, end=end):
                self.assertEqual(training.quick_preview_bounds(
                    {"event_seconds": event}, start, end,
                ), expected)

    def test_active_pipeline_enriches_pool_then_cuts_only_twelve(self):
        media_calls = []

        def enrich(items, media_paths=None, **_kwargs):
            media_calls.append((len(items), bool(media_paths)))
            return [dict(item, acoustic={"speech_ratio": 0.5}) for item in items]

        def previews(_url, items, _dir, max_duration):
            self.assertEqual(len(items), 12)
            return [{"candidate_id": item["candidate_id"], "clip": f"{item['candidate_id']}.mp4",
                     "event_time": item["time"], "duration_s": 40,
                     "preview_start": item["event_seconds"] - 10,
                     "preview_end": item["event_seconds"] + 30} for item in items]

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
            # Existing validation membership must not be overwritten by training UI.
            store.mark_vod_role("123", "evaluation", "test holdout")
            for name, kwargs in {
                "missing_tools": {"return_value": []},
                "training_output_dir": {"return_value": tmp},
                "get_vod_info": {"return_value": ("Test VOD", 4000)},
                "analyze_twitch_vod": {"return_value": candidates()},
                "create_training_previews": {"side_effect": previews},
                "CandidateMediaCache": {"return_value": mock.Mock(enrich_all=enrich)},
                "acquire_run_lock": {"return_value": "lock"},
                "release_run_lock": {},
            }.items():
                stack.enter_context(mock.patch.object(training, name, **kwargs))
            result = training.prepare_training_vod(
                "https://twitch.tv/videos/123", candidate_count=40,
                selection_mode="active12", selection_model=Model(),
                store=store, collect_twitch=False,
            )
            self.assertEqual(media_calls, [(40, False), (12, True)])
            self.assertEqual(result["selection"]["reason_counts"], training.ACTIVE_QUOTAS)
            self.assertTrue(all(clip["quick_preview"] == {"start": 4, "end": 16}
                                for clip in result["clips"]))
            stack.enter_context(mock.patch("api.state._store", store))
            payload = webapp._training_public_vod(result)
            self.assertEqual(payload["clips"][0]["quick_preview"], {"start": 4, "end": 16})
            ratings = [{"candidate_id": item["candidate_id"], "relevance": 2,
                        "start_delta": 0, "end_delta": 0, "note": ""}
                       for item in result["candidates"]]
            self.assertEqual(store.save_training_annotations(result["run_id"], ratings)["saved"], 12)
            self.assertEqual(store.vod_roles()[0]["role"], "evaluation")
            self.assertTrue(all(row["label_source"] == "validation" for row in store.annotations()))

    def test_api_active_mode_normalizes_count_and_rejects_too_small_pool(self):
        request = webapp.TrainingJobRequest(
            urls=["https://twitch.tv/videos/123"], selection_mode="active12",
            candidate_count=10,
        )
        with mock.patch("api.routers.lab.missing_tools", return_value=[]):
            with self.assertRaises(webapp.HTTPException) as error:
                webapp.create_training_job(request)
        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(request.preview_count, 12)


if __name__ == "__main__":
    unittest.main()
