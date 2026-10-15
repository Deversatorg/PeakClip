"""Production contract for the chat + local-ML reranker modes (union and pure)."""
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import local_mode; local_mode.enable()
import app as webapp
import local_ml_output
import pipeline
from storage import PeakclipStore


def candidates(count=12):
    return [
        {
            "candidate_id": f"candidate-{index:02d}",
            "vod_id": "123",
            "time": f"0:{index:02d}:00",
            "event_seconds": index * 60.0,
            "clip_start": index * 60.0 - 10.0,
            "clip_end": index * 60.0 + 30.0,
            "rank_score": float(count - index),
        }
        for index in range(1, count + 1)
    ]


def _run_with_mocks(tmp, source, ranked, *, enriched=None, **run_kwargs):
    store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(pipeline, "missing_tools", return_value=[]))
        stack.enter_context(mock.patch.object(pipeline, "get_output_dir", return_value=tmp))
        stack.enter_context(mock.patch.object(pipeline, "PeakclipStore", return_value=store))
        stack.enter_context(mock.patch.object(pipeline, "acquire_run_lock", return_value="lock"))
        stack.enter_context(mock.patch.object(pipeline, "release_run_lock"))
        analyze = stack.enter_context(mock.patch.object(
            pipeline, "analyze_twitch_vod", return_value=source))
        stack.enter_context(mock.patch.object(
            pipeline, "ready_model", return_value=(mock.Mock(), {
                "available": True, "feature_set": "media", "experiment_id": "active-1",
            })))
        stack.enter_context(mock.patch.object(
            pipeline, "rank_pool", return_value=(source if enriched is None else enriched, ranked)))

        rendered = []

        def fake_create(_url, selected, _duration, **kwargs):
            rendered.extend(row["candidate_id"] for row in selected)
            records = []
            for row in selected:
                record = {
                    "candidate_id": row["candidate_id"], "clip": row["candidate_id"] + ".mp4",
                    "event_time": row["event_seconds"], "duration_s": 40,
                }
                records.append(record)
                kwargs["on_clip"](record)
            return records

        cut = stack.enter_context(mock.patch.object(
            pipeline, "create_clips", side_effect=fake_create))
        result = pipeline.run_pipeline("https://twitch.tv/videos/123", **run_kwargs)
    return result, rendered, analyze, cut


