"""Expired login records and old invitation emails leave the pilot database."""
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import timedelta
from unittest.mock import patch

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

source_url = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not source_url:
    print("пропущен: нужен PEAKCLIP_DATABASE_URL")
    raise SystemExit(0)

source = make_url(source_url)
name = f"peakclip_authprune_{uuid.uuid4().hex[:8]}"
admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{name}"'))

with tempfile.TemporaryDirectory(prefix="peakclip-authprune-") as temp:
    os.environ.update({
        "PEAKCLIP_DATABASE_URL": source.set(database=name).render_as_string(
            hide_password=False),
        "PEAKCLIP_OUTPUT_DIR": os.path.join(temp, "output"),
        "PEAKCLIP_CACHE_DIR": os.path.join(temp, "cache"),
        "PEAKCLIP_STORAGE_BUCKET": "",
        "PEAKCLIP_LAB": "false",
        "PEAKCLIP_MAIL_BACKEND": "log",
        "PEAKCLIP_AUDIT_RETENTION_DAYS": "90",
        "PEAKCLIP_USAGE_RETENTION_DAYS": "90",
        "PEAKCLIP_DELETED_ACCOUNT_RETENTION_DAYS": "90",
    })
    os.makedirs(os.environ["PEAKCLIP_OUTPUT_DIR"])
    os.makedirs(os.environ["PEAKCLIP_CACHE_DIR"])

    try:
        migrated = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert migrated.returncode == 0, migrated.stdout + migrated.stderr

        from auth.sessions import now
        from db import session_factory
        from jobs.cleanup import cleanup_expired
        from models import (AuditLog, DeletionTask, EmailToken, Invitation,
                            Session, UploadIntent, UsageEvent, User)
        from settings import settings
        import footage
        from jobs import deletion_tasks
        from jobs import upload_intents

        assert settings.invite_record_grace_days == 30
        moment = now()
        with session_factory()() as db:
            user = User(email="prune@example.com", display_name="Pilot")
            old_deleted = User(email="old-deleted@example.invalid", display_name="",
                               deleted_at=moment - timedelta(days=91))
            recent_deleted = User(email="recent-deleted@example.invalid", display_name="",
                                  deleted_at=moment - timedelta(days=1))
            failed_deleted = User(email="failed-deleted@example.invalid", display_name="",
                                  deleted_at=moment - timedelta(days=91))
            db.add_all((user, old_deleted, recent_deleted, failed_deleted))
            db.flush()
            old_deleted_id, recent_deleted_id = old_deleted.id, recent_deleted.id
            failed_deleted_id = failed_deleted.id

            expired_session = Session(user_id=user.id, token_hash="a" * 64,
                                      user_agent="old device", ip="198.51.100.10",
                                      expires_at=moment - timedelta(seconds=1))
            active_session = Session(user_id=user.id, token_hash="b" * 64,
                                     user_agent="active device", ip="198.51.100.11",
                                     expires_at=moment + timedelta(days=1))
            expired_token = EmailToken(user_id=user.id, kind="reset",
                                       token_hash="c" * 64,
                                       expires_at=moment - timedelta(seconds=1))
            active_token = EmailToken(user_id=user.id, kind="verify",
                                      token_hash="d" * 64,
                                      expires_at=moment + timedelta(hours=1))
            invites = [
                Invitation(email="old-expired@example.com", token_hash="e" * 64,
                           expires_at=moment - timedelta(days=31)),
                Invitation(email="recent-expired@example.com", token_hash="f" * 64,
                           expires_at=moment - timedelta(days=1)),
                Invitation(email="active@example.com", token_hash="1" * 64,
                           expires_at=moment + timedelta(days=1)),
                Invitation(email="old-used@example.com", token_hash="2" * 64,
                           expires_at=moment + timedelta(days=60),
                           used_at=moment - timedelta(days=31)),
                Invitation(email="old-revoked@example.com", token_hash="3" * 64,
                           expires_at=moment + timedelta(days=60),
                           revoked_at=moment - timedelta(days=31)),
                Invitation(email="recent-used@example.com", token_hash="4" * 64,
                           expires_at=moment + timedelta(days=60),
                           used_at=moment - timedelta(days=1)),
            ]
            db.add_all([expired_session, active_session, expired_token,
                        active_token, *invites])
            db.add_all([
                AuditLog(user_id=user.id, action="account.login",
                         meta={"email": user.email}, ip="198.51.100.12",
                         created_at=moment - timedelta(days=91)),
                AuditLog(user_id=user.id, action="account.login",
                         meta={"email": user.email}, ip="198.51.100.13",
                         created_at=moment - timedelta(days=1)),
            ])
            db.add_all([
                UsageEvent(user_id=user.id, period="2026-01", kind="final",
                           source_minutes=12, created_at=moment - timedelta(days=91)),
                UsageEvent(user_id=user.id, period="2026-01", kind="reserved",
                           source_minutes=5, created_at=moment - timedelta(days=91)),
                UsageEvent(user_id=user.id, period=moment.strftime("%Y-%m"),
                           kind="final", source_minutes=7,
                           created_at=moment - timedelta(days=1)),
            ])
            db.commit()

        real_remove_owner = footage.remove_owner
        def remove_owner_with_failure(owner):
            if owner == failed_deleted_id:
                raise OSError("temporary footage cleanup error")
            return real_remove_owner(owner)

        with patch.object(footage, "remove_owner", side_effect=remove_owner_with_failure):
            summary = cleanup_expired()
        assert summary["sessions"] == 1, summary
        assert summary["email_tokens"] == 1, summary
        assert summary["invitations"] == 3, summary
        assert summary["audit_log"] == 1, summary
        assert summary["usage_events"] == 1, summary
        assert summary["tombstones_pruned"] == 1, summary
        with session_factory()() as db:
            assert list(db.scalars(select(Session.token_hash))) == ["b" * 64]
            assert list(db.scalars(select(EmailToken.token_hash))) == ["d" * 64]
            assert set(db.scalars(select(Invitation.email))) == {
                "recent-expired@example.com", "active@example.com",
                "recent-used@example.com",
            }
            remaining_ips = list(db.scalars(select(AuditLog.ip)))
            assert list(map(str, remaining_ips)) == ["198.51.100.13"]
            assert set(db.scalars(select(UsageEvent.kind))) == {"reserved", "final"}
            assert db.get(User, old_deleted_id) is None
            assert db.get(User, recent_deleted_id) is not None
            assert db.get(User, failed_deleted_id) is not None
        repeat = cleanup_expired()
        assert repeat["sessions"] == 0 and repeat["email_tokens"] == 0
        assert repeat["invitations"] == 0
        assert repeat["audit_log"] == 0
        assert repeat["usage_events"] == 0
        assert repeat["tombstones_pruned"] == 1
        with session_factory()() as db:
            assert db.get(User, failed_deleted_id) is None
        # A failed durable deletion can outlive its run. The account marker
        # must remain until the cleanup task succeeds, even after 90 days.
        with session_factory()() as db:
            pending_deleted = User(
                email="pending-deleted@example.invalid", display_name="",
                deleted_at=moment - timedelta(days=91))
            db.add(pending_deleted)
            db.flush()
            pending_deleted_id = pending_deleted.id
            task = DeletionTask(kind="objects", user_id=pending_deleted_id,
                                job_id=uuid.uuid4(),
                                payload={"bucket": "", "keys": []})
            db.add(task)
            db.commit()
            task_id = task.id

        with patch.object(deletion_tasks, "_remove",
                          side_effect=OSError("temporary object deletion failure")):
            pending = cleanup_expired()
        assert pending["deletions_attempted"] >= 1, pending
        assert pending["deletions_completed"] == 0, pending
        assert pending["tombstones_pruned"] == 0, pending
        with session_factory()() as db:
            assert db.get(User, pending_deleted_id) is not None
            assert db.get(DeletionTask, task_id) is not None

        recovered = cleanup_expired()
        assert recovered["deletions_completed"] >= 1, recovered
        assert recovered["tombstones_pruned"] == 1, recovered
        with session_factory()() as db:
            assert db.get(User, pending_deleted_id) is None
            assert db.get(DeletionTask, task_id) is None

        # A crashed PUT can leave an upload reservation after the run is gone.
        # Keep the account marker until that reservation is reconciled too.
        with session_factory()() as db:
            orphaned = User(email="pending-upload@example.invalid", display_name="",
                            deleted_at=moment - timedelta(days=91))
            db.add(orphaned)
            db.flush()
            orphaned_id = orphaned.id
            intent = UploadIntent(batch_id=uuid.uuid4(), user_id=orphaned_id,
                                  job_id=uuid.uuid4(), bucket="",
                                  storage_key=f"users/{orphaned_id}/orphan.mp4",
                                  bytes=123)
            db.add(intent)
            db.commit()
            batch_id = intent.batch_id
        assert cleanup_expired()["tombstones_pruned"] == 0
        with session_factory()() as db:
            assert db.get(User, orphaned_id) is not None
        assert upload_intents.recover_batch(batch_id)["deleted"] == 1
        assert cleanup_expired()["tombstones_pruned"] == 1
        with session_factory()() as db:
            assert db.get(User, orphaned_id) is None
        print("auth artifacts: expired credentials, invitation grace and idempotence OK")
    finally:
        admin.dispose()
        with admin.connect() as connection:
            connection.execute(text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :name AND pid <> pg_backend_pid()"), {"name": name})
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
