"""Integration and unit tests for framing rerender, outside motion diagnostics, and version switching."""
import csv
import json
import os
import shutil
import subprocess
import sys
import uuid
import numpy as np
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import local_mode; local_mode.enable()
import app
from config import FFMPEG, OUTPUT_DIR
import vertical as v
from jobs import clip_versions, rerender_framing, rerender


def post_render(client, path, **kwargs):
    headers = dict(kwargs.pop("headers", {}))
    headers.setdefault("Idempotency-Key", f"test-render-{uuid.uuid4().hex}")
    return client.post(path, headers=headers, **kwargs)


def test_outside_motion_alignment_and_veto_removal():
    """Тест диагностической метрики outside_motion_ratio и снятия безусловных вето."""
    geom = v.Geometry(1920, 1080, 30.0, 1.0)
    crop = v.crop_geometry(geom)

    # 1. Соответствие индексов: n-1 интервалов и n точек траектории
    # 5 интервалов (t=0..4) на 6 кадров (idx=0..5)
    raw_motion = np.ones((5, 100), dtype=np.float32)

    # На интервале t=2 происходит склейка / скачок спикера (> crop.crop_w * 0.35)
    # Интервал t=2 должен быть исключён и из числителя, и из знаменателя
    path = [(0, 100.0), (1, 100.0), (2, 100.0), (3, 900.0), (4, 900.0), (5, 900.0)]
    ratio = v._outside_motion_ratio(raw_motion, path, crop, geom)
    assert 0.0 <= ratio <= 1.0, f"Ratio out of bounds: {ratio}"

    # 2. Проверка снятия вето в choose_auto_template при confident ASD
    class DummyTrack:
        def __init__(self, x=100, y=100, w=100, h=100):
            self.box = (x, y, w, h)
            self.x = x

    class MockAnalysisASD:
        def __init__(self):
            self.ok = True
            self.tracks = [DummyTrack(200), DummyTrack(800)]
            self.logical_tracks = self.tracks
            self.spread = 600
            self.asd_path = [(0, 200), (1, 800)]
            self.asd_confidence = 0.95
            self.asd_shots = [(0, 1)]
            self.conference_grid = False
            self.path = [(0, 200), (1, 800)]
            self.shots = [(0, 1)]
            self.static_x = 500
            self.webcam = None
            self.webcam_refusal = "no webcam"
            self.layout_geom = None
            self.speaker_clarity = 0.0
            self.speaker_cuts = 0
            self.speaker_path = []
            self.raw_motion = np.ones((5, 100), dtype=np.float32)
            self.geom = geom

    analysis_asd = MockAnalysisASD()
    decision = v.choose_auto_template(analysis_asd, crop, after_speaker=True)
    assert decision.render_mode == "asd", f"Expected asd, got {decision.render_mode}"
    assert decision.template == "speaker_focus", f"Expected speaker_focus, got {decision.template}"

    # 3. Проверка снятия вето в evaluate_crop_fitness
    class MockAnalysisFitness:
        def __init__(self):
            self.ok = True
            self.tracks = [DummyTrack(960)]
            self.logical_tracks = self.tracks
            self.spread = 0
            self.face_span = 200
            self.path = [(0, 960.0), (1, 960.0)]
            self.shots = [(0, 1)]
            self.static_x = 657
            self.geom = geom
            self.raw_motion = np.zeros((1, 192), dtype=np.float32)
            self.raw_motion[0, 0:20] = 10.0
            self.raw_motion[0, 172:192] = 10.0
            self.importance = np.zeros((2, 192), dtype=np.float32)
            self.importance[:, 80:110] = 5.0

    fit, mode, coverage, detail = v.evaluate_crop_fitness(MockAnalysisFitness(), crop)
    assert fit is True, f"Expected fit=True, got {fit}: {detail}"
    print("test_outside_motion_alignment_and_veto_removal PASSED")


