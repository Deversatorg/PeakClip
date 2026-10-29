"""Удаление клипа из набора прогона (план управления клипами, этапы 0–2).

Две части.

Первая — без базы: какие перерисовки «касаются» клипа. Ссылки в задачах
перерисовки трёх видов (/files/…, подписанная, подписанная версия), и
сопоставление по ним решает, можно ли удалять клип сейчас.

Вторая — настоящая: своя база Postgres и свой бакет MinIO, как в
test_storage.py, которые тест создаёт и удаляет сам. Удаление — это три
хранилища сразу (строки clips, объекты бакета, файлы на диске), и подмена
любого из них спрятала бы ровно то, что проверяется. Пропускается без
PEAKCLIP_DATABASE_URL, без MinIO (127.0.0.1:9000) или без ffmpeg.

    py tests/test_clip_delete.py
"""
import csv
import json
import os
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid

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
    temp_name = f"peakclip_cliptest_{suffix}"
    bucket = f"peakclip-cliptest-{suffix}"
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

from jobs import clip_manage, queue  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


# --- fail closed when render status cannot be read -------------------------
from settings import settings


class BrokenQueue:
    connection = object()

    def get_job_ids(self):
        raise RuntimeError("Redis read failed")


saved_render_queue = queue.render_queue
queue.render_queue = lambda: BrokenQueue()
try:
    try:
        queue.render_touches("run-id", None, "user-id")
    except queue.RenderQueueUnavailable:
        check("ошибка чтения очереди не считается отсутствием задач", True, True)
    else:
        check("ошибка чтения очереди не считается отсутствием задач", False, True)
finally:
    queue.render_queue = saved_render_queue

saved_render_queue = queue.render_queue
saved_redis_url = settings.redis_url
queue.render_queue = lambda: None
settings.redis_url = "redis://configured-but-unavailable"
try:
    try:
        queue.render_touches("run-id", None, "user-id")
    except queue.RenderQueueUnavailable:
        check("отсутствующий Redis клиент в сервисном режиме закрывает удаление", True, True)
    else:
        check("отсутствующий Redis клиент в сервисном режиме закрывает удаление", False, True)
finally:
    queue.render_queue = saved_render_queue
    settings.redis_url = saved_redis_url


# --- без базы --------------------------------------------------------------
print("какие перерисовки касаются клипа")
JOB = "11111111-2222-3333-4444-555555555555"
NAMES = {"clip_1_0-01-00_Тест.mp4", "clip_1_0-01-00_Тест_vertical.mp4"}
signed = (f"https://minio:9000/bucket/users/u/runs/{JOB}/"
          + urllib.parse.quote("clip_1_0-01-00_Тест.mp4") + "?X-Amz-Signature=abc")
check("подписанная ссылка на этот клип",
      queue.items_touch_clip([{"clip_url": signed}], JOB, NAMES), True)
check("подписанная ссылка на версию (v2/) этого клипа",
      queue.items_touch_clip([{"clip_url": signed.replace(f"{JOB}/", f"{JOB}/v2/")}], JOB, NAMES),
      True)
check("локальная ссылка /files на вертикаль, клип — одиночный аргумент перекадрирования",
      queue.items_touch_clip({"clip_url": "", "vertical_url":
                              f"/files/{JOB}/clip_1_0-01-00_Тест_vertical.mp4"}, JOB, NAMES), True)
check("другой клип того же прогона",
      queue.items_touch_clip([{"clip_url": f"/files/{JOB}/clip_10_0-10-00_Другой.mp4"}], JOB, NAMES),
      False)
check("тот же файл в другом прогоне",
      queue.items_touch_clip([{"clip_url": f"/files/other/clip_1_0-01-00_Тест.mp4"}], JOB, NAMES),
      False)
check("пустые и кривые элементы не роняют проверку",
      queue.items_touch_clip([None, {}, "строка", {"clip_url": None}], JOB, NAMES), False)

print()
print("поиск клипа по ключу")
clips = [{"uid": "u1", "clip": "a.mp4"}, {"clip": "b.mp4"}]
check("новый клип — по uid", clip_manage.find_clip(clips, "u1"), clips[0])
check("у нового клипа имя файла ключом не служит", clip_manage.find_clip(clips, "a.mp4"), None)
check("старый клип — по имени файла", clip_manage.find_clip(clips, "b.mp4"), clips[1])
check("пустой ключ ничего не находит", clip_manage.find_clip(clips, ""), None)


