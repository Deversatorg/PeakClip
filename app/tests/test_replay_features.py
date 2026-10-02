"""Признаки перемоток YouTube: группа признаков, пул кандидатов, отказ без карты.

Это вход в YouTube-ветку локальной ML (вариант B): у YouTube нет чата, и место
чатовых признаков занимает карта перемоток. Проверяем ровно три вещи: набор
признаков собирается без чатовых, анализатор кладёт эти признаки в кандидатов и
умеет отдавать пул для переранжирования, а без карты перемоток признаков нет —
там ML применять нельзя, и это должно быть видно по данным, а не угадываться.
"""
import json
import math
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from unittest import mock
from unittest.mock import patch

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from ml_features import (
    CHAT_FEATURES,
    MEDIA_FEATURES,
    REPLAY_FEATURES,
    ContextPreprocessor,
    feature_names,
    platform_of,
    uses_text,
    value_from_payload,
)
from youtube_analyzer import get_heatmap_moments


def heatmap(duration=600, step=10, peaks=((120, 0.8), (300, 0.85))):
    """Ровная карта перемоток с заданными пиками и всплесками на краях."""
    table = dict(peaks)
    rows = []
    for start in range(0, duration, step):
        value = 0.1
        if start in (0, step):
            value = 0.9           # интро: его отсекает ignore_start
        elif start == duration - step:
            value = 0.7           # аутро
        rows.append({"start_time": start, "end_time": start + step,
                     "value": table.get(start, value)})
    return rows


def metadata(**overrides):
    data = {
        "id": "vid", "title": "Synthetic", "duration": 600,
        "heatmap": heatmap(),
        "chapters": [{"start_time": 100, "end_time": 200, "title": "Boss Battle"}],
    }
    data.update(overrides)
    return data


class ReplayFeatureSetTests(unittest.TestCase):
    def test_replay_set_has_no_chat_features(self):
        """Набор replay собирается из групп, а не поверх чатовых признаков:
        на YouTube их нельзя даже посчитать."""
        names = feature_names("replay")
        self.assertFalse(set(names) & set(CHAT_FEATURES) - {"duration"})
        self.assertNotIn("reaction_users", names)
        self.assertTrue(set(MEDIA_FEATURES) <= set(names))
        self.assertTrue(set(REPLAY_FEATURES) <= set(names))
        self.assertEqual(len(names), len(set(names)), "duration не должна дублироваться")

    def test_text_only_for_the_text_variant(self):
        """Обучать будем две модели: с текстом и без. Числовые признаки у них
        одни и те же, отличается только TF-IDF."""
        self.assertEqual(feature_names("replay"), feature_names("replay_text"))
        self.assertFalse(uses_text("replay"))
        self.assertTrue(uses_text("replay_text"))
        self.assertEqual(platform_of("replay"), "youtube")
        self.assertEqual(platform_of("replay_text"), "youtube")
        self.assertEqual(platform_of("media"), "twitch")

    def test_chat_sets_unchanged(self):
        """Активная Twitch-модель читает те же наборы — их состав не двигаем."""
        self.assertEqual(feature_names("chat"), list(CHAT_FEATURES))
        self.assertEqual(feature_names("media"), [*CHAT_FEATURES, *MEDIA_FEATURES])

    def test_features_read_from_candidate(self):
        """Анализатор кладёт признаки во вложенный 'replay' без префикса,
        а препроцессор спрашивает их по полному имени."""
        candidate = {
            "clip_start": 100.0, "clip_end": 145.0,
            "replay": {"value": 0.8, "z": 2.4, "rank_percentile": 1.0},
        }
        self.assertAlmostEqual(value_from_payload(candidate, "replay_value"), 0.8)
        self.assertAlmostEqual(value_from_payload(candidate, "replay_z"), 2.4)
        self.assertAlmostEqual(value_from_payload(candidate, "duration"), 45.0)
        # Не посчитанный признак — NaN, а не нуль: нуль модель поняла бы как
        # «перемоток не было», и это была бы другая история.
        self.assertTrue(math.isnan(value_from_payload(candidate, "replay_peak_width")))

    def test_preprocessor_builds_matrix_without_sklearn(self):
        """Числовая часть обучения не требует sklearn — значит датасет можно
        собрать и проверить даже в установке без ML-зависимостей."""
        names = feature_names("replay")
        rows = [
            {"clip_start": 0.0, "clip_end": 45.0, "vod_id": "vid",
             "replay": {"value": 0.8, "value_percentile": 0.97, "z": 2.4,
                        "prominence": 0.7, "local_baseline": 0.1, "score": 0.8,
                        "rank_percentile": 1.0, "peak_width": 3.0,
                        "is_local_max": 1.0, "position_ratio": 0.2,
                        "has_chapter": 1.0, "bucket_seconds": 10.0},
             "acoustic": {name: 1.0 for name in MEDIA_FEATURES}},
        ]
        matrix = ContextPreprocessor(names, include_text=False).fit_transform(rows)
        self.assertEqual(list(matrix.columns), names)
        self.assertTrue(matrix.notna().all().all())


