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
            "PEAKCLIP_HISTORY_RETENTION_DAYS": "90",
        })
        sys.path[:0] = [APP, os.path.join(APP, "src")]
        migrated = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert migrated.returncode == 0, migrated.stdout + migrated.stderr

        from auth.sessions import now
        from db import session_factory
        from jobs import quota, runner, sweeper
        from jobs.cleanup import cleanup_expired
        from models import Clip, Job, PilotFeedback, UsageEvent, User

        with session_factory()() as db:
            owner = User(email="cleanup@example.com", password_hash="unused",
                         display_name="Cleanup", email_verified_at=now())
            long_owner = User(email="cleanup-long@example.com", password_hash="unused",
                              display_name="Long retention", email_verified_at=now(),
                              plan="pro")
            ghost_owner = User(email="cleanup-ghost@example.com", password_hash="unused",
                               display_name="Ghost", email_verified_at=now())
            db.add_all((owner, long_owner, ghost_owner))
            db.flush()
            owner_id = owner.id
            jobs = {}
            for name, user_id, status, days_old in (
                ("expired_error", owner_id, "error", 8),
                ("expired_cancelled", owner_id, "cancelled", 8),
                ("recent_error", owner_id, "error", 1),
                ("active", owner_id, "running", 8),
                ("has_clip", owner_id, "done", 91),
                ("pro_recent", long_owner.id, "error", 8),
                ("pro_expired", long_owner.id, "error", 31),
                ("history_old", owner_id, "done", 91),
            ):
                job = Job(user_id=user_id, status=status, platform="twitch",
                          source_url="https://twitch.tv/videos/1", vod_id="1",
                          params={}, result={"clips": [], "plot_id": "stale"},
                          heartbeat_at=now() if status == "running" else None,
                          finished_at=now() - timedelta(days=days_old)
                          if status != "running" else None)
                if name in ("recent_error", "active"):
                    job.idempotency_key_hash = ("a" if name == "recent_error" else "b") * 64
                    job.idempotency_request_hash = "c" * 64
                    job.idempotency_expires_at = now() + timedelta(hours=-1 if name == "recent_error" else 1)
                db.add(job)
                db.flush()
                jobs[name] = job.id
                folder = os.path.join(output_dir, str(job.id))
                os.makedirs(folder)
                with open(os.path.join(folder, "artifact.txt"), "w", encoding="utf-8") as file:
                    file.write("left by pipeline")
            db.add(PilotFeedback(job_id=jobs["history_old"], user_id=owner_id,
                                 rating=5, note="late pilot feedback"))
            usage_row = UsageEvent(user_id=owner_id, job_id=jobs["history_old"],
                                   source_minutes=1, period=now().strftime("%Y-%m"),
                                   kind="final")
            db.add(usage_row)
            db.flush()
            usage_id = usage_row.id
            db.add(Clip(job_id=jobs["has_clip"], user_id=owner_id,
                        kind="horizontal", storage_key="test/keep", bytes=1,
                        expires_at=now() + timedelta(days=1)))
            # A clip published during a long run can reach its retention date
            # before that run finishes. Cleanup must leave its working set.
            db.add(Clip(job_id=jobs["active"], user_id=owner_id,
                        kind="horizontal", storage_key="test/active", bytes=1,
                        expires_at=now() - timedelta(days=1)))
            ghost = Job(user_id=ghost_owner.id, status="running", platform="twitch",
                        source_url="https://twitch.tv/videos/2", vod_id="2", params={},
                        started_at=now() - timedelta(hours=1),
                        heartbeat_at=now() - timedelta(hours=1))
            db.add(ghost)
            db.commit()
            ghost_id = ghost.id
            ghost_owner_id = ghost_owner.id
        assert quota.reserve(ghost_id, ghost_owner_id, 3600, {}) is None

        summary = cleanup_expired()
        assert summary["jobs"] == 4 and summary["stale_jobs"] == 1, summary
        assert summary["history_pruned"] == 1, summary
        assert summary["idempotency_keys"] == 1, summary
        for name in ("expired_error", "expired_cancelled", "pro_expired"):
            assert not os.path.exists(os.path.join(output_dir, str(jobs[name])))
        for name in ("recent_error", "active", "has_clip", "pro_recent"):
            assert os.path.isdir(os.path.join(output_dir, str(jobs[name])))
        assert not os.path.exists(os.path.join(output_dir, str(jobs["history_old"])))
        with session_factory()() as db:
            for name in ("expired_error", "expired_cancelled", "pro_expired"):
                job = db.get(Job, jobs[name])
                assert job is not None and job.result["expired"] is True
                assert job.result["clips"] == [] and "plot_id" not in job.result
            assert db.execute(select(Clip).where(
                Clip.job_id == jobs["has_clip"])).scalar_one_or_none() is not None
            assert db.get(Job, jobs["has_clip"]) is not None
            assert db.get(Job, jobs["active"]).status == "running"
            assert db.execute(select(Clip).where(
                Clip.job_id == jobs["active"])).scalar_one_or_none() is not None
            assert not (db.get(Job, jobs["active"]).result or {}).get("expired")
            assert db.get(Job, jobs["recent_error"]).idempotency_key_hash is None
            assert db.get(Job, jobs["active"]).idempotency_key_hash == "b" * 64
            assert db.get(Job, jobs["history_old"]) is None
            assert db.execute(select(PilotFeedback).where(
                PilotFeedback.job_id == jobs["history_old"])).scalar_one_or_none() is None
            assert db.get(UsageEvent, usage_id).job_id is None
            ghost = db.get(Job, ghost_id)
            usage = db.execute(select(UsageEvent).where(
                UsageEvent.job_id == ghost_id)).scalar_one()
            assert ghost.status == "error" and ghost.error_kind == "WorkerLost"
            assert ghost.finished_at is not None and usage.kind == "released"

        # A worker may resume after its lease and heartbeat expired. Its
        # supervisor must stop the pipeline, and its quota gate must reject
        # the run even if the old reservation has already been released.
        import progress
        from unittest.mock import patch

        class OneTick:
            def __init__(self):
                self.calls = 0

            def wait(self, _seconds):
                self.calls += 1
                return self.calls > 1

        progress.reset()
        with patch.object(runner, "STATUS_POLL_INTERVAL", 1):
            runner._supervisor(ghost_id, OneTick())
        assert progress.is_cancelled(), "resumed lost worker was not stopped"
        progress.reset()
        gate = runner._QuotaGate(str(ghost_id), ghost_owner_id, {})
        progress.bind(vod_gate=gate)
        try:
            progress.set_vod("late worker", 3600)
            assert gate.refused and progress.is_cancelled(), (
                "resumed lost worker passed the quota gate")
        finally:
            progress.bind(None, None)
            progress.reset()

        # A delayed worker can still return after the sweeper claimed its job.
        # Its late result must not turn the released run into a free success.
        runner._finish(ghost_id, "done", {"kind": "", "human": "", "detail": ""},
                       {"clips": [{"clip": "late.mp4"}], "status": "ok"})
        with session_factory()() as db:
            ghost = db.get(Job, ghost_id)
            assert ghost.status == "error" and ghost.error_kind == "WorkerLost"
            assert not (ghost.result or {}).get("clips")
        runner._save_partial(ghost_id, [{"clip": "late-partial.mp4"}])
        with session_factory()() as db:
            assert not (db.get(Job, ghost_id).result or {}).get("clips"), (
                "lost worker republished a partial clip")

        late_unreserved = Job(user_id=ghost_owner_id, status="error",
                              platform="twitch", source_url="https://twitch.tv/videos/4",
                              vod_id="4", params={})
        with session_factory()() as db:
            db.add(late_unreserved)
            db.commit()
            late_id = late_unreserved.id
        assert quota.reserve(late_id, ghost_owner_id, 3600, {},
                             require_running=True)
        with session_factory()() as db:
            assert db.execute(select(UsageEvent).where(
                UsageEvent.job_id == late_id)).scalar_one_or_none() is None

        again = cleanup_expired()
        assert again["jobs"] == 0 and again["stale_jobs"] == 0
        assert again["history_pruned"] == 0
        from cli import main as cli_main
        assert cli_main(["sweep-stale"]) == 0
        # A heartbeat arriving after a stale candidate was read must win over
        # the sweeper. The transition must recheck the timestamp in SQL.
        with session_factory()() as db:
            race_owner = User(email="cleanup-race@example.com", password_hash="unused",
                              display_name="Race", email_verified_at=now())
            db.add(race_owner)
            db.flush()
            race = Job(user_id=race_owner.id, status="running", platform="twitch",
                       source_url="https://twitch.tv/videos/3", vod_id="3", params={},
                       started_at=now() - timedelta(hours=1),
                       heartbeat_at=now() - timedelta(hours=1))
            db.add(race)
            db.commit()
            race_id, race_owner_id = race.id, race_owner.id
        assert quota.reserve(race_id, race_owner_id, 3600, {}) is None

        from sqlalchemy.sql.dml import Update

        with session_factory()() as db:
            execute = db.execute
            scalars = db.scalars
            refreshed = [False]

            def refresh_heartbeat():
                with session_factory()() as other:
                    row = other.get(Job, race_id)
                    row.heartbeat_at = now()
                    other.commit()
                refreshed[0] = True

            def intercept_execute(statement, *args, **kwargs):
                result = execute(statement, *args, **kwargs)
                if not refreshed[0]:
                    refresh_heartbeat()
                return result

            def intercept_scalars(statement, *args, **kwargs):
                if not refreshed[0] and isinstance(statement, Update):
                    refresh_heartbeat()
                return scalars(statement, *args, **kwargs)

            db.execute = intercept_execute
            db.scalars = intercept_scalars
            sweeper.sweep_stale(db)
            assert refreshed[0]
        with session_factory()() as db:
            race = db.get(Job, race_id)
            usage = db.execute(select(UsageEvent).where(
                UsageEvent.job_id == race_id)).scalar_one()
            assert race.status == "running" and usage.kind == "reserved"

        # The CLI must pass active VOD IDs from PostgreSQL into the pruner.
        # This exercises the production path, not only the standalone scanner.
        import candidate_cache_store
        from settings import settings
        with tempfile.TemporaryDirectory(prefix="peakclip_candidate_prune_") as cache_dir:
            old_cache_dir = candidate_cache_store.CACHE_DIR
            old_limit = settings.candidate_cache_max_gib
            candidate_cache_store.CACHE_DIR = cache_dir
            settings.candidate_cache_max_gib = 10 / (1024 ** 3)
            try:
                root = os.path.join(cache_dir, "candidates")
                for name in ("3", "unused"):
                    folder = os.path.join(root, name)
                    os.makedirs(folder)
                    with open(os.path.join(folder, "audio.wav"), "wb") as handle:
                        handle.write(b"123456")
                assert cli_main(["prune-candidate-cache"]) == 0
                assert os.path.isdir(os.path.join(root, "3"))
                assert not os.path.exists(os.path.join(root, "unused"))
            finally:
                candidate_cache_store.CACHE_DIR = old_cache_dir
                settings.candidate_cache_max_gib = old_limit

        print("cleanup: expired folders, lost worker, heartbeat race and late finish OK")
finally:
    admin.dispose()
    with admin.connect() as connection:
        connection.execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = :name AND pid <> pg_backend_pid()"), {"name": db_name})
        connection.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
