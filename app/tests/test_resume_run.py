"""Нарезка переживает перезаход (план 2026-10-07, этапы 1–2).

Что проверяется:
- GET /api/jobs/active находит идущий прогон человека — и только его;
- зависший прогон (воркер давно не стучал) закрывается сборщиком, а не
  отдаётся странице «идущим»;
- маршрут /api/jobs/active не перехватывается /api/jobs/{job_id};
- ответ о состоянии прогона несёт время старта и параметры запуска;
- история отдаёт идущий прогон полем `active`, не смешивая его со счётчиками;
- звезда у клипа идущего прогона ставится, а закрепление и удаление — нет;
- локальный инструмент без базы отвечает так же.

Своя временная база Postgres, как в test_history_actions.py. Хранилище и
Redis не нужны: без них ссылки остаются /files, а живой снимок прогресса
подменяется. Пропускается без PEAKCLIP_DATABASE_URL.

    py tests/test_resume_run.py
"""
import os
import subprocess
import sys
import uuid
from datetime import timedelta
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
skip_reason = "" if SOURCE_URL else "не задан PEAKCLIP_DATABASE_URL"

# Настройки читаются при импорте модулей приложения, поэтому окружение
# временной базы ставится ДО них. Хранилище и Redis выключены явно: тест не
# должен трогать ни бакет, ни очередь живого стека.
admin_engine = temp_name = None
if not skip_reason:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    source = make_url(SOURCE_URL)
    temp_name = f"peakclip_resumetest_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
    os.environ.update({
        "PEAKCLIP_DATABASE_URL": source.set(database=temp_name).render_as_string(hide_password=False),
        "PEAKCLIP_LAB": "false",
        "PEAKCLIP_MAIL_BACKEND": "log",
        "PEAKCLIP_CORS_ORIGINS": "http://testserver",
        "PEAKCLIP_REDIS_URL": "",
        "PEAKCLIP_STORAGE_BUCKET": "",
        "PEAKCLIP_STORAGE_ENDPOINT": "",
    })

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


# --- локальный инструмент: без базы ----------------------------------------
print("локальный режим")
from jobs import local  # noqa: E402

saved_job = dict(local._job)
try:
    local._job.update(id=None, status=None)
    check("прогона не было — None", local.active_for(), None)
    local._job.update(id="123-abcd", status="running", lines=[], clips=[], result=None,
                      params={"url": "https://twitch.tv/videos/123", "platform": "twitch",
                              "top": 5, "reranker": "off"},
                      started_at="2026-10-07T10:00:00+00:00")
    found = local.active_for()
    check("идущий прогон найден", (found or {}).get("job_id"), "123-abcd")
    check("параметры — только публичные",
          (found or {}).get("params"),
          {"url": "https://twitch.tv/videos/123", "platform": "twitch", "top": 5})
    check("время старта от сервера", (found or {}).get("started_at"), "2026-10-07T10:00:00+00:00")
    check("ответ о состоянии несёт блок job",
          (local.view("123-abcd") or {}).get("job", {}).get("job_id"), "123-abcd")
    local._job["status"] = "done"
    check("законченный — уже не идущий", local.active_for(), None)
finally:
    local._job.clear()
    local._job.update(saved_job)


