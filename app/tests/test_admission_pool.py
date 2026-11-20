"""Small PostgreSQL pool: parallel starts and keyed renders stay retryable.

Runs against an isolated temporary database and Redis DB 15. No worker runs.
"""
import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path[:0] = [APP, os.path.join(APP, "src")]

import config  # noqa: F401,E402

URL = os.environ.get("PEAKCLIP_DATABASE_URL", "")
if not URL:
    print("пропущен: не задан PEAKCLIP_DATABASE_URL")
    raise SystemExit(0)

from sqlalchemy import create_engine, select, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

source = make_url(URL)
name = f"peakclip_admission_{uuid.uuid4().hex[:8]}"
test_url = source.set(database=name).render_as_string(hide_password=False)
admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{name}"'))

os.environ.update({
    "PEAKCLIP_DATABASE_URL": test_url,
    "PEAKCLIP_REDIS_URL": os.environ.get("PEAKCLIP_REDIS_URL", "redis://redis:6379/15"),
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    "PEAKCLIP_JOB_STARTS_PER_MINUTE": "4",
    "PEAKCLIP_JOB_STARTS_PER_HOUR": "100",
    "PEAKCLIP_STORAGE_BUCKET": "",
})


def run():
    migrated = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                              cwd=APP, capture_output=True, text=True)
    assert migrated.returncode == 0, migrated.stderr

    from fastapi.testclient import TestClient
    from auth import passwords, ratelimit
    from auth.sessions import now
    from api.routers import public
    import app as webapp
    import db
    from jobs import queue
    from models import User
    from settings import settings

    public.missing_tools = lambda: []
    # The normal highlights request skips the first 30 seconds, so the
    # combined admission path checks real source duration before Postgres.
    import utils
    utils.get_vod_info = lambda _url: ("test VOD", 7200)
    queue.available = lambda: True
    queue.enqueue = lambda _job_id: True
    settings.output_max_gib = 1
    settings.queue_max_waiting = 100

    with db.session_factory()() as session:
        user = User(email="pool@example.com", password_hash=passwords.hash_password("dlinnyiparol"),
                    display_name="pool", email_verified_at=now(), accepted_terms_at=now())
        session.add(user)
        session.commit()
        user_id = str(user.id)

    with TestClient(webapp.app, raise_server_exceptions=False) as client:
        login = client.post("/api/auth/login", json={"email": "pool@example.com",
                                                     "password": "dlinnyiparol"})
        assert login.status_code == 200, login.text

        def single_connection_pool(timeout):
            db.reset()
            db._engine = create_engine(test_url, pool_size=1, max_overflow=0,
                                       pool_timeout=timeout,
                                       connect_args={"prepare_threshold": None})
            db._session_factory = None

        # One connection is enough for admission. The old callback opened a
        # second session under the advisory lock and timed out here.
        single_connection_pool(0.25)
        request = {"url": "https://twitch.tv/videos/123", "top": 1,
                   "candidate_count": 5, "resolution": "720p"}
        first = client.post("/api/jobs", json=request)
        assert first.status_code == 202, f"single start: {first.status_code} {first.text}"

        # Every admitted HTTP attempt consumes the minute counter, including
        # a failed/duplicate launch. No pool exhaustion may surface as 500.
        # Ten requests queue for one connection here. With a 0.25 s wait a
        # slow machine (full suite, other containers) hit the pool timeout:
        # 503 database_busy refunds its tokens by design, so the counter fell
        # short of 11 and the 429s could vanish. A generous wait only
        # serialises them; a request that needs a second connection still
        # never gets one and fails the strict counter below.
        single_connection_pool(10)
        with ThreadPoolExecutor(max_workers=10) as pool:
            replies = list(pool.map(lambda _: client.post("/api/jobs", json=request), range(10)))
        statuses = [reply.status_code for reply in replies]
        assert 500 not in statuses, statuses
        assert 503 not in statuses, statuses
        assert any(status == 429 for status in statuses), statuses
        assert int(ratelimit._client().get(f"jobs:minute:{user_id}") or 0) == 11, statuses

        single_connection_pool(0.25)
        with db.engine().connect() as held:
            held.execute(select(User.id).limit(1))
            busy = client.post("/api/jobs", json=request)
        assert busy.status_code == 503 and busy.headers.get("Retry-After") == "2", (
            busy.status_code, busy.text)

        # Render queue capacity is checked inside its owner transaction.
        # It must use that session rather than borrowing a second connection.
        class Target:
            job_ids = []
            connection = ratelimit._client()

        with db.session_factory()() as session:
            session.execute(select(User.id).limit(1))
            queue._render_capacity(Target(), user_id, db=session)

        # A keyed title/framing request used to hold a DB connection for the
        # whole handler, then open two more before enqueueing.
        public.rerender.locate = lambda _item, _user: "test.mp4"
        from jobs import rerender_framing
        rerender_framing.locate_and_validate = lambda _item, _user: "test.mp4"
        public._render_in_queue = lambda _token: True
        public._submit_render = lambda *_args, **_kwargs: {"render_id": "test-render"}
        for path, body in (
            ("/api/clips/rerender-title", {"clip_url": "/files/test.mp4", "new_title": "Title"}),
            ("/api/clips/rerender-framing", {"clip_url": "/files/test.mp4", "mode": "manual"}),
        ):
            reply = client.post(path, json=body,
                                headers={"Idempotency-Key": uuid.uuid4().hex})
            assert reply.status_code == 202, f"{path}: {reply.status_code} {reply.text}"

    db.reset()


try:
    run()
finally:
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()

print("admission pool: parallel starts and keyed renders passed")