def test_refusal_separation():
    """Тест разделения технической применимости и авторекомендаций."""
    geom = v.Geometry(1920, 1080, 30.0, 1.0)
    crop = v.crop_geometry(geom)

    class FakeAnalysis:
        def __init__(self, tracks_count):
            self.ok = True
            self.tracks = list(range(tracks_count))
            self.spread = 500
            self.path = [(0, 100), (1, 100)]
            self.shots = [(0, 1)]
            self.static_x = 100
            self.webcam = None
            self.layout_geom = None
            self.asd_path = []

    # smart не должен отклоняться при 1, 2, 3, 4, 6 людях в кадре
    for count in (1, 2, 3, 4, 6):
        fa = FakeAnalysis(count)
        why = v.refusal("smart", fa, crop)
        assert why is None, f"Expected None for smart with {count} tracks, got {why}"

    # asd и layout сохраняют технические отказы при отсутствии данных
    fa_missing = FakeAnalysis(2)
    why_asd = v.refusal("asd", fa_missing, crop)
    assert why_asd is not None and "asd:" in why_asd, f"Expected asd refusal, got {why_asd}"

    why_layout = v.refusal("layout", fa_missing, crop)
    assert why_layout is not None and "layout:" in why_layout, f"Expected layout refusal, got {why_layout}"
    print("test_refusal_separation PASSED")


