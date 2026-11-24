"""Durable publication state tests without a network or GPU.

SQLite verifies persistence/transition arithmetic, not PostgreSQL row locks.
The production-schema type adapter is isolated to this test subprocess.
"""
import os
import sys
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

APP = str(Path(__file__).resolve().parents[1])
sys.path[:0] = [APP, os.path.join(APP, "src")]

from sqlalchemy import JSON, create_engine, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import sessionmaker

from auth.sessions import now
from db import Base
from jobs import output_budget, publication, runner, uploads
from models import Clip, DeletionTask, Job, PublicationItem, UploadIntent, UsageEvent, User

TABLES = ("plans", "users", "jobs", "publication_items", "clips", "usage_events", "deletion_tasks", "upload_intents")
for name in TABLES:
    for column in Base.metadata.tables[name].columns:
        if isinstance(column.type, JSONB):
            column.type = JSON()
        if column.server_default is not None and "::jsonb" in str(column.server_default.arg):
            column.server_default.arg = text("'[]'")

engine = create_engine("sqlite://")
Base.metadata.create_all(engine, tables=[Base.metadata.tables[name] for name in TABLES])
factory = sessionmaker(engine, expire_on_commit=False, autoflush=False)


def make_job(root, clips=("one.mp4",)):
    with factory() as db:
        owner = User(email=f"{uuid.uuid4().hex}@example.test")
        db.add(owner)
        db.flush()
        job = Job(user_id=owner.id, status="running", platform="twitch", vod_id="1",
                  source_url="https://www.twitch.tv/videos/1", params={},
                  started_at=now() - timedelta(seconds=9), title="Source title")
        db.add(job)
        db.flush()
        usage_id = (db.scalar(select(func.max(UsageEvent.id))) or 0) + 1
        db.add(UsageEvent(id=usage_id, user_id=owner.id, job_id=job.id,
                          source_minutes=12.5, kind="reserved", period="2026-10"))
        db.commit()
        identity = job.id
    folder = Path(root, str(identity))
    folder.mkdir()
    for name in clips:
        (folder / name).write_bytes(b"video")
    return identity, folder


def handoff(identity, records=None, status="done"):
    with factory() as db:
        job = db.get(Job, identity)
        result = None if records is None else {"clips": records, "status": "ok"}
        assert publication.handoff_in_session(db, job, status,
            {"kind": "PipelineFailure" if status == "error" else "", "human": "", "detail": ""},
            result, {"stage": "scanning", "scan": {"done": 5, "total": 10}}, 9.25)
        db.commit()


def commit_clip(identity, name="one.mp4", kind="horizontal"):
    import blobs
    with factory() as db:
        job = db.get(Job, identity)
        row = Clip(job_id=identity, user_id=job.user_id, kind=kind, bytes=5,
                   storage_key=blobs.key_for(job.user_id, identity, name))
        db.add(row)
        db.commit()
        return str(row.id)


