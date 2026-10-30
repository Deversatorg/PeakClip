"""Integration test for POST /api/clips/rerender-title endpoint."""
import csv
import json
import os
import shutil
import sys
import tempfile
import uuid
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


import local_mode; local_mode.enable()
import app
from config import OUTPUT_DIR, FFMPEG


def post_render(client, path, **kwargs):
    headers = dict(kwargs.pop("headers", {}))
    headers.setdefault("Idempotency-Key", f"test-render-{uuid.uuid4().hex}")
    return client.post(path, headers=headers, **kwargs)

def test_rerender_clip_title_api():
    client = TestClient(app.app)

    # 1. Validation test: empty title
    res_empty = post_render(client, "/api/clips/rerender-title", json={
        "clip_url": "/files/non_existent.mp4",
        "new_title": "   "
    })
    assert res_empty.status_code == 400, f"Expected 400 for empty title, got {res_empty.status_code}"

    # A very long title should fail validation before libass/FFmpeg receives it.
    res_long = post_render(client, "/api/clips/rerender-title", json={
        "clip_url": "/files/non_existent.mp4", "new_title": "X" * 201})
    assert res_long.status_code == 422, res_long.text
    res_at_limit = post_render(client, "/api/clips/rerender-title", json={
        "clip_url": "/files/non_existent.mp4", "new_title": "X" * 200})
    assert res_at_limit.status_code == 404, res_at_limit.text

    # 2. Validation test: non-existent file
    res_missing = post_render(client, "/api/clips/rerender-title", json={
        "clip_url": "/files/definitely_missing_12345.mp4",
        "new_title": "Какой-то заголовок"
    })
    assert res_missing.status_code == 404, f"Expected 404 for missing file, got {res_missing.status_code}"

    # 3. Validation test: path traversal attempt outside OUTPUT_DIR
    res_traversal = post_render(client, "/api/clips/rerender-title", json={
        "clip_url": "/files/../../app.py",
        "new_title": "Хакерское название"
    })
    assert res_traversal.status_code in (400, 404), f"Expected 400 or 404, got {res_traversal.status_code}"

    # 4. Successful re-render test with mock/real media inside OUTPUT_DIR
    test_folder_name = "_test_rerender_run"
    test_dir = os.path.join(OUTPUT_DIR, test_folder_name)
    os.makedirs(test_dir, exist_ok=True)

    try:
        clip_name = "clip_1.mp4"
        clip_path = os.path.join(test_dir, clip_name)
        ass_path = os.path.join(test_dir, "clip_1.ass")
        csv_path = os.path.join(test_dir, "clips.csv")

        # Generate a small 1-second mp4 file using ffmpeg
        cmd = [
            FFMPEG, "-y",
            "-f", "lavfi", "-i", "color=c=black:s=720x1280:d=1.0:r=25",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "1.0",
            "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac",
            clip_path
        ]
        import subprocess
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)

        # Initial minimal ASS
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Привет мир\n")

        # Initial CSV
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["clip", "title", "duration_s"])
            writer.writeheader()
            writer.writerow({"clip": clip_name, "title": "Старое название", "duration_s": "1.0"})

        new_title = "Новое супер название клипа"
        res = post_render(client, "/api/clips/rerender-title", json={
            "clip_url": f"/files/{test_folder_name}/{clip_name}",
            "subtitle_url": f"/files/{test_folder_name}/clip_1.ass",
            "new_title": new_title,
            "subtitle_style": "tiktok_classic",
            "title_style": {"mode": "static"},
            "color_grade": {
                "brightness": 0.08,
                "contrast": 1.15,
                "saturation": 1.2,
                "gamma": 0.95
            }
        })

        assert res.status_code == 200, f"Expected 200, got {res.status_code}: {res.text}"
        data = res.json()
        assert data["ok"] is True
        assert data["title"] == new_title
        assert data["title_style"]["mode"] == "static"
        assert data["color_grade"]["contrast"] == 1.15
        assert f"/files/{test_folder_name}/{clip_name}?t=" in data["url"]

        # Check backup created
        backup_path = clip_path + ".orig.mp4"
        assert os.path.isfile(backup_path), "Backup .orig.mp4 must be created on first burn"

        # Check CSV updated
        with open(csv_path, "r", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
            assert len(rows) == 1
            assert rows[0]["title"] == new_title, f"Expected {new_title}, got {rows[0]['title']}"
            assert json.loads(rows[0]["title_style"])["mode"] == "static"
            assert json.loads(rows[0]["color_grade"])["brightness"] == 0.08

        # Check ASS updated with TitleOverlay
        with open(ass_path, "r", encoding="utf-8-sig") as f:
            ass_content = f.read()
            assert "TitleOverlay" in ass_content
            # Uppercase title in ASS dialogue
            assert "НОВОЕ" in ass_content
            title_line = next(line for line in ass_content.splitlines()
                              if line.startswith("Dialogue: 2,") and "НОВОЕ" in line)
            assert r"\fad(" not in title_line, "Static title must not fade out"

        # 5. Clean master test: when .clean.mp4 exists, burns directly from clean master
        clean_clip_name = "clip_clean.mp4"
        clean_clip_path = os.path.join(test_dir, clean_clip_name)
        clean_master_path = os.path.join(test_dir, "clip_clean.clean.mp4")
        shutil.copy2(clip_path, clean_clip_path)
        shutil.copy2(clip_path, clean_master_path)

        res_clean = post_render(client, "/api/clips/rerender-title", json={
            "clip_url": f"/files/{test_folder_name}/{clean_clip_name}",
            "new_title": "Чистый рендер без дублей",
            "subtitle_style": "tiktok_classic"
        })
        assert res_clean.status_code == 200, f"Expected 200, got {res_clean.status_code}"
        assert not os.path.isfile(clean_clip_path + ".orig.mp4"), "When .clean.mp4 is available, .orig.mp4 should not be created"

        # 6. Dual-target parallel burning test: both horizontal and vertical targets simultaneously
        v_clip_name = "clip_1_vertical.mp4"
        v_clip_path = os.path.join(test_dir, v_clip_name)
        shutil.copy2(clip_path, v_clip_path)

        res_dual = post_render(client, "/api/clips/rerender-title", json={
            "clip_url": f"/files/{test_folder_name}/{clip_name}",
            "vertical_url": f"/files/{test_folder_name}/{v_clip_name}",
            "subtitle_url": f"/files/{test_folder_name}/clip_1.ass",
            "new_title": "Параллельный прожиг двух клипов",
            "subtitle_style": "tiktok_classic"
        })
        assert res_dual.status_code == 200, f"Expected 200 for dual burn, got {res_dual.status_code}: {res_dual.text}"
        data_dual = res_dual.json()
        assert data_dual["ok"] is True
        assert data_dual["vertical_url"] is not None
        assert f"{v_clip_name}?t=" in data_dual["vertical_url"]
        assert os.path.isfile(v_clip_path), "Vertical clip must exist after parallel burn"

        print("All API rerender tests PASSED successfully!")
    finally:
        if os.path.exists(test_dir):
            shutil.rmtree(test_dir, ignore_errors=True)


def test_rerender_title_batch_api():
    client = TestClient(app.app)

    # 1. Empty batch
    res_empty = post_render(client, "/api/clips/rerender-title-batch", json={"items": []})
    assert res_empty.status_code == 200
    assert res_empty.json() == {"ok": True, "results": []}

    # 2. Batch with valid and invalid items
    test_folder_name = "_test_rerender_batch_run"
    test_dir = os.path.join(OUTPUT_DIR, test_folder_name)
    os.makedirs(test_dir, exist_ok=True)

    try:
        clip1_name = "clip_batch_1.mp4"
        clip2_name = "clip_batch_2.mp4"
        clip1_path = os.path.join(test_dir, clip1_name)
        clip2_path = os.path.join(test_dir, clip2_name)

        import subprocess
        for cp in (clip1_path, clip2_path):
            cmd = [
                FFMPEG, "-y",
                "-f", "lavfi", "-i", "color=c=blue:s=720x1280:d=1.0:r=25",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                "-t", "1.0",
                "-c:v", "libx264", "-preset", "ultrafast",
                "-c:a", "aac",
                cp
            ]
            subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)

        batch_payload = {
            "items": [
                {
                    "clip_url": f"/files/{test_folder_name}/{clip1_name}",
                    "new_title": "Пакетный заголовок 1"
                },
                {
                    "clip_url": f"/files/{test_folder_name}/{clip2_name}",
                    "new_title": "Пакетный заголовок 2"
                },
                {
                    "clip_url": f"/files/{test_folder_name}/missing.mp4",
                    "new_title": "Несуществующий файл"
                }
            ]
        }

        res = post_render(client, "/api/clips/rerender-title-batch", json=batch_payload)
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        results = data["results"]
        assert len(results) == 3

        # Item 1 succeeded
        assert results[0]["ok"] is True
        assert results[0]["title"] == "Пакетный заголовок 1"
        assert f"{clip1_name}?t=" in results[0]["url"]

        # Item 2 succeeded
        assert results[1]["ok"] is True
        assert results[1]["title"] == "Пакетный заголовок 2"
        assert f"{clip2_name}?t=" in results[1]["url"]

        # Item 3 failed gracefully without failing the whole batch
        assert results[2]["ok"] is False
        assert "не найден" in results[2]["error"].lower() or "not found" in results[2]["error"].lower()

        print("All API batch rerender tests PASSED successfully!")
    finally:
        if os.path.exists(test_dir):
            shutil.rmtree(test_dir, ignore_errors=True)


