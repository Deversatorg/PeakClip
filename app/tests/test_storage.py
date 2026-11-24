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
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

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


class WorkerKilled(BaseException):
    """Model a process exit after PostgreSQL committed but before returning."""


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
    from jobs import cleanup, links, output_budget, storage_audit, uploads
    from settings import settings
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
        shutil.copy2(os.path.join(folder, name),
                     os.path.join(folder, name[:-4] + ".clean.mp4"))
    with open(os.path.join(folder, "clip_1_0-01-00_Проверка.ass"), "w", encoding="utf-8") as fh:
        fh.write("[Script Info]\n")

    record = {"clip": clip_name, "vertical_file": vertical_name, "candidate_id": "c1",
              "event_time": "0:01:00", "duration_s": 1.0, "title": "Проверка"}

    # --- заливка --------------------------------------------------------------
    files = uploads.store_clip(job_id, record, folder)
    check(set(files) == {"horizontal", "vertical", "subtitle", "thumb"},
          f"залиты не все файлы клипа: {sorted(files)}")
    original_put = blobs.put_file
    retry_puts = []
    blobs.put_file = lambda *args, **kwargs: retry_puts.append(args[0])
    try:
        retried_files = uploads.store_clip(job_id, record, folder)
    finally:
        blobs.put_file = original_put
    check(retried_files == files and not retry_puts,
          "повтор уже зафиксированного клипа должен вернуть те же ID без PUT")

    source_path = os.path.join(folder, vertical_name)
    source_isfile = os.path.isfile
    try:
        with patch.object(uploads.os.path, "isfile",
                          side_effect=lambda path: False if path == source_path
                          else source_isfile(path)):
            uploads.store_clip(job_id, record, folder)
    except RuntimeError as exc:
        check(str(exc) == "output_source_missing",
              f"повтор без исходного клипа получил неверный отказ: {exc}")
    else:
        check(False, "повтор без локального исходника принял существующую запись")

    retry_clip_name = "clip_retry_0-01-00_Проверка.mp4"
    shutil.copy2(os.path.join(folder, clip_name), os.path.join(folder, retry_clip_name))
    retry_record = {**record, "clip": retry_clip_name, "vertical_file": None}
    from sqlalchemy.orm import Session
    original_commit = Session.commit
    commit_calls = 0

    def commit_then_lose_reply(db):
        nonlocal commit_calls
        commit_calls += 1
        original_commit(db)
        if commit_calls == 2:
            raise RuntimeError("publication reply lost")

    with patch.object(Session, "commit", commit_then_lose_reply):
        try:
            uploads.store_clip(job_id, retry_record, folder)
        except RuntimeError as exc:
            check(str(exc) == "publication reply lost",
                  f"неожиданная ошибка после фиксации клипа: {exc}")
        else:
            check(False, "сбойный ответ после фиксации клипа не смоделирован")
    committed_ids = {}
    retry_puts = []
    blobs.put_file = lambda *args, **kwargs: retry_puts.append(args[0])
    try:
        retry_ids = uploads.store_clip(job_id, retry_record, folder)
    finally:
        blobs.put_file = original_put
    with session_factory()() as db:
        from sqlalchemy import select
        for row in db.scalars(select(Clip).where(Clip.job_id == job_id)):
            if os.path.basename(row.storage_key).startswith(
                    os.path.splitext(retry_clip_name)[0]):
                committed_ids[row.kind] = str(row.id)
    check(retry_ids == committed_ids and not retry_puts,
          "после потерянного commit-ответа повтор должен вернуть зафиксированные ID без PUT")
    with session_factory()() as db:
        retry_rows = [row for row in db.scalars(select(Clip).where(Clip.job_id == job_id))
                      if os.path.basename(row.storage_key).startswith(
                          os.path.splitext(retry_clip_name)[0])]
        retry_keys = [row.storage_key for row in retry_rows]
        for row in retry_rows:
            db.delete(row)
        db.commit()
    blobs.delete_keys(retry_keys)

    try:
        uploads.store_clip(job_id, {**record, "title": "Другой заголовок"}, folder)
    except RuntimeError as exc:
        check(str(exc) == "output_key_already_recorded",
              f"несовпадающая запись клипа отклонена неясно: {exc}")
    else:
        check(False, "повтор с несовпадающими метаданными клипа принят")

    from models import DeletionTask, UploadIntent
    horizontal_key = blobs.key_for(owner_id, job_id, clip_name)
    with session_factory()() as db:
        db.add(UploadIntent(batch_id=uuid.uuid4(), user_id=owner_id, job_id=job_id,
                            bucket=bucket, target_id=blobs.target_id(),
                            storage_key=horizontal_key,
                            bytes=os.path.getsize(os.path.join(folder, clip_name))))
        db.commit()
    try:
        uploads.store_clip(job_id, record, folder)
    except RuntimeError as exc:
        check(str(exc) == "output_key_upload_in_progress",
              f"повтор с активным upload intent получил неверный отказ: {exc}")
    else:
        check(False, "повтор обошёл активный upload intent")
    with session_factory()() as db:
        db.query(UploadIntent).filter(UploadIntent.storage_key == horizontal_key).delete()
        deletion = DeletionTask(kind="objects", user_id=owner_id, job_id=job_id,
                                payload={"keys": [horizontal_key]})
        db.add(deletion)
        db.commit()
        deletion_id = deletion.id
    try:
        uploads.store_clip(job_id, record, folder)
    except RuntimeError as exc:
        check(str(exc) == "output_key_pending_cleanup",
              f"повтор с ожидающим удалением получил неверный отказ: {exc}")
    else:
        check(False, "повтор обошёл задачу удаления объекта")
    with session_factory()() as db:
        db.query(DeletionTask).filter(DeletionTask.id == deletion_id).delete()
        db.commit()

    plot_path = os.path.join(folder, "engagement_plot.png")
    with open(plot_path, "wb") as fh:
        fh.write(b"plot")
    plot_id = uploads.store_plot(job_id, folder)
    plot_puts = []
    blobs.put_file = lambda *args, **kwargs: plot_puts.append(args[0])
    try:
        retried_plot_id = uploads.store_plot(job_id, folder)
    finally:
        blobs.put_file = original_put
    check(retried_plot_id == plot_id and not plot_puts,
          "повтор уже зафиксированного графика должен вернуть тот же ID без PUT")
    with session_factory()() as db:
        plot = db.get(Clip, uuid.UUID(plot_id))
        plot_key = plot.storage_key if plot is not None else None
        if plot is not None:
            db.delete(plot)
        db.commit()
    if plot_key:
        blobs.delete_keys([plot_key])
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

    # The whole multi-file version must be refused before its first PUT.
    prior_limit = settings.output_max_gib
    settings.output_max_gib = (recorded_bytes + os.path.getsize(
        os.path.join(folder, clip_name))) / 1024 ** 3
    try:
        try:
            uploads.store_version(str(job_id), {
                "horizontal": os.path.join(folder, clip_name),
                "vertical": os.path.join(folder, vertical_name)}, "Too large")
        except output_budget.OutputBudgetExceeded:
            pass
        else:
            check(False, "многофайловая версия обошла лимит аккаунта")
        inventory = storage_audit.snapshot()
        check(inventory["dbObjects"] == 4 and inventory["userBytes"] == recorded_bytes
              and inventory["untrackedUserObjects"] == 0,
              f"отказ по лимиту оставил частичную версию: {inventory}")
    finally:
        settings.output_max_gib = prior_limit

    # If the database cannot commit after S3 accepted a file, compensate
    # immediately rather than leaving an invisible, billable object.
    from sqlalchemy.orm import Session
    original_commit = Session.commit
    commit_calls = 0

    def publication_commit_fails(db):
        nonlocal commit_calls
        commit_calls += 1
        if commit_calls == 2:
            raise RuntimeError("commit failed")
        return original_commit(db)

    try:
        with patch.object(Session, "commit", publication_commit_fails):
            uploads.store_version(str(job_id), {
                "horizontal": os.path.join(folder, clip_name)}, "DB failure")
    except RuntimeError as exc:
        check(str(exc) == "commit failed", f"неожиданный отказ БД: {exc}")
    else:
        check(False, "сбой фиксации БД не прошёл через откат S3")
    inventory = storage_audit.snapshot()
    check(inventory["dbObjects"] == 4 and inventory["untrackedUserObjects"] == 0,
          f"сбой БД оставил объект без учёта: {inventory}")

    # If immediate cleanup fails, the pre-PUT intent retains the byte charge
    # until the hourly cleaner succeeds.
    original_put, original_delete = blobs.put_file, blobs.delete_keys
    def accepted_then_lost_reply(key, path, content_type=None):
        original_put(key, path, content_type)
        raise ConnectionError("reply lost after PUT")
    def delete_unavailable(_keys):
        raise ConnectionError("bucket unavailable")
    blobs.put_file, blobs.delete_keys = accepted_then_lost_reply, delete_unavailable
    try:
        try:
            uploads.store_version(str(job_id), {
                "horizontal": os.path.join(folder, clip_name)}, "Cleanup retry")
        except ConnectionError:
            pass
        else:
            check(False, "сбой после PUT не передан вызывающему коду")
    finally:
        blobs.put_file, blobs.delete_keys = original_put, original_delete
    from models import UploadIntent
    with session_factory()() as db:
        intents = list(db.scalars(select(UploadIntent).where(
            UploadIntent.user_id == owner_id)))
        check(len(intents) == 1 and intents[0].bytes > 0,
              "не сохранено намерение загрузки после сбоя бакета")
        check(output_budget.charged_bytes(db, owner_id) > recorded_bytes,
              "объект в очереди удаления не занимает квоту")
    try:
        uploads.store_version(str(job_id), {
            "horizontal": os.path.join(folder, clip_name)}, "Retry before cleanup")
    except RuntimeError as exc:
        check(str(exc) == "output_key_upload_in_progress",
              f"неожиданный отказ повтора до очистки: {exc}")
    else:
        check(False, "повтор перезаписал объект, ожидающий удаления")
    from jobs.upload_intents import retry_pending
    check(retry_pending(older_than=timedelta(seconds=0))["completed"] == 1,
          "повторная очистка объекта не завершилась")
    inventory = storage_audit.snapshot()
    check(inventory["dbObjects"] == 4 and inventory["untrackedUserObjects"] == 0,
          f"повторная очистка оставила объект: {inventory}")

    # A hard worker death after the first PUT of a two-file batch skips
    # Python's Exception handler. Both reservations remain, even though only
    # one object reached S3, and the cleaner reconciles both keys.
    def put_then_die(key, path, content_type=None):
        original_put(key, path, content_type)
        raise WorkerKilled()

    try:
        with patch.object(blobs, "put_file", put_then_die):
            uploads.store_version(str(job_id), {
                "horizontal": os.path.join(folder, clip_name),
                "vertical": os.path.join(folder, vertical_name)}, "Killed after PUT")
    except WorkerKilled:
        pass
    else:
        check(False, "не удалось смоделировать смерть worker после PUT")
    with session_factory()() as db:
        intents = list(db.scalars(select(UploadIntent).where(
            UploadIntent.user_id == owner_id)))
        check(len(intents) == 2 and output_budget.charged_bytes(db, owner_id) > recorded_bytes,
              "обрыв worker потерял намерение загрузки или квоту")
        check(all(intent.target_id == blobs.target_id() for intent in intents),
              "намерение загрузки не запомнило цель хранилища")
        interrupted_batch = intents[0].batch_id
    check(storage_audit.snapshot(at=now() + timedelta(hours=2))["untrackedUserObjects"] == 1,
          "обрыв worker не оставил ожидаемый объект для сверки")
    from jobs import upload_intents
    with patch.object(settings, "storage_endpoint", "https://other-provider.invalid"):
        with patch.object(blobs, "delete_keys") as wrong_target_delete:
            changed_target = upload_intents.recover_batch(interrupted_batch)
            check(changed_target["errors"] == 2 and changed_target["remaining"],
                  "после смены S3-адреса намерения должны остаться на разбор")
            wrong_target_delete.assert_not_called()
    with session_factory()() as db:
        check(output_budget.charged_bytes(db, owner_id) > recorded_bytes,
              "смена S3-адреса не должна освобождать квоту старых объектов")
        legacy = db.get(UploadIntent, intents[0].id)
        legacy.target_id = None
        db.commit()
    with patch.object(blobs, "delete_keys") as unproven_delete:
        legacy_target = upload_intents.recover_batch(interrupted_batch)
        check(legacy_target["errors"] >= 1 and legacy_target["remaining"],
              "старое намерение без адреса хранилища нельзя удалять вслепую")
        # The other intent in this batch may be safely reconciled; the legacy
        # key itself must never be sent to the current target.
        check(all(call.args[0] != [intents[0].storage_key]
                  for call in unproven_delete.call_args_list),
              "неизвестная цель старого намерения была передана в S3")
    with session_factory()() as db:
        db.get(UploadIntent, intents[0].id).target_id = blobs.target_id()
        db.commit()
    check(retry_pending(older_than=timedelta(seconds=0))["completed"] == 1,
          "уборка не подобрала загрузку после смерти worker")
    check(storage_audit.snapshot()["untrackedUserObjects"] == 0,
          "уборка не удалила объект после смерти worker")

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

        # Подписанная ссылка на готовый MP4 не позволяет вывести URL чистого
        # мастера. Для новой схемы субтитров сервис выдаёт отдельный маршрут,
        # где проверяются вход, владелец, текущий клип и срок хранения.
        clean_record = {**record, "words": True}
        with session_factory()() as db:
            job = db.get(Job, job_id)
            job.result = {"clips": [clean_record], "status": "ok"}
            db.commit()
        clean_signed, _ = links.sign([clean_record], None, owner_id, job_id)
        clean_url = clean_signed[0].get("clean_url")
        clean_vertical_url = clean_signed[0].get("clean_vertical_url")
        check(clean_url and clean_vertical_url, "сервис не выдал ссылки на чистые мастера")
        state = mine.get(f"/api/jobs/{job_id}")
        check(state.status_code == 200 and state.json()["clips"][0].get("clean_url") == clean_url,
              "ответ задачи не передал ссылку чистого мастера в интерфейс")
        for url in (clean_url, clean_vertical_url):
            response = mine.get(url)
            check(response.status_code == 200 and response.content
                  and response.headers.get("cache-control") == "private, no-store",
                  f"чистый мастер владельцу не отдан: {url} ({response.status_code})")
            check(mine.head(url).status_code == 200, "HEAD чистого мастера не работает")
            check(theirs.get(url).status_code == 404, "чужому отдан чистый мастер")
        source_url = f"/api/clips/source?clip=/files/{job_id}/{clip_name}&target=horizontal"
        check(mine.get(source_url).status_code == 200,
              "владелец не может получить живой чистый исходник")
        with TestClient(webapp.app) as guest:
            check(guest.get(clean_url).status_code == 401,
                  "чистый мастер доступен без входа")
        check(mine.get(f"/api/jobs/{job_id}/clean/{clip_name[:-4]}.clean.mp4").status_code == 404,
              "имя чистого мастера позволило обойти проверку записи клипа")
        foreign_clean, _ = links.sign([clean_record], None, other_id, job_id)
        check(not foreign_clean[0].get("clean_url"),
              "чужому подписана ссылка на чистый мастер")
        with session_factory()() as db:
            row = db.get(Clip, uuid.UUID(files["horizontal"]))
            valid_until = row.expires_at
            row.expires_at = now() + timedelta(seconds=60)
            db.commit()
        expiring_url = links.clip_url(files["horizontal"], owner_id)
        ttl = parse_qs(urlsplit(expiring_url or "").query).get("X-Amz-Expires", [None])[0]
        check(ttl is not None and 0 < int(ttl) <= 60,
              "подписанная ссылка переживает срок хранения клипа")
        with session_factory()() as db:
            row = db.get(Clip, uuid.UUID(files["horizontal"]))
            row.expires_at = now() - timedelta(seconds=1)
            db.commit()
        check(mine.get(clean_url).status_code == 404,
              "истёкший клип всё ещё отдаёт чистый мастер")
        check(mine.get(source_url).status_code == 404,
              "истёкший клип всё ещё отдаёт исходник через меню скачивания")
        check(mine.get(f"/api/clips/{files['horizontal']}/url").status_code == 404,
              "истёкшему клипу выписана новая подписанная ссылка")
        expired_signed, _ = links.sign([clean_record], None, owner_id, job_id)
        check(not expired_signed[0].get("url"),
              "истёкший клип остаётся доступен через ответ задачи")
        with session_factory()() as db:
            row = db.get(Clip, uuid.UUID(files["horizontal"]))
            row.expires_at = valid_until
            db.commit()
        with session_factory()() as db:
            job = db.get(Job, job_id)
            job.retention_state = "deleting"
            db.commit()
        check(mine.get(source_url).status_code == 404,
              "исходник доступен после начала очистки прогона")
        check(mine.get(clean_url).status_code == 404,
              "чистый мастер доступен после начала очистки прогона")
        check(mine.head(clean_url).status_code == 404,
              "HEAD чистого мастера доступен после начала очистки прогона")
        check(mine.get(f"/api/clips/{files['horizontal']}/open").status_code == 404,
              "прогону в очистке выписана новая подписанная ссылка")
        with session_factory()() as db:
            job = db.get(Job, job_id)
            job.retention_state = "live"
            db.commit()
        with session_factory()() as db:
            job = db.get(Job, job_id)
            job.result = {"clips": [record], "status": "ok"}
            db.commit()
        check(mine.get(clean_url).status_code == 404,
              "мастер доступен после удаления клипа из результатов")

        # --- версия после перерисовки ---------------------------------------
        # Новая версия ложится рядом, а не поверх: старая ссылка продолжает
        # показывать то, что показывала, а прогон начинает указывать на новую.
        from jobs import clip_versions, rerender, service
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

            # A migrated version may have no historical title. Switching to it
            # must still publish its file IDs without blanking the current name.
            manifest = clip_versions.load(folder, clip_versions.clean_base_of(clip_name))
            clip_versions.entry_of(manifest, "v1")["row"]["title"] = ""
            clip_versions._save(folder, clip_versions.clean_base_of(clip_name), manifest)
            restored = rerender.restore({"clip_url": burned["url"],
                                          "vertical_url": burned.get("vertical_url")}, owner)
            check(restored.get("ok") is True and restored.get("restorable") is False,
                  f"возврат исходного клипа не удался: {restored}")
            current = mine.get("/api/runs").json()["runs"][0]["clips"][0]
            check(current["title"] == "Через очередь" and
                  current["clipIds"].get("horizontal") == (restored.get("files") or {}).get("horizontal"),
                  "версия без заголовка не обновила файлы или стёрла имя клипа")
            reopened = mine.get(f"/api/jobs/{job_id}")
            check(reopened.status_code == 200 and not reopened.json()["clips"][0]["restorable"],
                  "после возврата задача всё ещё предлагает возврат")

            # A late quota refusal after encoding must restore the active
            # local version and leave the bucket unchanged.
            prior_limit = settings.output_max_gib
            with session_factory()() as db:
                used = output_budget.charged_bytes(db, owner_id)
            settings.output_max_gib = used / 1024 ** 3
            try:
                before_history = clip_versions.load(folder,
                    clip_versions.clean_base_of(clip_name))
                before_objects = storage_audit.snapshot()["dbObjects"]
                rejected = rerender.run_batch([item], str(owner_id))["results"][0]
                after = clip_versions.load(folder,
                    clip_versions.clean_base_of(clip_name))
                check(rejected.get("ok") is False and rejected.get("status") == 402,
                      f"поздний отказ по месту не показан: {rejected}")
                check(after["active"] == before_history["active"] and
                      len(after["versions"]) == len(before_history["versions"]),
                      "поздний отказ оставил новую версию активной")
                check(storage_audit.snapshot()["dbObjects"] == before_objects,
                      "поздний отказ создал частичный объект")
            finally:
                settings.output_max_gib = prior_limit

        # Clip rows and Job.result must commit together. Kill the worker just
        # after that commit, before store_version can return to the renderer.
        # Recovery must retain the published local version and its S3 objects.
        from sqlalchemy.orm import Session

        base = clip_versions.clean_base_of(clip_name)
        clip_versions.begin_render_update(folder, base)
        crash_entry, _ = clip_versions.add(
            folder, base, "burn", ("horizontal",), prune=False)
        original_commit = Session.commit
        commit_calls = 0

        def commit_then_die(db):
            nonlocal commit_calls
            commit_calls += 1
            result = original_commit(db)
            if commit_calls == 2:
                raise WorkerKilled()
            return result

        try:
            with patch.object(Session, "commit", commit_then_die):
                uploads.store_version(
                    str(job_id), {"horizontal": os.path.join(folder, clip_name)},
                    "After commit", publish_filename=clip_name,
                    publish_user_id=owner_id,
                    before_commit=lambda new_ids: clip_versions.set_blob(
                        folder, base, crash_entry["id"], new_ids))
        except WorkerKilled:
            pass
        else:
            check(False, "не удалось смоделировать смерть после фиксации версии")
        finally:
            clip_versions.release_render_update(folder, base)

        check(clip_versions.recover_render_update(folder, base),
              "журнал не восстановлен после смерти worker")
        recovered = clip_versions.load(folder, base)
        committed_ids = clip_versions.entry_of(recovered, crash_entry["id"])["blob"]
        with session_factory()() as db:
            committed_job = db.get(Job, job_id)
            published = committed_job.result["clips"][0]
            check(published["files"]["horizontal"] == committed_ids["horizontal"]
                  and published["title"] == "After commit",
                  "новая версия не опубликована вместе со строками clips")
            check(db.get(Clip, uuid.UUID(committed_ids["horizontal"])) is not None,
                  "опубликованная версия потеряла строку clips")
        check(recovered["active"] == crash_entry["id"],
              "восстановление откатило уже опубликованную версию")
        check(storage_audit.snapshot()["untrackedUserObjects"] == 0,
              "авария после commit оставила объект без строки БД")

        # PostgreSQL can commit successfully and lose the response. The
        # ordinary Exception path must inspect the durable result before it
        # removes the local version.
        clip_versions.begin_render_update(folder, base)
        ambiguous_entry, _ = clip_versions.add(
            folder, base, "burn", ("horizontal",), prune=False)

        commit_calls = 0

        def commit_then_lose_reply(db):
            nonlocal commit_calls
            commit_calls += 1
            result = original_commit(db)
            if commit_calls == 2:
                raise ConnectionError("commit reply lost")
            return result

        try:
            with patch.object(Session, "commit", commit_then_lose_reply):
                clip_versions.upload_with_rollback(
                    lambda: uploads.store_version(
                        str(job_id), {"horizontal": os.path.join(folder, clip_name)},
                        "Committed without reply", publish_filename=clip_name,
                        publish_user_id=owner_id,
                        before_commit=lambda new_ids: clip_versions.set_blob(
                            folder, base, ambiguous_entry["id"], new_ids)),
                    folder, base, ambiguous_entry["id"], crash_entry["id"])
        except ConnectionError as exc:
            check(str(exc) == "commit reply lost",
                  f"потеря ответа commit была скрыта: {exc}")
        else:
            check(False, "не удалось смоделировать потерянный ответ commit")
        finally:
            clip_versions.release_render_update(folder, base)
        check(clip_versions.recover_render_update(folder, base),
              "журнал не завершён после неоднозначного commit")
        ambiguous_history = clip_versions.load(folder, base)
        check(ambiguous_history["active"] == ambiguous_entry["id"]
              and clip_versions.entry_of(ambiguous_history, ambiguous_entry["id"]) is not None,
              "потерянный ответ commit удалил опубликованную локальную версию")
        with session_factory()() as db:
            latest_files = db.get(Job, job_id).result["clips"][0]["files"]
            check(latest_files["horizontal"] ==
                  clip_versions.entry_of(ambiguous_history, ambiguous_entry["id"])["blob"]["horizontal"],
                  "БД и локальная история разошлись после потерянного ответа")

        # A failure after the manifest has the proposed IDs but before the DB
        # commit must restore the previous aliases and remove the rolled-back
        # PUT. No new Clip row or hidden quota charge may survive.
        before_failure = storage_audit.snapshot()
        clip_versions.begin_render_update(folder, base)
        failed_entry, _ = clip_versions.add(
            folder, base, "burn", ("horizontal",), prune=False)

        def stage_then_fail(new_ids):
            clip_versions.set_blob(folder, base, failed_entry["id"], new_ids)
            raise RuntimeError("publication interrupted before commit")

        try:
            uploads.store_version(
                str(job_id), {"horizontal": os.path.join(folder, clip_name)},
                "Never published", publish_filename=clip_name,
                publish_user_id=owner_id, before_commit=stage_then_fail)
        except RuntimeError as exc:
            check(str(exc) == "publication interrupted before commit",
                  f"неожиданный отказ публикации: {exc}")
        else:
            check(False, "сбой до фиксации версии не остановил публикацию")
        finally:
            clip_versions.abort_current_render_update()
        after_failure = storage_audit.snapshot()
        check(after_failure["dbObjects"] == before_failure["dbObjects"]
              and after_failure["untrackedUserObjects"] == 0,
              "сбой до commit оставил строку или объект в бакете")
        rolled_back = clip_versions.load(folder, base)
        check(rolled_back["active"] == ambiguous_entry["id"] and
              clip_versions.entry_of(rolled_back, failed_entry["id"]) is None,
              "сбой до commit оставил неопубликованную локальную версию")

        # More than KEEP edits must retire old S3 rows as well as local files.
        # Fail the final delete once: quota remains charged by the durable
        # deletion task until a retry succeeds. Shared/current files survive.
        from models import DeletionTask
        version_keys = []
        first_new_id = first_new_url = None
        for index in range(clip_versions.KEEP + 2):
            clip_versions.begin_render_update(folder, base)
            latest_entry, _ = clip_versions.add(
                folder, base, "burn", ("horizontal",), prune=False)
            new_ids, new_urls = uploads.store_version(
                str(job_id), {"horizontal": os.path.join(folder, clip_name)},
                f"Version {index}", publish_filename=clip_name,
                publish_user_id=owner_id,
                before_commit=lambda ids, vid=latest_entry["id"]:
                    clip_versions.set_blob(folder, base, vid, ids))
            if index == 0:
                first_new_id = new_ids["horizontal"]
                first_new_url = new_urls["horizontal"]
            with session_factory()() as db:
                version_keys.append(db.get(Clip, uuid.UUID(new_ids["horizontal"])).storage_key)
            clip_versions.finish_add(folder, base)
            if index == clip_versions.KEEP + 1:
                with patch.object(blobs, "delete_keys",
                                  side_effect=ConnectionError("prune delete unavailable")):
                    clip_versions.finish_render_update(folder, base)
            else:
                clip_versions.finish_render_update(folder, base)
        numbers = [int(key.rsplit("/", 2)[-2][1:]) for key in version_keys]
        check(numbers == sorted(set(numbers)),
              f"после уборки версии повторно использовали ключ: {version_keys}")
        pruned_history = clip_versions.load(folder, base)
        check(len(pruned_history["versions"]) == clip_versions.KEEP + 1
              and clip_versions.entry_of(pruned_history, "v1") is not None,
              "локальная история не сохранила v1 и последние версии")
        with session_factory()() as db:
            check(db.get(Clip, uuid.UUID(first_new_id)) is None,
                  "отброшенная версия осталась строкой clips")
            check(db.get(Clip, uuid.UUID(new_ids["horizontal"])) is not None,
                  "активная версия удалена вместе со старой")
            current_vertical = (db.get(Job, job_id).result["clips"][0]
                                ["files"].get("vertical"))
            check(current_vertical and db.get(Clip, uuid.UUID(current_vertical)) is not None,
                  "общая с прежней версией вертикаль удалена")
            pending = list(db.scalars(select(DeletionTask).where(
                DeletionTask.user_id == owner_id, DeletionTask.job_id == job_id,
                DeletionTask.kind == "objects")))
            check(bool(pending) and all(task.payload.get("target_id") == blobs.target_id()
                                        for task in pending),
                  "очистка старой версии не сохранила адрес хранилища")
            check(bool(pending) and output_budget.charged_bytes(db, owner_id) >
                  sum(row.bytes for row in db.scalars(select(Clip).where(
                      Clip.user_id == owner_id))),
                  "сбой удаления старой версии не удержал квоту")
        check(fetch(first_new_url)[0] in (403, 404),
              "ссылка на отброшенную версию всё ещё открывается")
        check(fetch(new_urls["horizontal"])[0] == 200,
              "ссылка на активную версию пропала при уборке")
        from jobs.deletion_tasks import retry_pending as retry_deletions
        check(retry_deletions()["completed"] >= 1,
              "повтор удаления старой версии не завершился")
        with session_factory()() as db:
            check(not list(db.scalars(select(DeletionTask.id).where(
                DeletionTask.user_id == owner_id, DeletionTask.job_id == job_id,
                DeletionTask.kind == "objects"))),
                "после успешного повтора осталась задача удаления версии")

        # A worker can die after pruning the local manifest but before
        # scheduling S3 cleanup. The hourly sweep must find the detached row.
        from jobs import version_prune
        before_sweep = storage_audit.snapshot()["dbObjects"]
        clip_versions.begin_render_update(folder, base)
        sweep_entry, _ = clip_versions.add(
            folder, base, "burn", ("horizontal",), prune=False)
        uploads.store_version(
            str(job_id), {"horizontal": os.path.join(folder, clip_name)},
            "Recover pruned storage", publish_filename=clip_name,
            publish_user_id=owner_id,
            before_commit=lambda ids: clip_versions.set_blob(
                folder, base, sweep_entry["id"], ids))
        clip_versions.finish_add(folder, base)
        with patch.object(version_prune, "prune_clip",
                          side_effect=ConnectionError("prune database unavailable")):
            clip_versions.finish_render_update(folder, base)
        sweep = version_prune.sweep_pending()
        check(sweep["scheduled"] >= 1 and sweep["errors"] == 0,
              f"часовая уборка не нашла отброшенную версию: {sweep}")
        check(storage_audit.snapshot()["dbObjects"] == before_sweep,
              "часовая уборка не восстановила число учтённых объектов")
        kept = clip_versions.load(folder, base)["versions"][1]
        with session_factory()() as db:
            check(db.get(Clip, uuid.UUID(kept["blob"]["horizontal"])) is not None,
                  "сохранённая версия потеряла объект")
        clip_versions.begin_render_update(folder, base)
        kept_entry, kept_history = clip_versions.activate(folder, base, kept["id"])
        reopened_version = clip_versions.response(
            folder, base, kept_entry, kept_history, owner,
            {"clip_url": new_urls["horizontal"]})
        clip_versions.finish_render_update(folder, base)
        check(fetch(reopened_version["url"])[0] == 200,
              "сохранённая старая версия не открылась после уборки")

        # Rerendered versions inherit their source clip's retention deadline.
        # Their response URLs must be capped to the remaining lifetime, and
        # no URL may be returned once that deadline has arrived.
        with session_factory()() as db:
            horizontal_rows = [row for row in db.scalars(select(Clip).where(
                Clip.job_id == job_id, Clip.kind == "horizontal"))
                if row.storage_key.rsplit("/", 1)[-1] == clip_name]
            latest_horizontal = max(horizontal_rows, key=lambda row: row.created_at)
            frozen_now = now()
            short_deadline = frozen_now + timedelta(seconds=30)
            latest_horizontal.expires_at = short_deadline
            db.commit()
        with patch("auth.sessions.now", return_value=frozen_now):
            short_ids, short_urls = uploads.store_version(
                str(job_id), {"horizontal": os.path.join(folder, clip_name)},
                "Near expiry")
        ttl = int(parse_qs(urlsplit(short_urls["horizontal"]).query)["X-Amz-Expires"][0])
        check(ttl <= 30,
              f"ссылка перерисованной версии переживёт срок клипа: TTL={ttl}s")
        with session_factory()() as db:
            short_row = db.get(Clip, uuid.UUID(short_ids["horizontal"]))
            check(short_row.expires_at == short_deadline,
                  "версия перерисовки продлила срок исходного клипа")
            short_row.expires_at = frozen_now
            db.commit()
        with patch("auth.sessions.now", return_value=frozen_now):
            _expired_ids, expired_urls = uploads.store_version(
                str(job_id), {"horizontal": os.path.join(folder, clip_name)},
                "At expiry")
        check(expired_urls.get("horizontal") is None,
              "перерисовка выписала ссылку после срока хранения клипа")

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
    # Expiry is permanent for this run, so exercise account cleanup with a
    # separate live run instead of uploading into the run cleaned above.
    with session_factory()() as db:
        account_job = Job(user_id=owner_id, status="done", platform="twitch",
                          source_url="https://twitch.tv/videos/2", vod_id="2",
                          title="Проверка удаления аккаунта", params={"reranker": "off"},
                          started_at=now(), finished_at=now())
        db.add(account_job)
        db.commit()
        account_job_id = account_job.id
    account_folder = os.path.join(OUTPUT_DIR, str(account_job_id))
    os.makedirs(account_folder, exist_ok=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                    "-i", "color=c=red:s=320x180:d=1", "-pix_fmt", "yuv420p",
                    os.path.join(account_folder, clip_name)], check=True)
    try:
        uploads.store_clip(job_id, {"clip": clip_name, "duration_s": 1.0}, account_folder)
    except RuntimeError as exc:
        check(str(exc) == "run_expired", f"истёкший прогон отклонил загрузку: {exc}")
    else:
        check(False, "истёкший прогон принял загрузку")
    uploads.store_clip(account_job_id, {"clip": clip_name, "duration_s": 1.0}, account_folder)
    removed = cleanup.remove_user_files(owner_id)
    check(removed >= 1, f"удаление аккаунта не убрало объекты: {removed}")
    check(not os.path.isdir(account_folder), "удаление аккаунта не убрало локальную папку")

    check_extend_publication(other_id, FFMPEG, OUTPUT_DIR)


