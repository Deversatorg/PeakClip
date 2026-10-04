"""Finished runs without uploaded clips must not keep local output forever."""
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import timedelta

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not SOURCE_URL:
    raise SystemExit("PEAKCLIP_DATABASE_URL is required")

from sqlalchemy import create_engine, select, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

source = make_url(SOURCE_URL)
db_name = f"peakclip_cleanup_{uuid.uuid4().hex[:8]}"
db_url = source.set(database=db_name).render_as_string(hide_password=False)
admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{db_name}"'))

try:
    with tempfile.TemporaryDirectory(prefix="peakclip_cleanup_") as output_dir:
        os.environ.update({
            "PEAKCLIP_DATABASE_URL": db_url,
            "PEAKCLIP_OUTPUT_DIR": output_dir,
            "PEAKCLIP_STORAGE_BUCKET": "",
            "PEAKCLIP_LAB": "false",
        })
        sys.path[:0] = [APP, os.path.join(APP, "src")]
        migrated = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert migrated.returncode == 0, migrated.stdout + migrated.stderr

        from auth.sessions import now
        from db import session_factory
        from jobs.cleanup import cleanup_expired
        from models import Clip, Job, User

        with session_factory()() as db:
            owner = User(email="cleanup@example.com", password_hash="unused",
                         display_name="Cleanup", email_verified_at=now())
            long_owner = User(email="cleanup-long@example.com", password_hash="unused",
                              display_name="Long retention", email_verified_at=now(),
                              plan="pro")
            db.add_all((owner, long_owner))
            db.flush()
            owner_id = owner.id
            jobs = {}
            for name, user_id, status, days_old in (
                ("expired_error", owner_id, "error", 8),
                ("expired_cancelled", owner_id, "cancelled", 8),
                ("recent_error", owner_id, "error", 1),
                ("active", owner_id, "running", 8),
                ("has_clip", owner_id, "done", 8),
                ("pro_recent", long_owner.id, "error", 8),
                ("pro_expired", long_owner.id, "error", 31),
            ):
                job = Job(user_id=user_id, status=status, platform="twitch",
                          source_url="https://twitch.tv/videos/1", vod_id="1",
                          params={}, result={"clips": [], "plot_id": "stale"},
                          finished_at=now() - timedelta(days=days_old)
                          if status != "running" else None)
                db.add(job)
                db.flush()
                jobs[name] = job.id
                folder = os.path.join(output_dir, str(job.id))
                os.makedirs(folder)
                with open(os.path.join(folder, "artifact.txt"), "w", encoding="utf-8") as file:
                    file.write("left by pipeline")
            db.add(Clip(job_id=jobs["has_clip"], user_id=owner_id,
                        kind="horizontal", storage_key="test/keep", bytes=1,
                        expires_at=now() + timedelta(days=1)))
            db.commit()

        summary = cleanup_expired()
        assert summary["jobs"] == 3, summary
        for name in ("expired_error", "expired_cancelled", "pro_expired"):
            assert not os.path.exists(os.path.join(output_dir, str(jobs[name])))
        for name in ("recent_error", "active", "has_clip", "pro_recent"):
            assert os.path.isdir(os.path.join(output_dir, str(jobs[name])))
        with session_factory()() as db:
            for name in ("expired_error", "expired_cancelled", "pro_expired"):
                job = db.get(Job, jobs[name])
                assert job is not None and job.result["expired"] is True
                assert job.result["clips"] == [] and "plot_id" not in job.result
            assert db.execute(select(Clip).where(
                Clip.job_id == jobs["has_clip"])).scalar_one_or_none() is not None

        assert cleanup_expired()["jobs"] == 0
        print("cleanup without clips: expired terminal folders removed; others kept")
finally:
    admin.dispose()
    with admin.connect() as connection:
        connection.execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = :name AND pid <> pg_backend_pid()"), {"name": db_name})
        connection.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