def _make_clip(path, colour="black"):
    import subprocess
    subprocess.run([
        FFMPEG, "-y",
        "-f", "lavfi", "-i", f"color=c={colour}:s=720x1280:d=1.0:r=25",
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
        "-t", "1.0", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", path,
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)


def _digest(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def test_restore_title_api():
    """Return to the original version after two burns, preserving its media and metadata."""
    client = TestClient(app.app)
    folder = "_test_restore_run"
    test_dir = os.path.join(OUTPUT_DIR, folder)
    os.makedirs(test_dir, exist_ok=True)
    try:
        clip_path = os.path.join(test_dir, "clip_r.mp4")
        ass_path = os.path.join(test_dir, "clip_r.ass")
        csv_path = os.path.join(test_dir, "clips.csv")
        _make_clip(clip_path)
        original_ass = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
                        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, "
                        "MarginV, Effect, Text\n"
                        "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Привет мир\n")
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(original_ass)
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["clip", "title", "duration_s"])
            writer.writeheader()
            writer.writerow({"clip": "clip_r.mp4", "title": "Исходное название",
                             "duration_s": "1.0"})
        before = _digest(clip_path)
        url = f"/files/{folder}/clip_r.mp4"

        # Selecting the already active original is harmless and idempotent.
        original = client.post("/api/clips/restore-title", json={"clip_url": url})
        assert original.status_code == 200, original.text
        assert original.json()["active_version"] == "v1"

        for title in ("Первая правка", "Вторая правка"):
            res = post_render(client, "/api/clips/rerender-title", json={
                "clip_url": url, "subtitle_url": f"/files/{folder}/clip_r.ass",
                "new_title": title})
            assert res.status_code == 200, res.text
            assert res.json()["active_version"] != "v1"
            assert any(version["id"] == "v1" for version in res.json()["versions"])
        assert _digest(clip_path) != before, "прожиг должен был изменить файл"

        res = client.post("/api/clips/restore-title", json={"clip_url": url})
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["restored"] is True and data["title"] == "Исходное название"
        assert f"/files/{folder}/clip_r.mp4?t=" in data["url"]

        assert _digest(clip_path) == before, "видео должно вернуться к исходнику"
        with open(ass_path, encoding="utf-8-sig") as f:
            assert f.read() == original_ass
        with open(csv_path, encoding="utf-8-sig") as f:
            assert list(csv.DictReader(f))[0]["title"] == "Исходное название"
        from jobs import clip_versions
        history = clip_versions.load(test_dir, "clip_r")
        assert history["active"] == "v1"
        assert len(history["versions"]) == 3

        # The original stays selectable after another visit to the editor.
        assert client.post("/api/clips/restore-title", json={"clip_url": url}).status_code == 200
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)


if __name__ == "__main__":
    test_rerender_clip_title_api()
    test_rerender_title_batch_api()
    test_restore_title_api()