def check_extend_publication(owner_id, ffmpeg, output_dir):
    from datetime import timedelta
    from pathlib import Path

    import blobs
    from auth.sessions import now
    from db import session_factory
    from jobs import extend, output_budget, service, sweeper, upload_intents
    from models import Clip, Job, UploadIntent
    from sqlalchemy import select

    run_token = uuid.uuid4().hex
    parent_id, extension_id = uuid.uuid4(), uuid.uuid4()
    folder = Path(output_dir) / str(parent_id)
    folder.mkdir()
    source = folder / "fixture.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi",
                    "-i", "color=c=red:s=320x180:d=1", "-pix_fmt", "yuv420p",
                    str(source)], check=True)
    with session_factory()() as db:
        base = {"user_id": owner_id, "platform": "twitch", "vod_id": "3",
                "source_url": "https://twitch.tv/videos/3"}
        db.add(Job(id=parent_id, status="done", finished_at=now(), result={"clips": []}, **base))
        db.flush()
        db.add(Job(id=extension_id, parent_id=parent_id, kind="extend", status="running",
                   heartbeat_at=now(),
                   params={"run_token": run_token, "ops": [extend._new_op("add") for _ in range(3)]},
                   **base))
        db.commit()

    def cut(workspace, _url, moment, _result, _params, attempt):
        name = f"clip_x{attempt[:19]}_0-00-01.mp4"
        shutil.copyfile(source, workspace / name)
        return {"clip": name, "candidate_id": moment["candidate_id"], "duration_s": 1}

    real_merge = extend._merge

    def state():
        with session_factory()() as db:
            parent = db.get(Job, parent_id)
            extension = db.get(Job, extension_id)
            clips = list(db.scalars(select(Clip).where(Clip.job_id == parent_id)))
            intents = list(db.scalars(select(UploadIntent).where(UploadIntent.job_id == parent_id)))
            return parent.result, (extension.status, extension.error_kind), clips, intents

    def object_keys():
        prefix = f"users/{owner_id}/runs/{parent_id}/"
        response = blobs.client().list_objects_v2(Bucket=bucket, Prefix=prefix)
        return {row["Key"] for row in response.get("Contents", [])}

    def charged():
        with session_factory()() as db:
            return output_budget.charged_bytes(db, owner_id)

    try:
        with (patch.object(extend, "_cut", side_effect=cut),
              patch.object(extend, "_choose", return_value=({"candidate_id": "c"}, {}, {}))):
            success = extend._claim(extension_id, run_token)
            extend._run_op(str(extension_id), parent_id, success)
            result, _, clips, intents = state()
            committed_keys = object_keys()
            committed_bytes = charged()
            check(len(result["clips"]) == 1 and result["ops_used"] == 1 and not intents
                  and committed_keys == {row.storage_key for row in clips}
                  and set(result["clips"][0]["files"].values()) == {str(row.id) for row in clips},
                  "дорезка должна зафиксировать клип и запись прогона вместе")

            crash = extend._claim(extension_id, run_token)

            def before_commit_exit(*args):
                real_merge(*args)
                raise WorkerKilled("остановка после PUT и установки локальных файлов")

            with (patch.object(extend, "_merge", side_effect=before_commit_exit),
                  patch.object(extend, "_recover_workspace", return_value=False)):
                try:
                    extend._run_op(str(extension_id), parent_id, crash)
                except WorkerKilled:
                    pass
                else:
                    check(False, "авария перед коммитом не смоделирована")

            result, _, clips, intents = state()
            check(len(result["clips"]) == 1 and result["ops_used"] == 1 and len(intents) >= 1
                  and object_keys() - committed_keys == {row.storage_key for row in intents}
                  and charged() == committed_bytes + sum(row.bytes for row in intents)
                  and len(list(folder.glob("clip_x*.mp4"))) == 2,
                  "до коммита остановленная попытка должна оставить только намерения и рабочие файлы")
            for batch in {row.batch_id for row in intents}:
                upload_intents.recover_batch(batch)
            extend._settle_op(extension_id, crash, state="failed", error="process died")
            check(extend.recover_workspaces() == 1 and object_keys() == committed_keys
                  and len(list(folder.glob("clip_x*.mp4"))) == 1
                  and not state()[3] and charged() == committed_bytes,
                  "восстановление должно освободить S3, резерв и локальные файлы сбойной попытки")

            stale = extend._claim(extension_id, run_token)
            with session_factory()() as db:
                row = db.get(Job, extension_id)
                row.heartbeat_at = now() - timedelta(minutes=10)
                db.commit()
            with (patch("jobs.bus.worker_alive", return_value=False),
                  patch("jobs.sweeper.time.sleep")):
                with session_factory()() as db:
                    sweeper.sweep_stale(db)
            try:
                extend._run_op(str(extension_id), parent_id, stale)
            except extend.ClipManageError as exc:
                check(exc.code == "extend_inactive", "просроченную попытку отклонили неявно")
            else:
                check(False, "воркер записал клип после WorkerLost")
            extend._abort(extension_id, run_token, "cancelled", "поздняя отмена")
            result, status, _, intents = state()
            check(status == ("error", "WorkerLost") and len(result["clips"]) == 1
                  and result["ops_used"] == 1 and not intents
                  and object_keys() == committed_keys and not list(folder.glob(".extend-*")),
                  "поздние merge и abort не должны менять результат или удерживать файлы")
            with session_factory()() as db:
                check(all("attempt" not in op for op in service.latest_extension(db, parent_id)["ops"]),
                      "токены попыток не должны возвращаться в ответе API")
    finally:
        shutil.rmtree(folder)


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