def test_rerender_framing_api_and_versions():
    client = TestClient(app.app)

    # 1. Валидация: пустой clip_url
    res_empty = post_render(client, "/api/clips/rerender-framing", json={
        "clip_url": "",
        "mode": "auto"
    })
    assert res_empty.status_code == 400

    # 2. Валидация: несуществующий файл
    res_missing = post_render(client, "/api/clips/rerender-framing", json={
        "clip_url": "/files/definitely_missing_12345.mp4",
        "mode": "auto"
    })
    assert res_missing.status_code == 404

    test_folder = "_test_framing_suite"
    test_dir = os.path.join(OUTPUT_DIR, test_folder)
    os.makedirs(test_dir, exist_ok=True)

    try:
        clean_name = "test_clip.clean.mp4"
        vert_name = "test_clip_vertical.mp4"
        clean_path = os.path.join(test_dir, clean_name)
        vert_path = os.path.join(test_dir, vert_name)
        ass_path = os.path.join(test_dir, "test_clip.ass")
        csv_path = os.path.join(test_dir, "clips.csv")

        # Создаем тестовое видео 1280x720 16:9
        cmd = [
            FFMPEG, "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=1280x720:d=1.0:r=25",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "1.0",
            "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac",
            clean_path
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        shutil.copy2(clean_path, vert_path)

        with open(ass_path, "w", encoding="utf-8") as f:
            f.write("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Тест кадрирования\n")

        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["clip", "title", "duration_s"])
            writer.writeheader()
            writer.writerow({"clip": vert_name, "title": "Заголовок 1", "duration_s": "1.0"})

        # Валидация недопустимых ссылок ('undefined', 'null', '')
        for bad_url in ["undefined", "null", "", "   "]:
            res_bad_framing = post_render(client, "/api/clips/rerender-framing", json={"clip_url": bad_url, "mode": "crop"})
            assert res_bad_framing.status_code == 400, f"Expected 400 for clip_url={bad_url}"
            res_bad_switch = client.post("/api/clips/switch-version", json={"clip_url": bad_url, "version_id": "v1"})
            assert res_bad_switch.status_code == 400, f"Expected 400 for switch version with clip_url={bad_url}"
            res_bad_title = post_render(client, "/api/clips/rerender-title", json={"clip_url": bad_url, "new_title": "Test"})
            assert res_bad_title.status_code == 400, f"Expected 400 for title rerender with clip_url={bad_url}"

        # Валидация ручного режима
        res_no_crop = post_render(client, "/api/clips/rerender-framing", json={
            "clip_url": f"/files/{test_folder}/{vert_name}",
            "mode": "manual"
        })
        assert res_no_crop.status_code == 400

        res_bad_crop = post_render(client, "/api/clips/rerender-framing", json={
            "clip_url": f"/files/{test_folder}/{vert_name}",
            "mode": "manual",
            "manual_crop": {"x": 0.8, "y": 0.0, "width": 0.5, "height": 1.0}
        })
        assert res_bad_crop.status_code == 400

        # Успешный manual перерендер (v2)
        res_manual = post_render(client, "/api/clips/rerender-framing", json={
            "clip_url": f"/files/{test_folder}/{vert_name}",
            "mode": "manual",
            "manual_crop": {"x": 0.25, "y": 0.0, "width": 0.5, "height": 1.0}
        })
        assert res_manual.status_code == 200, res_manual.text
        data_manual = res_manual.json()
        assert data_manual["ok"] is True
        assert data_manual["version_id"] == "v2"
        assert data_manual["mode"] == "manual"
        assert data_manual["results"][0]["version_id"] == "v2", \
            "опрос очереди отдаёт results[0] даже для одиночного кадрирования"
        assert os.path.isfile(os.path.join(test_dir, "test_clip_vertical.v2.mp4"))
        assert os.path.isfile(os.path.join(test_dir, "test_clip_vertical.clean.v2.mp4"))

        # Успешный blur перерендер (v3)
        res_blur = post_render(client, "/api/clips/rerender-framing", json={
            "clip_url": f"/files/{test_folder}/{vert_name}",
            "mode": "blur"
        })
        assert res_blur.status_code == 200, res_blur.text
        data_blur = res_blur.json()
        assert data_blur["version_id"] == "v3"
        assert data_blur["mode"] == "blur"
        assert os.path.isfile(os.path.join(test_dir, "test_clip_vertical.v3.mp4"))
        assert os.path.isfile(os.path.join(test_dir, "test_clip_vertical.clean.v3.mp4"))

        # Успешный smart перерендер (v4)
        res_smart = post_render(client, "/api/clips/rerender-framing", json={
            "clip_url": f"/files/{test_folder}/{vert_name}",
            "mode": "smart"
        })
        assert res_smart.status_code == 200, res_smart.text
        data_smart = res_smart.json()
        assert data_smart["version_id"] == "v4"
        assert data_smart["mode"] == "smart"
        assert os.path.isfile(os.path.join(test_dir, "test_clip_vertical.v4.mp4"))
        assert os.path.isfile(os.path.join(test_dir, "test_clip_vertical.clean.v4.mp4"))

        # Переключение версии на v2
        res_switch = client.post("/api/clips/switch-version", json={
            "clip_url": f"/files/{test_folder}/{vert_name}",
            "version_id": "v2"
        })
        assert res_switch.status_code == 200, res_switch.text
        assert res_switch.json()["active_version"] == "v2"

        # Последующий прожиг заголовка поверх активной версии (v2)
        from auth import ratelimit
        ratelimit.reset("render:testclient")
        ratelimit.reset("render:127.0.0.1")
        ratelimit.reset("render:local")

        res_title = post_render(client, "/api/clips/rerender-title", json={
            "clip_url": f"/files/{test_folder}/{vert_name}",
            "subtitle_url": f"/files/{test_folder}/test_clip.ass",
            "new_title": "Обновленный заголовок v2",
            "subtitle_style": "tiktok_classic"
        })
        assert res_title.status_code == 200, res_title.text
        assert res_title.json()["title"] == "Обновленный заголовок v2"

        # Проверка защиты от сбоев при ошибке субтитров
        # Портим ASS
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write("INVALID ASS CONTENT WITHOUT HEADER\nDialogue: bad\n")

        res_fail = post_render(client, "/api/clips/rerender-framing", json={
            "clip_url": f"/files/{test_folder}/{vert_name}",
            "mode": "smart"
        })
        assert res_fail.status_code == 500, f"Expected 500 on subtitle failure, got {res_fail.status_code}: {res_fail.text}"

        # The title burn is itself a version. Failed framing must neither add
        # another version nor move the active pointer away from that burn.
        manifest = clip_versions.load(test_dir, "test_clip")
        assert len(manifest["versions"]) == 5, manifest
        assert manifest["active"] == res_title.json()["version_id"], manifest

        print("test_rerender_framing_api_and_versions PASSED")
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)