# --- с базой и хранилищем ---------------------------------------------------
def run_service():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if migrate.returncode != 0:
        check("схема накатилась", migrate.stderr[-500:], "")
        return

    from botocore.exceptions import ClientError
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    import app as webapp
    import blobs
    from auth import passwords
    from auth.sessions import now
    from config import FFMPEG, OUTPUT_DIR
    from db import session_factory
    from jobs import clip_versions, uploads
    from models import Clip, Job, User

    blobs.ensure_bucket()

    # S3 Multi-Object Delete can report a failed key inside a successful HTTP
    # response. It must keep the durable cleanup task pending for a retry.
    original_client = blobs.client
    class PartialDelete:
        def delete_objects(self, **_kwargs):
            return {"Errors": [{"Key": "a", "Code": "AccessDenied"}]}
    blobs.client = lambda: PartialDelete()
    try:
        try:
            blobs.delete_keys(["a"])
        except RuntimeError as exc:
            check("частичный отказ S3 обнаружен", "AccessDenied" in str(exc), True)
        else:
            check("частичный отказ S3 обнаружен", False, True)
    finally:
        blobs.client = original_client

    def make_user(email):
        with session_factory()() as db:
            user = User(email=email, password_hash=passwords.hash_password("dlinnyiparol"),
                        display_name=email.split("@")[0], email_verified_at=now(),
                        accepted_terms_at=now())
            db.add(user)
            db.commit()
            return user.id

    owner_id = make_user("owner@example.com")
    make_user("other@example.com")

    with session_factory()() as db:
        job = Job(user_id=owner_id, status="done", platform="twitch",
                  source_url="https://twitch.tv/videos/1", vod_id="1", title="Стрим",
                  params={"reranker": "off", "vertical": "blur"}, started_at=now(), finished_at=now())
        db.add(job)
        db.commit()
        job_id = job.id

    folder = os.path.join(OUTPUT_DIR, str(job_id))
    os.makedirs(folder, exist_ok=True)
    try:
        bases = {"one": "clip_1_0-01-00_Первый, удаляемый", "ten": "clip_10_0-10-00_Десятый"}
        records = {}
        for tag, cb in bases.items():
            for name in (f"{cb}.mp4", f"{cb}_vertical.mp4", f"{cb}.clean.mp4",
                         f"{cb}_vertical.clean.mp4"):
                subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi",
                                "-i", "color=c=blue:s=320x180:d=1", "-pix_fmt", "yuv420p",
                                os.path.join(folder, name)], check=True)
            with open(os.path.join(folder, f"{cb}.ass"), "w", encoding="utf-8") as fh:
                fh.write("[Script Info]\n")
            record = {"clip": f"{cb}.mp4", "vertical_file": f"{cb}_vertical.mp4",
                      "candidate_id": f"cand-{tag}", "event_time": "0:01:00",
                      "duration_s": 1.0, "title": tag}
            record["files"] = uploads.store_clip(job_id, record, folder)
            records[tag] = record
        # Новый прогон — с uid, старый клип — без: ключом служит имя файла.
        records["one"]["uid"] = "uid-one"

        # Перерисовка первого клипа: версия в истории и её строки в хранилище.
        one = bases["one"]
        for suffix in (".v2.mp4", "_vertical.v2.mp4"):
            shutil.copy(os.path.join(folder, f"{one}.mp4"), os.path.join(folder, one + suffix))
        version_ids, _urls = uploads.store_version(
            job_id, {"horizontal": os.path.join(folder, f"{one}.mp4"),
                     "vertical": os.path.join(folder, f"{one}_vertical.mp4")}, "Новое название")
        with open(os.path.join(folder, f"{one}.versions.json"), "w", encoding="utf-8") as fh:
            json.dump({"active": "v2", "versions": [
                {"id": "v1", "n": 1, "files": {"horizontal": f"{one}.mp4"}},
                {"id": "v2", "n": 2, "files": {"horizontal": f"{one}.v2.mp4",
                                               "vertical": f"{one}_vertical.v2.mp4"},
                 "blob": version_ids}]}, fh)
        # The per-clip advisory lock is intentionally persistent so other
        # processes never lock a different inode; deletion must include it.
        with open(os.path.join(folder, f"{one}.render-update.lock"), "wb"):
            pass
        with open(os.path.join(folder, f"{one}.render-update.json"), "w", encoding="utf-8") as fh:
            json.dump({"previous_active": "v1"}, fh)
        records["one"]["files"] = {**records["one"]["files"], **version_ids}
        with open(os.path.join(folder, "clips.csv"), "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=["clip", "vertical_file", "title"])
            writer.writeheader()
            for tag in ("one", "ten"):
                writer.writerow({key: records[tag][key] for key in ("clip", "vertical_file", "title")})

        with session_factory()() as db:
            job = db.get(Job, job_id)
            job.result = {"clips": [records["one"], records["ten"]], "status": "ok"}
            db.commit()
            rows = db.execute(select(Clip).where(Clip.job_id == job_id)).scalars().all()
            keys_by_tag = {tag: {row.storage_key for row in rows
                                 if row.storage_key.rsplit("/", 1)[-1].startswith(bases[tag] + ".")
                                 or row.storage_key.rsplit("/", 1)[-1].startswith(bases[tag] + "_")}
                           for tag in bases}
        check("у первого клипа в хранилище и основные файлы, и версии",
              len(keys_by_tag["one"]) >= 6, True)

        def exists(key):
            try:
                blobs.client().head_object(Bucket=bucket, Key=key)
                return True
            except ClientError:
                return False

        url = f"/api/jobs/{job_id}/clips/"
        with TestClient(webapp.app) as mine, TestClient(webapp.app) as theirs, \
                TestClient(webapp.app) as guest:
            for client, email in ((mine, "owner@example.com"), (theirs, "other@example.com")):
                client.post("/api/auth/login", json={"email": email, "password": "dlinnyiparol"})
            used_before = mine.get("/api/account/storage").json()["outputBytes"]

            print()
            print("отказы")
            check("без входа — 401", guest.delete(url + "uid-one").status_code, 401)
            check("чужой прогон неотличим от несуществующего — 404",
                  theirs.delete(url + "uid-one").status_code, 404)
            check("несуществующий клип — 404", mine.delete(url + "nope").status_code, 404)
            check("кривой идентификатор прогона — 404",
                  mine.delete("/api/jobs/not-a-uuid/clips/uid-one").status_code, 404)

            with session_factory()() as db:
                db.get(Job, job_id).status = "running"
                db.commit()
            answer = mine.delete(url + "uid-one")
            check("пока идёт нарезка — 409 run_active",
                  (answer.status_code, answer.json()["detail"]["code"]), (409, "run_active"))
            with session_factory()() as db:
                job = db.get(Job, job_id)
                job.status = "done"
                job.result = {**job.result, "comparison": {"comparison_id": "c"}}
                db.commit()
            answer = mine.delete(url + "uid-one")
            check("в слепом сравнении — 409 comparison",
                  (answer.status_code, answer.json()["detail"]["code"]), (409, "comparison"))
            with session_factory()() as db:
                job = db.get(Job, job_id)
                job.result = {key: value for key, value in job.result.items() if key != "comparison"}
                db.commit()

            saved = queue.render_touches
            queue.render_touches = lambda *args: True
            try:
                answer = mine.delete(url + "uid-one")
            finally:
                queue.render_touches = saved
            check("клип перерисовывается — 409 render_pending",
                  (answer.status_code, answer.json()["detail"]["code"]), (409, "render_pending"))
            def render_status_unavailable(*args):
                raise queue.RenderQueueUnavailable()
            queue.render_touches = render_status_unavailable
            try:
                answer = mine.delete(url + "uid-one")
            finally:
                queue.render_touches = saved
            check("ошибка проверки очереди закрывает удаление — 503",
                  (answer.status_code, answer.json()["detail"]["code"]),
                  (503, "render_queue_unavailable"))
            check("после отказов на месте и клипы, и файлы",
                  (len(mine.get(f"/api/jobs/{job_id}").json()["clips"]),
                   all(exists(key) for key in keys_by_tag["one"])), (2, True))

            print()
            print("удаление нового клипа по uid")
            check("ответ 204", mine.delete(url + "uid-one").status_code, 204)
            state = mine.get(f"/api/jobs/{job_id}").json()
            check("в наборе остался только соседний клип",
                  [clip["clip"] for clip in state["clips"]], [records["ten"]["clip"]])
            with session_factory()() as db:
                job = db.get(Job, job_id)
                left = {row.storage_key for row in
                        db.execute(select(Clip).where(Clip.job_id == job_id)).scalars()}
                check("момент удалённого клипа записан в отвергнутые",
                      job.result.get("rejected"), ["cand-one"])
            check("строк хранилища удалённого клипа нет — ни основных, ни версий",
                  left & keys_by_tag["one"], set())
            check("строки соседа целы", keys_by_tag["ten"] <= left, True)
            check("объектов удалённого клипа в бакете нет",
                  [key for key in keys_by_tag["one"] if exists(key)], [])
            check("объекты соседа в бакете целы", all(exists(key) for key in keys_by_tag["ten"]), True)
            on_disk = set(os.listdir(folder))
            check("файлов удалённого клипа на диске нет, включая версии и превью",
                  sorted(name for name in on_disk if name.startswith(one)), [])
            check("файлы соседа на диске целы",
                  {f"{bases['ten']}.mp4", f"{bases['ten']}_vertical.mp4"} <= on_disk, True)
            check("строка удалённого клипа убрана из clips.csv",
                  clip_versions.read_row(folder, one), {})
            used_after = mine.get("/api/account/storage").json()["outputBytes"]
            check("занятое место уменьшилось", used_after < used_before, True)
            check("повторное удаление — 404, а не ошибка", mine.delete(url + "uid-one").status_code,
                  404)

            print()
            print("удаление клипа старого прогона по имени файла")
            legacy = urllib.parse.quote(records["ten"]["clip"], safe="")
            original_delete_keys = blobs.delete_keys
            def failed_delete(_keys):
                raise ConnectionError("storage unavailable")
            blobs.delete_keys = failed_delete
            try:
                check("ответ 204 при временном сбое бакета",
                      mine.delete(url + legacy).status_code, 204)
            finally:
                blobs.delete_keys = original_delete_keys
            from models import DeletionTask
            with session_factory()() as db:
                task = db.execute(select(DeletionTask).where(
                    DeletionTask.job_id == job_id)).scalar_one_or_none()
                check("ключи удалённого клипа сохранены для повтора", task is not None, True)
                check("байты клипа заняты до очистки", (task.payload.get("bytes") or 0) > 0,
                      True)
            usage = mine.get("/api/account/storage").json()
            check("очередь удаления остаётся в квоте",
                  usage["outputChargedBytes"] > usage["outputBytes"], True)
            check("объекты ещё ждут повтора",
                  all(exists(key) for key in keys_by_tag["ten"]), True)
            from jobs import rerender
            from types import SimpleNamespace
            try:
                rerender.locate({"clip_url": f"/files/{job_id}/{records['ten']['clip']}",
                                 "new_title": "Поздний прожиг"},
                                SimpleNamespace(id=owner_id))
            except rerender.RerenderError as exc:
                check("удалённый клип не перерисовывается до очистки",
                      exc.status, 404)
            else:
                check("удалённый клип не перерисовывается до очистки", False, True)
            from jobs.deletion_tasks import retry_pending
            check("уборка завершает очистку", retry_pending()["completed"], 1)
            usage = mine.get("/api/account/storage").json()
            check("квота освобождена после удаления объекта",
                  usage["outputChargedBytes"], usage["outputBytes"])
            check("объекты удалены после повтора",
                  [key for key in keys_by_tag["ten"] if exists(key)], [])
            check("набор пуст", mine.get(f"/api/jobs/{job_id}").json()["clips"], [])
            runs = mine.get("/api/runs").json()["runs"]
            check("история показывает прогон без клипов", [len(run["clips"]) for run in runs], [0])
            with session_factory()() as db:
                check("строк хранилища у прогона не осталось",
                      db.execute(select(Clip).where(Clip.job_id == job_id)).scalars().all(), [])
                check("отвергнуты оба момента",
                      db.get(Job, job_id).result.get("rejected"), ["cand-one", "cand-ten"])
    finally:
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
