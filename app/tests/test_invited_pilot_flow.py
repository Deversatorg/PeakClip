"""Приглашение → подтверждение → квота → очередь → изоляция → отмена.

Тест использует отдельную временную базу и подменяет только доставку письма и
GPU-очередь. Реальные Postgres/API/сессии/проверки владельца остаются на месте.
"""
import os
import subprocess
import sys
import uuid
from contextlib import ExitStack, redirect_stdout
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
    "PEAKCLIP_QUEUE_MAX_WAITING": "4",
})


def run():
    migrated = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert migrated.returncode == 0, migrated.stdout + migrated.stderr

    from fastapi.testclient import TestClient
    import app as webapp
    from api import footage_slots
    from api.routers import public
    from auth import mail
    from cli import invite_create
    from db import session_factory
    from jobs import queue
    from models import Job, Plan
    from auth.sessions import now
    from settings import settings

    sent = []
    mail._send_log = lambda to, subject, body: sent.append((to, body))
    enqueued = []
    queue.available = lambda: True
    queue.enqueue = lambda job_id: (enqueued.append(str(job_id)), True)[1]
    queue.stop = lambda _job_id: True
    # The queue is stubbed and no media is processed in this API scenario.
    # Keep it runnable on hosts without ffmpeg/ffprobe/yt-dlp as well as CI.
    public.missing_tools = lambda: []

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

    # The full suite shares Redis across test processes. Use a distinct client IP
    # for this scenario so earlier signup tests do not consume its 10/min limit.
    def pilot_client():
        return TestClient(webapp.app, client=("198.51.100.73", 50000))

    with pilot_client() as first, pilot_client() as second:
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
        settings.pilot_paused = True
        try:
            assert first.get("/api/health").json()["pilotPaused"] is True
            blocked = first.post("/api/jobs", json=payload)
            assert blocked.status_code == 503 and blocked.json()["detail"] == "pilot_paused"
            paused_posts = (
                ("/api/clips/rerender-title", {"clip_url": "clip.mp4", "new_title": "Pilot"}),
                ("/api/clips/rerender-title-batch", {"items": []}),
                ("/api/clips/restore-title", {"clip_url": "clip.mp4"}),
                ("/api/clips/rerender-framing", {"clip_url": "clip.mp4", "mode": "auto"}),
                ("/api/footage/link", {"url": "https://youtube.com/watch?v=123"}),
            )
            for path, body in paused_posts:
                refusal = first.post(path, json=body)
                assert refusal.status_code == 503, (path, refusal.text)
                assert refusal.json()["detail"] == "pilot_paused"
            prepare = first.post("/api/footage/p_sample/prepare")
            assert prepare.status_code == 503 and prepare.json()["detail"] == "pilot_paused"
            upload = first.post("/api/footage/upload", content=b"test")
            assert upload.status_code == 503 and upload.json()["detail"] == "pilot_paused"
            assert enqueued == [job_id]
            assert first.get(f"/api/jobs/{job_id}").status_code == 200
        finally:
            settings.pilot_paused = False
        footage_slots.KEY_PREFIX = f"test-invited-footage:{uuid.uuid4().hex}"
        with footage_slots.slot(), footage_slots.slot():
            saturated = first.post("/api/footage/upload", content=b"test")
            assert saturated.status_code == 503
            assert saturated.json()["detail"] == "footage_busy"
        active = first.get("/api/account/active-job")
        assert active.status_code == 200 and active.json()["job"]["jobId"] == job_id
        assert active.json()["job"]["status"] == "queued"

        second_token = invitation("second@example.com")
        second_verify = signup(second, "second@example.com", second_token)
        assert second.post("/api/auth/email/verify", json={"token": second_verify}).status_code == 204
        assert second.get(f"/api/jobs/{job_id}").status_code == 404
        assert second.get("/api/account/active-job").json() == {"job": None}
        assert second.post(f"/api/jobs/{job_id}/cancel").status_code == 404
        assert first.get(f"/api/jobs/{job_id}").status_code == 200
        assert first.post(f"/api/jobs/{job_id}/cancel").status_code == 200
        assert first.get("/api/account/active-job").json() == {"job": None}
        assert first.post("/api/auth/logout").status_code == 204
        assert first.get(f"/api/jobs/{job_id}").status_code == 401
        assert first.get("/api/account/active-job").status_code == 401

        # Пять приглашённых: один GPU-прогон уже идёт, четыре ждут. Следующее
        # приглашение может создать аккаунт, но не переполнить очередь.
        assert first.post("/api/auth/login", json={
            "email": "first@example.com", "password": "good pilot password",
        }).status_code == 200
        running = first.post("/api/jobs", json=payload)
        assert running.status_code == 202, running.text
        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(running.json()["job_id"]))
            row.status = "running"
            row.heartbeat_at = now()
            db.commit()
        active = first.get("/api/account/active-job").json()["job"]
        assert active["jobId"] == running.json()["job_id"] and active["status"] == "running"

        waiting = second.post("/api/jobs", json=payload)
        assert waiting.status_code == 202, waiting.text
        with ExitStack() as stack:
            for number in range(3, 7):
                client = stack.enter_context(pilot_client())
                email = f"pilot{number}@example.com"
                verify = signup(client, email, invitation(email))
                assert client.post("/api/auth/email/verify", json={
                    "token": verify,
                }).status_code == 204
                attempt = client.post("/api/jobs", json=payload)
                if number <= 5:
                    assert attempt.status_code == 202, attempt.text
                else:
                    assert attempt.status_code == 503, attempt.text
                    assert attempt.headers.get("Retry-After")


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
