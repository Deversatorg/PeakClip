"""Лабораторные версии клипа в режиме сервиса: только администратор (2026-10-18).

Маршруты /api/runs/{run}/candidates/{cand}/versions[/{version}/ratings] читают
и пишут лабораторную SQLite: рецепты версий и оценки 0–3 под общим
reviewer_id="local-user". В режиме сервиса им хватало входа: любой вошедший,
зная run_id чужого прогона, читал рецепты его версий и дописывал оценки. Теперь
туда пускают только администратора — почему не владельца, сказано в
public._check_version_access. Локальный режим (без базы) проверяет
test_clip_store.py.

Без базы — что каждый маршрут версий стоит под require_admin. Со своей базой
Postgres, как test_clip_feedback.py, — запросы трёх человек: владельца прогона,
постороннего и администратора. Хранилище не нужно: маршруты его не трогают.
Часть с базой пропускается без PEAKCLIP_DATABASE_URL.

    py tests/test_clip_version_access.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()

# Настройки читаются при импорте модулей приложения, поэтому окружение
# временной базы ставится ДО них.
admin_engine = temp_name = None
if SOURCE_URL:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    source = make_url(SOURCE_URL)
    temp_name = f"peakclip_versiontest_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
    os.environ.update({
        "PEAKCLIP_DATABASE_URL": source.set(database=temp_name).render_as_string(hide_password=False),
        "PEAKCLIP_LAB": "false",
        "PEAKCLIP_MAIL_BACKEND": "log",
        "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    })

from fastapi.routing import APIRoute  # noqa: E402

from api.deps import require_admin  # noqa: E402
from api.routers import public  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


# --- без базы ----------------------------------------------------------------
print("маршруты версий под require_admin")
# Новый маршрут версий с одним current_user вернул бы дыру — поэтому проверяются
# все маршруты с /versions в пути, а не три известных по имени.
guards = {f"{','.join(sorted(route.methods))} {route.path}":
          any(dep.call is require_admin for dep in route.dependant.dependencies)
          for route in public.router.routes
          if isinstance(route, APIRoute) and "/versions" in route.path}
check("маршрутов версий три", len(guards), 3)
check("у каждого — require_admin", guards, dict.fromkeys(guards, True))


# --- с базой -----------------------------------------------------------------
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
    from clip_contract import clip_version, window, with_final_window
    from db import session_factory
    from models import Job, User
    from storage import PeakclipStore

    def make_user(email, role="user"):
        with session_factory()() as db:
            user = User(email=email, password_hash=passwords.hash_password("dlinnyiparol"),
                        display_name=email.split("@")[0], email_verified_at=now(),
                        accepted_terms_at=now(), role=role)
            db.add(user)
            db.commit()
            return user.id

    owner_id = make_user("owner@example.com")
    make_user("other@example.com")
    make_user("admin@example.com", role="admin")

    # Прогон владельца — как его оставляет воркер: строка задачи в Postgres
    # с лабораторным run_id в итоге, а в SQLite — прогон с job_id этой задачи
    # (pipeline.start_run), кандидат и одна версия клипа.
    run_id = f"123-{uuid.uuid4().hex[:12]}"
    with session_factory()() as db:
        job = Job(user_id=owner_id, status="done", platform="twitch",
                  source_url="https://twitch.tv/videos/123", vod_id="123", title="Мой",
                  params={"reranker": "off"}, started_at=now(), finished_at=now(),
                  result={"clips": [], "status": "ok", "run_id": run_id})
        db.add(job)
        db.commit()
        job_id = str(job.id)

    tmp = tempfile.mkdtemp(prefix="peakclip-versions-")
    try:
        lab = PeakclipStore(os.path.join(tmp, "lab.sqlite3"))
        candidate = {"candidate_id": "c1", "event_seconds": 60, "time": "0:01:00"}
        lab.start_run(run_id, job_id, "123", {}, "test")
        lab.save_candidates(run_id, [candidate], ["c1"], [])
        version = clip_version(with_final_window(candidate, 45, 80), "https://twitch.tv/videos/123",
                               window(45, 80), window(45, 80), boundary_source="manual",
                               settings={})
        lab.save_clip_version(run_id, {"candidate_id": "c1", "clip_version": version})
        version_id = version["version_id"]

        versions = f"/api/runs/{run_id}/candidates/c1/versions"
        ratings = f"{versions}/{version_id}/ratings"
        ghost = f"/api/runs/123-{'0' * 12}/candidates/c1/versions"

        def answer(response):
            return response.status_code, response.json()

        with patch("api.state._store", lab), TestClient(webapp.app) as owner, \
                TestClient(webapp.app) as other, TestClient(webapp.app) as admin, \
                TestClient(webapp.app) as guest:
            print()
            print("вход")
            for client, email in ((owner, "owner@example.com"), (other, "other@example.com"),
                                  (admin, "admin@example.com")):
                check(email, client.post("/api/auth/login", json={
                    "email": email, "password": "dlinnyiparol"}).status_code, 200)

            print()
            print("без входа")
            check("рецепты версий — 401", guest.get(versions).status_code, 401)
            check("оценка — 401", guest.post(ratings, json={"relevance": 1}).status_code, 401)

            print()
            print("посторонний на чужом прогоне")
            refusal = answer(other.get(versions))
            check("рецепты версий — 403", refusal[0], 403)
            check("оценка — тот же отказ",
                  answer(other.post(ratings, json={"relevance": 0})), refusal)
            check("история оценок — тот же отказ", answer(other.get(ratings)), refusal)

            print()
            print("свой, чужой и несуществующий неразличимы")
            check("несуществующий прогон — тот же отказ", answer(other.get(ghost)), refusal)
            check("владельцу — тот же отказ: у сервиса это лаборатория",
                  answer(owner.get(versions)), refusal)
            check("и оценка владельца — тоже",
                  answer(owner.post(ratings, json={"relevance": 3})), refusal)
            check("отказы ничего не записали", lab.clip_rating_history(run_id, "c1", version_id), [])

            print()
            print("администратор — лаборатория как была")
            got = admin.get(versions)
            check("рецепты версий",
                  (got.status_code, [item["version_id"] for item in got.json().get("versions", [])]),
                  (200, [version_id]))
            check("оценка — 200", admin.post(ratings, json={"relevance": 2}).status_code, 200)
            check("в истории она одна, под лабораторным local-user",
                  [(row["reviewer_id"], row["relevance"])
                   for row in admin.get(ratings).json()["ratings"]], [("local-user", 2)])
            check("несуществующий прогон — 404", admin.get(ghost).status_code, 404)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if not SOURCE_URL:
    print()
    print("с базой: пропущено — не задан PEAKCLIP_DATABASE_URL")
else:
    try:
        run_service()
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
