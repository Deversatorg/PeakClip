"""Хранилище результатов: заливка, подписанные ссылки, владелец, уборка.

Тест работает на СВОЕЙ базе и в СВОЁМ бакете, которые создаёт и удаляет сам.
Видео — настоящее, секунда цветного поля от ffmpeg: превью снимается реальным
вызовом, а не подменой.

Пропускается без PEAKCLIP_DATABASE_URL, без доступного хранилища (MinIO из
docker-compose.yml на 127.0.0.1:9000) или без ffmpeg.

    py tests/test_storage.py
"""
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
ENDPOINT = os.environ.get("PEAKCLIP_TEST_STORAGE_ENDPOINT", "http://127.0.0.1:9000")
if not SOURCE_URL:
    print("пропущен: не задан PEAKCLIP_DATABASE_URL")
    sys.exit(0)

try:
    urllib.request.urlopen(ENDPOINT + "/minio/health/live", timeout=3)
except Exception as exc:
    print(f"пропущен: хранилище недоступно ({exc})")
    sys.exit(0)

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

source = make_url(SOURCE_URL)
suffix = uuid.uuid4().hex[:8]
temp_name = f"peakclip_storagetest_{suffix}"
temp_url = source.set(database=temp_name).render_as_string(hide_password=False)
bucket = f"peakclip-test-{suffix}"

admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin_engine.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{temp_name}"'))

os.environ.update({
    "PEAKCLIP_DATABASE_URL": temp_url,
    "PEAKCLIP_LAB": "false",
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    "PEAKCLIP_STORAGE_BUCKET": bucket,
    "PEAKCLIP_STORAGE_ENDPOINT": ENDPOINT,
    "PEAKCLIP_STORAGE_ACCESS_KEY": os.environ.get("PEAKCLIP_TEST_STORAGE_KEY", "peakclip"),
    "PEAKCLIP_STORAGE_SECRET_KEY": os.environ.get("PEAKCLIP_TEST_STORAGE_SECRET",
                                                  "peakclip-dev-secret"),
})

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)
    return condition


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""


