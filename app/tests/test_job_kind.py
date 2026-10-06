"""Вид задачи и родитель: дорезка клипов рядом с прогоном (план управления
клипами, этап 3).

Дорезка — отдельная строка jobs (kind='extend', parent_id = прогон). Для
человека её нет: в истории, в списке последних прогонов — только прогоны.
Странице прогона она видна полем `extension`. Удаление прогона уносит его
дорезки. Уникальный индекс «один активный на человека» покрывает и её:
дорезка не наложится на новый прогон.

Своя база Postgres, как в test_storage.py; пропускается без PEAKCLIP_DATABASE_URL.

    py tests/test_job_kind.py
"""
import os
import subprocess
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not SOURCE_URL:
    print("пропущен: не задан PEAKCLIP_DATABASE_URL")
    sys.exit(0)

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

source = make_url(SOURCE_URL)
temp_name = f"peakclip_kindtest_{uuid.uuid4().hex[:8]}"
admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin_engine.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
os.environ.update({
    "PEAKCLIP_DATABASE_URL": source.set(database=temp_name).render_as_string(hide_password=False),
    "PEAKCLIP_LAB": "false",
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    "PEAKCLIP_STORAGE_BUCKET": "",
})

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def run():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if migrate.returncode != 0:
        check("схема накатилась", migrate.stderr[-500:], "")
        return

    from fastapi.testclient import TestClient
    from sqlalchemy.exc import IntegrityError

    import app as webapp
    from auth import passwords
    from auth.sessions import now
    from db import session_factory
    from models import Job, User

    with session_factory()() as db:
        user = User(email="owner@example.com", password_hash=passwords.hash_password("dlinnyiparol"),
                    display_name="owner", email_verified_at=now(), accepted_terms_at=now())
        db.add(user)
        db.commit()
        user_id = user.id

    def job(**fields):
        with session_factory()() as db:
            fields.setdefault("params", {})
            row = Job(user_id=user_id, platform="twitch", source_url="https://twitch.tv/videos/1",
                      vod_id="1", title="Стрим", **fields)
            db.add(row)
            db.commit()
            return row.id

    print("умолчание: строка без вида — прогон")
    run_id = job(status="done", result={"clips": [], "status": "ok"},
                 started_at=now(), finished_at=now())
    with session_factory()() as db:
        check("kind по умолчанию", db.get(Job, run_id).kind, "run")
        db.execute(text("INSERT INTO jobs (id, user_id, status, platform, source_url, vod_id, title, "
                        "params, error, feedback_submitted, worker) VALUES "
                        "(:id, :user, 'done', 'twitch', 'u', '1', 't', '{}', '', false, '')"),
                   {"id": uuid.uuid4(), "user": user_id})
        db.commit()
        kinds = {row[0] for row in db.execute(text("SELECT kind FROM jobs"))}
        check("строка, вставленная старым кодом без kind, — прогон (умолчание базы)", kinds, {"run"})
        db.execute(text("DELETE FROM jobs WHERE id <> :id"), {"id": run_id})
        db.commit()

    ops = [{"id": "op1", "op": "add", "target": None, "candidate_id": None, "state": "pending"}]
    extend_id = job(status="done", kind="extend", parent_id=run_id, params={"ops": ops},
                    started_at=now(), finished_at=now())

    with TestClient(webapp.app) as client:
        client.post("/api/auth/login", json={"email": "owner@example.com", "password": "dlinnyiparol"})

        print()
        print("для человека дорезки нет")
        runs = client.get("/api/runs").json()["runs"]
        check("история — только прогон", [item["runId"] for item in runs], [str(run_id)])
        from jobs import service
        recent = service.recent(type("U", (), {"id": user_id})())
        check("последние прогоны — только прогон", [item["runId"] for item in recent], [str(run_id)])

        print()
        print("страница прогона видит дорезку")
        state = client.get(f"/api/jobs/{run_id}").json()
        check("extension — последняя дорезка с её операциями",
              (state["extension"] or {}).get("id"), str(extend_id))
        check("операции дорезки", (state["extension"] or {}).get("ops"), ops)
        check("у самой дорезки поля extension нет",
              client.get(f"/api/jobs/{extend_id}").json()["extension"], None)
        check("обычный прогон — не «подряд»", state["sequential"], False)
        seq_id = job(status="done", params={"mode": "sequential"},
                     result={"clips": [], "status": "ok"}, started_at=now(), finished_at=now())
        check("«подряд» — по параметрам прогона (страница прячет «Заменить»)",
              client.get(f"/api/jobs/{seq_id}").json()["sequential"], True)
        with session_factory()() as db:
            db.delete(db.get(Job, seq_id))
            db.commit()

        newer = job(status="queued", kind="extend", parent_id=run_id, params={"ops": []})
        check("активная дорезка новее законченной — в ответе она",
              client.get(f"/api/jobs/{run_id}").json()["extension"]["id"], str(newer))

        print()
        print("один активный на человека — и дорезка тоже")
        try:
            job(status="running")
            check("второй активный не вставился", "вставился", "IntegrityError")
        except IntegrityError:
            check("новый прогон при активной дорезке упирается в индекс", True, True)

        print()
        print("свободные моменты прогона (этап 4)")
        pool = [{"candidate_id": cid, "clip_start": start, "clip_end": start + 30,
                 "event_seconds": start + 10, "rank_score": rank, "time": "0:00:00",
                 "chat_messages": [{"text": "ахаха"}]}
                for cid, start, rank in (("a", 100, 50), ("b", 400, 40), ("c", 800, 30),
                                         ("d", 1200, 20))]
        with session_factory()() as db:
            row = db.get(Job, run_id)
            row.result = {"clips": [{"candidate_id": "a"}], "rejected": ["b"], "candidates": pool,
                          "status": "ok"}
            db.get(Job, newer).params = {"ops": [{"id": "o", "op": "add", "candidate_id": "c",
                                                  "state": "working"}]}
            db.commit()
        answer = client.get(f"/api/jobs/{run_id}/moments")
        check("ответ 200", answer.status_code, 200)
        check("без клипа набора, отвергнутого и режущегося сейчас",
              [m["candidate_id"] for m in answer.json()["moments"]], ["d"])
        check("у момента — сообщения чата", answer.json()["moments"][0]["chat"], ["ахаха"])
        check("у дорезки своих моментов нет — 404",
              client.get(f"/api/jobs/{extend_id}/moments").status_code, 404)
        with session_factory()() as db:
            row = db.get(Job, run_id)
            row.result = {**row.result, "comparison": {"comparison_id": "x"}}
            db.commit()
        answer = client.get(f"/api/jobs/{run_id}/moments")
        check("слепое сравнение — 409", (answer.status_code, answer.json()["detail"]["code"]),
              (409, "comparison"))

        print()
        print("выгрузка данных — все задачи, с видом")
        export = client.get("/api/account/export").json()["runs"]
        check("в выгрузке и прогон, и дорезки",
              sorted((item["kind"], item["parent_id"]) for item in export),
              sorted([("run", None), ("extend", str(run_id)), ("extend", str(run_id))]))

    print()
    print("удаление прогона уносит его дорезки")
    with session_factory()() as db:
        db.delete(db.get(Job, run_id))
        db.commit()
        left = db.execute(text("SELECT count(*) FROM jobs")).scalar_one()
    check("задач не осталось", left, 0)


try:
    run()
finally:
    try:
        import db as db_module
        db_module.reset()
    except Exception:  # noqa: BLE001
        pass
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
