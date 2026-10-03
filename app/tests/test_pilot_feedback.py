"""Postgres-backed contract for private pilot feedback.

Uses a disposable database created from PEAKCLIP_DATABASE_URL. Run with
``py tests/test_pilot_feedback.py``. Skips when PostgreSQL is not configured.
"""
import os
import subprocess
import sys
import uuid
from datetime import timedelta

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]
import config  # noqa: F401,E402

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not SOURCE_URL:
    print("пропущен: не задан PEAKCLIP_DATABASE_URL")
    raise SystemExit(0)

from sqlalchemy import create_engine, select, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

source = make_url(SOURCE_URL)
db_name = f"peakclip_feedback_{uuid.uuid4().hex[:8]}"
db_url = source.set(database=db_name).render_as_string(hide_password=False)
admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
try:
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{db_name}"'))
except Exception as exc:
    raise RuntimeError(f"PostgreSQL cannot create disposable database: {exc}") from exc

os.environ.update({
    "PEAKCLIP_DATABASE_URL": db_url,
    "PEAKCLIP_LAB": "false",
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    "PEAKCLIP_STORAGE_BUCKET": "",
})


def run():
    migrated = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert migrated.returncode == 0, migrated.stdout + migrated.stderr

    from fastapi.testclient import TestClient
    import app as webapp
    from auth import passwords, sessions
    from db import session_factory
    from models import Job, PilotFeedback, User
    from jobs.cleanup import cleanup_expired

    def make_user(email):
        with session_factory()() as db:
            row = User(email=email, password_hash=passwords.hash_password("correct horse battery"),
                       display_name="Pilot", email_verified_at=sessions.now(),
                       accepted_terms_at=sessions.now())
            db.add(row)
            db.flush()
            token = sessions.create(db, row)
            db.commit()
            return row.id, token

    def make_job(user_id, status="done"):
        with session_factory()() as db:
            row = Job(user_id=user_id, status=status, platform="twitch",
                      source_url="https://twitch.tv/videos/1", vod_id="1",
                      params={}, finished_at=sessions.now())
            db.add(row)
            db.commit()
            return row.id

    owner_id, owner_token = make_user("pilot-owner@example.com")
    other_id, other_token = make_user("pilot-other@example.com")
    run_id = make_job(owner_id)
    active_id = make_job(owner_id, "running")

    with TestClient(webapp.app) as owner, TestClient(webapp.app) as other:
        owner.cookies.set(sessions.COOKIE_NAME, owner_token)
        other.cookies.set(sessions.COOKIE_NAME, other_token)

        assert owner.put(f"/api/runs/{run_id}/pilot-feedback", json={}).status_code == 422
        for invalid in ({"rating": 0}, {"rating": 6}, {"rating": 2.5},
                        {"note": " "}, {"note": "x" * 2001}):
            assert owner.put(f"/api/runs/{run_id}/pilot-feedback", json=invalid).status_code == 422
        assert owner.put(f"/api/runs/{active_id}/pilot-feedback",
                         json={"rating": 4}).status_code == 404
        assert other.put(f"/api/runs/{run_id}/pilot-feedback",
                         json={"rating": 4}).status_code == 404

        created = owner.put(f"/api/runs/{run_id}/pilot-feedback",
                            json={"rating": 4, "note": "  Helpful  "})
        assert created.status_code == 200, created.text
        assert created.json()["feedback"]["note"] == "Helpful"
        updated = owner.put(f"/api/runs/{run_id}/pilot-feedback",
                            json={"rating": 5, "note": "Revised"})
        assert updated.status_code == 200 and updated.json()["feedback"]["rating"] == 5
        listed = owner.get("/api/runs").json()["runs"]
        item = next(run for run in listed if run["runId"] == str(run_id))
        assert item["feedback"]["note"] == "Revised"
        assert other.get("/api/runs").json()["runs"] == []
        exported = owner.get("/api/account/export").json()
        exported_run = next(run for run in exported["runs"] if run["id"] == str(run_id))
        assert exported_run["feedback"] == {
            "rating": 5, "note": "Revised",
            "updated_at": updated.json()["feedback"]["updatedAt"],
        }

    # Editing refreshes the 90-day window; stale feedback is pruned by cleanup.
    with session_factory()() as db:
        row = db.execute(select(PilotFeedback).where(
            PilotFeedback.job_id == run_id)).scalar_one()
        row.updated_at = sessions.now() - timedelta(days=91)
        db.commit()
    cleanup_expired()
    with session_factory()() as db:
        assert db.execute(select(PilotFeedback).where(
            PilotFeedback.job_id == run_id)).scalar_one_or_none() is None

    # Idempotent writes are accepted repeatedly until the per-account limit.
    rate_user_id, rate_token = make_user("pilot-rate@example.com")
    rate_run = make_job(rate_user_id)
    with TestClient(webapp.app) as rate_client:
        rate_client.cookies.set(sessions.COOKIE_NAME, rate_token)
        for score in range(20):
            result = rate_client.put(f"/api/runs/{rate_run}/pilot-feedback",
                                     json={"rating": score % 5 + 1})
            assert result.status_code == 200, result.text
        limited = rate_client.put(f"/api/runs/{rate_run}/pilot-feedback",
                                  json={"rating": 5})
        assert limited.status_code == 429

    # The account deletion path clears feedback immediately while preserving
    # the existing scrubbed-run deletion lifecycle.
    doomed_id, doomed_token = make_user("pilot-delete@example.com")
    doomed_run = make_job(doomed_id)
    with session_factory()() as db:
        db.add(PilotFeedback(job_id=doomed_run, user_id=doomed_id,
                             rating=3, note="erase me"))
        db.commit()
    with TestClient(webapp.app) as doomed:
        doomed.cookies.set(sessions.COOKIE_NAME, doomed_token)
        response = doomed.post("/api/auth/account/delete",
                               json={"password": "correct horse battery"})
        assert response.status_code == 204, response.text
    with session_factory()() as db:
        assert db.execute(select(PilotFeedback).where(
            PilotFeedback.job_id == doomed_run)).scalar_one_or_none() is None


try:
    run()
    print("pilot feedback: owner isolation, validation, edits, export, retention, deletion OK")
finally:
    admin.dispose()
    with admin.connect() as connection:
        connection.execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = :name AND pid <> pg_backend_pid()"), {"name": db_name})
        connection.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