def run():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not check(migrate.returncode == 0, f"схема не накатилась:\n{migrate.stderr}"):
        return

    from fastapi.testclient import TestClient

    import app as webapp
    import blobs
    from auth import passwords
    from auth.sessions import now
    from config import FFMPEG, OUTPUT_DIR
    from datetime import timedelta
    from db import session_factory
    from jobs import cleanup, links, storage_audit, uploads
    from models import Clip, Job, User
    from sqlalchemy import select

    blobs.ensure_bucket()

    def make_user(email):
        with session_factory()() as db:
            user = User(email=email, password_hash=passwords.hash_password("dlinnyiparol"),
                        display_name=email.split("@")[0], email_verified_at=now(),
                        accepted_terms_at=now())
            db.add(user)
            db.commit()
            return user.id

    owner_id = make_user("owner@example.com")
    other_id = make_user("other@example.com")

    # Задача, как её оставляет воркер: папка по идентификатору, клип, вертикаль,
    # субтитры. Видео — секунда цветного поля.
    with session_factory()() as db:
        job = Job(user_id=owner_id, status="done", platform="twitch",
                  source_url="https://twitch.tv/videos/1", vod_id="1",
                  title="Проверочный стрим", params={"reranker": "off", "vertical": "blur"},
                  started_at=now(), finished_at=now())
        db.add(job)
        db.commit()
        job_id = job.id

    folder = os.path.join(OUTPUT_DIR, str(job_id))
    os.makedirs(folder, exist_ok=True)
    clip_name = "clip_1_0-01-00_Проверка.mp4"
    vertical_name = "clip_1_0-01-00_Проверка_vertical.mp4"
    for name in (clip_name, vertical_name):
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                        "-i", "color=c=blue:s=320x180:d=1", "-pix_fmt", "yuv420p",
                        os.path.join(folder, name)], check=True)
    with open(os.path.join(folder, "clip_1_0-01-00_Проверка.ass"), "w", encoding="utf-8") as fh:
        fh.write("[Script Info]\n")

    record = {"clip": clip_name, "vertical_file": vertical_name, "candidate_id": "c1",
              "event_time": "0:01:00", "duration_s": 1.0, "title": "Проверка"}

    # --- заливка --------------------------------------------------------------
    files = uploads.store_clip(job_id, record, folder)
    check(set(files) == {"horizontal", "vertical", "subtitle", "thumb"},
          f"залиты не все файлы клипа: {sorted(files)}")
    with session_factory()() as db:
        rows = db.execute(select(Clip).where(Clip.job_id == job_id)).scalars().all()
        check(len(rows) == 4, f"строк clips: {len(rows)}, ожидалось 4")
        check(all(row.storage_key.startswith(f"users/{owner_id}/runs/{job_id}/") for row in rows),
              "ключи обязаны начинаться с пользователя и задачи")
        check(all(row.expires_at is not None and row.bytes > 0 for row in rows),
              "у каждого файла должны быть срок хранения и размер")
        recorded_bytes = sum(row.bytes for row in rows)

    inventory = storage_audit.snapshot()
    check(inventory["dbObjects"] == 4 and inventory["userBytes"] == recorded_bytes
          and inventory["missingDbObjects"] == 0
          and inventory["untrackedUserObjects"] == 0,
          f"сверка бакета и БД после заливки: {inventory}")
    # An S3 upload can outlive a rolled-back database transaction. Keep this
    # object outside Clip, then classify it only after the one-hour grace.
    untracked_key = f"users/{owner_id}/runs/{job_id}/untracked-check.bin"
    blobs.client().put_object(Bucket=bucket, Key=untracked_key, Body=b"probe")
    inventory = storage_audit.snapshot(at=now() + timedelta(hours=2))
    check(inventory["untrackedUserObjects"] == 1
          and inventory["untrackedUserBytes"] == 5
          and inventory["userBytes"] == recorded_bytes + 5,
          f"объект без строки clips не найден: {inventory}")
    blobs.delete_keys([untracked_key])

    record["files"] = files
    with session_factory()() as db:
        job = db.get(Job, job_id)
        job.result = {"clips": [record], "status": "ok"}
        job.progress = {"vod": {"title": "Проверочный стрим", "duration": 7200}}
        db.commit()

    # --- подписанные ссылки ---------------------------------------------------
    signed, _ = links.sign([record], None, owner_id)
    status, body = fetch(signed[0]["url"])
    check(status == 200 and len(body) > 0, f"подписанная ссылка владельца не отдаёт видео: {status}")
    check(signed[0].get("thumb_url"), "у клипа нет ссылки на превью")

    foreign, _ = links.sign([record], None, other_id)
    check("url" not in foreign[0] or foreign[0]["url"] == record.get("url"),
          "чужому человеку подписана ссылка на чужой клип")

    missing = {**record, "files": {}, "url": f"/files/{job_id}/{clip_name}",
               "vertical_url": f"/files/{job_id}/{vertical_name}"}
    unsigned_missing, _ = links.sign([missing], None, owner_id)
    check(not unsigned_missing[0].get("url") and not unsigned_missing[0].get("vertical_url"),
          "сервис показал локальные ссылки на клип, который не попал в бакет")

    unsigned = signed[0]["url"].split("?")[0]
    check(fetch(unsigned)[0] == 403, "объект отдаётся без подписи — бакет не приватный")

    # --- маршруты -------------------------------------------------------------
    with TestClient(webapp.app) as mine, TestClient(webapp.app) as theirs:
        for client, email in ((mine, "owner@example.com"), (theirs, "other@example.com")):
            client.post("/api/auth/login", json={"email": email, "password": "dlinnyiparol"})

        runs = mine.get("/api/runs").json()["runs"]
        check(len(runs) == 1 and runs[0]["title"] == "Проверочный стрим",
              f"история владельца: {runs}")
        if runs:
            clip = runs[0]["clips"][0]
            check(clip["atSec"] == 60 and clip["url"] and clip["thumb"],
                  f"клип в истории без времени, ссылки или превью: {clip}")
            check(runs[0]["expiresAt"], "в истории не виден срок хранения")
        check(theirs.get("/api/runs").json()["runs"] == [], "чужая история не пуста")

        fresh = mine.get(f"/api/clips/{files['horizontal']}/url")
        check(fresh.status_code == 200 and fetch(fresh.json()["url"])[0] == 200,
              f"свежая ссылка владельцу: {fresh.status_code}")
        check(theirs.get(f"/api/clips/{files['horizontal']}/url").status_code == 404,
              "свежую ссылку на чужой файл получить нельзя")
        opened = mine.get(f"/api/clips/{files['horizontal']}/open", follow_redirects=False)
        check(opened.status_code == 307 and opened.headers.get("cache-control") == "no-store" and
              fetch(opened.headers.get("location", ""))[0] == 200,
              "открытие через постоянную ссылку должно дать свежую подпись")
        check(theirs.get(f"/api/clips/{files['horizontal']}/open").status_code == 404,
              "чужой клип нельзя открыть через постоянную ссылку")
        downloaded = mine.get(f"/api/clips/{files['horizontal']}/download", follow_redirects=False)
        check(downloaded.status_code == 307 and downloaded.headers.get("cache-control") == "no-store" and
              "attachment" in downloaded.headers.get("location", ""),
              "скачивание через постоянную ссылку должно запросить attachment")
        check(theirs.get(f"/api/clips/{files['horizontal']}/download").status_code == 404,
              "чужой клип нельзя скачать через постоянную ссылку")

        # С хранилищем /files молчит для всех, включая владельца: все ссылки
        # сервиса подписанные, и обход подписи через диск закрыт целиком.
        check(theirs.get(f"/files/{job_id}/{clip_name}").status_code == 404,
              "маршрут /files отдаёт чужую папку")
        check(mine.get(f"/files/{job_id}/{clip_name}").status_code == 404,
              "маршрут /files отдаёт файл в обход подписанных ссылок")

        # --- версия после перерисовки ---------------------------------------
        # Новая версия ложится рядом, а не поверх: старая ссылка продолжает
        # показывать то, что показывала, а прогон начинает указывать на новую.
        from jobs import rerender, service
        old_url = signed[0]["url"]
        ids, urls = uploads.store_version(
            str(job_id), {"horizontal": os.path.join(folder, clip_name)}, "Новый заголовок")
        check(set(ids) == {"horizontal"} and ids["horizontal"] != files["horizontal"],
              f"версия не завела новую строку: {ids}")
        with session_factory()() as db:
            row = db.get(Clip, uuid.UUID(ids["horizontal"]))
            check(row.storage_key == f"users/{owner_id}/runs/{job_id}/v2/{clip_name}",
                  f"ключ версии: {row.storage_key}")
            check(row.title == "Новый заголовок" and row.candidate_id == "c1",
                  "версия не унаследовала клип и не получила новое название")
        check(fetch(urls["horizontal"])[0] == 200, "ссылка на новую версию не открывается")
        check(fetch(old_url)[0] == 200, "новая версия затёрла старую")
        check(rerender.relative_clip_path(urls["horizontal"]) == f"{job_id}/{clip_name}",
              "ссылка на версию не сводится к рабочей копии прогона")

        owner = type("Owner", (), {"id": owner_id})()
        service.rename_clip(str(job_id), clip_name, "Новый заголовок", owner, files=ids)
        runs = mine.get("/api/runs").json()["runs"]
        check(runs and runs[0]["clips"][0]["clipIds"].get("horizontal") == ids["horizontal"]
              and runs[0]["clips"][0]["title"] == "Новый заголовок",
              "история после перерисовки указывает на старую версию")

        # --- настоящая перерисовка — та функция, которую зовёт воркер ---------
        # Ссылки в запросе — подписанные, как их присылает страница сервиса.
        item = {"clip_url": urls["horizontal"], "vertical_url": signed[0]["vertical_url"],
                "new_title": "Через очередь"}
        burned = rerender.run_batch([item], str(owner_id))["results"][0]
        check(burned.get("ok") is True, f"перерисовка владельца не удалась: {burned}")
        if burned.get("ok"):
            check(f"/runs/{job_id}/v3/" in burned["url"].split("?")[0],
                  f"горизонталь не легла третьей версией: {burned['url'].split('?')[0]}")
            check(f"/runs/{job_id}/v2/" in (burned.get("vertical_url") or "").split("?")[0],
                  "вертикаль не легла второй версией")
            check(set(burned.get("files", {})) >= {"horizontal", "vertical", "subtitle"},
                  f"итог без идентификаторов новых файлов: {burned.get('files')}")
            check(fetch(burned["url"])[0] == 200, "прожжённая версия не открывается")
            clip = mine.get("/api/runs").json()["runs"][0]["clips"][0]
            check(clip["title"] == "Через очередь"
                  and clip["clipIds"].get("vertical") == burned["files"]["vertical"],
                  f"история не увидела перерисовку: {clip}")
            reopened = mine.get(f"/api/jobs/{job_id}")
            check(reopened.status_code == 200 and reopened.json()["clips"][0]["restorable"],
                  "после повторного открытия задачи нет кнопки возврата")
            check(theirs.get(f"/api/jobs/{job_id}").status_code == 404,
                  "чужому пользователю доступна точка возврата")

            restored = rerender.restore({"clip_url": burned["url"],
                                         "vertical_url": burned.get("vertical_url")}, owner)
            check(restored.get("ok") is True and restored.get("restorable") is False,
                  f"возврат исходного клипа не удался: {restored}")
            reopened = mine.get(f"/api/jobs/{job_id}")
            check(reopened.status_code == 200 and not reopened.json()["clips"][0]["restorable"],
                  "после возврата задача всё ещё предлагает возврат")

        stranger = rerender.run_batch([item], str(other_id))["results"][0]
        check(stranger.get("ok") is False and stranger.get("status") == 404,
              f"воркер перерисовал чужой клип: {stranger}")

        usage = mine.get("/api/account/storage").json()
        check(usage["outputBytes"] > 0, f"занятое место не посчитано: {usage}")

    # --- уборка по сроку ------------------------------------------------------
    with session_factory()() as db:
        for row in db.execute(select(Clip).where(Clip.job_id == job_id)).scalars():
            row.expires_at = now() - timedelta(days=1)
        db.commit()
    summary = cleanup.cleanup_expired()
    check(summary["jobs"] == 1 and summary["objects"] >= 4,
          f"уборка не убрала истёкший прогон: {summary}")
    check(not os.path.isdir(folder), "уборка не удалила локальную папку")
    check(fetch(signed[0]["url"])[0] in (403, 404), "объект пережил уборку")
    with session_factory()() as db:
        left = db.execute(select(Clip).where(Clip.job_id == job_id)).scalars().all()
        check(left == [], "строки clips пережили уборку")
        job = db.get(Job, job_id)
        check(job is not None and (job.result or {}).get("expired") is True,
              "прогон обязан остаться в истории с пометкой об истёкшем сроке")

    # --- удаление аккаунта уносит файлы ---------------------------------------
    os.makedirs(folder, exist_ok=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                    "-i", "color=c=red:s=320x180:d=1", "-pix_fmt", "yuv420p",
                    os.path.join(folder, clip_name)], check=True)
    uploads.store_clip(job_id, {"clip": clip_name, "duration_s": 1.0}, folder)
    removed = cleanup.remove_user_files(owner_id)
    check(removed >= 1, f"удаление аккаунта не убрало объекты: {removed}")
    check(not os.path.isdir(folder), "удаление аккаунта не убрало локальную папку")


try:
    run()
finally:
    try:
        import blobs
        blobs.delete_prefix("")
        blobs.client().delete_bucket(Bucket=bucket)
    except Exception:
        pass
    try:
        import db as db_module
        db_module.reset()
    except Exception:
        pass
    with admin_engine.connect() as connection:
        connection.execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE datname = '{temp_name}'"))
        connection.execute(text(f'DROP DATABASE IF EXISTS "{temp_name}"'))
    admin_engine.dispose()

if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)

print("хранилище: заливка, подписи, владелец, история, уборка и удаление работают")