def test_real_clip_smart_multiperson_if_available():
    """Тест перерендера реального многолюдного клипа, если доступен в output."""
    real_run = os.path.join(OUTPUT_DIR, "d1625cb5-4aa6-440c-be51-5deb68daf1c7")
    clean_src = os.path.join(real_run, "clip_3_1-15-00_Бля, такого трештока.clean.mp4")
    vert_src = os.path.join(real_run, "clip_3_1-15-00_Бля, такого трештока_vertical.mp4")
    ass_src = os.path.join(real_run, "clip_3_1-15-00_Бля, такого трештока.ass")

    if not (os.path.isfile(clean_src) and os.path.isfile(vert_src)):
        print("Real clip files not found; skipping real clip integration test.")
        return

    test_folder = "_test_real_clip_suite"
    test_dir = os.path.join(OUTPUT_DIR, test_folder)
    os.makedirs(test_dir, exist_ok=True)

    try:
        shutil.copy2(clean_src, os.path.join(test_dir, "clip_3.clean.mp4"))
        shutil.copy2(vert_src, os.path.join(test_dir, "clip_3_vertical.mp4"))
        if os.path.isfile(ass_src):
            shutil.copy2(ass_src, os.path.join(test_dir, "clip_3.ass"))

        # Явный smart перерендер через rerender_framing.render_framing
        payload = {
            "clip_url": f"/files/{test_folder}/clip_3_vertical.mp4",
            "mode": "smart"
        }
        res = rerender_framing.render_framing(payload, user=None)
        assert res["ok"] is True
        assert res["version_id"] == "v2"
        assert res["mode"] == "smart"
        assert len(res["versions"]) == 2
        assert res["versions"][1]["active"] is True

        v2_mp4 = os.path.join(test_dir, "clip_3_vertical.v2.mp4")
        v2_clean = os.path.join(test_dir, "clip_3_vertical.clean.v2.mp4")
        assert os.path.isfile(v2_mp4)
        assert os.path.isfile(v2_clean)

        v2_geom = v.probe_geometry(v2_mp4)
        clean_geom = v.probe_geometry(clean_src)
        assert abs(v2_geom.fps - clean_geom.fps) < 0.1
        assert abs(v2_geom.src_w / v2_geom.src_h - 9 / 16) < 0.01

        print("test_real_clip_smart_multiperson_if_available PASSED")
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)