class ReplayPoolTests(unittest.TestCase):
    @patch("youtube_analyzer.fetch_youtube_metadata")
    def test_pool_is_ordered_by_strength_and_carries_features(self, mock_fetch):
        mock_fetch.return_value = metadata()
        with tempfile.TemporaryDirectory() as tmp:
            pool = get_heatmap_moments(url="https://youtu.be/vid", top_k=2, pool_size=8,
                                       max_duration=30, ignore_start=20, ignore_end=20,
                                       output_dir=tmp, use_cache=False)

        self.assertGreater(len(pool), 2, "пул должен быть шире числа клипов")
        scores = [item["replay"]["score"] for item in pool]
        self.assertEqual(scores, sorted(scores, reverse=True), "пул идёт по силе")
        self.assertAlmostEqual(pool[0]["replay"]["rank_percentile"], 1.0)
        self.assertAlmostEqual(pool[-1]["replay"]["rank_percentile"], 1 / len(pool))

        # Анализатор отвечает только за свою группу: звук, речь и текст
        # добавляет обогащение медиа (CandidateMediaCache), как и на Twitch.
        for item in pool:
            self.assertEqual(item["replay_source"], "heatmap")
            for name in REPLAY_FEATURES:
                self.assertTrue(
                    math.isfinite(value_from_payload(item, name)),
                    f"{name} не посчитан для момента {item['time']}",
                )
            replay = item["replay"]
            self.assertTrue(0 < replay["value_percentile"] <= 1)
            self.assertTrue(0 <= replay["position_ratio"] <= 1)
            self.assertAlmostEqual(replay["bucket_seconds"], 10.0)

        # Пик внутри главы отмечен, и ширина пика — целое число бакетов.
        self.assertTrue(any(item["replay"]["has_chapter"] == 1.0 for item in pool))
        self.assertTrue(all(item["replay"]["peak_width"] >= 0 for item in pool))

    @patch("youtube_analyzer.fetch_youtube_metadata")
    def test_without_pool_size_behaviour_is_unchanged(self, mock_fetch):
        """Обычная нарезка YouTube не должна измениться: ровно top_k моментов
        в хронологическом порядке, как их резали до появления пула."""
        mock_fetch.return_value = metadata()
        with tempfile.TemporaryDirectory() as tmp:
            moments = get_heatmap_moments(url="https://youtu.be/vid", top_k=2,
                                          max_duration=30, ignore_start=20, ignore_end=20,
                                          output_dir=tmp, use_cache=False)
        self.assertEqual(len(moments), 2)
        times = [item["event_seconds"] for item in moments]
        self.assertEqual(times, sorted(times))

    @patch("youtube_analyzer.fetch_youtube_metadata")
    def test_no_heatmap_means_no_replay_features(self, mock_fetch):
        """Без карты перемоток кандидаты берутся из глав или ровной сетки.
        Признаков перемоток там нет — по этому признаку умный отбор и должен
        отключаться, вместо того чтобы ранжировать вслепую."""
        for heatmap_value, expected in ((None, "chapters"), (None, "uniform")):
            chapters = ([{"start_time": 100, "end_time": 200, "title": "Ch"},
                         {"start_time": 250, "end_time": 350, "title": "Ch2"}]
                        if expected == "chapters" else [])
            mock_fetch.return_value = metadata(heatmap=heatmap_value, chapters=chapters)
            with self.subTest(source=expected), tempfile.TemporaryDirectory() as tmp:
                moments = get_heatmap_moments(url="https://youtu.be/vid", top_k=2,
                                              pool_size=8, max_duration=30,
                                              output_dir=tmp, use_cache=False)
                self.assertTrue(moments)
                for item in moments:
                    self.assertEqual(item["replay_source"], expected)
                    self.assertNotIn("replay", item)
                    self.assertTrue(math.isnan(value_from_payload(item, "replay_value")))