with tempfile.TemporaryDirectory() as root, \
     patch.object(publication, "OUTPUT_DIR", root), \
     patch.object(publication, "session_factory", return_value=factory):
    # Callback is durable and replayed callbacks keep one identity.
    identity, folder = make_job(root, ("one.mp4", "two.mp4"))
    record = {"clip": "one.mp4", "title": "one", "duration_s": 1.0}
    uid = publication.stage_clip(identity, record)
    assert uid == publication.stage_clip(identity, record)
    with factory() as db:
        assert len(list(db.scalars(select(PublicationItem).where(PublicationItem.job_id == identity)))) == 1

    # GPU path never calls storage, even when storage is deliberately broken.
    def pipeline(_url, **kwargs):
        kwargs["on_clip"](record)
        return {"clips": [record]}
    with patch.dict(sys.modules, {"pipeline": SimpleNamespace(run_pipeline=pipeline), "api.helpers": SimpleNamespace(_attach_urls=lambda record, folder: record)}), \
         patch.object(runner.blobs, "enabled", return_value=True), \
         patch.object(uploads, "store_clip", side_effect=AssertionError("GPU attempted PUT")):
        assert runner._run_pipeline("https://www.twitch.tv/videos/1", {}, str(identity), str(folder))["clips"] == [record]

    # A cutter that swallows callback failures must not yield successful render.
    def swallowing_pipeline(_url, **kwargs):
        try:
            kwargs["on_clip"](record)
        except RuntimeError:
            pass
        return {"clips": []}
    with patch.dict(sys.modules, {"pipeline": SimpleNamespace(run_pipeline=swallowing_pipeline), "api.helpers": SimpleNamespace(_attach_urls=lambda record, folder: record)}), \
         patch.object(runner.blobs, "enabled", return_value=True), \
         patch.object(publication, "stage_clip", side_effect=RuntimeError("staging unavailable")):
        try:
            runner._run_pipeline("https://www.twitch.tv/videos/1", {}, str(identity), str(folder))
        except RuntimeError as exc:
            assert str(exc) == "staging unavailable"
        else:
            raise AssertionError("swallowed durable callback failure became success")

    # CPU starts while rendering, and publishes confirmed references early.
    stored = commit_clip(identity)
    with patch.object(uploads, "store_clip", return_value={"horizontal": stored}):
        assert publication.run_once()
    with factory() as db:
        job = db.get(Job, identity)
        assert job.status == "running" and job.result["clips"][0]["files"]["horizontal"] == stored

    # Final reconciliation stages the missing callback; final order is authoritative.
    second = {"clip": "two.mp4", "title": "two"}
    handoff(identity, [second, record])
    assert not publication.finalize(identity), "pending required clip cannot produce done"
    second_id = commit_clip(identity, "two.mp4")
    with patch.object(uploads, "store_clip", return_value={"horizontal": second_id}):
        assert publication.run_once()
    with factory() as db:
        job = db.get(Job, identity)
        assert job.status == "done" and job.render_seconds == 9.25
        assert [r["clip"] for r in job.result["clips"]] == ["two.mp4", "one.mp4"]
        assert "_required" not in job.result["clips"][0]
        usage = db.scalar(select(UsageEvent).where(UsageEvent.job_id == identity))
        assert usage.kind == "final" and usage.source_minutes == 12.5 and usage.gpu_seconds == 9.25
    assert not publication.finalize(identity), "terminal replay must not settle twice"

    # Crash after Clip commit and expired lease: rehydrate even on cancellation.
    identity, folder = make_job(root)
    publication.stage_clip(identity, record)
    handoff(identity, [record])
    stored = commit_clip(identity)
    with factory() as db:
        job = db.get(Job, identity)
        job.publication_data = dict(job.publication_data, cancel_requested=True)
        item = db.scalar(select(PublicationItem).where(PublicationItem.job_id == identity))
        item.state, item.claim_token = "claimed", uuid.uuid4()
        item.claim_until = now() - timedelta(seconds=1)
        db.commit()
    assert publication.finalize(identity)
    with factory() as db:
        job = db.get(Job, identity)
        assert job.status == "cancelled" and job.result["clips"][0]["files"]["horizontal"] == stored
        usage = db.scalar(select(UsageEvent).where(UsageEvent.job_id == identity))
        assert usage.source_minutes == 6.2 and usage.gpu_seconds == 9.25

    # Expired unpublished work fails without exposing missing links.
    identity, folder = make_job(root)
    publication.stage_clip(identity, record)
    handoff(identity, [record])
    with factory() as db:
        job = db.get(Job, identity)
        job.render_finished_at = now() - timedelta(seconds=publication.PUBLICATION_SECONDS + 1)
        db.commit()
    assert publication.finalize(identity)
    with factory() as db:
        job = db.get(Job, identity)
        assert job.status == "error" and job.result["clips"] == []
        assert job.error_kind == "PublicationFailed" and root not in job.error
        assert "Клипы не сохранились" in job.error and "Минуты возвращены" in job.error

    # Worker death retains staged output, private render failure and GPU duration.
    identity, folder = make_job(root)
    publication.stage_clip(identity, record)
    with factory() as db:
        job = db.get(Job, identity)
        assert publication.recover_worker_lost(db, job)
        assert job.status == "publishing" and job.publication_data["status"] == "error"
        assert job.render_seconds >= 9
        db.commit()
    stored = commit_clip(identity)
    assert publication.finalize(identity)
    with factory() as db:
        assert db.get(Job, identity).status == "error"

    # Orphan intent from a dead process is reconciled before the retry's PUT.
    identity, folder = make_job(root)
    publication.stage_clip(identity, record)
    handoff(identity, [record])
    import blobs
    with factory() as db:
        job = db.get(Job, identity)
        batch = uuid.uuid4()
        db.add(UploadIntent(batch_id=batch, user_id=job.user_id, job_id=identity,
            storage_key=blobs.key_for(job.user_id, identity, "one.mp4"), bytes=5, bucket=""))
        db.commit()
    order = []
    def recovered(batch_id):
        assert batch_id == batch
        order.append("recover")
        with factory() as db:
            for row in db.scalars(select(UploadIntent).where(UploadIntent.batch_id == batch_id)):
                db.delete(row)
            db.commit()
        return {"active": 0, "remaining": 0, "errors": 0}
    def uploaded(*args, **kwargs):
        assert order == ["recover"]
        order.append("put")
        return {"horizontal": commit_clip(identity)}
    with patch("jobs.upload_intents.recover_batch", side_effect=recovered), \
         patch.object(uploads, "store_clip", side_effect=uploaded):
        publication._publish(publication._claim())
    assert order == ["recover", "put"]
    assert publication.finalize(identity)

    # Missing local required bytes are permanent; visible published clips survive.
    identity, folder = make_job(root)
    publication.stage_clip(identity, record)
    handoff(identity, [record])
    (folder / "one.mp4").unlink()
    with patch.object(uploads, "store_clip", side_effect=AssertionError("missing file attempted PUT")):
        assert publication.run_once()
    with factory() as db:
        assert db.get(Job, identity).status == "error"

    # Incomplete committed variants cannot become an unlisted object leak.
    identity, folder = make_job(root, ("one.mp4", "one_vertical.mp4"))
    vertical_record = dict(record, vertical_file="one_vertical.mp4")
    publication.stage_clip(identity, vertical_record)
    handoff(identity, [vertical_record])
    orphan = commit_clip(identity)
    with factory() as db:
        job = db.get(Job, identity)
        job.render_finished_at = now() - timedelta(seconds=publication.PUBLICATION_SECONDS + 1)
        db.commit()
    assert publication.finalize(identity)
    with factory() as db:
        assert db.get(Clip, uuid.UUID(orphan)) is None
        task = db.scalar(select(DeletionTask).where(DeletionTask.job_id == identity))
        assert task is not None and task.payload["bytes"] == 5
        assert db.get(Job, identity).result["clips"] == []

    # _finish persists a private render result and exposes no unconfirmed files.
    identity, folder = make_job(root)
    with patch("db.session_factory", return_value=factory), \
         patch.object(runner.blobs, "enabled", return_value=True), \
         patch.object(runner, "_facts", return_value={}), \
         patch.object(runner.progress, "snapshot", return_value={"stage": "done"}):
        assert runner._finish(identity, "done", {"kind": "", "human": "", "detail": ""},
                              {"clips": [record], "output_dir": str(folder)}, render_seconds=8.5)
    with factory() as db:
        job = db.get(Job, identity)
        assert job.status == "publishing" and job.finished_at is None
        assert job.render_seconds == 8.5 and not (job.result or {}).get("clips")
        assert job.title == "Source title"
        assert job.publication_data["result"]["clips"] == [record]

    # Path traversal is rejected before a queue entry exists.
    for bad in ("../bad.mp4", "C:\\bad.mp4", "/bad.mp4"):
        try:
            publication.normalize_record({"clip": bad}, root)
        except ValueError:
            pass
        else:
            raise AssertionError("unsafe filename accepted")

    (Path(root) / "empty.mp4").write_bytes(b"")
    try:
        publication.normalize_record({"clip": "empty.mp4"}, root)
    except ValueError as exc:
        assert str(exc) == "invalid_publication_file"
    else:
        raise AssertionError("zero-byte clip accepted")

    # A failed run retains its Clip rows for cleanup, but invisible media must
    # not consume the owner's output budget. Done/cancelled remain billable.
    identity, _folder = make_job(root)
    commit_clip(identity)
    with factory() as db:
        job = db.get(Job, identity)
        assert output_budget.charged_bytes(db, job.user_id) == 5
        job.status = "cancelled"
        db.commit()
        assert output_budget.charged_bytes(db, job.user_id) == 5
        job.status = "error"
        db.commit()
        assert output_budget.charged_bytes(db, job.user_id) == 0

    # Both storage failure paths must no longer promise partial clips below.
    for budget_exhausted in (False, True):
        message = str(runner.IncompleteUpload({}, 1, [], budget_exhausted))
        assert "Клипы не сохранились" in message
        assert "Минуты возвращены" in message
        assert "показаны ниже" not in message

print("durable publication: staging, GPU release, early visibility, order, crashes, retries, deadline, worker loss and filenames passed")
