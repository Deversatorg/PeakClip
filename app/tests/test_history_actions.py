"""Действия в истории профиля (план 2026-10-05): закрепление, избранное,
удаление нарезки, очистка всей истории.

Своя база Postgres и свой бакет MinIO, как в test_clip_delete.py: тест создаёт
и удаляет их сам. Удаление нарезки — это три хранилища сразу (строки базы,
объекты бакета, папка на диске), и подмена любого из них спрятала бы ровно то,
что проверяется. Пропускается без PEAKCLIP_DATABASE_URL или без MinIO
(127.0.0.1:9000).

    py tests/test_history_actions.py
"""
import os
import shutil
import subprocess
import sys
import urllib.request
import uuid
from datetime import timedelta
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
ENDPOINT = os.environ.get("PEAKCLIP_TEST_STORAGE_ENDPOINT", "http://127.0.0.1:9000")

skip_reason = ""
if not SOURCE_URL:
    skip_reason = "не задан PEAKCLIP_DATABASE_URL"
else:
    try:
        urllib.request.urlopen(ENDPOINT + "/minio/health/live", timeout=3)
    except Exception as exc:  # noqa: BLE001
        skip_reason = f"хранилище недоступно ({exc})"

# Настройки читаются при импорте модулей приложения, поэтому окружение
# временной базы и бакета ставится ДО них.
admin_engine = temp_name = bucket = None
if not skip_reason:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    source = make_url(SOURCE_URL)
    suffix = uuid.uuid4().hex[:8]
    temp_name = f"peakclip_histtest_{suffix}"
    bucket = f"peakclip-histtest-{suffix}"
    admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
    os.environ.update({
        "PEAKCLIP_DATABASE_URL": source.set(database=temp_name).render_as_string(hide_password=False),
        "PEAKCLIP_LAB": "false",
        "PEAKCLIP_MAIL_BACKEND": "log",
        "PEAKCLIP_CORS_ORIGINS": "http://testserver",
        "PEAKCLIP_STORAGE_BUCKET": bucket,
        "PEAKCLIP_STORAGE_ENDPOINT": ENDPOINT,
        "PEAKCLIP_STORAGE_ACCESS_KEY": os.environ.get("PEAKCLIP_TEST_STORAGE_KEY", "peakclip"),
        "PEAKCLIP_STORAGE_SECRET_KEY": os.environ.get("PEAKCLIP_TEST_STORAGE_SECRET",
                                                      "peakclip-dev-secret"),
    })

from jobs import queue  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


# --- без базы --------------------------------------------------------------
print("перерисовка, касающаяся нарезки целиком (names=None)")
JOB = "11111111-2222-3333-4444-555555555555"
check("любой файл этого прогона",
      queue.items_touch_clip([{"clip_url": f"/files/{JOB}/clip_7_Любой.mp4"}], JOB, None), True)
check("файл другого прогона",
      queue.items_touch_clip([{"clip_url": "/files/other/clip_7_Любой.mp4"}], JOB, None), False)
check("пустой набор имён — по-прежнему «ни один клип»",
      queue.items_touch_clip([{"clip_url": f"/files/{JOB}/clip_7_Любой.mp4"}], JOB, set()), False)


