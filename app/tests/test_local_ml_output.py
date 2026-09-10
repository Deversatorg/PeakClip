"""Production contract for the 80-candidate chat + local-ML output mode."""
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

import app as webapp
import local_ml_output
import pipeline
from storage import PeakclipStore


def candidates(count=80):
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


class LocalMlOutputTests(unittest.TestCase):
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

    def test_pipeline_renders_unique_union_with_partner_options(self):
        source = candidates()
        # One overlap (candidate-10), hence 19 physical renders for 20 list slots.
        ml_ids = ["candidate-10", *[f"candidate-{i:02d}" for i in range(11, 20)]]
        rest = [row["candidate_id"] for row in source if row["candidate_id"] not in ml_ids]
        order = ml_ids + rest
        by_id = {row["candidate_id"]: row for row in source}
        ranked = [dict(by_id[cid], ml_rank=rank) for rank, cid in enumerate(order, 1)]

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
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
                pipeline, "rank_pool", return_value=(source, ranked)))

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
            result = pipeline.run_pipeline(
                "https://twitch.tv/videos/123", reranker="local_ml", top=3,
                candidate_count=20, max_duration=90, subtitles=True, burn_subs=True,
                vertical_mode="auto", subtitle_style="minimal_pop", audio_filter="clean+denoise",
                resolution="720p", asr_model="small",
            )

        analyze.assert_called_once()
        self.assertEqual(analyze.call_args.kwargs["top_k"], 80)
        self.assertEqual(len(rendered), 19)
        self.assertEqual(len(rendered), len(set(rendered)))
        self.assertEqual(result["ranking_groups"]["chat"],
                         [f"candidate-{i:02d}" for i in range(1, 11)])
        self.assertEqual(result["ranking_groups"]["ml"], ml_ids)
        self.assertEqual(result["ranking_groups"]["unique_render_count"], 19)
        self.assertTrue(cut.call_args.kwargs["subtitles"])
        self.assertTrue(cut.call_args.kwargs["burn_subs"])
        self.assertEqual(cut.call_args.kwargs["vertical_mode"], "auto")
        self.assertEqual(cut.call_args.kwargs["subtitle_style"], "minimal_pop")
        self.assertEqual(cut.call_args.kwargs["audio_filter"], "clean+denoise")
        self.assertEqual(cut.call_args.kwargs["resolution"], "720p")
        self.assertTrue(all(row["ranking_mode"] == "chat_ml_80" for row in result["clips"]))

    def test_public_contract_and_ui_expose_the_mode(self):
        request = webapp.JobRequest(
            url="https://twitch.tv/videos/123", reranker="local_ml", candidate_count=80)
        self.assertEqual(request.candidate_count, 80)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('option value="local_ml"', html)
        self.assertIn("Топ-10 чата", html)
        self.assertIn("Топ-10 ML", html)
        self.assertIn("chat-${i}", html)
        self.assertIn("ml-${i}", html)
        self.assertIn("clip__rating-btn", html)
        self.assertIn("CURRENT_RUN_ID", html)


if __name__ == "__main__":
    unittest.main()
