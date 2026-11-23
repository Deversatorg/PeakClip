"""Exercise live state and lease races against an isolated PostgreSQL database."""
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "src")]

from sqlalchemy import create_engine, func, inspect, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL")
BASE_REVISION = "6d0c29aef41b"
MAX_AGE = timedelta(minutes=5)


@unittest.skipUnless(SOURCE_URL, "PEAKCLIP_DATABASE_URL is required for PostgreSQL tests")
class StreamPostgresTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = make_url(SOURCE_URL)
        name = "peakclip_streamtest_" + uuid.uuid4().hex[:12]
        admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
        cls.addClassCleanup(admin.dispose)

        def admin_sql(statement):
            with admin.connect() as conn:
                conn.execute(text(statement))

        admin_sql(f'CREATE DATABASE "{name}"')
        cls.addClassCleanup(admin_sql, f'DROP DATABASE "{name}" WITH (FORCE)')
        target = source.set(database=name)
        cls.url = target.render_as_string(hide_password=False)
        cls.engine = create_engine(target)
        cls.addClassCleanup(cls.engine.dispose)
        cls.factory = sessionmaker(cls.engine, autoflush=False, expire_on_commit=False)
        cls.alembic("upgrade", "head")

    @classmethod
    def alembic(cls, *args, check=True):
        return subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=APP,
            env=dict(os.environ, PEAKCLIP_DATABASE_URL=cls.url),
            capture_output=True, text=True, check=check, timeout=60,
        )

    def setUp(self):
        from jobs import stream_store
        from models import Job, StreamDiskReservation, StreamMoment, StreamSession, User

        self.store = stream_store
        self.Job = Job
        self.User = User
        self.Session = StreamSession
        self.Moment = StreamMoment
        self.Reservation = StreamDiskReservation
        self.host = uuid.uuid4().hex

    def make_job(self, *, host=None, bypass_host_cap=False, kind="stream", user_id=None):
        with self.factory.begin() as db:
            if user_id is None:
                owner = self.User(email=f"{uuid.uuid4().hex}@example.test",
                                  display_name="stream test", password_hash="test")
                db.add(owner)
                db.flush()
                user_id = owner.id
            job = self.Job(user_id=user_id, kind=kind, status="queued", title="stream test",
                           platform="twitch", source_url="https://www.twitch.tv/example")
            if bypass_host_cap or kind != "stream":
                db.add(job)
                db.flush()
                if kind == "stream":
                    db.add(self.Session(job_id=job.id, host_id=host or self.host))
            elif self.store.create_session(db, job, host or self.host) is None:
                return None
            return job.id

    def claim_session(self, job_id):
        with self.factory.begin() as db:
            return self.store.claim_session(db, job_id, self.host)

    def add(self, job_id, owner, candidate="moment", *, event=20, score=1, ready=True):
        with self.factory.begin() as db:
            row = self.store.add_moment(db, job_id, owner, candidate_id=candidate,
                                       clip_start_s=event - 10, event_s=event,
                                       clip_end_s=event + 10, score=score, max_age=MAX_AGE)
            self.assertIsNotNone(row)
            if ready and row.status == "detected":
                self.assertTrue(self.store.mark_ready(db, job_id, owner, row.id, max_duration=45))
            return row.id

    def running(self, *, bypass_host_cap=False):
        job = self.make_job(bypass_host_cap=bypass_host_cap)
        token = self.claim_session(job)
        self.assertIsNotNone(token)
        with self.factory.begin() as db:
            self.assertTrue(self.store.renew_session(db, job, token, record_head_s=100))
        return job, token

    def cut(self, db):
        return self.store.claim_moment(db, self.host, reserve_bytes=100, available_bytes=100)

    def expire_cut(self, moment_id):
        with self.factory.begin() as db:
            before = func.now() - timedelta(seconds=1)
            db.execute(update(self.Moment).where(self.Moment.id == moment_id)
                       .values(claim_until=before))
            db.execute(update(self.Reservation).where(self.Reservation.moment_id == moment_id)
                       .values(lease_until=before))


