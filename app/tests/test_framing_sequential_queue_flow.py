"""End-to-end integration test verifying real sequential framing rerenders through RQ queue:
- Rerender 1 (manual)
- Rerender 2 (blur) on same card without page reload
- Switch version (v1 -> v2)
- Rerender 3 (manual) on same card
Verifies that:
- Requests go through real FastAPI endpoints into Redis queue (HTTP 202).
- Real background RQ worker processes the jobs.
- GET /api/renders/{id} returns completed results.
- Card state preserves original 16:9 clip URL without reloading page or losing URL.
"""
import csv
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
import uuid

# Этот тест создаёт пользователя в указанной БД и запускает настоящий ffmpeg
# и RQ worker. Общий run_all.py не должен делать это на базе разработчика.
if os.environ.get("PEAKCLIP_RUN_FRAMING_E2E") != "1":
    print("пропущен: реальный framing E2E запускается с PEAKCLIP_RUN_FRAMING_E2E=1")
    sys.exit(0)

from fastapi.testclient import TestClient

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

# Своя временная база, как у test_queue.py: раньше тест писал пользователя
# test_flow_runner@example.com и задачи прямо в базу из PEAKCLIP_DATABASE_URL —
# то есть в рабочую базу разработчика — и не убирал их. Окружение ставится
# ДО импорта приложения: настройки читаются при импорте.
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not SOURCE_URL:
    print("пропущен: не задан PEAKCLIP_DATABASE_URL")
    sys.exit(0)