def test_extract_clip_speech_intervals_metadata_and_ass():
    """Тест извлечения речевых интервалов из метаданных анализа и fallback на .ass."""
    test_dir = os.path.join(OUTPUT_DIR, "_test_speech_intervals")
    os.makedirs(test_dir, exist_ok=True)
    try:
        clean_base = "clip_test_1"
        duration = 30.0

        # 1. Проверка парсинга candidates.json + local_ml_run.json
        ml_data = {
            "clips": [
                {
                    "clip": f"{clean_base}.mp4",
                    "vertical_file": f"{clean_base}_vertical.mp4",
                    "candidate_id": "cand_123",
                    "clip_version": {
                        "render_window": {"start": 100.0, "end": 130.0}
                    }
                }
            ]
        }
        with open(os.path.join(test_dir, "local_ml_run.json"), "w", encoding="utf-8") as f:
            json.dump(ml_data, f)

        cand_data = [
            {
                "candidate_id": "cand_123",
                "analysis_window": {"start": 95.0, "end": 135.0},
                "transcript": [
                    {"start": 10.0, "end": 15.0},  # VOD: 105..110 -> Clip: 5..10
                    {"start": 16.0, "end": 20.0},  # VOD: 111..115 -> Clip: 11..15
                    {"start": 20.5, "end": 25.0},  # VOD: 115.5..120 -> Clip: 15.5..20
                ]
            }
        ]
        with open(os.path.join(test_dir, "candidates.json"), "w", encoding="utf-8") as f:
            json.dump(cand_data, f)

        res = rerender_framing.extract_clip_speech_intervals(test_dir, clean_base, duration)
        assert len(res) == 1, f"Expected 1 merged interval, got {res}"
        assert abs(res[0][0] - 4.5) < 1e-4 and abs(res[0][1] - 20.5) < 1e-4

        # 2. Проверка fallback на .ass (когда candidates.json нет)
        os.remove(os.path.join(test_dir, "candidates.json"))
        ass_content = (
            "[Script Info]\nTitle: Test\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Dialogue: 0,0:00:02.00,0:00:05.00,TitleOverlay,,0,0,0,,Заголовок\n"
            "Dialogue: 0,0:00:02.00,0:00:05.00,TitlePlate,,0,0,0,,{\\p1}m 0 0{\\p0}\n"
            "Dialogue: 0,0:00:03.00,0:00:06.00,Default,,0,0,0,,Первая фраза речи\n"
            "Dialogue: 0,0:00:10.00,0:00:12.00,Default,,0,0,0,,Вторая фраза речи\n"
        )
        with open(os.path.join(test_dir, f"{clean_base}.ass"), "w", encoding="utf-8-sig") as f:
            f.write(ass_content)

        res_ass = rerender_framing.extract_clip_speech_intervals(test_dir, clean_base, duration)
        assert len(res_ass) == 2, f"Expected 2 intervals from ASS fallback, got {res_ass}"
        assert abs(res_ass[0][0] - 2.5) < 1e-4 and abs(res_ass[0][1] - 6.5) < 1e-4
        assert abs(res_ass[1][0] - 9.5) < 1e-4 and abs(res_ass[1][1] - 12.5) < 1e-4

        # 3. Проверка None, когда нет ни метаданных, ни ASS (неизвестные интервалы)
        res_none = rerender_framing.extract_clip_speech_intervals(test_dir, "completely_unknown_clip", duration)
        assert res_none is None, f"Expected None for missing speech data, got {res_none}"

        # 4. Проверка [], когда метаданные найдены, но подтверждено отсутствие речи (transcript: [])
        empty_base = "clip_empty_speech"
        ml_empty = {
            "clips": [{
                "clip": f"{empty_base}.mp4",
                "candidate_id": "cand_empty",
                "clip_version": {"render_window": {"start": 0.0, "end": 10.0}}
            }]
        }
        with open(os.path.join(test_dir, "local_ml_run.json"), "w", encoding="utf-8") as f:
            json.dump(ml_empty, f)
        cand_empty = [{
            "candidate_id": "cand_empty",
            "analysis_window": {"start": 0.0, "end": 10.0},
            "transcript": []
        }]
        with open(os.path.join(test_dir, "candidates.json"), "w", encoding="utf-8") as f:
            json.dump(cand_empty, f)

        res_confirmed_empty = rerender_framing.extract_clip_speech_intervals(test_dir, empty_base, 10.0)
        assert res_confirmed_empty == [], f"Expected [] for confirmed silence, got {res_confirmed_empty}"

        # 5. Проверка None, когда метаданных нет, а ASS содержит только заголовок и плашку (без речи)
        title_only_base = "clip_title_only"
        ass_title_only = (
            "[Script Info]\nTitle: Only Title\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Dialogue: 0,0:00:00.00,0:00:10.00,TitleOverlay,,0,0,0,,Заголовок клипа\n"
            "Dialogue: 0,0:00:00.00,0:00:10.00,TitlePlate,,0,0,0,,{\\p1}m 0 0{\\p0}\n"
        )
        with open(os.path.join(test_dir, f"{title_only_base}.ass"), "w", encoding="utf-8-sig") as f:
            f.write(ass_title_only)

        res_title_only = rerender_framing.extract_clip_speech_intervals(test_dir, title_only_base, 10.0)
        assert res_title_only is None, f"Expected None for title-only ASS, got {res_title_only}"

        print("test_extract_clip_speech_intervals_metadata_and_ass PASSED")
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)


