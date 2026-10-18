"""A persistent cleanup failure must not starve unrelated file deletions."""
import os
import subprocess
import sys
import uuid
from datetime import timedelta

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

source_url = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not source_url:
    print("пропущен: нужен PEAKCLIP_DATABASE_URL")
    raise SystemExit(0)

source = make_url(source_url)
name = f"peakclip_cleanup_fair_{uuid.uuid4().hex[:8]}"
admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{name}"'))

try:
    os.environ["PEAKCLIP_DATABASE_URL"] = source.set(database=name).render_as_string(
        hide_password=False)
    os.environ["PEAKCLIP_STORAGE_BUCKET"] = ""
    migrated = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                              cwd=APP, capture_output=True, text=True)
    assert migrated.returncode == 0, migrated.stdout + migrated.stderr

    from auth.sessions import now
    from db import session_factory
    from jobs import deletion_tasks, upload_intents
    from models import DeletionTask, UploadIntent, User

    moment = now()
    with session_factory()() as db:
        owner = User(email="cleanup-fairness@example.invalid", display_name="Pilot")
        db.add(owner)
        db.flush()
        first_delete = DeletionTask(
            kind="objects", user_id=owner.id, job_id=uuid.uuid4(),
            payload={"bucket": "old-provider", "keys": ["old-key"]},
            created_at=moment - timedelta(hours=2))
        second_delete = DeletionTask(
            kind="objects", user_id=owner.id, job_id=uuid.uuid4(),
            payload={"bucket": "", "keys": []},
            created_at=moment - timedelta(hours=1))
        first_upload = UploadIntent(
            batch_id=uuid.uuid4(), user_id=owner.id, job_id=uuid.uuid4(),
            bucket="old-provider", storage_key="old-upload", bytes=1,
            created_at=moment - timedelta(hours=2))
        second_upload = UploadIntent(
            batch_id=uuid.uuid4(), user_id=owner.id, job_id=uuid.uuid4(),
            bucket="", storage_key="new-upload", bytes=1,
            created_at=moment - timedelta(hours=1))
        db.add_all((first_delete, second_delete, first_upload, second_upload))
        db.commit()
        first_delete_id, second_delete_id = first_delete.id, second_delete.id
        first_upload_id, second_upload_id = first_upload.id, second_upload.id

    assert deletion_tasks.retry_pending(limit=1)["completed"] == 0
    assert deletion_tasks.retry_pending(limit=1)["completed"] == 1, (
        "an old failed deletion must not consume every hourly cleanup slot")
    with session_factory()() as db:
        assert db.get(DeletionTask, first_delete_id) is not None
        assert db.get(DeletionTask, second_delete_id) is None

    assert upload_intents.retry_pending(limit=1, older_than=timedelta(0))["completed"] == 0
    assert upload_intents.retry_pending(limit=1, older_than=timedelta(0))["completed"] == 1, (
        "an old failed upload batch must not consume every hourly cleanup slot")
    with session_factory()() as db:
        assert db.get(UploadIntent, first_upload_id) is not None
        assert db.get(UploadIntent, second_upload_id) is None
    print("cleanup fairness: failed storage target does not starve newer tasks")
finally:
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()