class YoutubeMlPathTests(unittest.TestCase):
    """Пайплайн на YouTube: пул для модели, отказ без карты перемоток."""

    def _run(self, moments, **kwargs):
        import pipeline
        from storage import PeakclipStore

        params = dict(url="https://youtu.be/vid", platform="youtube", mode="highlights",
                      reranker="local_ml_only", top=2, candidate_count=8, max_duration=30)
        params.update(kwargs)
        calls = {}

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
            stack.enter_context(patch.object(pipeline, "missing_tools", return_value=[]))
            stack.enter_context(patch.object(pipeline, "get_output_dir", return_value=tmp))
            stack.enter_context(patch.object(pipeline, "PeakclipStore", return_value=store))
            stack.enter_context(patch.object(pipeline, "acquire_run_lock", return_value="lock"))
            stack.enter_context(patch.object(pipeline, "release_run_lock"))
            stack.enter_context(patch.object(
                pipeline, "ready_model", return_value=(mock.Mock(), {
                    "available": True, "feature_set": "replay", "experiment_id": "yt-1",
                })))
            heatmap_mock = stack.enter_context(patch.object(
                pipeline, "get_heatmap_moments", return_value=moments))
            stack.enter_context(patch.object(
                pipeline, "rank_pool", side_effect=lambda *a, **k: (a[2], list(reversed(a[2])))))

            def fake_create(_url, selected, _duration, **cut):
                records = []
                for row in selected:
                    record = {"candidate_id": row["candidate_id"], "clip": row["candidate_id"] + ".mp4",
                              "event_time": row["event_seconds"], "duration_s": 30}
                    records.append(record)
                    cut["on_clip"](record)
                return records

            stack.enter_context(patch.object(pipeline, "create_clips", side_effect=fake_create))
            result = pipeline.run_pipeline(**params)
            calls["heatmap"] = heatmap_mock.call_args
        return result, calls

    @staticmethod
    def _moments(count=8, source="heatmap"):
        moments = []
        for index in range(count):
            item = {
                "time": f"0:0{index}:00", "event_seconds": 60.0 * (index + 1),
                "clip_start": 60.0 * (index + 1), "clip_end": 60.0 * (index + 1) + 30,
                "z": 2.0, "raw": 0.5, "mode": "highlights", "replay_source": source,
            }
            if source == "heatmap":
                item["replay"] = {"value": 0.5, "value_percentile": 0.9, "z": 2.0,
                                  "prominence": 0.3, "local_baseline": 0.2, "score": 0.7,
                                  "rank_percentile": 1.0 - index / count, "peak_width": 3.0,
                                  "is_local_max": 1.0, "position_ratio": 0.3,
                                  "has_chapter": 0.0, "bucket_seconds": 10.0}
            moments.append(item)
        return moments

    def test_pool_is_requested_for_the_model(self):
        """Модели нужен пул шире числа клипов — иначе ей нечего пересортировывать.
        Размер берётся из candidate_count, как на Twitch."""
        result, calls = self._run(self._moments(8))
        self.assertEqual(calls["heatmap"].kwargs["pool_size"], 8)
        self.assertEqual(calls["heatmap"].kwargs["top_k"], 2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["clips"]), 2)
        # rank_pool в этом тесте переворачивает пул, значит клипы идут по
        # порядку модели, а не по силе перемоток.
        # candidate_id пайплайн собирает как "<vod>-youtube-<индекс в пуле>".
        self.assertEqual([clip["candidate_id"].rsplit("-", 1)[-1] for clip in result["clips"]],
                         ["7", "6"])

    def test_without_pool_the_plain_run_asks_for_top_k_only(self):
        """Без модели YouTube работает как раньше: пул не запрашивается."""
        result, calls = self._run(self._moments(2), reranker="off")
        self.assertIsNone(calls["heatmap"].kwargs["pool_size"])
        self.assertEqual(len(result["clips"]), 2)

    def test_missing_heatmap_refuses_the_model(self):
        """Главы и ровная сетка не несут признаков перемоток: прогон должен
        остановиться с понятной причиной, а не ранжировать по пустым признакам."""
        for source in ("chapters", "uniform"):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, "карты перемоток"):
                    self._run(self._moments(8, source=source))