def test_manual_and_blur_skip_face_analysis():
    """Тест того, что для manual, blur и crop анализ лиц вообще не вызывается."""
    test_dir = os.path.join(OUTPUT_DIR, "_test_skip_analysis")
    os.makedirs(test_dir, exist_ok=True)
    try:
        clean_path = os.path.join(test_dir, "clip_skip.clean.mp4")
        vert_path = os.path.join(test_dir, "clip_skip_vertical.mp4")
        cmd = [
            FFMPEG, "-y",
            "-f", "lavfi", "-i", "color=c=green:s=1280x720:d=1.0:r=25",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "1.0",
            "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac",
            clean_path
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        shutil.copy2(clean_path, vert_path)

        called_analysis = []
        orig_basic = v.basic_scene_analysis

        def tracked_basic(*args, **kwargs):
            called_analysis.append(args)
            return orig_basic(*args, **kwargs)

        v.basic_scene_analysis = tracked_basic
        try:
            # manual
            rerender_framing.render_framing({
                "clip_url": f"/files/_test_skip_analysis/clip_skip_vertical.mp4",
                "mode": "manual",
                "manual_crop": {"x": 0.1, "y": 0.0, "width": 0.5, "height": 1.0}
            }, user=None)
            assert len(called_analysis) == 0, f"Analysis should NOT be called for manual, got {len(called_analysis)}"

            # blur
            rerender_framing.render_framing({
                "clip_url": f"/files/_test_skip_analysis/clip_skip_vertical.mp4",
                "mode": "blur"
            }, user=None)
            assert len(called_analysis) == 0, f"Analysis should NOT be called for blur, got {len(called_analysis)}"
        finally:
            v.basic_scene_analysis = orig_basic
        print("test_manual_and_blur_skip_face_analysis PASSED")
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)