# --- с базой и хранилищем ---------------------------------------------------
def run_service():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if migrate.returncode != 0:
        check("схема накатилась", migrate.stderr[-500:], "")
        return

    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    import app as webapp
    import blobs
    from auth import passwords
    from auth.sessions import now
    from config import OUTPUT_DIR
    from db import session_factory
    from jobs import history
    from models import Clip, DeletionTask, Job, UsageEvent, User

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
    folders = []

    def make_run(user_id, title, age_minutes=0, status="done", clips=(), kind="run",
                 parent_id=None):
        """Прогон с файлами: строки clips, объекты бакета, папка на диске."""
        moment = now() - timedelta(minutes=age_minutes)
        with session_factory()() as db:
            job = Job(user_id=user_id, status=status, kind=kind, parent_id=parent_id,
                      platform="twitch", source_url="https://twitch.tv/videos/1", vod_id="1",
                      title=title, params={"reranker": "off"}, queued_at=moment,
                      started_at=moment, finished_at=moment)
            db.add(job)
            db.flush()
            records = []
            for n, uid in enumerate(clips, 1):
                name = f"clip_{n}_{title}.mp4"
                key = blobs.key_for(user_id, job.id, name)
                blobs.client().put_object(Bucket=bucket, Key=key, Body=b"video")
                db.add(Clip(job_id=job.id, user_id=user_id, kind="horizontal",
                            storage_key=key, bytes=5, title=title))
                records.append({"uid": uid, "clip": name, "candidate_id": f"cand-{uid}",
                                "event_time": "0:01:00", "duration_s": 1.0, "title": uid})
            job.result = {"clips": records, "status": "ok"}
            db.commit()
            folder = os.path.join(OUTPUT_DIR, str(job.id))
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "clips.csv"), "w", encoding="utf-8") as fh:
                fh.write("clip\n")
            folders.append(folder)
            return job.id

    def objects(user_id, job_id):
        listing = blobs.client().list_objects_v2(
            Bucket=bucket, Prefix=f"users/{user_id}/runs/{job_id}/")
        return listing.get("KeyCount", 0)

    def history_ids(client):
        return [run["runId"] for run in client.get("/api/runs").json()["runs"]]

    try:
        old = make_run(owner_id, "Старый", age_minutes=120, clips=("o1", "o2"))
        fresh = make_run(owner_id, "Свежий", age_minutes=10, clips=("f1",))
        # Законченная дорезка старого прогона: её клипы лежат в прогоне, а
        # строка — дочерняя, и удаление прогона обязано убрать и её.
        child = make_run(owner_id, "Дорезка", age_minutes=60, kind="extend", parent_id=old)
        theirs_run = make_run(other_id, "Чужой", clips=("t1",))
        with session_factory()() as db:
            db.add(UsageEvent(user_id=owner_id, job_id=old, source_minutes=42.0,
                              period=now().strftime("%Y-%m"), kind="final"))
            db.commit()

        with TestClient(webapp.app) as mine, TestClient(webapp.app) as theirs, \
                TestClient(webapp.app) as guest:
            for client, email in ((mine, "owner@example.com"), (theirs, "other@example.com")):
                client.post("/api/auth/login", json={"email": email, "password": "dlinnyiparol"})
            quota_before = mine.get("/api/account/quota").json()

            print()
            print("история")
            answer = mine.get("/api/runs").json()
            check("свежие сверху, дорезки отдельной строкой нет",
                  [run["runId"] for run in answer["runs"]], [str(fresh), str(old)])
            check("total — все нарезки", answer["total"], 2)
            check("у клипа есть ключ uid", [c["key"] for c in answer["runs"][1]["clips"]],
                  ["o1", "o2"])

            print()
            print("закрепление")
            pin = f"/api/runs/{old}/pin"
            check("без входа — 401", guest.put(pin, json={"pinned": True}).status_code, 401)
            check("чужая нарезка — 404", theirs.put(pin, json={"pinned": True}).status_code, 404)
            check("кривой идентификатор — 404",
                  mine.put("/api/runs/nope/pin", json={"pinned": True}).status_code, 404)
            check("дорезка — не нарезка истории, 404",
                  mine.put(f"/api/runs/{child}/pin", json={"pinned": True}).status_code, 404)
            check("лишнее поле — 422",
                  mine.put(pin, json={"pinned": True, "x": 1}).status_code, 422)
            first = mine.put(pin, json={"pinned": True}).json()
            check("закреплена", first["pinned"], True)
            again = mine.put(pin, json={"pinned": True}).json()
            check("повторное «закрепить» не сдвигает время", again["pinnedAt"], first["pinnedAt"])
            runs = {run["runId"]: run for run in mine.get("/api/runs").json()["runs"]}
            check("история видит закрепление", (runs[str(old)]["pinned"], runs[str(fresh)]["pinned"]),
                  (True, False))
            owner = SimpleNamespace(id=owner_id)
            check("закреплённая старше лимита свежих всё равно в истории",
                  [run["runId"] for run in history.runs_for(owner, limit=1)],
                  [str(fresh), str(old)])
            check("без закрепления лимит действует как раньше",
                  [run["runId"] for run in history.runs_for(SimpleNamespace(id=other_id), limit=1)],
                  [str(theirs_run)])
            check("открепить", mine.put(pin, json={"pinned": False}).json(),
                  {"pinned": False, "pinnedAt": None})
            check("после открепления лимит снова режет старую",
                  [run["runId"] for run in history.runs_for(owner, limit=1)], [str(fresh)])

            print()
            print("избранное")
            fav = f"/api/runs/{old}/clips/o1/favorite"
            check("чужая нарезка — 404", theirs.put(fav, json={"favorite": True}).status_code, 404)
            check("несуществующий клип — 404",
                  mine.put(f"/api/runs/{old}/clips/nope/favorite",
                           json={"favorite": True}).status_code, 404)
            check("отметить", mine.put(fav, json={"favorite": True}).json(), {"favorite": True})
            mine.put(f"/api/runs/{old}/clips/o2/favorite", json={"favorite": True})
            mine.put(fav, json={"favorite": True})
            with session_factory()() as db:
                check("повторная отметка не дублирует ключ",
                      db.get(Job, old).favorite_clips, ["o2", "o1"])
            runs = {run["runId"]: run for run in mine.get("/api/runs").json()["runs"]}
            check("история видит звёзды", [c["favorite"] for c in runs[str(old)]["clips"]],
                  [True, True])
            check("снять отметку", mine.put(f"/api/runs/{old}/clips/o2/favorite",
                                            json={"favorite": False}).json(), {"favorite": False})
            check("удаление клипа — 204", mine.delete(f"/api/jobs/{old}/clips/o1").status_code, 204)
            with session_factory()() as db:
                check("звезда удалённого клипа ушла вместе с ним", db.get(Job, old).favorite_clips,
                      [])

            print()
            print("удаление нарезки: отказы")
            gone = f"/api/runs/{old}"
            check("без входа — 401", guest.delete(gone).status_code, 401)
            check("чужая — 404", theirs.delete(gone).status_code, 404)
            saved = queue.render_touches
            queue.render_touches = lambda *args: True
            try:
                answer = mine.delete(gone)
            finally:
                queue.render_touches = saved
            check("идёт перерисовка — 409 render_pending",
                  (answer.status_code, answer.json()["detail"]["code"]), (409, "render_pending"))
            def render_status_unavailable(*args):
                raise queue.RenderQueueUnavailable()
            queue.render_touches = render_status_unavailable
            try:
                answer = mine.delete(gone)
            finally:
                queue.render_touches = saved
            check("ошибка проверки очереди закрывает удаление истории — 503",
                  (answer.status_code, answer.json()["detail"]["code"]),
                  (503, "render_queue_unavailable"))
            with session_factory()() as db:
                check("нарезка остаётся после ошибки проверки очереди",
                      db.get(Job, old) is not None, True)
                db.get(Job, child).status = "queued"
                db.commit()
            answer = mine.delete(gone)
            check("идёт дорезка — 409 extension_active",
                  (answer.status_code, answer.json()["detail"]["code"]), (409, "extension_active"))
            with session_factory()() as db:
                db.get(Job, child).status = "done"
                db.commit()
            check("после отказов файлы на месте", objects(owner_id, old), 1)

            print()
            print("удаление нарезки")
            mine.put(pin, json={"pinned": True})
            check("ответ 204", mine.delete(gone).status_code, 204)
            check("в истории её нет", history_ids(mine), [str(fresh)])
            with session_factory()() as db:
                check("строки прогона и дорезки нет", (db.get(Job, old), db.get(Job, child)),
                      (None, None))
                check("строк файлов нет",
                      db.execute(select(func.count()).select_from(Clip)
                                 .where(Clip.job_id == old)).scalar_one(), 0)
                usage = db.execute(select(UsageEvent).where(UsageEvent.user_id == owner_id)
                                   ).scalars().all()
                check("запись расхода осталась, без ссылки на прогон",
                      [(event.source_minutes, event.job_id) for event in usage], [(42.0, None)])
            check("объектов в бакете нет", objects(owner_id, old), 0)
            check("папки на диске нет", os.path.isdir(os.path.join(OUTPUT_DIR, str(old))), False)
            quota_after = mine.get("/api/account/quota").json()
            check("потраченные минуты не вернулись",
                  quota_after.get("remainingMinutes"), quota_before.get("remainingMinutes"))
            check("повторное удаление — 404", mine.delete(gone).status_code, 404)
            check("чужая нарезка не тронута", objects(other_id, theirs_run), 1)

            print()
            print("очистка всей истории")
            busy = make_run(owner_id, "Занятая", age_minutes=5, clips=("b1",))
            make_run(owner_id, "Отменённая", age_minutes=3, status="cancelled")
            running = make_run(owner_id, "Идёт", age_minutes=1, status="running", clips=("r1",))
            queue.render_touches = lambda job_id, names, user_id: str(job_id) == str(busy)
            try:
                answer = mine.post("/api/runs/clear")
            finally:
                queue.render_touches = saved
            check("занятая пропущена и названа", answer.json(), {"deleted": 2, "skipped": 1})
            check("в истории осталась только занятая", history_ids(mine), [str(busy)])
            with session_factory()() as db:
                check("идущий прогон не тронут", db.get(Job, running).status, "running")
            check("файлы идущего прогона целы", objects(owner_id, running), 1)
            check("чужая история цела", history_ids(theirs), [str(theirs_run)])
            check("guest — 401", guest.post("/api/runs/clear").status_code, 401)
            check("повторная очистка добирает остальное", mine.post("/api/runs/clear").json(),
                  {"deleted": 1, "skipped": 0})
            answer = mine.get("/api/runs").json()
            check("история пуста", (answer["runs"], answer["total"]), ([], 0))
            check("пустая история очищается без ошибок", mine.post("/api/runs/clear").json(),
                  {"deleted": 0, "skipped": 0})

            print()
            print("сбой бакета при удалении нарезки повторяется")
            retry_run = make_run(owner_id, "Повтор", clips=("retry",))
            original_delete = blobs.delete_prefix
            def unavailable(_prefix):
                raise ConnectionError("storage unavailable")
            blobs.delete_prefix = unavailable
            try:
                check("запись исчезла из истории при сбое бакета",
                      mine.delete(f"/api/runs/{retry_run}").status_code, 204)
            finally:
                blobs.delete_prefix = original_delete
            with session_factory()() as db:
                task = db.execute(select(DeletionTask).where(
                    DeletionTask.job_id == retry_run)).scalar_one_or_none()
                check("намерение очистки сохранено после коммита", task is not None, True)
                check("байты нарезки заняты до очистки", task.payload.get("bytes"), 5)
                check("удалённая нарезка не вернулась",
                      db.get(Job, retry_run), None)
            check("объект пережил сбой для повтора", objects(owner_id, retry_run), 1)
            from obs import metrics
            check("неоконченная очистка видна оператору",
                  "peakclip_deletions_pending 1" in metrics.render(), True)
            from jobs.deletion_tasks import retry_pending
            check("уборка повторила удаление", retry_pending()["completed"], 1)
            check("объект удалён после повтора", objects(owner_id, retry_run), 0)
            with session_factory()() as db:
                check("намерение убрано после успешной очистки",
                      db.execute(select(DeletionTask).where(
                          DeletionTask.job_id == retry_run)).scalar_one_or_none(), None)
            check("метрика снова нулевая",
                  "peakclip_deletions_pending 0" in metrics.render(), True)

            print()
            print("сбой диска при удалении нарезки повторяется")
            retry_folder_run = make_run(owner_id, "Повтор диска", clips=("disk",))
            import jobs.cleanup as cleaner
            original_remove = cleaner.remove_run_folder
            def locked_folder(_job_id):
                raise OSError("folder is busy")
            cleaner.remove_run_folder = locked_folder
            try:
                check("история удалена при занятой папке",
                      mine.delete(f"/api/runs/{retry_folder_run}").status_code, 204)
            finally:
                cleaner.remove_run_folder = original_remove
            check("объект уже убран", objects(owner_id, retry_folder_run), 0)
            check("папка осталась для повтора",
                  os.path.isdir(os.path.join(OUTPUT_DIR, str(retry_folder_run))), True)
            check("уборка повторила удаление папки", retry_pending()["completed"], 1)
            check("папка удалена",
                  os.path.isdir(os.path.join(OUTPUT_DIR, str(retry_folder_run))), False)

            print()
            print("прямое переключение версии и удаление")
            edit_run = make_run(owner_id, "Версия", clips=("version",))
            from concurrent.futures import ThreadPoolExecutor
            from threading import Event
            from jobs import clip_versions
            entered_edit, release_edit = Event(), Event()
            original_switch = clip_versions._switch_now
            def paused_switch(*_args):
                entered_edit.set()
                release_edit.wait(timeout=5)
                return {"ok": True}
            clip_versions._switch_now = paused_switch
            try:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    version = pool.submit(clip_versions.switch,
                                          {"clip_url": f"/files/{edit_run}/clip_1.mp4",
                                           "version_id": "v1"},
                                          SimpleNamespace(id=owner_id))
                    check("переключение удерживает блокировку",
                          entered_edit.wait(timeout=5), True)
                    refused = mine.delete(f"/api/runs/{edit_run}")
                    check("удаление ждёт конца переключения",
                          (refused.status_code, refused.json()["detail"]["code"]),
                          (409, "version_active"))
                    clip_refused = mine.delete(
                        f"/api/jobs/{edit_run}/clips/version")
                    check("удаление клипа тоже ждёт конца переключения",
                          (clip_refused.status_code,
                           clip_refused.json()["detail"]["code"]),
                          (409, "version_active"))
                    try:
                        queue.enqueue_render([{"new_title": "test"}], owner_id)
                    except queue.RenderQueueUserBusy:
                        check("новый GPU-прожиг не входит в прямую правку", True, True)
                    else:
                        check("новый GPU-прожиг не входит в прямую правку", False, True)
                    release_edit.set()
                    check("переключение завершилось", version.result(timeout=10), {"ok": True})
                edit_account_id = make_user("edit-account@example.com")
                edit_account_run = make_run(edit_account_id, "Версия другого аккаунта",
                                            clips=("version",))
                entered_edit.clear()
                release_edit.clear()
                with TestClient(webapp.app) as edit_account:
                    edit_account.post("/api/auth/login", json={
                        "email": "edit-account@example.com", "password": "dlinnyiparol"})
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        version = pool.submit(clip_versions.switch,
                                              {"clip_url": f"/files/{edit_account_run}/clip_1.mp4",
                                               "version_id": "v1"},
                                              SimpleNamespace(id=edit_account_id))
                        check("переключение другого аккаунта началось",
                              entered_edit.wait(timeout=5), True)
                        account_refused = edit_account.post(
                            "/api/auth/account/delete", json={"password": "dlinnyiparol"})
                        check("аккаунт нельзя удалить во время переключения",
                              account_refused.status_code, 409)
                        release_edit.set()
                        check("второе переключение завершилось",
                              version.result(timeout=10), {"ok": True})
            finally:
                release_edit.set()
                clip_versions._switch_now = original_switch
            check("после переключения удалить можно",
                  mine.delete(f"/api/runs/{edit_run}").status_code, 204)
    finally:
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)


if skip_reason:
    print()
    print(f"с базой и хранилищем: пропущено — {skip_reason}")
else:
    try:
        run_service()
    finally:
        try:
            import blobs
            blobs.delete_prefix("")
            blobs.client().delete_bucket(Bucket=bucket)
        except Exception:  # noqa: BLE001
            pass
        try:
            import db as db_module
            db_module.reset()
        except Exception:  # noqa: BLE001
            pass
        from sqlalchemy import text
        with admin_engine.connect() as connection:
            connection.execute(text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{temp_name}'"))
            connection.execute(text(f'DROP DATABASE IF EXISTS "{temp_name}"'))
        admin_engine.dispose()

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
