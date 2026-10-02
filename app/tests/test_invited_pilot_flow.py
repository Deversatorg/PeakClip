"""Приглашение → подтверждение → квота → очередь → изоляция → отмена.

Тест использует отдельную временную базу и подменяет только доставку письма и
GPU-очередь. Реальные Postgres/API/сессии/проверки владельца остаются на месте.
"""
import os
import subprocess
import sys
import uuid
from contextlib import redirect_stdout
from io import StringIO
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

source_url = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not source_url:
    print("пропущен: нужен PEAKCLIP_DATABASE_URL")
    sys.exit(0)

source = make_url(source_url)
name = f"peakclip_pilotflow_{uuid.uuid4().hex[:8]}"
admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{name}"'))

os.environ.update({
    "PEAKCLIP_DATABASE_URL": source.set(database=name).render_as_string(hide_password=False),
    "PEAKCLIP_BASE_URL": "http://localhost:8420",
    "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_INVITES_REQUIRED": "true",
    "PEAKCLIP_LAB": "false",
    "PEAKCLIP_STORAGE_BUCKET": "",
    "PEAKCLIP_JOB_STARTS_PER_MINUTE": "20",
})


def run():
    migrated = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert migrated.returncode == 0, migrated.stdout + migrated.stderr

    from fastapi.testclient import TestClient
    import app as webapp
    from auth import mail
    from cli import invite_create
    from db import session_factory
    from jobs import queue
    from models import Plan

    sent = []
    mail._send_log = lambda to, subject, body: sent.append((to, body))
    enqueued = []
    queue.available = lambda: True
    queue.enqueue = lambda job_id: (enqueued.append(str(job_id)), True)[1]
    queue.stop = lambda _job_id: True

    with session_factory()() as db:
        free = db.get(Plan, "free")
        free.monthly_minutes = 120
        free.max_vod_minutes = 60
        free.max_clips = 3
        free.max_height = 720
        db.commit()

    def invitation(email):
        output = StringIO()
        with redirect_stdout(output):
            invite_create(email, hours=24)
        link = urlsplit(output.getvalue().split("Ссылка: ", 1)[1].strip())
        assert link.path == "/signup" and not link.query
        return parse_qs(link.fragment)["invite"][0]

    def signup(client, email, token):
        result = client.post("/api/auth/signup", json={
            "name": "Pilot", "email": email, "password": "good pilot password",
            "terms": True, "invite_token": token,
        })
        assert result.status_code == 201, result.text
        assert result.json()["emailVerified"] is False
        assert sent[-1][0] == email
        verify = sent[-1][1].split(mail.VERIFY_PATH, 1)[1].split()[0]
        return verify

    with TestClient(webapp.app) as first, TestClient(webapp.app) as second:
        missing = first.post("/api/auth/signup", json={
            "email": "first@example.com", "password": "good pilot password",
            "terms": True,
        })
        assert missing.status_code == 400 and missing.json()["detail"] == "invite_required"

        first_token = invitation("first@example.com")
        verify = signup(first, "first@example.com", first_token)
        reused = second.post("/api/auth/signup", json={
            "email": "first@example.com", "password": "good pilot password",
            "terms": True, "invite_token": first_token,
        })
        assert reused.status_code == 400 and reused.json()["detail"] == "invite_used"

        payload = {"url": "https://twitch.tv/videos/123", "platform": "twitch",
                   "resolution": "720p", "candidate_count": 15, "top": 3}
        before = first.post("/api/jobs", json=payload)
        assert before.status_code == 403 and before.json()["detail"] == "email_not_verified"
        assert first.post("/api/auth/email/verify", json={"token": verify}).status_code == 204

        quota = first.get("/api/account/quota")
        assert quota.status_code == 200
        assert quota.json()["plan"]["monthlyMinutes"] == 120
        assert quota.json()["plan"]["maxVodMinutes"] == 60
        assert quota.json()["plan"]["maxClips"] == 3

        over = first.post("/api/jobs", json={**payload, "top": 4})
        assert over.status_code == 402 and over.json()["detail"]["code"] == "plan_clips"
        created = first.post("/api/jobs", json=payload)
        assert created.status_code == 202, created.text
        job_id = created.json()["job_id"]
        assert job_id in enqueued

        second_token = invitation("second@example.com")
        second_verify = signup(second, "second@example.com", second_token)
        assert second.post("/api/auth/email/verify", json={"token": second_verify}).status_code == 204
        assert second.get(f"/api/jobs/{job_id}").status_code == 404
        assert second.post(f"/api/jobs/{job_id}/cancel").status_code == 404
        assert first.get(f"/api/jobs/{job_id}").status_code == 200
        assert first.post(f"/api/jobs/{job_id}/cancel").status_code == 200
        assert first.post("/api/auth/logout").status_code == 204
        assert first.get(f"/api/jobs/{job_id}").status_code == 401


try:
    run()
finally:
    try:
        import db
        db.reset()
    except ImportError:
        pass
    with admin.connect() as connection:
        connection.execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE datname = '{name}'"))
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
    admin.dispose()

print("путь приглашённого пользователя: ok")
