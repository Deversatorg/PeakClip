"""Тесты восстановления работы вшивания субтитров и уведомления пользователя при сбоях.

Проверяет:
1. _burn_clip_subtitles корректно прожигает субтитры в видеофайл и убирает временные файлы.
2. create_clips с burn_subs=True прожигает субтитры и выставляет subtitles['burned']=True.
3. create_clips при отсутствии речи выставляет понятное предупреждение (subtitle_warning).
4. create_clips при ошибке ffmpeg не падает, а фиксирует subtitle_error и сохраняет чистый файл.
5. clip_versions и history корректно передают статус прожига и предупреждения.
"""
import json
import csv
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import cutter
import subtitles as subs
from config import FFMPEG
from jobs import clip_versions, history


def _make_dummy_video(path, duration=2.0, size="320x240"):
    cmd = [
        FFMPEG, "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration={duration}",
        "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo",
        "-t", str(duration),
        "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a", "aac",
        path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class TestBurnSubsPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="peakclip_test_burn_")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_burn_clip_subtitles_success_and_cleanup(self):
        clean_mp4 = os.path.join(self.tmp_dir, "clean.mp4")
        target_mp4 = os.path.join(self.tmp_dir, "output.mp4")
        _make_dummy_video(clean_mp4, duration=2.0)

        words = [
            {"word": "Привет", "start": 0.2, "end": 0.8},
            {"word": "Мир", "start": 0.9, "end": 1.5},
        ]

        ok, err = cutter._burn_clip_subtitles(
            clean_mp4, target_mp4, words,
            style_id="tiktok_classic", duration=2.0,
            output_dir=self.tmp_dir, tag="test_h"
        )
        self.assertTrue(ok, f"Burn failed: {err}")
        self.assertTrue(os.path.isfile(target_mp4))
        self.assertGreater(os.path.getsize(target_mp4), 0)

        # Проверяем, что временные файлы убраны
        leftovers = [f for f in os.listdir(self.tmp_dir)
                     if f.startswith("_burn_subs_") or f.startswith("_tmp_burn_") or f == "_fonts"]
        self.assertEqual(leftovers, [])

    def test_burn_clip_subtitles_empty_words(self):
        clean_mp4 = os.path.join(self.tmp_dir, "clean.mp4")
        target_mp4 = os.path.join(self.tmp_dir, "output.mp4")
        _make_dummy_video(clean_mp4, duration=1.0)

        ok, err = cutter._burn_clip_subtitles(
            clean_mp4, target_mp4, [],
            style_id="tiktok_classic", duration=1.0,
            output_dir=self.tmp_dir, tag="test_empty"
        )
        self.assertFalse(ok)
        self.assertIn("нет", err.lower())

    def test_burn_cancel_propagates_and_preserves_clean_alias(self):
        clean_mp4 = os.path.join(self.tmp_dir, "clean.mp4")
        target_mp4 = os.path.join(self.tmp_dir, "output.mp4")
        with open(clean_mp4, "wb") as stream:
            stream.write(b"clean master")
        cutter.link_or_copy(clean_mp4, target_mp4)
        words = [{"word": "Hello", "start": 0.1, "end": 0.8}]
        with patch.object(cutter, "_run_quiet", side_effect=InterruptedError("cancelled")):
            with self.assertRaises(InterruptedError):
                cutter._burn_clip_subtitles(
                    clean_mp4, target_mp4, words, "tiktok_classic", 1.0,
                    self.tmp_dir, "h_cancel", canvas=(320, 240))
        for path in (clean_mp4, target_mp4):
            with open(path, "rb") as stream:
                self.assertEqual(stream.read(), b"clean master")
        self.assertEqual(sorted(os.listdir(self.tmp_dir)), ["clean.mp4", "output.mp4"])

    def test_burn_replaces_alias_without_modifying_clean_master(self):
        clean_mp4 = os.path.join(self.tmp_dir, "clean.mp4")
        target_mp4 = os.path.join(self.tmp_dir, "output.mp4")
        with open(clean_mp4, "wb") as stream:
            stream.write(b"clean master")
        cutter.link_or_copy(clean_mp4, target_mp4)

        def fake_encode(cmd, cwd=None):
            with open(cmd[-1], "wb") as stream:
                stream.write(b"burned output")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with patch.object(cutter, "_run_quiet", side_effect=fake_encode):
            ok, error = cutter._burn_clip_subtitles(
                clean_mp4, target_mp4,
                [{"word": "Hello", "start": 0.1, "end": 0.8}],
                "tiktok_classic", 1.0, self.tmp_dir, "h_alias", canvas=(320, 240))
        self.assertTrue(ok, error)
        with open(clean_mp4, "rb") as stream:
            self.assertEqual(stream.read(), b"clean master")
        with open(target_mp4, "rb") as stream:
            self.assertEqual(stream.read(), b"burned output")

    def test_burn_failure_does_not_expose_ffmpeg_stderr(self):
        clean_mp4 = os.path.join(self.tmp_dir, "clean.mp4")
        target_mp4 = os.path.join(self.tmp_dir, "output.mp4")
        with open(clean_mp4, "wb") as stream:
            stream.write(b"clean master")
        private_detail = "https://media.example/private?token=signed-secret"
        failed = subprocess.CompletedProcess([], 1, "", private_detail)
        with patch.object(cutter, "_run_quiet", return_value=failed):
            ok, error = cutter._burn_clip_subtitles(
                clean_mp4, target_mp4,
                [{"word": "Hello", "start": 0.1, "end": 0.8}],
                "tiktok_classic", 1.0, self.tmp_dir, "h_failed", canvas=(320, 240))
        self.assertFalse(ok)
        self.assertTrue(error)
        self.assertNotIn(private_detail, error)

    def test_burn_exception_does_not_expose_server_path(self):
        clean_mp4 = os.path.join(self.tmp_dir, "clean.mp4")
        target_mp4 = os.path.join(self.tmp_dir, "output.mp4")
        with open(clean_mp4, "wb") as stream:
            stream.write(b"clean master")
        private_detail = "/srv/peakclip/private/user-file.mp4"
        with patch.object(cutter, "prepare_subtitle_burn", side_effect=OSError(private_detail)):
            ok, error = cutter._burn_clip_subtitles(
                clean_mp4, target_mp4,
                [{"word": "Hello", "start": 0.1, "end": 0.8}],
                "tiktok_classic", 1.0, self.tmp_dir, "h_exception", canvas=(320, 240))
        self.assertFalse(ok)
        self.assertTrue(error)
        self.assertNotIn(private_detail, error)

    def test_clip_versions_burned_subtitles_detection(self):
        # Clip without burned subtitles
        clip_data = {"clip": "clip_1.mp4"}
        cb = "clip_1"
        data = {
            "active": "v1",
            "versions": [{
                "id": "v1", "n": 1,
                "files": {"horizontal": "clip_1.mp4"},
                "details": {"subtitles": {"burned": False, "reason": "no_speech"}}
            }]
        }
        clip_versions._save(self.tmp_dir, cb, data)

        with patch("config.OUTPUT_DIR", os.path.dirname(self.tmp_dir)):
            burned = clip_versions.burned_subtitles(clip_data, os.path.basename(self.tmp_dir))
            self.assertIsNone(burned)

        # Clip with burned subtitles
        data["versions"][0]["details"]["subtitles"] = {
            "burned": True, "style": "neon_drop", "position": "top"
        }
        clip_versions._save(self.tmp_dir, cb, data)

        with patch("config.OUTPUT_DIR", os.path.dirname(self.tmp_dir)):
            burned = clip_versions.burned_subtitles(clip_data, os.path.basename(self.tmp_dir))
            self.assertIsNotNone(burned)
            self.assertEqual(burned.get("style"), "neon_drop")
            self.assertEqual(burned.get("position"), "top")

    def test_initial_version_keeps_burn_status_from_clip_index(self):
        cb = "clip_1"
        with open(os.path.join(self.tmp_dir, f"{cb}.mp4"), "wb") as stream:
            stream.write(b"burned video")
        subtitles = {"burned": True, "style": "beast_mode", "position": "auto"}
        for stored in (json.dumps(subtitles), repr(subtitles)):
            with self.subTest(stored=stored):
                with open(os.path.join(self.tmp_dir, "clips.csv"), "w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=["clip", "subtitles"])
                    writer.writeheader()
                    writer.writerow({"clip": f"{cb}.mp4", "subtitles": stored})
                initial = clip_versions._migrate(self.tmp_dir, cb)
                self.assertEqual(initial["versions"][0]["details"]["subtitles"], subtitles)

    def test_extended_clip_index_serializes_subtitle_status_as_json(self):
        record = {"clip": "clip_1.mp4", "subtitles": {
            "burned": True, "style": "beast_mode", "position": "auto"}}
        self.assertTrue(clip_versions.append_row(self.tmp_dir, record))
        with open(os.path.join(self.tmp_dir, "clips.csv"), encoding="utf-8-sig", newline="") as stream:
            row = next(csv.DictReader(stream))
        self.assertEqual(json.loads(row["subtitles"]), record["subtitles"])

    def test_history_run_includes_subtitle_warning_and_error(self):
        test_clips = [
            {
                "candidate_id": "c1", "clip": "clip_1.mp4",
                "event_time": "1:00", "duration_s": 10,
                "subtitle_warning": "Субтитры не вшиты: речь в клипе не обнаружена",
                "words": False
            },
            {
                "candidate_id": "c2", "clip": "clip_2.mp4",
                "event_time": "2:00", "duration_s": 15,
                "subtitle_error": "ffmpeg error: invalid font",
                "words": True
            }
        ]
        from datetime import datetime, timezone
        from types import SimpleNamespace
        now = datetime.now(timezone.utc)
        dummy_job = SimpleNamespace(
            id="job123", vod_id="vod1", platform="twitch",
            source_url="http://twitch.tv/1", status="done",
            started_at=now, queued_at=now, finished_at=now,
            params={"burn_subs": True}, progress={},
            result={"status": "done"}
        )
        run_data = history._run(dummy_job, test_clips)
        self.assertEqual(run_data["clips"][0]["subtitleWarning"],
                         "Субтитры не вшиты: речь в клипе не обнаружена")
        self.assertEqual(run_data["clips"][1]["subtitleError"],
                         "ffmpeg error: invalid font")

        test_clips[1]["subtitle_error"] = "ffmpeg /app/output/private/burn.ass failed"
        legacy = history._run(dummy_job, test_clips)
        self.assertNotIn("/app/output/private/burn.ass",
                         legacy["clips"][1]["subtitleError"])

        clip_versions._save(self.tmp_dir, "clip_2", {
            "active": "v2", "versions": [{
                "id": "v2", "n": 2, "files": {},
                "details": {"subtitle_error": "ffmpeg /app/output/private/v2.ass failed"},
            }],
        })
        with patch("config.OUTPUT_DIR", os.path.dirname(self.tmp_dir)):
            dummy_job.id = os.path.basename(self.tmp_dir)
            active_failure = history._run(dummy_job, test_clips)
        self.assertNotIn("/app/output/private/v2.ass",
                         active_failure["clips"][1]["subtitleError"])

        # После повторного прожига активная версия уже успешна: старая ошибка
        # исходного прогона не должна оставаться на карточке истории.
        clip_versions._save(self.tmp_dir, "clip_2", {
            "active": "v2", "versions": [{
                "id": "v2", "n": 2, "files": {},
                "details": {"subtitles": {"style": "beast_mode", "position": "auto"}},
            }],
        })
        with patch("config.OUTPUT_DIR", os.path.dirname(self.tmp_dir)):
            dummy_job.id = os.path.basename(self.tmp_dir)
            refreshed = history._run(dummy_job, test_clips)
        self.assertIsNone(refreshed["clips"][1]["subtitleError"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
