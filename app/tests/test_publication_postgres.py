"""PostgreSQL + MinIO publication lock integration test.

Uses a uniquely named temporary database and bucket. Set PEAKCLIP_DATABASE_URL
to a PostgreSQL admin URL and optionally PEAKCLIP_TEST_STORAGE_ENDPOINT.
Run with: python tests/test_publication_postgres.py
"""
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent
sys.path[:0] = [str(APP), str(APP / "src")]

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
ENDPOINT = os.environ.get("PEAKCLIP_TEST_STORAGE_ENDPOINT", "http://127.0.0.1:9000")
if not SOURCE_URL:
    print("skipped: PEAKCLIP_DATABASE_URL is not set")
    sys.exit(0)

import urllib.request
try:
    urllib.request.urlopen(ENDPOINT + "/minio/health/live", timeout=3)
except Exception as exc:
    print(f"skipped: MinIO is unavailable ({exc})")
    sys.exit(0)

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url

source = make_url(SOURCE_URL)
suffix = uuid.uuid4().hex[:10]
db_name = f"peakclip_pubtest_{suffix}"
bucket = f"peakclip-pubtest-{suffix}"
database_url = source.set(database=db_name).render_as_string(hide_password=False)
admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin.connect() as conn:
    conn.execute(text(f'CREATE DATABASE "{db_name}"'))

os.environ.update({
    "PEAKCLIP_DATABASE_URL": database_url,
    "PEAKCLIP_LAB": "false",
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_STORAGE_BUCKET": bucket,
    "PEAKCLIP_STORAGE_ENDPOINT": ENDPOINT,
    "PEAKCLIP_STORAGE_ACCESS_KEY": os.environ.get("PEAKCLIP_TEST_STORAGE_KEY", "peakclip"),
    "PEAKCLIP_STORAGE_SECRET_KEY": os.environ.get(
        "PEAKCLIP_TEST_STORAGE_SECRET", "peakclip-dev-secret"),
})

failures = []

def check(condition, message):
    if not condition:
        failures.append(message)

