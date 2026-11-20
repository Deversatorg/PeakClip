"""PostgreSQL, Redis DB 15 and MinIO integration for the live GPU drain."""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import main, skipUnless
from unittest.mock import AsyncMock, patch

from sqlalchemy import delete, func, select, update

from test_stream_hls import fragments, times
from test_stream_store import SOURCE_URL, StreamPostgresTestCase

REDIS_URL = os.environ.get("PEAKCLIP_REDIS_URL", "")
MINIO = os.environ.get("PEAKCLIP_TEST_STORAGE_ENDPOINT", "")


@skipUnless(SOURCE_URL and REDIS_URL.rstrip("/").endswith("/15"), "needs PostgreSQL and Redis DB 15")
class StreamCutTests(StreamPostgresTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        fixture = Path(temp.name)
        fragments(fixture, "synthetic", "mpegts", duration=62)
        cls.segments = [(fixture / f"synthetic{i}.ts").read_bytes() for i in range(31)]

    def setUp(self):
        super().setUp()
        # The publisher picks work globally. A staged fixture from an earlier
        # test must not survive after that fixture's files are torn down.
        with self.factory.begin() as db:
            db.execute(delete(self.User))
        import blobs
        import db
        from jobs import bus, publication, queue, stream_cut
        from settings import settings

        self.cut_job, self.publication = stream_cut, publication
        self.redis = bus.raw_client()
        self.stream_queue = "stream-test-" + self.host
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name)
        for target, fields in (
            (settings, {"database_url": self.url, "stream_host_id": self.host,
                        "min_free_disk_gib": 0, "stream_cut_reserve_mib": 16}),
            (stream_cut, {"OUTPUT_DIR": str(self.output), "LEASE_POLL": .03}),
            (publication, {"OUTPUT_DIR": str(self.output)}),
            (queue, {"STREAM_QUEUE": self.stream_queue}),
        ):
            patcher = patch.multiple(target, **fields)
            patcher.start()
            self.addCleanup(patcher.stop)
        db.reset()
        blobs.reset()
        self.addCleanup(db.reset)
        self.addCleanup(blobs.reset)
        self.addCleanup(self.redis.delete, stream_cut._signal_key(self.host))

    def prepare(self, *, candidate=True):
        from stream.segments import SegmentKey, SegmentStore

        job, token = self.running()
        with self.factory.begin() as db:
            db.get(self.Job, job).params = {
                "max_duration": 20, "use_asr": False, "auto_title": False,
                "vertical": "off", "subtitles": False, "resolution": "720p",
            }
        spool = SegmentStore(self.store.stream_directory(job) / "ring", "fixture")
        with spool.batch_index():
            for i, data in enumerate(self.segments):
                with spool.stage(len(data)) as file:
                    file.write(data)
                    spool.commit(file, SegmentKey("fixture", 0, i), i * 2, (i + 1) * 2, 0)
        mid = self.add(job, token) if candidate else None
        if mid:
            spool.pin(str(mid), 0, 55)
        return job, token, mid, spool

    def pending(self, moment, state, *, reason=None, attempts=None):
        with self.factory() as db:
            row = db.get(self.Moment, moment)
            self.assertEqual(row.status, state)
            if reason is not None:
                self.assertEqual(row.reason, reason)
            if attempts is not None:
                self.assertEqual(row.attempts, attempts)
            self.assertIsNone(db.get(self.Reservation, self.host))

    def assert_attempts_removed(self, job):
        self.assertFalse(list(self.store.stream_directory(job).glob("cut-*-*")))

    def bucket(self):
        import blobs
        from settings import settings

        if not MINIO:
            self.skipTest("needs the dev MinIO endpoint")
        name = "peakclip-stream-test-" + uuid.uuid4().hex[:16]
        patcher = patch.multiple(settings, storage_bucket=name, storage_endpoint=MINIO,
                                storage_access_key=os.environ["PEAKCLIP_TEST_STORAGE_KEY"],
                                storage_secret_key=os.environ["PEAKCLIP_TEST_STORAGE_SECRET"])
        patcher.start()
        self.addCleanup(patcher.stop)
        blobs.reset()
        blobs.ensure_bucket()

        def remove_bucket():
            blobs.delete_prefix("")
            blobs.client().delete_bucket(Bucket=name)

        self.addCleanup(remove_bucket)
        return name

    def publish_ready(self):
        from obs import journal

        with patch.object(journal, "event", wraps=journal.event) as events:
            self.assertTrue(self.publication.run_once())
        failures = [entry.kwargs for entry in events.call_args_list
                    if entry.args == ("publication_attempt_failed",)]
        self.assertEqual(failures, [])

    def test_ready_to_drain_to_minio_then_finalize(self):
        import blobs
        from models import Clip, PublicationItem

        bucket = self.bucket()
        job, token, moment, _ = self.prepare()
        self.assertEqual(self.cut_job.run_drain(self.host), 1)
        self.pending(moment, "staged", attempts=1)
        self.assert_attempts_removed(job)
        with self.factory() as db:
            item = db.scalar(select(PublicationItem).where(PublicationItem.moment_id == moment))
            source = self.output / str(job) / item.source_name
            self.assertAlmostEqual(times(source)[1], 20, delta=.2)
        self.publish_ready()
        self.pending(moment, "published")
        with self.factory.begin() as db:
            obj = db.scalar(select(Clip).where(Clip.job_id == job, Clip.kind == "horizontal"))
            self.assertGreater(blobs.client().head_object(Bucket=bucket, Key=obj.storage_key)["ContentLength"], 0)
            self.assertTrue(self.store.request_stop(db, job))
            self.assertTrue(self.store.finish_recording(db, job, token, record_head_s=100))
            self.assertTrue(self.store.release_session(db, job, token))
            self.store.recover(db, self.host)
        self.publication.finalize(job)
        with self.factory() as db:
            self.assertEqual(db.get(self.Job, job).status, "done")

    def test_short_window_skip_and_three_exceptions(self):
        job, _, moment, _ = self.prepare()
        with patch.object(self.cut_job, "_render", return_value={
            "status": "skipped", "reason": "window_too_short",
        }):
            self.assertEqual(self.cut_job.run_drain(self.host), 1)
        self.pending(moment, "skipped", reason="window_too_short", attempts=1)
        self.assert_attempts_removed(job)
        other_job, _, other, _ = self.prepare_with_fresh_host()
        with (patch.object(self.cut_job, "_render", side_effect=RuntimeError("test")),
              patch.object(self.cut_job, "signal_drain")):
            for _ in range(3):
                self.assertEqual(self.cut_job.run_drain(self.host), 1)
        self.pending(other, "failed", reason="attempts_exhausted", attempts=3)
        self.assert_attempts_removed(other_job)

    def prepare_with_fresh_host(self):
        from settings import settings
        self.host = uuid.uuid4().hex
        settings.stream_host_id = self.host
        return self.prepare()

    def test_drain_retries_staging_while_the_publisher_holds_job(self):
        job, _, moment, _ = self.prepare()
        rendering, proceed, contention = threading.Event(), threading.Event(), threading.Event()
        stage = self.store.stage_moment

        def render(cut, folder, _):
            rendering.set()
            if not proceed.wait(12):
                raise TimeoutError("fixture did not let the render finish")
            (folder / "sample.mp4").write_bytes(b"retained output")
            return {"clip": "sample.mp4"}

        def retry(*args, **kwargs):
            try:
                return stage(*args, **kwargs)
            except self.store.StageBusy:
                contention.set()
                raise

        with (patch.object(self.cut_job, "_render", side_effect=render) as cut,
              patch.object(self.store, "stage_moment", side_effect=retry),
              ThreadPoolExecutor() as pool):
            run = pool.submit(self.cut_job.run_drain, self.host)
            try:
                self.assertTrue(rendering.wait(10))
                with self.factory.begin() as publisher:
                    publisher.get(self.Job, job, with_for_update=True)
                    proceed.set()
                    self.assertTrue(contention.wait(10))
            finally:
                proceed.set()
            self.assertEqual(run.result(15), 1)
            cut.assert_called_once()
        self.pending(moment, "staged", attempts=1)
        self.assert_attempts_removed(job)

    def test_disk_low_keeps_ready_and_attempts(self):
        job, _, moment, _ = self.prepare()
        with (patch.object(self.cut_job, "_available_bytes", return_value=0),
              patch.object(self.cut_job, "signal_drain") as signal):
            self.assertEqual(self.cut_job.run_drain(self.host), 0)
            signal.assert_not_called()
        self.pending(moment, "ready", attempts=0)
        self.assert_attempts_removed(job)

    def test_abort_and_stop_deadline_interrupt_render(self):
        import progress

        for reason in ("aborted", "stop_deadline"):
            job, _, moment, _ = self.prepare_with_fresh_host()
            entered = threading.Event()

            def cut(*_):
                entered.set()
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    progress.check_cancelled()
                    time.sleep(.02)
                raise AssertionError("cut was not cancelled by its lease")

            with (patch.object(self.cut_job, "_render", side_effect=cut),
                  ThreadPoolExecutor(max_workers=1) as pool):
                result = pool.submit(self.cut_job.run_drain, self.host)
                self.assertTrue(entered.wait(10))
                with self.factory.begin() as db:
                    if reason == "aborted":
                        db.get(self.Moment, moment).abort = True
                    else:
                        db.execute(update(self.Session).where(self.Session.job_id == job).values(
                            stop_requested_at=func.now() - self.store.finalize_limit()
                        ))
                self.assertEqual(result.result(18), 1)
            self.pending(moment, "skipped", reason=reason, attempts=1)
            self.assert_attempts_removed(job)

    def test_competing_drains_share_one_reservation(self):
        _, _, moment, _ = self.prepare()
        entered, release = threading.Event(), threading.Event()

        def cut(*_):
            entered.set()
            if not release.wait(15):
                raise TimeoutError("test did not release cut")
            return {"status": "skipped", "reason": "window_too_short"}

        with (patch.object(self.cut_job, "_render", side_effect=cut),
              ThreadPoolExecutor(max_workers=2) as pool):
            first = pool.submit(self.cut_job.run_drain, self.host)
            try:
                self.assertTrue(entered.wait(10))
                self.assertEqual(pool.submit(self.cut_job.run_drain, self.host).result(10), 0)
                with self.factory() as db:
                    self.assertEqual(db.get(self.Reservation, self.host).moment_id, moment)
            finally:
                release.set()
            self.assertEqual(first.result(15), 1)
        self.pending(moment, "skipped", attempts=1)

    def rq_job(self):
        from rq import Queue
        from rq.job import Job

        target = Queue(self.stream_queue, connection=self.redis)
        job_id = self.redis.lpop(target.key)
        self.assertIsNotNone(job_id)
        job = Job.fetch(job_id.decode(), connection=self.redis)
        self.addCleanup(job.delete)
        return job

    def test_recovery_replaces_a_signal_whose_queue_entry_was_lost(self):
        target = "rq:queue:" + self.stream_queue
        self.addCleanup(self.redis.delete, target)
        self.assertTrue(self.cut_job.signal_drain(self.host))
        previous = self.rq_job()
        self.assertTrue(self.cut_job.signal_drain(self.host))
        recovered = self.rq_job()
        self.assertNotEqual(previous.id, recovered.id)
        self.cut_job._consume_signal(self.host, previous.id, self.redis)
        self.assertEqual(self.redis.get(self.cut_job._signal_key(self.host)), recovered.id.encode())

    def test_reap_stale_attempts_leaves_the_current_writer_alone(self):
        from stream.segments import local_owner

        old = self.output / f"cut-{uuid.uuid4().hex}-dead"
        live = self.output / f"cut-{uuid.uuid4().hex}-live"
        old.mkdir()
        (old / "leftover").write_bytes(b"partial render")
        past = time.time() - self.store.LEASE.total_seconds() - 1
        os.utime(old, (past, past))
        with local_owner(live, self.cut_job.ATTEMPT_LOCK) as acquired:
            self.assertTrue(acquired)
            os.utime(live, (past, past))
            self.cut_job.reap_attempts(self.output)
            self.assertFalse(old.exists())
            self.assertTrue(live.exists())

    def test_signal_coalesces_and_ready_during_cut_runs_without_recovery(self):
        job, token, first, _ = self.prepare()
        self.addCleanup(self.redis.delete, "rq:queue:" + self.stream_queue)
        self.assertTrue(self.cut_job.signal_drain(self.host))
        self.assertFalse(self.cut_job.signal_drain(self.host))
        rendered = []
        second = None

        def cut(cut, *_):
            nonlocal second
            rendered.append(cut.moment_id)
            if cut.moment_id == first:
                second = self.add(job, token, "next")
                self.assertTrue(self.cut_job.signal_drain(self.host))
                self.assertFalse(self.cut_job.signal_drain(self.host))
            return {"status": "skipped", "reason": "window_too_short"}

        with (patch.object(self.cut_job, "_render", side_effect=cut),
              patch.object(self.cut_job, "_competing_jobs", return_value=True)):
            self.assertEqual(self.rq_job().perform(), 1)
            self.assertEqual(self.rq_job().perform(), 1)
        self.assertEqual(rendered, [first, second])
        self.assertFalse(self.redis.exists(self.cut_job._signal_key(self.host)))
        self.assert_attempts_removed(job)


    def test_loopback_watcher_rq_publisher_and_manual_stop(self):
        import blobs
        import stream_watcher
        from models import Clip
        from test_stream_watcher import WatcherTests

        bucket = self.bucket()
        job = self.make_job()
        token = self.claim_session(job)
        params = {"max_duration": 5, "use_asr": False, "auto_title": False,
                  "vertical": "off", "subtitles": False, "resolution": "720p"}
        self.addCleanup(self.redis.delete, "rq:queue:" + self.stream_queue)
        with self.factory.begin() as db:
            db.get(self.Job, job).params = params

        async def scenario():
            class Bridge:
                ready = asyncio.Event()
                rows = {}
                end_reason = None
                released = False

                async def call(bridge, operation, *args, **kwargs):
                    result = await asyncio.to_thread(self.cut_job._db, operation, *args, **kwargs)
                    if operation is self.store.mark_ready and result:
                        def get_row():
                            with self.factory() as db:
                                return db.get(self.Moment, args[-1])
                        row = await asyncio.to_thread(get_row)
                        bridge.rows[row.id] = row
                    elif operation is self.store.finish_recording and result:
                        bridge.end_reason = kwargs["reason"]
                    elif operation is self.store.release_session and result:
                        bridge.released = True
                    return result

            bridge = Bridge()

            async def signal():
                self.assertTrue(await asyncio.to_thread(self.cut_job.signal_drain, self.host))
                bridge.ready.set()

            folder = self.store.stream_directory(job)
            folder.mkdir(parents=True)
            self.rec = stream_watcher.Recording(job, token, time.time(), params, folder,
                                                asyncio.Event(), db=bridge.call, on_ready=signal)

            async def drain_publish_stop():
                self.assertEqual(await asyncio.to_thread(self.rq_job().perform), 1)
                mid, = bridge.rows
                self.pending(mid, "staged")
                await asyncio.to_thread(self.publish_ready)
                self.pending(mid, "published")
                self.assertTrue(await asyncio.to_thread(self.cut_job._db, self.store.request_stop, job))

            # Reuse the real fake HTTP and fake IRC servers from the watcher test.
            original_db, self.db = getattr(self, "db", None), bridge
            try:
                await WatcherTests.exercise_loopback(self, when_ready=drain_publish_stop,
                                                     stop_requested=True)
            finally:
                self.db = original_db
            await asyncio.to_thread(self.cut_job._db, self.store.recover, self.host)
            self.assertTrue(await asyncio.to_thread(self.publication.finalize, job))
            await asyncio.to_thread(stream_watcher._reap, folder, {})
            self.assertFalse(list(folder.glob("ring/pieces/*")))
            self.assertFalse((folder / "ring" / "index.json").exists())
            self.assertFalse((folder / "detector.json").exists())
            self.assert_attempts_removed(job)
            with self.factory() as db:
                self.assertEqual(db.get(self.Job, job).status, "done")
                clip = db.scalar(select(Clip).where(Clip.job_id == job, Clip.kind == "horizontal"))
                self.assertGreater(blobs.client().head_object(Bucket=bucket, Key=clip.storage_key)["ContentLength"], 0)

        asyncio.run(scenario())


    @skipUnless(sys.platform.startswith("linux"), "requires SIGKILL")
    def test_killed_watcher_restores_recording_on_the_same_host(self):
        import select as fd_wait

        import stream_watcher
        from stream.chat import LiveSource

        job = self.make_job()
        folder = self.store.stream_directory(job)
        app = Path(__file__).resolve().parents[1]
        script = """
import sys, time
from pathlib import Path
import stream_watcher as w
from stream.detector import StreamDetector
from stream.segments import SegmentKey, SegmentStore
job, token, platform, url, started, params = w._db_call(w._claim, sys.argv[1])
folder = w.stream_store.stream_directory(job)
with w._local_owner(folder) as acquired:
    assert acquired
    t0 = time.time() - 40
    w._json_write(folder / 'recording.json', {'broadcast_id': 'fixture', 't0': t0})
    store = SegmentStore(folder / 'ring', 'fixture')
    store.gap(SegmentKey('fixture', 0, 1), 0, 5, 0, 'advertisement')
    detector = StreamDetector('fixture', connected=True)
    detector.advance(20)
    w._json_write(folder / 'detector.json', {'detector': detector.snapshot(), 'candidates': []})
    w._db_call(w.stream_store.renew_session, job, token, record_head_s=5)
    print('watcher-ready', flush=True)
    time.sleep(120)
"""
        env = dict(os.environ, PEAKCLIP_DATABASE_URL=self.url, PEAKCLIP_OUTPUT_DIR=str(self.output))
        with subprocess.Popen([sys.executable, "-c", script, self.host], cwd=app, env=env,
                              text=True, stdout=subprocess.PIPE) as child:
            try:
                readable, _, _ = fd_wait.select([child.stdout], [], [], 30)
                self.assertTrue(readable)
                self.assertEqual(child.stdout.readline().strip(), "watcher-ready")
            finally:
                child.kill()
                child.wait(timeout=10)
        self.assertIsNone(self.claim_session(job))
        with self.factory.begin() as db:
            old = db.get(self.Session, job).owner_token
            db.execute(update(self.Session).where(self.Session.job_id == job)
                       .values(lease_until=func.now() - self.store.LEASE))
        claim = stream_watcher._db_call(stream_watcher._claim, self.host)
        self.assertIsNotNone(claim)
        self.assertNotEqual(claim[1], old)

        async def resume():
            rec = stream_watcher.Recording(job, claim[1], claim[4], claim[5], folder, asyncio.Event())
            rec._run_media = AsyncMock(return_value="shutdown")
            lookup = AsyncMock(return_value=LiveSource("fixture", "https://unused.test/playlist"))
            self.assertEqual(await rec.run(lookup, lambda _: None, None), "shutdown")
            rec._run_media.assert_awaited_once()
            self.assertEqual(rec.store.durable_head, 5)
            self.assertGreaterEqual(rec.detector.clock, 40)
            self.assertFalse(rec.detector.connected)
            await rec.close("shutdown")

        asyncio.run(resume())


if __name__ == "__main__":
    main(verbosity=2)