class StreamStoreTests(StreamPostgresTestCase):
    def test_admissions_keep_user_and_host_limits(self):
        barrier = threading.Barrier(2)

        def launch():
            barrier.wait(10)
            return self.make_job()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: launch(), range(2)))
        active, = (job for job in results if job is not None)
        with self.factory() as db:
            user_id = db.get(self.Job, active).user_id
        with self.assertRaises(IntegrityError):
            self.make_job(kind="run", user_id=user_id)

    def test_two_drain_claims_and_disk_reservation(self):
        job, owner = self.running()
        first = self.add(job, owner, "first")
        self.add(job, owner, "second")
        with self.factory.begin() as db:
            self.assertIsNone(self.store.claim_moment(
                db, self.host, reserve_bytes=101, available_bytes=100))
            winner = self.cut(db)
            self.assertEqual(winner.id, first)

            def competing_claim():
                with self.factory.begin() as rival:
                    return self.cut(rival)

            with ThreadPoolExecutor() as pool:
                self.assertIsNone(pool.submit(competing_claim).result(10))
        with self.factory.begin() as db:
            self.assertIsNone(self.cut(db))
            reservation = db.get(self.Reservation, self.host)
            self.assertEqual((reservation.moment_id, reservation.reserved_bytes), (first, 100))
            self.assertEqual(self.store.recover(db, self.host), [])

    def test_round_robin_and_oldest_ready(self):
        job_a, owner_a = self.running()
        first = self.add(job_a, owner_a, "first")
        second = self.add(job_a, owner_a, "second", score=99)
        job_b, owner_b = self.running(bypass_host_cap=True)
        other = self.add(job_b, owner_b, "other")
        for expected in (first, other, second):
            with self.factory.begin() as db:
                row = self.cut(db)
                self.assertEqual(row.id, expected)
                db.flush()
                self.assertTrue(self.store.finish_moment(
                    db, row.id, row.claim_token, outcome="skipped"))

    def test_expired_claim_cannot_write_and_third_attempt_is_terminal(self):
        job, owner = self.running()
        moment = self.add(job, owner)
        old_token = None
        for attempt in range(1, 4):
            with self.factory.begin() as db:
                claim = self.cut(db)
                self.assertEqual(claim.attempts, attempt)
                token = claim.claim_token
                self.assertNotEqual(token, old_token)
                if old_token:
                    self.assertFalse(self.store.finish_moment(
                        db, moment, old_token, outcome="failed"))
                old_token = token
            self.expire_cut(moment)
            with self.factory.begin() as db:
                self.assertFalse(self.store.renew_moment(db, moment, token))
                self.assertFalse(self.store.finish_moment(db, moment, token, outcome="failed"))
                self.assertEqual(self.store.recover(db, self.host), [job] if attempt < 3 else [])
                self.assertEqual(db.get(self.Moment, moment).status,
                                 "ready" if attempt < 3 else "failed")
                self.assertIsNone(db.get(self.Reservation, self.host))

    def test_stop_before_claim_and_repeated_stop(self):
        job = self.make_job()
        with self.factory.begin() as db:
            self.assertTrue(self.store.request_stop(db, job))
        with self.factory.begin() as db:
            state = db.get(self.Session, job)
            first = state.stop_requested_at
            self.assertEqual((state.record_end_s, state.end_reason), (0, "user_stop"))
            self.assertEqual(db.get(self.Job, job).status, "cancelled")
            self.assertIsNone(self.store.claim_session(db, job, self.host))
            self.assertTrue(self.store.request_stop(db, job))
            self.assertEqual(state.stop_requested_at, first)

    def test_manual_stop_races_offline_boundary(self):
        job, owner = self.running()
        barrier = threading.Barrier(2)

        def stop(offline):
            barrier.wait(10)
            with self.factory.begin() as db:
                if offline:
                    return self.store.finish_recording(db, job, owner, record_head_s=110)
                return self.store.request_stop(db, job)

        with ThreadPoolExecutor() as pool:
            self.assertEqual(list(pool.map(stop, (False, True))), [True, True])
        with self.factory.begin() as db:
            state = db.get(self.Session, job)
            self.assertEqual(state.record_end_s, 110)
            original = state.stop_requested_at, state.end_reason
            self.assertIn(state.end_reason, ("user_stop", "stream_ended"))
            self.assertTrue(self.store.finish_recording(db, job, owner, record_head_s=120))
            self.assertFalse(self.store.renew_session(db, job, owner, record_head_s=120))
            self.assertEqual(state.record_end_s, 110)
            self.assertEqual((state.stop_requested_at, state.end_reason), original)

    def test_recovery_freezes_boundary_after_watcher_death(self):
        job, owner = self.running()
        ready = self.add(job, owner)
        outside = self.add(job, owner, "outside", event=110, ready=False)
        with self.factory.begin() as db:
            self.assertTrue(self.store.request_stop(db, job))
            self.assertIsNone(db.get(self.Session, job).record_end_s)
            db.execute(update(self.Session).where(self.Session.job_id == job)
                       .values(lease_until=func.now() - timedelta(seconds=1)))
        with self.factory.begin() as db:
            self.assertEqual(self.store.recover(db, self.host), [job])
            self.assertFalse(self.store.finish_recording(db, job, owner, record_head_s=150))
            self.assertEqual(db.get(self.Session, job).record_end_s, 100)
            self.assertEqual(db.get(self.Moment, outside).reason, "event_outside_window")
            self.assertEqual(self.cut(db).id, ready)

    def test_stop_deadline_fences_drain_and_skips_backlog(self):
        job, owner = self.running()
        cutting = self.add(job, owner, "cutting")
        waiting = self.add(job, owner, "waiting")
        with self.factory.begin() as db:
            claim = self.cut(db)
            self.assertEqual(claim.id, cutting)
            token = claim.claim_token
            self.assertTrue(self.store.request_stop(db, job))
            db.flush()
            db.execute(update(self.Session).where(self.Session.job_id == job)
                       .values(stop_requested_at=func.now() - timedelta(seconds=181)))
        with self.factory.begin() as db:
            self.assertFalse(self.store.renew_moment(db, cutting, token))
            self.assertIsNone(self.store.stage_moment(db, cutting, token, {"clip": "would-be.mp4"}))
            self.assertEqual(self.store.recover(db, self.host), [])
            for moment in (cutting, waiting):
                self.assertEqual(db.get(self.Moment, moment).reason, "stop_deadline")
            self.assertEqual(db.get(self.Session, job).record_end_s, 100)

    def test_unowned_session_times_out(self):
        job = self.make_job()
        with self.factory.begin() as db:
            db.execute(update(self.Job).where(self.Job.id == job)
                       .values(queued_at=func.now() - timedelta(minutes=31)))
        with self.factory.begin() as db:
            self.assertIsNone(self.store.claim_session(db, job, self.host))
            self.assertEqual(self.store.recover(db, self.host), [])
            self.assertEqual(db.get(self.Job, job).status, "error")
            self.assertEqual(db.get(self.Session, job).end_reason, "watcher_lost")

    def test_limit_expires_age_then_skips_weakest(self):
        job, owner = self.running()
        expired = self.add(job, owner, "expired", score=50)
        weak = self.add(job, owner, "weak", score=1)
        with self.factory.begin() as db:
            db.execute(update(self.Moment).where(self.Moment.id == expired)
                       .values(expires_at=func.now() - timedelta(seconds=1)))
        first_strong = self.add(job, owner, "strong", score=10)
        second_strong = self.add(job, owner, "stronger", score=20)
        self.assertEqual(self.add(job, owner, "stronger", score=20), second_strong)
        with self.factory() as db:
            self.assertEqual(db.get(self.Moment, expired).reason, "moment_expired")
            self.assertEqual(db.get(self.Moment, weak).reason, "queue_limit")
            self.assertEqual(db.get(self.Moment, first_strong).status, "ready")

    def test_stage_is_atomic_and_unique_by_moment(self):
        from models import PublicationItem

        job, owner = self.running()
        moment = self.add(job, owner)
        with self.factory.begin() as db:
            token = self.cut(db).claim_token
        with tempfile.TemporaryDirectory() as root, patch("jobs.publication.OUTPUT_DIR", root):
            folder = self.store.stream_directory(job)
            folder.mkdir(parents=True)
            source = folder.parent / "clip.mp4"
            record = {"clip": source.name, "title": "clip"}
            with self.assertRaises(FileNotFoundError), self.factory.begin() as db:
                self.store.stage_moment(db, moment, token, record)
            source.write_bytes(b"test")
            with self.factory.begin() as db:
                self.assertEqual(db.get(self.Moment, moment).status, "cutting")
                self.assertIsNotNone(db.get(self.Reservation, self.host))
                self.assertIsNone(self.store.stage_moment(db, moment, uuid.uuid4(), record))
                item = self.store.stage_moment(db, moment, token, record)
                self.assertEqual(item.moment_id, moment)
            with self.factory.begin() as db:
                self.assertEqual(db.get(self.Moment, moment).status, "staged")
                self.assertIsNone(self.store.stage_moment(db, moment, token, record))
                self.assertIsNone(db.get(self.Reservation, self.host))
            with self.assertRaises(IntegrityError), self.factory.begin() as db:
                db.add(PublicationItem(job_id=job, moment_id=moment, kind="clip", ordinal=2,
                                       source_name="another.mp4", record={}))

    def test_moment_published_only_after_upload_succeeds(self):
        from jobs import publication
        from models import PublicationItem

        job, owner = self.running()
        moment = self.add(job, owner)
        with self.factory.begin() as db:
            token = self.cut(db).claim_token
        with (tempfile.TemporaryDirectory() as root, patch.object(publication, "OUTPUT_DIR", root),
              patch.object(publication, "session_factory", return_value=self.factory),
              patch("jobs.uploads.store_clip") as store_clip):
            folder = self.store.stream_directory(job)
            folder.mkdir(parents=True)
            (folder.parent / "clip.mp4").write_bytes(b"test")
            with self.factory.begin() as db:
                item_id = self.store.stage_moment(db, moment, token, {"clip": "clip.mp4"}).id

            store_clip.side_effect = RuntimeError("temporary storage error")
            publication._publish(publication._claim())
            with self.factory.begin() as db:
                self.assertEqual(db.get(self.Moment, moment).status, "staged")
                item = db.get(PublicationItem, item_id)
                self.assertEqual(item.state, "pending")
                item.next_attempt_at = None

            store_clip.side_effect = None
            store_clip.return_value = {"horizontal": str(uuid.uuid4())}
            publication._publish(publication._claim())
            with self.factory() as db:
                self.assertEqual(db.get(self.Moment, moment).status, "published")
                self.assertEqual(db.get(PublicationItem, item_id).state, "published")

    def test_shared_active_route_and_retention_recognize_stream_kind(self):
        from api.routers import public
        from auth.sessions import now
        from jobs import cleanup, history, sweeper
        from jobs import service

        job_id = self.make_job()
        with self.factory.begin() as db:
            job = db.get(self.Job, job_id)
            user = db.get(self.User, job.user_id)
            job.queued_at = now() - timedelta(minutes=5)
        with (patch.object(service, "_session", self.factory),
              patch.object(public, "optional_user", return_value=user),
              patch.object(public.store, "service_mode", return_value=True),
              patch("jobs.bus.raw_client", side_effect=AssertionError("queried RQ for stream")),
              patch("jobs.bus.request_cancel", side_effect=AssertionError("cancelled via Redis"))):
            active = public.active_job(None)["job"]
            self.assertEqual((active["job_id"], active["kind"]), (str(job_id), "stream"))
            with self.factory() as db:
                self.assertEqual(sweeper._lost_queued_ids(db, now() - timedelta(minutes=3)), [])
            self.assertTrue(service.cancel(str(job_id), user)["ok"])
        with self.factory.begin() as db:
            job = db.get(self.Job, job_id)
            self.assertEqual(job.status, "cancelled")
            job.finished_at = now() - timedelta(days=365)
            self.assertIn(job, list(db.scalars(history._finished_runs(user))))
        with patch.object(cleanup, "_session", self.factory):
            self.assertIsNotNone(cleanup._claim_expired_run(job_id, user.id, now()))

    def test_stage_retries_after_publisher_unlocks_job(self):
        job, owner = self.running()
        moment = self.add(job, owner)
        with self.factory.begin() as db:
            token = self.cut(db).claim_token
        with tempfile.TemporaryDirectory() as root, patch("jobs.publication.OUTPUT_DIR", root):
            folder = self.store.stream_directory(job)
            folder.mkdir(parents=True)
            (folder.parent / "clip.mp4").write_bytes(b"test")

            def stage():
                with self.factory.begin() as db:
                    result = self.store.stage_moment(db, moment, token, {"clip": "clip.mp4"})
                    return result.moment_id if result else None

            with ThreadPoolExecutor() as pool:
                with self.factory.begin() as publisher:
                    publisher.get(self.Job, job, with_for_update=True)
                    with self.assertRaises(self.store.StageBusy):
                        pool.submit(stage).result(10)
                self.assertEqual(pool.submit(stage).result(10), moment)
        with self.factory() as db:
            self.assertEqual(db.get(self.Moment, moment).attempts, 1)

    def test_recovery_promotes_tail_and_finishes_manual_stop(self):
        job, owner = self.running()
        moment = self.add(job, owner, event=91, ready=False)
        with self.factory.begin() as db:
            self.assertFalse(self.store.mark_ready(db, job, owner, moment, max_duration=45))
            self.assertTrue(self.store.request_stop(db, job))
            self.assertTrue(self.store.renew_session(db, job, owner).stop_requested)
            db.flush()
            db.execute(update(self.Session).where(self.Session.job_id == job)
                       .values(lease_until=func.now() - timedelta(seconds=1)))
        with self.factory.begin() as db:
            self.assertEqual(self.store.recover(db, self.host), [job])
            self.assertEqual(db.get(self.Moment, moment).status, "ready")
        with self.factory.begin() as db:
            row = self.cut(db)
            token = row.claim_token
            db.flush()
            self.assertTrue(self.store.finish_moment(db, moment, token, outcome="skipped"))
        with self.factory.begin() as db:
            self.assertEqual(self.store.sweep_orphans(db), (1, True))
            self.assertEqual(db.get(self.Job, job).status, "done")
            self.assertEqual(db.get(self.Session, job).end_reason, "user_stop")

    def test_only_the_assigned_host_can_claim(self):
        job = self.make_job()
        with self.factory.begin() as db:
            self.assertEqual(self.store.claimable_jobs(db, "other"), [])
            self.assertIsNone(self.store.claim_session(db, job, "other"))
        self.assertIsNotNone(self.claim_session(job))

    def test_crashed_watcher_can_be_reclaimed_after_lease_expiry(self):
        job, old = self.running()
        self.assertIsNone(self.claim_session(job))
        with self.factory.begin() as db:
            db.execute(update(self.Session).where(self.Session.job_id == job)
                       .values(lease_until=func.now() - timedelta(seconds=1)))
        new = self.claim_session(job)
        self.assertIsNotNone(new)
        self.assertNotEqual(old, new)
        with self.factory.begin() as db:
            self.assertIsNone(self.store.renew_session(db, job, old, record_head_s=500))
            self.assertTrue(self.store.renew_session(db, job, new, record_head_s=80))
            self.assertEqual(db.get(self.Session, job).record_head_s, 100)

    def test_lost_watcher_skips_waiting_and_claimed_backlog(self):
        job, owner = self.running()
        cutting = self.add(job, owner, "cutting")
        with self.factory.begin() as db:
            self.assertEqual(self.cut(db).id, cutting)
        ready = self.add(job, owner, "ready")
        detected = self.add(job, owner, "detected", ready=False)
        with self.factory.begin() as db:
            db.execute(update(self.Session).where(self.Session.job_id == job)
                       .values(lease_until=func.now() - timedelta(minutes=31)))
        with self.factory.begin() as db:
            self.assertEqual(self.store.recover(db, self.host), [])
            self.assertEqual(db.get(self.Job, job).status, "error")
            self.assertIsNone(db.get(self.Reservation, self.host))
            for moment in (ready, detected, cutting):
                row = db.get(self.Moment, moment)
                self.assertEqual((row.status, row.reason), ("skipped", "watcher_lost"))

    def test_z_migration_round_trip_and_data_guard(self):
        self.make_job()
        denied = self.alembic("downgrade", BASE_REVISION, check=False)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("Cannot downgrade while stream jobs exist", denied.stderr)
        with self.engine.begin() as connection:
            connection.execute(text("DELETE FROM jobs WHERE kind = 'stream'"))
        self.alembic("downgrade", BASE_REVISION)
        self.assertFalse(inspect(self.engine).has_table("stream_moments"))
        self.alembic("upgrade", "head")
        self.assertTrue(inspect(self.engine).has_table("stream_moments"))
        self.alembic("check")


if __name__ == "__main__":
    unittest.main(verbosity=2)