try:
    migration = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=120)
    if migration.returncode:
        raise RuntimeError(f"migration failed:\n{migration.stderr}")

    from auth.sessions import now
    from config import FFMPEG, OUTPUT_DIR
    import blobs
    from db import session_factory
    from jobs import publication, quota
    from obs import metrics
    from models import Clip, Job, PublicationItem, UsageEvent, User

    blobs.ensure_bucket()
    job_id = None
    folder = None
    with session_factory()() as db:
        owner = User(email=f"publisher-{suffix}@example.test",
                     password_hash="integration-test", display_name="publisher",
                     email_verified_at=now(), accepted_terms_at=now())
        db.add(owner)
        db.flush()
        job = Job(user_id=owner.id, status="running", platform="twitch", vod_id="1",
                  source_url="https://twitch.tv/videos/1", title="integration",
                  params={}, started_at=now() - timedelta(seconds=8))
        db.add(job)
        db.flush()
        db.add(UsageEvent(user_id=owner.id, job_id=job.id, source_minutes=6.0,
                          clips=0, gpu_seconds=0, period=quota.period_of(), kind="reserved"))
        db.commit()
        job_id = job.id

    folder = Path(OUTPUT_DIR) / str(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    clip_name = "publication_integration.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=blue:s=320x180:d=1", "-pix_fmt", "yuv420p",
                    str(folder / clip_name)], check=True, timeout=30)
    record = {"clip": clip_name, "title": "integration", "duration_s": 1.0}
    publication.stage_clip(job_id, record)

    entered_put, release_put = threading.Event(), threading.Event()
    publisher_error = []
    original_put = blobs.put_file
    def slow_put(*args, **kwargs):
        entered_put.set()
        if not release_put.wait(20):
            raise TimeoutError("test did not release blocked MinIO PUT")
        return original_put(*args, **kwargs)

    def run_publisher():
        try:
            publication.run_once()
        except BaseException as exc:
            publisher_error.append(exc)

    try:
        blobs.put_file = slow_put
        publisher = threading.Thread(target=run_publisher, name="cpu-publisher", daemon=True)
        publisher.start()
        check(entered_put.wait(15), "publisher never reached the blocked MinIO PUT")
        if entered_put.is_set():
            # This is the GPU worker's handoff transaction: it takes the Job
            # row lock while CPU publication is paused inside S3 I/O.
            started = time.monotonic()
            with session_factory()() as db:
                job = db.get(Job, job_id, with_for_update=True)
                accepted = publication.handoff_in_session(
                    db, job, "done", {"kind": "", "human": "", "detail": ""},
                    {"clips": [record]}, {"stage": "scanning", "scan": {"done": 5, "total": 10}}, 8.0)
                db.commit()
            elapsed = time.monotonic() - started
            check(accepted, "handoff did not queue publication")
            check(elapsed < 2.0,
                  f"Job handoff blocked behind S3 PUT for {elapsed:.3f}s")
            with session_factory()() as db:
                check(db.get(Job, job_id).status == "publishing",
                      "handoff did not persist publishing state while PUT was blocked")
            check("peakclip_publication_jobs 1" in metrics.render(),
                  "monitoring did not expose the blocked publication")
        release_put.set()
        publisher.join(timeout=30)
        check(not publisher.is_alive(), "publisher did not finish after PUT was released")
        check(not publisher_error, f"publisher raised: {publisher_error!r}")
    finally:
        release_put.set()
        blobs.put_file = original_put

    with session_factory()() as db:
        job = db.get(Job, job_id)
        item = db.scalar(select(PublicationItem).where(
            PublicationItem.job_id == job_id, PublicationItem.kind == "clip"))
        clips = list(db.scalars(select(Clip).where(Clip.job_id == job_id)))
        usage = db.scalar(select(UsageEvent).where(UsageEvent.job_id == job_id))
        check(job.status == "done", f"final job status is {job.status!r}")
        check(len((job.result or {}).get("clips", [])) == 1,
              "final job result does not expose exactly one published clip")
        check(item is not None and item.state == "published",
              "publication item was not confirmed")
        check({row.kind for row in clips} == {"horizontal", "thumb"},
              f"expected horizontal and thumbnail Clip rows, got {[row.kind for row in clips]}")
        check(usage is not None and usage.kind == "final" and usage.clips == 1
              and usage.gpu_seconds == 8.0,
              f"quota settlement is incorrect: {usage!r}")
        check(db.scalar(select(func.count()).select_from(UsageEvent).where(
            UsageEvent.job_id == job_id)) == 1,
            "quota settlement created duplicate usage rows")
        keys = [row.storage_key for row in clips]
    for key in keys:
        response = blobs.client().head_object(Bucket=bucket, Key=key)
        check(response["ContentLength"] > 0, f"MinIO object is empty: {key}")

    # A terminal replay must not settle the quota a second time.
    check(not publication.finalize(job_id), "terminal publication replay was accepted")
    with session_factory()() as db:
        usage = db.scalar(select(UsageEvent).where(UsageEvent.job_id == job_id))
        check(usage.kind == "final" and usage.clips == 1,
              "terminal replay changed the settled quota")

    # A cancellation committed during publication must exclude its pending
    # item from the PostgreSQL claim query, and settle without an S3 PUT.
    with session_factory()() as db:
        cancelled_owner = User(email=f"cancel-{suffix}@example.test",
                               password_hash="integration-test", display_name="cancel")
        db.add(cancelled_owner)
        db.flush()
        cancelled = Job(user_id=cancelled_owner.id, status="running", platform="twitch",
                        vod_id="2", source_url="https://twitch.tv/videos/2", params={},
                        started_at=now() - timedelta(seconds=5))
        db.add(cancelled)
        db.flush()
        db.add(UsageEvent(user_id=cancelled_owner.id, job_id=cancelled.id,
                          source_minutes=6.0, clips=0, gpu_seconds=0,
                          period=quota.period_of(), kind="reserved"))
        db.commit()
        cancelled_id = cancelled.id
    cancelled_folder = Path(OUTPUT_DIR) / str(cancelled_id)
    cancelled_folder.mkdir(parents=True, exist_ok=True)
    (cancelled_folder / clip_name).write_bytes(b"not uploaded")
    publication.stage_clip(cancelled_id, record)
    with session_factory()() as db:
        cancelled = db.get(Job, cancelled_id, with_for_update=True)
        publication.handoff_in_session(db, cancelled, "done",
                                       {"kind": "", "human": "", "detail": ""},
                                       {"clips": [record]}, {"stage": "cutting"}, 5.0)
        cancelled.publication_data = dict(cancelled.publication_data,
                                          cancel_requested=True)
        db.commit()
    check(publication.run_once(), "cancelled publication was not finalized")
    with session_factory()() as db:
        cancelled = db.get(Job, cancelled_id)
        check(cancelled.status == "cancelled", "publication cancellation was ignored")
        check(db.scalar(select(func.count()).select_from(Clip).where(
            Clip.job_id == cancelled_id)) == 0,
            "cancelled publication uploaded an unconfirmed clip")
finally:
    try:
        import blobs as blob_module
        blob_module.delete_prefix("")
        blob_module.client().delete_bucket(Bucket=bucket)
    except Exception:
        pass
    try:
        import db as db_module
        db_module.reset()
    except Exception:
        pass
    with admin.connect() as conn:
        conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                          f"WHERE datname = '{db_name}'"))
        conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    admin.dispose()

if failures:
    raise SystemExit("integration failures:\n - " + "\n - ".join(failures))
print("publication PostgreSQL + MinIO lock integration passed")