# --- сервис: база -----------------------------------------------------------
def run_service():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if migrate.returncode != 0:
        check("схема накатилась", migrate.stderr[-500:], "")
        return

    from fastapi.testclient import TestClient

    import app as webapp
    from auth import passwords
    from auth.sessions import now
    from db import session_factory
    from jobs import bus
    from models import Job, User

    def make_user(email):
        with session_factory()() as db:
            user = User(email=email, password_hash=passwords.hash_password("dlinnyiparol"),
                        display_name=email.split("@")[0], email_verified_at=now(),
                        accepted_terms_at=now())
            db.add(user)
            db.commit()
            return user.id

    def make_job(user_id, status, title="Стрим", clips=(), heartbeat_age=0, age_minutes=0):
        moment = now() - timedelta(minutes=age_minutes)
        with session_factory()() as db:
            job = Job(user_id=user_id, status=status, kind="run",
                      platform="twitch", source_url="https://twitch.tv/videos/77", vod_id="77",
                      title=title,
                      params={"url": "https://twitch.tv/videos/77", "platform": "twitch",
                              "top": 5, "burn_subs": True, "vertical": "blur",
                              "mode": "highlights", "reranker": "off"},
                      queued_at=moment,
                      started_at=None if status == "queued" else moment,
                      finished_at=moment if status in ("done", "error", "cancelled") else None,
                      heartbeat_at=(None if status == "queued"
                                    else now() - timedelta(minutes=heartbeat_age)))
            job.result = {"clips": [{"uid": uid, "clip": f"clip_{n}.mp4",
                                     "candidate_id": f"cand-{uid}", "event_time": "0:02:00",
                                     "duration_s": 30.0, "title": uid}
                                    for n, uid in enumerate(clips, 1)]}
            db.add(job)
            db.commit()
            return job.id

    def set_status(job_id, status):
        with session_factory()() as db:
            job = db.get(Job, job_id)
            job.status = status
            job.finished_at = now()
            db.commit()

    owner_id = make_user("owner@example.com")
    other_id = make_user("other@example.com")
    done_id = make_job(owner_id, "done", title="Вчерашний", clips=("d1",), age_minutes=60)

    live_snapshot = {
        "stage": "cutting", "percent": 71,
        "cutting": {"current": 3, "total": 5, "label": "Клип 3", "step": "Кодирую видео"},
        "moments": [{"index": 1}, {"index": 2}, {"index": 3}, {"index": 4}, {"index": 5}],
        "vod": {"title": "Живой стрим", "duration": 5400},
    }
    saved_read = bus.read_progress
    bus.read_progress = lambda job_id: live_snapshot

    try:
        with TestClient(webapp.app) as mine, TestClient(webapp.app) as theirs, \
                TestClient(webapp.app) as guest:
            for client, email in ((mine, "owner@example.com"), (theirs, "other@example.com")):
                client.post("/api/auth/login", json={"email": email, "password": "dlinnyiparol"})

            print()
            print("активный прогон: нет")
            check("гость — пустой ответ, не 401", guest.get("/api/jobs/active").json(), {"job": None})
            check("законченный прогон — не активный", mine.get("/api/jobs/active").json(),
                  {"job": None})
            answer = mine.get("/api/runs").json()
            check("история: active = null", answer.get("active"), None)
            check("/api/runs/active — null", mine.get("/api/runs/active").json(), {"run": None})

            print()
            print("активный прогон: идёт")
            run_id = make_job(owner_id, "running", title="Живой", clips=("a1", "a2"))
            job = mine.get("/api/jobs/active").json()["job"]
            check("найден свой", (job or {}).get("job_id"), str(run_id))
            check("статус", job["status"], "running")
            check("параметры — только публичные", job["params"],
                  {"url": "https://twitch.tv/videos/77", "platform": "twitch", "mode": "highlights",
                   "top": 5, "burn_subs": True, "vertical": "blur"})
            check("время старта есть", bool(job["started_at"]), True)
            check("чужой не видит", theirs.get("/api/jobs/active").json(), {"job": None})

            state = mine.get(f"/api/jobs/{run_id}")
            check("ответ о состоянии — 200", state.status_code, 200)
            check("в нём блок job со стартом", state.json().get("job", {}).get("started_at"),
                  job["started_at"])
            check("чужой прогон — 404", theirs.get(f"/api/jobs/{run_id}").status_code, 404)

            print()
            print("история видит идущий прогон")
            answer = mine.get("/api/runs").json()
            active = answer.get("active") or {}
            check("active — этот прогон", active.get("runId"), str(run_id))
            check("в список законченных не попал",
                  [run["runId"] for run in answer["runs"]], [str(done_id)])
            check("в total не входит", answer["total"], 1)
            check("статус running", active.get("status"), "running")
            check("клипы — частичный список", [c["key"] for c in active.get("clips", [])],
                  ["a1", "a2"])
            check("длительность записи — из живого снимка", active.get("vodDurationSec"), 5400.0)
            live = active.get("live") or {}
            check("ход прогона", (live.get("stage"), live.get("percent"), live.get("cutting")),
                  ("cutting", 71, {"current": 3, "total": 5}))
            check("заказано клипов", live.get("expected"), 5)
            check("не очередь и не завис", (live.get("queued"), live.get("stale")), (False, False))
            check("/api/runs/active — то же",
                  (mine.get("/api/runs/active").json()["run"] or {}).get("runId"), str(run_id))
            check("/api/runs/active не перехвачен /runs/{id}",
                  mine.get("/api/runs/active").status_code, 200)

            print()
            print("действия с идущим прогоном")
            fav = f"/api/runs/{run_id}/clips/a1/favorite"
            check("звезда — можно сразу", mine.put(fav, json={"favorite": True}).json(),
                  {"favorite": True})
            check("звезда видна в карточке",
                  [c["favorite"] for c in mine.get("/api/runs/active").json()["run"]["clips"]],
                  [True, False])
            check("чужому — 404", theirs.put(fav, json={"favorite": True}).status_code, 404)
            check("закрепить — нельзя, 404",
                  mine.put(f"/api/runs/{run_id}/pin", json={"pinned": True}).status_code, 404)
            check("удалить нарезку — нельзя, 404",
                  mine.delete(f"/api/runs/{run_id}").status_code, 404)

            print()
            print("конец прогона")
            set_status(run_id, "done")
            check("active снова null", mine.get("/api/runs/active").json(), {"run": None})
            answer = mine.get("/api/runs").json()
            check("прогон встал в историю первым", [run["runId"] for run in answer["runs"]][0],
                  str(run_id))
            done_run = answer["runs"][0]
            check("звезда, поставленная во время нарезки, осталась",
                  [c["favorite"] for c in done_run["clips"]], [True, False])

            print()
            print("очередь")
            queued_id = make_job(owner_id, "queued", title="Ждёт")
            bus.read_progress = lambda job_id: None
            job = mine.get("/api/jobs/active").json()["job"]
            check("ждущий очереди — тоже активный", (job or {}).get("status"), "queued")
            check("старта ещё нет", job["started_at"], None)
            live = (mine.get("/api/runs/active").json()["run"] or {}).get("live") or {}
            check("карточка: в очереди", (live.get("stage"), live.get("queued")), ("queued", True))
            set_status(queued_id, "cancelled")

            print()
            print("зависший прогон")
            stale_id = make_job(owner_id, "running", title="Брошенный", heartbeat_age=10)
            check("воркер молчит 10 минут — не активный", mine.get("/api/jobs/active").json(),
                  {"job": None})
            with session_factory()() as db:
                swept = db.get(Job, stale_id)
                check("сборщик закрыл его ошибкой", (swept.status, swept.error_kind),
                      ("error", "WorkerLost"))
    finally:
        bus.read_progress = saved_read


if not skip_reason:
    try:
        run_service()
    finally:
        try:
            from db import engine
            engine().dispose()
        except Exception:  # noqa: BLE001
            pass
        with admin_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{temp_name}" WITH (FORCE)'))
else:
    print(f"\nсервис пропущен: {skip_reason}")

print()
if failures:
    print(f"FAIL: {len(failures)} — {', '.join(failures)}")
    sys.exit(1)
print("OK")