def test_cut_ass_not_burned_on_reframe():
    """Регрессия 2026-10-18: «перерендерил клип в полный кадр с размытием —
    вылезли вторые субтитры; со вставкой фото вторые пропадают».

    Нарезка кладёт рядом с клипом со словами .ass (субтитры стилем по
    умолчанию под холст 16:9 — для ссылки «Субтитры»), но в кадр их не
    вшивает: окно клипа рисует субтитры поверх чистого файла, в файл они
    ложатся по «Вшить в MP4». Перекадрирование вжигало этот .ass в новую
    вертикаль, а версия кадра не помнила, что в ней что-то вшито, — окно
    рисовало свои субтитры поверх вшитых. Со вставкой превью играет чистый
    мастер без наложения, поэтому там второй слой и пропадал.
    """
    import hashlib
    import cutter
    import subtitles as subs
    from jobs import clip_versions

    def digest(path):
        with open(path, "rb") as fh:
            return hashlib.sha1(fh.read()).hexdigest()

    def active(res):
        return next(ver for ver in res["versions"] if ver["active"])

    job = "_test_reframe_cut_ass"
    folder = os.path.join(OUTPUT_DIR, job)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    try:
        base = "clip_1_0-00-05_Кадр"
        # Как после нарезки: чистые мастера, главные имена — ссылки на них.
        for name, size in ((f"{base}.clean.mp4", "1280x720"), (f"{base}_vertical.clean.mp4", "720x1280")):
            subprocess.run([FFMPEG, "-v", "error", "-y",
                            "-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration=2",
                            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-shortest",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", os.path.join(folder, name)], check=True)
        cutter.link_or_copy(os.path.join(folder, f"{base}.clean.mp4"), os.path.join(folder, f"{base}.mp4"))
        cutter.link_or_copy(os.path.join(folder, f"{base}_vertical.clean.mp4"),
                            os.path.join(folder, f"{base}_vertical.mp4"))
        words = [{"word": "Привет", "start": 0.2, "end": 0.9}, {"word": "мир", "start": 1.0, "end": 1.7}]
        subs.save_words(os.path.join(folder, f"{base}.words.json"), words, 2.0, language="ru",
                        canvas={"horizontal": [1280, 720], "vertical": [720, 1280]})
        # .ass — тем же вызовом, что в cutter.create_clips: только субтитры, холст горизонтали.
        ass_path = os.path.join(folder, f"{base}.ass")
        subs.write_ass([{"words": words}], 0.0, 2.0, ass_path=ass_path,
                       style_id=subs.DEFAULT_STYLE_ID, canvas=(1280, 720))
        assert os.path.isfile(ass_path)
        with open(os.path.join(folder, "clips.csv"), "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["clip", "vertical_file", "title", "subtitles", "words"])
            writer.writeheader()
            writer.writerow({"clip": f"{base}.mp4", "vertical_file": f"{base}_vertical.mp4", "title": "Кадр",
                             "subtitles": {"burned": False, "style": subs.DEFAULT_STYLE_ID, "position": "auto"},
                             "words": True})

        url = f"/files/{job}/{base}_vertical.mp4"
        main_v = os.path.join(folder, f"{base}_vertical.mp4")
        clean_v = os.path.join(folder, f"{base}_vertical.clean.mp4")
        record = {"clip": f"{base}.mp4"}

        # Свежий клип: в новый кадр не вшивается ничего, и версия так и говорит —
        # окно рисует субтитры поверх чистого файла один раз.
        for mode in ("blur", "crop", "auto"):
            res = rerender_framing.render_framing({"clip_url": url, "mode": mode}, user=None)
            assert res["ok"] is True, res
            assert digest(main_v) == digest(clean_v), f"{mode}: .ass нарезки вжёгся в новую вертикаль"
            assert active(res)["subtitles"] is None, f"{mode}: {active(res)}"
            assert clip_versions.burned_subtitles(record, job) is None
        assert os.path.isfile(ass_path), "ссылка «Субтитры» не должна пропадать"

        # Оформление вшили — новый кадр получает его же, из .ass прожига, и версия
        # это помнит: окно играет файл без наложения.
        burned = rerender.burn({"clip_url": f"/files/{job}/{base}.mp4", "vertical_url": url,
                                "new_title": "Кадр", "subtitle_style": subs.DEFAULT_STYLE_ID,
                                "subtitles": {"enabled": True, "style": "neon_drop", "position": "top"}},
                               None)
        assert burned["subtitles"] == {"style": "neon_drop", "position": "top"}, burned
        with open(ass_path, encoding="utf-8-sig") as fh:
            styles = {line.split(",", 4)[3] for line in fh if line.startswith("Dialogue:")}
        # Один слой субтитров (выбранный стиль) и заголовок с подложкой.
        assert {s for s in styles if not s.startswith("Title")} == {"NeonDrop"}, styles
        res = rerender_framing.render_framing({"clip_url": url, "mode": "blur"}, user=None)
        assert digest(main_v) != digest(clean_v), "вшитое оформление потерялось при смене кадра"
        assert active(res)["subtitles"] == {"style": "neon_drop", "position": "top"}, active(res)

        # Назад к исходнику: его снимок вернул .ass нарезки, но вшитым он от этого не стал.
        clip_versions.activate(folder, base, "v1")
        assert os.path.isfile(ass_path)
        res = rerender_framing.render_framing({"clip_url": url, "mode": "crop"}, user=None)
        assert digest(main_v) == digest(clean_v), "после возврата к исходнику .ass нарезки вжёгся"
        assert active(res)["subtitles"] is None

        # Старый клип (слов нет): субтитры вшиты при нарезке, .ass — их запись,
        # и новый кадр получает их, как раньше.
        os.remove(os.path.join(folder, f"{base}.words.json"))
        rerender_framing.render_framing({"clip_url": url, "mode": "blur"}, user=None)
        assert digest(main_v) != digest(clean_v), "у старого клипа субтитры пропали при смене кадра"
        print("test_cut_ass_not_burned_on_reframe PASSED")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_queue_refusal_and_recovery():
    """Тест обработки отказа воркером: status done, ok False, http_status 400, refusal."""
    item_refusal = {
        "clip_url": "/files/nonexistent/missing.mp4",
        "mode": "layout"
    }
    # locate_and_validate вызовет RerenderError(404)
    res = rerender_framing.run_framing(item_refusal, user_id=None)
    assert res["status"] == "done", f"Expected top-level status 'done', got {res['status']}"
    assert res["ok"] is False
    assert res["http_status"] == 404
    assert res["error_type"] == "error"
    assert "Файл клипа не найден" in res["error"]
    assert len(res["results"]) == 1
    assert res["results"][0]["status"] == 404

    # Проверка, что 500 исключения не маскируются
    orig_render = rerender_framing.render_framing
    def raise_500(*args, **kwargs):
        raise rerender.RerenderError(500, "Internal error")
    rerender_framing.render_framing = raise_500
    try:
        try:
            rerender_framing.run_framing(item_refusal, user_id=None)
            assert False, "Expected 500 error to be re-raised"
        except rerender.RerenderError as exc:
            assert exc.status == 500
    finally:
        rerender_framing.render_framing = orig_render

    # Проверка, что технический сбой рендера (без отказа кадрирования) даёт 500, а не отказ режима 400
    test_dir = os.path.join(OUTPUT_DIR, "_test_tech_failure")
    os.makedirs(test_dir, exist_ok=True)
    try:
        clean_path = os.path.join(test_dir, "clip_tech.clean.mp4")
        vert_path = os.path.join(test_dir, "clip_tech_vertical.mp4")
        cmd = [
            FFMPEG, "-y",
            "-f", "lavfi", "-i", "color=c=black:s=1280x720:d=1.0:r=25",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "1.0",
            "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac",
            clean_path
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        shutil.copy2(clean_path, vert_path)

        orig_rvfs = v.render_vertical_from_source
        def mock_failed_render(*args, **kwargs):
            return {"fallback_from": ["ffmpeg died with sigkill"], "out_path": None}
        v.render_vertical_from_source = mock_failed_render
        try:
            try:
                rerender_framing.render_framing({
                    "clip_url": f"/files/_test_tech_failure/clip_tech_vertical.mp4",
                    "mode": "blur"
                }, user=None)
                assert False, "Expected RerenderError on failed render"
            except rerender.RerenderError as exc:
                assert exc.status == 500, f"Expected 500 for technical failure, got {exc.status}"
                assert exc.error_type == "error", f"Expected error_type 'error', got {exc.error_type}"
        finally:
            v.render_vertical_from_source = orig_rvfs
        # Detection crashes and unreadable frames are technical errors, not
        # evidence that this clip has no webcam.
        from unittest.mock import patch
        from types import SimpleNamespace
        for failure in (RuntimeError("detector failed"), SimpleNamespace(ok=False)):
            kwargs = ({"side_effect": failure} if isinstance(failure, Exception)
                      else {"return_value": failure})
            with patch.object(v, "basic_scene_analysis", **kwargs):
                try:
                    rerender_framing.render_framing({
                        "clip_url": "/files/_test_tech_failure/clip_tech_vertical.mp4",
                        "mode": "layout"
                    }, user=None)
                    assert False, "Expected technical analysis error"
                except rerender.RerenderError as exc:
                    assert exc.status == 500
                    assert exc.error_type == "error"
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)

    print("test_queue_refusal_and_recovery PASSED")


if __name__ == "__main__":
    test_outside_motion_alignment_and_veto_removal()
    test_refusal_separation()
    test_rerender_framing_api_and_versions()
    test_extract_clip_speech_intervals_metadata_and_ass()
    test_manual_and_blur_skip_face_analysis()
    test_cut_ass_not_burned_on_reframe()
    test_queue_refusal_and_recovery()
    test_real_clip_smart_multiperson_if_available()
    print("ALL FRAMING TESTS PASSED SUCCESSFULLY!")