class ModelPlatformGuardTests(unittest.TestCase):
    """Модель годится только для той платформы, на признаках которой училась."""

    def _ready(self, feature_set, platform):
        import local_ml_output
        fake = mock.Mock()
        fake.status.return_value = {"available": True, "feature_set": feature_set}
        with patch.object(local_ml_output, "LocalCandidateRanker", return_value=fake), \
             patch.object(local_ml_output.speech, "is_available", return_value=True):
            return local_ml_output.ready_model(platform)

    def test_chat_model_is_refused_for_youtube(self):
        with self.assertRaisesRegex(ValueError, "Twitch"):
            self._ready("media", "youtube")

    def test_replay_model_is_refused_for_twitch(self):
        with self.assertRaisesRegex(ValueError, "YouTube"):
            self._ready("replay", "twitch")

    def test_matching_model_passes(self):
        for feature_set, platform in (("media", "twitch"), ("chat", "twitch"),
                                      ("replay", "youtube"), ("replay_text", "youtube")):
            with self.subTest(feature_set=feature_set):
                _model, status = self._ready(feature_set, platform)
                self.assertEqual(status["feature_set"], feature_set)


class YoutubeLabelingRunTests(unittest.TestCase):
    """Прогон для разметки на YouTube: пул перемоток вместо чата.

    Метки для YouTube-модели собирать больше нечем: чата нет, публичных клипов
    нет, «информативный» отбор внутри пула опирается на Twitch-модель. Поэтому
    размечается верх пула по перемоткам — тот самый baseline, с которым потом и
    будет сравниваться обученная модель.
    """

    def _prepare(self, moments, **kwargs):
        import training
        from storage import PeakclipStore

        params = dict(url="https://youtu.be/vid", platform="youtube",
                      preview_count=8, candidate_count=20, max_duration=40)
        params.update(kwargs)

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
            stack.enter_context(patch.object(training, "missing_tools", return_value=[]))
            stack.enter_context(patch.object(training, "training_output_dir", return_value=tmp))
            stack.enter_context(patch.object(training, "get_vod_info",
                                             return_value=("Видео", 1800)))
            stack.enter_context(patch.object(training, "acquire_run_lock", return_value="lock"))
            stack.enter_context(patch.object(training, "release_run_lock"))
            stack.enter_context(patch.object(training, "LocalCandidateRanker"))
            collector = stack.enter_context(patch.object(training, "TwitchClipCollector"))
            heatmap_mock = stack.enter_context(patch.object(
                training, "get_heatmap_moments", return_value=moments))
            media = stack.enter_context(patch.object(training, "CandidateMediaCache"))
            media.return_value.enrich_all.side_effect = lambda items, **kw: [
                dict(item, media_status="ok", acoustic={"mean_rms_db": -20.0}) for item in items
            ]

            def fake_previews(_url, candidates, _out, **kw):
                return [{"candidate_id": item["candidate_id"],
                         "clip": item["candidate_id"] + ".mp4",
                         "event_time": item["time"], "duration_s": 40.0}
                        for item in candidates]

            stack.enter_context(patch.object(training, "create_training_previews",
                                             side_effect=fake_previews))
            result = training.prepare_training_vod(store=store, **params)
            run = store.run(result["run_id"])
            saved = store.run_candidates(result["run_id"])
            return result, run, saved, heatmap_mock.call_args, collector

    def test_youtube_run_is_labelled_from_the_replay_pool(self):
        moments = YoutubeMlPathTests._moments(20)
        result, run, saved, heatmap_call, collector = self._prepare(moments)

        # Платформа записана в параметры прогона: по ней датасет делится.
        self.assertEqual(run["params"]["platform"], "youtube")
        self.assertEqual(run["params"]["selection_mode"], "baseline")
        self.assertEqual(heatmap_call.kwargs["pool_size"], 20)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["clips"]), 8, "размечаем preview_count моментов")

        # Публичные Twitch Clips на YouTube не собираются.
        collector.assert_not_called()

        # Признаки перемоток доехали до хранилища — иначе обучать будет нечем.
        for candidate in saved:
            payload = candidate.get("replay") or {}
            self.assertTrue(payload, f"нет признаков перемоток у {candidate['candidate_id']}")
            for name in REPLAY_FEATURES:
                self.assertTrue(math.isfinite(value_from_payload(candidate, name)), name)

    def test_video_without_heatmap_is_refused(self):
        moments = YoutubeMlPathTests._moments(20, source="uniform")
        with self.assertRaisesRegex(ValueError, "карты перемоток"):
            self._prepare(moments)