class LocalMlOutputTests(unittest.TestCase):
    def test_cancelled_pipeline_run_is_not_recorded_as_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
            output = os.path.join(tmp, "output")
            os.makedirs(output)
            with ExitStack() as stack:
                stack.enter_context(mock.patch.object(pipeline, "missing_tools", return_value=[]))
                stack.enter_context(mock.patch.object(pipeline, "PeakclipStore", return_value=store))
                stack.enter_context(mock.patch.object(pipeline, "acquire_run_lock", return_value="lock"))
                stack.enter_context(mock.patch.object(pipeline, "release_run_lock"))
                stack.enter_context(mock.patch.object(
                    pipeline, "analyze_twitch_vod", side_effect=InterruptedError("cancelled")))
                started = stack.enter_context(mock.patch.object(
                    store, "start_run", wraps=store.start_run))
                with self.assertRaises(InterruptedError):
                    pipeline.run_pipeline("https://twitch.tv/videos/123", output_dir=output)
            run_id = started.call_args.args[0]
            self.assertEqual(store.run(run_id)["status"], "cancelled")

    def test_kick_uses_only_chat_compatible_twitch_model(self):
        model = mock.Mock()
        with mock.patch.object(local_ml_output, "LocalCandidateRanker", return_value=model):
            for feature_set in ("chat", "media"):
                model.status.return_value = {"available": True, "feature_set": feature_set}
                with mock.patch.object(local_ml_output.speech, "is_available", return_value=True):
                    selected, status = local_ml_output.ready_model("kick")
                self.assertIs(selected, model)
                self.assertEqual((status["trained_for"], status["applied_to"]),
                                 ("twitch", "kick"))
            model.status.return_value = {"available": True, "feature_set": "replay"}
            with self.assertRaisesRegex(ValueError, "не подходит"):
                local_ml_output.ready_model("kick")

    def test_ready_model_rejects_missing_model(self):
        fake = mock.Mock()
        fake.status.return_value = {"available": False, "reason": "missing"}
        with mock.patch.object(local_ml_output, "LocalCandidateRanker", return_value=fake):
            with self.assertRaisesRegex(ValueError, "missing"):
                local_ml_output.ready_model()

    def test_chat_only_model_does_not_download_media(self):
        source = candidates(3)
        model = mock.Mock()
        model.rerank.side_effect = lambda rows: list(reversed(rows))
        with mock.patch.object(local_ml_output, "CandidateMediaCache") as media:
            pool, ranked = local_ml_output.rank_pool(
                "url", "123", source, model, {"feature_set": "chat"})
        media.assert_not_called()
        self.assertEqual([row["candidate_id"] for row in ranked],
                         ["candidate-03", "candidate-02", "candidate-01"])
        self.assertTrue(all(row["signal_mode"] == "early" for row in pool))

    def test_transient_audio_failure_is_retried(self):
        source = candidates(3)
        model = mock.Mock()
        model.rerank.side_effect = lambda rows: list(rows)
        calls = {}

        def enrich(candidate, **_kwargs):
            cid = candidate["candidate_id"]
            calls[cid] = calls.get(cid, 0) + 1
            if cid == "candidate-02" and calls[cid] == 1:
                return dict(candidate, media_status="audio_error")
            return dict(candidate, media_status="ok", acoustic={"speech_ratio": 0.5})

        with mock.patch.object(local_ml_output, "CandidateMediaCache") as media:
            media.return_value.enrich.side_effect = enrich
            pool, ranked = local_ml_output.rank_pool(
                "url", "123", source, model, {"feature_set": "media"}, output_count=2)

        self.assertEqual(calls, {"candidate-01": 1, "candidate-02": 2, "candidate-03": 1})
        self.assertEqual(len(pool), 3)
        self.assertEqual(len(ranked), 3)

    def test_transient_asr_failure_is_retried_and_real_silence_is_kept(self):
        source = candidates(3)
        model = mock.Mock()
        model.rerank.side_effect = lambda rows: list(rows)
        calls = {}

        def enrich(candidate, **_kwargs):
            cid = candidate["candidate_id"]
            calls[cid] = calls.get(cid, 0) + 1
            if cid == "candidate-02" and calls[cid] == 1:
                return dict(candidate, media_status="asr_error", media_error_type="RuntimeError")
            status = "no_speech" if cid == "candidate-03" else "ok"
            return dict(candidate, media_status=status, acoustic={"speech_ratio": 0.0})

        with mock.patch.object(local_ml_output, "CandidateMediaCache") as media:
            media.return_value.enrich.side_effect = enrich
            pool, ranked = local_ml_output.rank_pool(
                "url", "123", source, model,
                {"feature_set": "media"}, output_count=2)

        self.assertEqual(calls, {"candidate-01": 1, "candidate-02": 2, "candidate-03": 1})
        self.assertEqual([row["media_status"] for row in pool], ["ok", "ok", "no_speech"])
        self.assertEqual(len(ranked), 3)

    def test_persistent_asr_failure_is_skipped(self):
        source = candidates(3)
        model = mock.Mock()
        model.rerank.side_effect = lambda rows: list(rows)

        def enrich(candidate, **_kwargs):
            if candidate["candidate_id"] == "candidate-02":
                return dict(candidate, media_status="asr_error", media_error_type="RuntimeError")
            return dict(candidate, media_status="ok", acoustic={"speech_ratio": 0.5})

        with mock.patch.object(local_ml_output, "CandidateMediaCache") as media:
            media.return_value.enrich.side_effect = enrich
            pool, ranked = local_ml_output.rank_pool(
                "url", "123", source, model,
                {"feature_set": "media"}, output_count=2)

        self.assertEqual(media.return_value.enrich.call_count, 4)
        self.assertEqual([row["candidate_id"] for row in pool],
                         ["candidate-01", "candidate-03"])
        self.assertEqual([row["candidate_id"] for row in ranked],
                         ["candidate-01", "candidate-03"])

    def test_persistent_audio_failure_skips_only_bad_candidate(self):
        source = candidates(3)
        model = mock.Mock()
        model.rerank.side_effect = lambda rows: list(rows)

        def enrich(candidate, **_kwargs):
            if candidate["candidate_id"] == "candidate-02":
                return dict(candidate, media_status="audio_error", media_error_type="ValueError")
            return dict(candidate, media_status="ok", acoustic={"speech_ratio": 0.5})

        with mock.patch.object(local_ml_output, "CandidateMediaCache") as media:
            media.return_value.enrich.side_effect = enrich
            pool, ranked = local_ml_output.rank_pool(
                "url", "123", source, model, {"feature_set": "media"}, output_count=2)
            self.assertEqual(media.return_value.enrich.call_count, 4)

        self.assertEqual([row["candidate_id"] for row in pool],
                         ["candidate-01", "candidate-03"])
        self.assertEqual([row["candidate_id"] for row in ranked],
                         ["candidate-01", "candidate-03"])

        with mock.patch.object(local_ml_output, "CandidateMediaCache") as media:
            media.return_value.enrich.side_effect = enrich
            with self.assertRaisesRegex(ValueError, "Недостаточно кандидатов"):
                local_ml_output.rank_pool(
                    "url", "123", source, model, {"feature_set": "media"}, output_count=3)

    def test_pipeline_uses_remaining_candidates_after_media_failure(self):
        source = candidates(12)
        usable = [row for row in source if row["candidate_id"] != "candidate-01"]
        ranked = [dict(row, ml_rank=rank) for rank, row in enumerate(usable, 1)]
        with tempfile.TemporaryDirectory() as tmp:
            result, rendered, _analyze, _cut = _run_with_mocks(
                tmp, source, ranked, enriched=usable,
                reranker="local_ml", top=2, candidate_count=12)

        self.assertEqual(rendered, ["candidate-02", "candidate-03"])
        self.assertEqual(result["ranking_groups"]["pool_size"], 11)
        self.assertNotIn("candidate-01", result["ranking_groups"]["chat"])

    def test_top_and_candidate_count_pass_through_for_union_mode(self):
        """top/candidate_count are no longer hardcoded to 10/80 — the caller's
        values flow straight to the chat scan and to the rerank slice."""
        source = candidates(12)
        # ML top-3 overlaps the chat top-3 on one id (candidate-03).
        order = ["candidate-03", "candidate-06", "candidate-07",
                 *[f"candidate-{i:02d}" for i in (1, 2, 4, 5, 8, 9, 10, 11, 12)]]
        by_id = {row["candidate_id"]: row for row in source}
        ranked = [dict(by_id[cid], ml_rank=rank) for rank, cid in enumerate(order, 1)]

        with tempfile.TemporaryDirectory() as tmp:
            result, rendered, analyze, cut = _run_with_mocks(
                tmp, source, ranked,
                reranker="local_ml", top=3, candidate_count=12, max_duration=90,
                subtitles=True, burn_subs=True, vertical_mode="auto",
                subtitle_style="minimal_pop", audio_filter="clean+denoise",
                resolution="720p", asr_model="small",
            )

        analyze.assert_called_once()
        self.assertEqual(analyze.call_args.kwargs["top_k"], 12)
        # Пул уходит в переранжирование целиком, а в «Найденные пики» анализатор
        # не публикует ничего: отбор переделает модель, и промежуточный топ по
        # чату сменился бы другим набором посреди прогона. Раньше тут шёл весь
        # пул: 80 пиков при десяти заказанных клипах.
        self.assertEqual(analyze.call_args.kwargs["preview_count"], 0)
        # baseline {01,02,03} union reranked-top {03,06,07} = 5 unique renders.
        self.assertEqual(sorted(rendered), ["candidate-01", "candidate-02",
                                            "candidate-03", "candidate-06", "candidate-07"])
        self.assertEqual(len(rendered), len(set(rendered)))
        self.assertEqual(result["ranking_groups"]["mode"], "chat_ml_union")
        self.assertEqual(result["ranking_groups"]["top"], 3)
        self.assertEqual(result["ranking_groups"]["chat"],
                         ["candidate-01", "candidate-02", "candidate-03"])
        self.assertEqual(result["ranking_groups"]["ml"],
                         ["candidate-03", "candidate-06", "candidate-07"])
        self.assertEqual(result["ranking_groups"]["unique_render_count"], 5)
        self.assertTrue(cut.call_args.kwargs["subtitles"])
        self.assertTrue(cut.call_args.kwargs["burn_subs"])
        self.assertEqual(cut.call_args.kwargs["vertical_mode"], "auto")
        self.assertEqual(cut.call_args.kwargs["subtitle_style"], "minimal_pop")
        self.assertEqual(cut.call_args.kwargs["audio_filter"], "clean+denoise")
        self.assertEqual(cut.call_args.kwargs["resolution"], "720p")
        self.assertTrue(all(row["ranking_mode"] == "chat_ml_union" for row in result["clips"]))

    def test_local_ml_only_skips_the_chat_union(self):
        """'local_ml_only' takes the model's own top-N straight, with no
        baseline (chat-order) candidates mixed in."""
        source = candidates(12)
        order = ["candidate-05", "candidate-01",
                 *[f"candidate-{i:02d}" for i in (2, 3, 4, 6, 7, 8, 9, 10, 11, 12)]]
        by_id = {row["candidate_id"]: row for row in source}
        ranked = [dict(by_id[cid], ml_rank=rank) for rank, cid in enumerate(order, 1)]

        with tempfile.TemporaryDirectory() as tmp:
            result, rendered, analyze, _cut = _run_with_mocks(
                tmp, source, ranked,
                reranker="local_ml_only", top=2, candidate_count=12,
            )

        self.assertEqual(analyze.call_args.kwargs["top_k"], 12)
        self.assertEqual(analyze.call_args.kwargs["preview_count"], 0)
        self.assertEqual(rendered, ["candidate-05", "candidate-01"])
        self.assertEqual(result["ranking_groups"]["mode"], "local_ml_only")
        self.assertEqual(result["ranking_groups"]["chat"], [])
        self.assertEqual(result["ranking_groups"]["ml"], ["candidate-05", "candidate-01"])
        self.assertEqual(result["ranking_groups"]["unique_render_count"], 2)
        self.assertTrue(all(row["ranking_mode"] == "local_ml_only" for row in result["clips"]))

    def test_candidate_pool_must_be_2x_to_10x_top(self):
        source = candidates(12)
        ranked = [dict(row, ml_rank=rank) for rank, row in enumerate(source, 1)]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "candidate_count must be between"):
                _run_with_mocks(tmp, source, ranked,
                                reranker="local_ml", top=3, candidate_count=5)   # < 2x
            with self.assertRaisesRegex(ValueError, "candidate_count must be between"):
                _run_with_mocks(tmp, source, ranked,
                                reranker="local_ml_only", top=1, candidate_count=11)  # > 10x

    def test_public_contract_and_ui_expose_the_mode(self):
        request = webapp.JobRequest(
            url="https://twitch.tv/videos/123", reranker="local_ml", candidate_count=80,
            top=10)
        self.assertEqual(request.candidate_count, 80)
        pure_request = webapp.JobRequest(
            url="https://twitch.tv/videos/123", reranker="local_ml_only", candidate_count=40,
            top=5)
        self.assertEqual(pure_request.reranker, "local_ml_only")
        from ui_sources import page_source
        html = page_source("main")
        # «Умный отбор» — пользовательский метод; объединение с чатом включает
        # только служебный тумблер «Нарезать двумя способами».
        self.assertIn('name="method" defaultValue="local_ml_only"', html)
        self.assertIn('id="dualCut"', html)
        self.assertIn("return 'local_ml'", html)
        self.assertIn("chatClips.length", html)
        self.assertIn("mlClips.length", html)
        # Ключ карточки ведётся от candidate_id, а не от места в массиве:
        # клипы приходят по одному и пересортировываются, и на индексе id полей
        # держаться не может.
        self.assertIn("'chat-' + clipDomKey", html)
        self.assertIn("'ml-' + clipDomKey", html)
        self.assertIn("clip__rating", html)
        self.assertIn("clip__grade", html)
        self.assertIn("CURRENT_RUN_ID", html)


if __name__ == "__main__":
    unittest.main()