_source = make_url(SOURCE_URL)
TEMP_DB = f"peakclip_framingseq_{uuid.uuid4().hex[:8]}"
_admin = create_engine(_source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with _admin.connect() as _connection:
    _connection.execute(text(f'CREATE DATABASE "{TEMP_DB}"'))
os.environ["PEAKCLIP_DATABASE_URL"] = _source.set(database=TEMP_DB).render_as_string(
    hide_password=False)
_migrate = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
                          env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
if _migrate.returncode != 0:
    print(_migrate.stdout, _migrate.stderr)
    sys.exit(1)


def drop_temp_db():
    try:
        import db as db_module
        db_module.reset()
    except Exception:
        pass
    with _admin.connect() as connection:
        connection.execute(text(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{TEMP_DB}'"))
        connection.execute(text(f'DROP DATABASE IF EXISTS "{TEMP_DB}"'))
    _admin.dispose()


import app as webapp  # noqa: E402
from config import FFMPEG, OUTPUT_DIR
from db import session_factory
from models import User, Job
from auth import passwords, sessions, ratelimit
from jobs import queue


def create_or_get_test_user():
    with session_factory()() as db:
        user = db.query(User).filter(User.email == "test_flow_runner@example.com").first()
        if not user:
            user = User(
                email="test_flow_runner@example.com",
                password_hash=passwords.hash_password("test_pass_12345"),
                display_name="Flow Tester",
                email_verified_at=datetime.now(timezone.utc),
                accepted_terms_at=datetime.now(timezone.utc),
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        token = sessions.create(db, user)
        db.commit()
        return user, token


def render_headers():
    return {"Idempotency-Key": f"test-render-{uuid.uuid4().hex}"}


def simulate_apply_framing_result(card, result):
    """Accurately mirrors frontend applyFramingResult and applyBurnResult logic (frontend editorPageCardResults.ts)."""
    field = card["field"]
    ds = field["dataset"]

    # In applyBurnResult:
    clip_url = result.get("clip_url")
    if clip_url and clip_url not in ("undefined", "null", ""):
        ds["url"] = clip_url

    vert_url = result.get("vertical_url") or result.get("vurl")
    if vert_url and vert_url not in ("undefined", "null", ""):
        ds["vurl"] = vert_url

    sub_url = result.get("sub_url") or result.get("subtitle_url")
    if sub_url and sub_url not in ("undefined", "null", ""):
        ds["sub"] = sub_url

    if "versions" in result:
        card["versions"] = result["versions"]
    if "active_version" in result:
        card["active_version"] = result["active_version"]
    elif "version_id" in result:
        card["active_version"] = result["version_id"]


def wait_for_render_client(client, render_id, timeout_sec=60):
    start = time.time()
    while time.time() - start < timeout_sec:
        res = client.get(f"/api/renders/{render_id}")
        assert res.status_code == 200, f"Error getting render status: {res.status_code} {res.text}"
        data = res.json()
        status = data.get("status")
        if status == "done":
            results = data.get("results") or []
            item = results[0] if results else data
            assert item.get("ok") is True, f"Render failed: {item}"
            return item
        elif status == "error":
            raise RuntimeError(f"Render job errored: {data}")
        time.sleep(1.0)
    raise TimeoutError(f"Render job {render_id} timed out after {timeout_sec}s")


def start_render_worker():
    """Свой воркер очереди перерисовок — в потоке этого же процесса.

    Раньше тест ждал внешний render-worker, слушающий тот же Redis. В
    полном прогоне тестов (свой номер базы Redis) его нет, и тест падал по
    таймауту, хотя сама перерисовка работала. Сигналы RQ ставит только в
    главном потоке, поэтому их здесь нет, а таймаут задачи — по таймеру.
    """
    import threading
    from rq import SimpleWorker
    from rq.timeouts import TimerDeathPenalty

    class ThreadWorker(SimpleWorker):
        death_penalty_class = TimerDeathPenalty

        def _install_signal_handlers(self):
            pass

    target = queue.render_queue()
    stop = threading.Event()

    def loop():
        worker = ThreadWorker([target], connection=target.connection)
        while not stop.is_set():
            worker.work(burst=True, logging_level="WARNING")
            stop.wait(0.5)

    threading.Thread(target=loop, daemon=True).start()
    return stop


def test_sequential_queue_flow():
    worker_stop = start_render_worker()
    user, token = create_or_get_test_user()
    user_id_str = str(user.id)
    ratelimit.reset(f"render:{user_id_str}")

    job_id = uuid.uuid4()
    with session_factory()() as db:
        job = Job(id=job_id, user_id=user.id, platform="twitch", source_url="https://twitch.tv/videos/123", status="done", params={}, result={})
        db.add(job)
        db.commit()

    test_folder = str(job_id)
    test_dir = os.path.join(OUTPUT_DIR, test_folder)
    os.makedirs(test_dir, exist_ok=True)

    try:
        clip_name = "clip_seq.mp4"
        clean_name = "clip_seq.clean.mp4"
        vert_name = "clip_seq_vertical.mp4"
        clip_path = os.path.join(test_dir, clip_name)
        clean_path = os.path.join(test_dir, clean_name)
        vert_path = os.path.join(test_dir, vert_name)
        ass_path = os.path.join(test_dir, "clip_seq.ass")
        csv_path = os.path.join(test_dir, "clips.csv")

        # 1. Generate real 16:9 test video with FFmpeg
        cmd = [
            FFMPEG, "-y",
            "-f", "lavfi", "-i", "color=c=purple:s=1280x720:d=1.5:r=25",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "1.5",
            "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac",
            clean_path
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        shutil.copy2(clean_path, clip_path)
        shutil.copy2(clean_path, vert_path)

        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(
                "[Script Info]\n"
                "ScriptType: v4.00+\n"
                "PlayResX: 1080\n"
                "PlayResY: 1920\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                "Style: Default,Arial,60,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:00.00,0:00:01.50,Default,,0,0,0,,Тест последовательного рендера\n"
            )

        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["clip", "title", "duration_s"])
            writer.writeheader()
            writer.writerow({"clip": vert_name, "title": "Последовательный тест", "duration_s": "1.5"})

        original_clip_url = f"/files/{test_folder}/{clip_name}"
        initial_vert_url = f"/files/{test_folder}/{vert_name}"

        # Initialize the frontend card object exactly as the editor page renders it
        card = {
            "domKey": "0",
            "dataset": {
                "clipKey": "0",
                "candidate": "cand_seq_001",
                "runId": "run_seq_test"
            },
            "field": {
                "dataset": {
                    "clipId": "0",
                    "candidateId": "cand_seq_001",
                    "runId": "run_seq_test",
                    "url": original_clip_url,
                    "origUrl": original_clip_url,
                    "vurl": initial_vert_url,
                    "sub": f"/files/{test_folder}/clip_seq.ass",
                    "style": "tiktok_classic"
                },
                "value": "Последовательный тест"
            },
            "versions": []
        }

        with TestClient(webapp.app) as client:
            client.cookies.set(sessions.COOKIE_NAME, token)

            # -------------------------------------------------------------
            # STEP 1: Первый перерендер (ручная рамка, v2) через РЕАЛЬНУЮ ОЧЕРЕДЬ
            # -------------------------------------------------------------
            print("--- STEP 1: Первый перерендер (manual, v2) ---")
            req1_url = card["field"]["dataset"]["url"]
            assert req1_url == original_clip_url, f"Expected {original_clip_url}, got {req1_url}"

            res1 = client.post("/api/clips/rerender-framing", json={
                "clip_url": req1_url,
                "vertical_url": card["field"]["dataset"]["vurl"],
                "subtitle_url": card["field"]["dataset"]["sub"],
                "mode": "manual",
                "manual_crop": {"x": 0.2, "y": 0.0, "width": 0.5, "height": 1.0}
            }, headers=render_headers())
            assert res1.status_code == 202, f"Expected 202 from queue, got {res1.status_code}: {res1.text}"
            render_id_1 = res1.json()["render_id"]
            print(f"Render 1 enqueued: render_id={render_id_1}, waiting for worker...")

            result1 = wait_for_render_client(client, render_id_1)
            print(f"Render 1 done: version={result1.get('version_id')}, vurl={result1.get('vertical_url')}")
            print(f"Render 1 versions: {result1.get('versions')}")
            assert result1.get("ok") is True
            assert result1.get("version_id") == "v2"

            # Применяем результат кадрирования к карточке (applyFramingResult)
            simulate_apply_framing_result(card, result1)

            # Проверяем карточку: исходная ссылка ОБЯЗАНА сохраниться, вертикальное видео обновлено
            assert card["field"]["dataset"]["url"] == original_clip_url, (
                f"Исходная ссылка повреждена после 1-го перерендера: {card['field']['dataset']['url']}"
            )
            assert os.path.isfile(os.path.join(test_dir, "clip_seq_vertical.v2.mp4")), "Файл v2 должен существовать"

            # -------------------------------------------------------------
            # STEP 2: Второй перерендер (blur, v3) НА ТОЙ ЖЕ КАРТОЧКЕ БЕЗ ОБНОВЛЕНИЯ СТРАНИЦЫ
            # -------------------------------------------------------------
            print("--- STEP 2: Второй перерендер (blur, v3) без перезагрузки ---")
            req2_url = card["field"]["dataset"]["url"]
            assert req2_url == original_clip_url, (
                f"Второй перерендер получил повреждённый URL: {req2_url}"
            )

            res2 = client.post("/api/clips/rerender-framing", json={
                "clip_url": req2_url,
                "vertical_url": card["field"]["dataset"]["vurl"],
                "subtitle_url": card["field"]["dataset"]["sub"],
                "mode": "blur"
            }, headers=render_headers())
            assert res2.status_code == 202, f"Expected 202 from queue, got {res2.status_code}: {res2.text}"
            render_id_2 = res2.json()["render_id"]
            print(f"Render 2 enqueued: render_id={render_id_2}, waiting for worker...")

            result2 = wait_for_render_client(client, render_id_2)
            print(f"Render 2 done: version={result2.get('version_id')}, vurl={result2.get('vertical_url')}")
            assert result2.get("ok") is True
            assert result2.get("version_id") == "v3"

            # Применяем результат кадрирования к карточке
            simulate_apply_framing_result(card, result2)

            # Проверяем карточку: исходная ссылка ПО-ПРЕЖНЕМУ СОХРАНЕНА!
            assert card["field"]["dataset"]["url"] == original_clip_url, (
                f"Исходная ссылка повреждена после 2-го перерендера: {card['field']['dataset']['url']}"
            )
            assert bool(card["field"]["dataset"]["vurl"])
            assert os.path.isfile(os.path.join(test_dir, "clip_seq_vertical.v3.mp4")), "Файл v3 должен существовать"

            # -------------------------------------------------------------
            # STEP 3: Переключение версии (v1 -> v2) НА ТОЙ ЖЕ КАРТОЧКЕ
            # -------------------------------------------------------------
            print("--- STEP 3: Переключение версии на v2 ---")
            req3_switch_url = card["field"]["dataset"]["url"]
            assert req3_switch_url == original_clip_url, (
                f"Переключение версий получило повреждённый URL: {req3_switch_url}"
            )

            res_switch = client.post("/api/clips/switch-version", json={
                "clip_url": req3_switch_url,
                "version_id": "v2"
            })
            assert res_switch.status_code == 200, f"Expected 200, got {res_switch.status_code}: {res_switch.text}"
            switch_data = res_switch.json()
            assert switch_data.get("ok") is True
            assert switch_data.get("active_version") == "v2"

            # Применяем результат переключения к карточке
            simulate_apply_framing_result(card, switch_data)

            # Проверяем карточку: исходная ссылка ПО-ПРЕЖНЕМУ ЦЕЛА!
            assert card["field"]["dataset"]["url"] == original_clip_url, (
                f"Исходная ссылка повреждена после переключения версий: {card['field']['dataset']['url']}"
            )
            assert card["active_version"] == "v2"
            assert bool(card["field"]["dataset"]["vurl"])

            # -------------------------------------------------------------
            # STEP 4: Третий перерендер (manual, v4) НА ТОЙ ЖЕ КАРТОЧКЕ БЕЗ ОБНОВЛЕНИЯ СТРАНИЦЫ
            # -------------------------------------------------------------
            print("--- STEP 4: Третий перерендер (manual, v4) без перезагрузки ---")
            req4_url = card["field"]["dataset"]["url"]
            assert req4_url == original_clip_url, (
                f"Третий перерендер получил повреждённый URL: {req4_url}"
            )

            res3 = client.post("/api/clips/rerender-framing", json={
                "clip_url": req4_url,
                "vertical_url": card["field"]["dataset"]["vurl"],
                "subtitle_url": card["field"]["dataset"]["sub"],
                "mode": "manual",
                "manual_crop": {"x": 0.4, "y": 0.0, "width": 0.5, "height": 1.0}
            }, headers=render_headers())
            assert res3.status_code == 202, f"Expected 202 from queue, got {res3.status_code}: {res3.text}"
            render_id_3 = res3.json()["render_id"]
            print(f"Render 3 enqueued: render_id={render_id_3}, waiting for worker...")

            result3 = wait_for_render_client(client, render_id_3)
            print(f"Render 3 done: version={result3.get('version_id')}, vurl={result3.get('vertical_url')}")
            assert result3.get("ok") is True
            assert result3.get("version_id") == "v4"

            # Применяем результат кадрирования к карточке
            simulate_apply_framing_result(card, result3)

            # Финальная проверка карточки: исходная ссылка не повреждена и не потеряна!
            assert card["field"]["dataset"]["url"] == original_clip_url, (
                f"Исходная ссылка повреждена после 3-го перерендера: {card['field']['dataset']['url']}"
            )
            assert card["active_version"] == "v4"
            assert os.path.isfile(os.path.join(test_dir, "clip_seq_vertical.v4.mp4")), "Файл v4 должен существовать"

            # Проверяем список версий
            versions = result3.get("versions") or []
            v_ids = [v["version_id"] for v in versions]
            assert "v1" in v_ids and "v2" in v_ids and "v3" in v_ids and "v4" in v_ids, f"All versions present: {v_ids}"

            print("=== ВСЕ ЭТАПЫ ПОСЛЕДОВАТЕЛЬНОГО ПЕРЕРЕНДЕРА И ПЕРЕКЛЮЧЕНИЯ УСПЕШНО ПРОЙДЕНЫ! ===")

    finally:
        worker_stop.set()
        shutil.rmtree(test_dir, ignore_errors=True)


if __name__ == "__main__":
    try:
        test_sequential_queue_flow()
    finally:
        drop_temp_db()