class DatasetPlatformTests(unittest.TestCase):
    """Строки датасета знают свою платформу, и обучение берёт только свои."""

    HEADER = ("run_id,vod_id,candidate_id,verdict,label,label_source,run_params_json,"
              "features_json,transcript_text,baseline_rank\n")

    def _csv(self, lines):
        handle = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                             encoding="utf-8-sig", newline="")
        handle.write(self.HEADER)
        for line in lines:
            handle.write(line + "\n")
        handle.close()
        return handle.name

    def test_platform_from_params_and_from_features(self):
        import ml_training

        yt_params = json.dumps({"platform": "youtube"}).replace('"', '""')
        replay = json.dumps({"replay": {"value": 0.5}}).replace('"', '""')
        chat = json.dumps({"reaction_users": 12}).replace('"', '""')
        path = self._csv([
            f'r1,v1,c1,approve,1,training,"{yt_params}","{replay}",текст,1',
            # Старые прогоны платформу не писали — её выдаёт состав признаков.
            f'r2,v2,c2,reject,0,training,,"{replay}",текст,2',
            f'r3,v3,c3,approve,1,training,,"{chat}",текст,3',
        ])
        try:
            rows, _audit = ml_training.load_labeled_rows(path)
        finally:
            os.unlink(path)

        self.assertEqual([row["platform"] for row in rows], ["youtube", "youtube", "twitch"])
        self.assertEqual(len(ml_training.rows_for_platform(rows, "youtube")), 2)
        self.assertEqual(len(ml_training.rows_for_platform(rows, "twitch")), 1)

    def test_feature_set_decides_the_platform(self):
        """Набор признаков и платформа связаны жёстко: replay-модель никогда не
        должна увидеть чатовую строку, и наоборот."""
        from ml_features import platform_of

        self.assertEqual(platform_of("replay"), "youtube")
        self.assertEqual(platform_of("replay_text"), "youtube")
        self.assertEqual(platform_of("chat"), "twitch")
        self.assertEqual(platform_of("combined"), "twitch")


if __name__ == "__main__":
    unittest.main(verbosity=2)
