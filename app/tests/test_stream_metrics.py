"""Live metrics use the media clock and preserve the ordinary VOD dashboard."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "src")]

from rq.exceptions import NoSuchJobError
from sqlalchemy import delete, func, select

from obs import metrics, stream_metrics
from test_stream_store import StreamPostgresTestCase


class StreamMetricsTests(StreamPostgresTestCase):
    def setUp(self):
        super().setUp()
        with self.factory.begin() as db:
            db.execute(delete(self.Job))

    def test_metrics_use_distinct_clocks_and_do_not_pollute_vod(self):
        from settings import settings

        live = self.make_job()
        stale = self.make_job(bypass_host_cap=True)
        stopped = self.make_job(bypass_host_cap=True)
        vod = self.make_job(kind="run")
        live_token, stop_token = self.claim_session(live), self.claim_session(stopped)
        with self.factory.begin() as db:
            stamp = db.scalar(select(func.now()))
            self.store.renew_session(db, live, live_token, snapshot={
                "chat": "ok", "chat_gaps": 2, "capture_pause_reason": "disk_low",
            })
            # A restart with an older snapshot cannot reduce the stored total.
            self.store.renew_session(db, live, live_token, snapshot={
                "chat_gaps": 1, "capture_pause_reason": "disk_low",
            })
            row = db.get(self.Job, live)
            row.facts = {"stream": {"capture_origin_at": (stamp - timedelta(seconds=600)).timestamp()}}
            row.timings = {"elapsed": 9999, "stages": {"cut": [999]}}
            row.finished_at = stamp
            db.get(self.Job, stale).queued_at = stamp - timedelta(minutes=3)
            self.store.request_stop(db, stopped)
            db.get(self.Session, stopped).lease_until = stamp - timedelta(seconds=1)
            db.get(self.Session, stopped).heartbeat_at = stamp - timedelta(minutes=3)
            row = db.get(self.Job, vod)
            row.status, row.finished_at = "done", stamp
            row.timings = {"elapsed": 42, "stages": {"cut": [11]}}
            row.progress = {"chat_gaps": 999, "capture_pause_reason": "budget_exceeded"}

            def moment(job_id, candidate, event, published_age, ready_age, *, status="published", reason=None):
                db.add(self.Moment(job_id=job_id, candidate_id=candidate, event_s=event,
                    clip_start_s=event, clip_end_s=event + 10, score=1, status=status, reason=reason,
                    updated_at=stamp - timedelta(seconds=published_age),
                    ready_at=stamp - timedelta(seconds=ready_age), expires_at=stamp + timedelta(minutes=5)))

            moment(live, "first", 400, 10, 35)
            moment(live, "second", 500, 20, 60)
            moment(live, "outside-lag-window", 100, 1900, 1930)
            moment(live, "missed", 500, 3, 30, status="failed", reason="arbitrary_private_reason")
            moment(stopped, "manual-stop", 10, 3, 30, status="skipped", reason="stop_deadline")
            self.assertIsNotNone(stop_token)

        out = metrics._Writer()
        with (patch.object(settings, "database_url", self.url),
              patch("db.session_factory", return_value=self.factory)):
            metrics._jobs(out)
        rendered = out.text()
        for sample in (
            "peakclip_stream_sessions_active 3",
            "peakclip_stream_watcher_overdue 1",
            'peakclip_stream_capture_paused{reason="disk_low"} 1',
            'peakclip_stream_capture_paused{reason="budget_exceeded"} 0',
            "peakclip_stream_chat_gaps_total 2",
            'peakclip_stream_moments_total{status="published"} 3',
            'peakclip_stream_moments_skipped_total{reason="other"} 1',
            "peakclip_stream_clip_lag_seconds 184.5",
            "peakclip_stream_cut_lag_seconds 39.25",
            "peakclip_stream_clip_lag_samples 2",
            "peakclip_stream_outcomes_window 4",
            "peakclip_stream_skip_ratio 0.25",
            "peakclip_runs_window 1",
            'peakclip_stage_seconds_avg{stage="cut"} 11.0',
            "peakclip_run_seconds_avg 42.0",
            "peakclip_queue_wait_seconds 0.0",
        ):
            self.assertIn(sample + "\n", rendered)
        self.assertNotIn("arbitrary_private_reason", rendered)
        self.assertEqual(rendered.count("# TYPE peakclip_stream_capture_paused gauge"), 1)

    def test_confirmation_timestamp_stays_stable_across_reconciliation(self):
        from jobs.publication import _sync_moment

        live = self.make_job()
        with self.factory.begin() as db:
            stamp = db.scalar(select(func.now()))
            moment = self.Moment(job_id=live, candidate_id="fixture", event_s=10,
                                 clip_start_s=5, clip_end_s=15, score=1, status="staged",
                                 expires_at=stamp + timedelta(minutes=5),
                                 updated_at=stamp - timedelta(seconds=10))
            db.add(moment)
            db.flush()
            item = SimpleNamespace(job_id=live, moment_id=moment.id, state="published")
            _sync_moment(db, item)
            db.refresh(moment)
            published_at = moment.updated_at
            self.assertGreaterEqual(published_at, stamp)
            _sync_moment(db, item)
            db.refresh(moment)
            self.assertEqual(moment.updated_at, published_at)


class DrainMetricsTests(unittest.TestCase):
    def test_uses_first_real_queued_entry_and_tolerates_naive_rq_dates(self):
        stamp = datetime(2026, 11, 21, tzinfo=timezone.utc)
        def fetch(key, **_):
            if key == "stale":
                raise NoSuchJobError(key)
            if key == "moved":
                return SimpleNamespace(origin="gpu", enqueued_at=stamp)
            return SimpleNamespace(origin="stream",
                enqueued_at=(stamp - timedelta(seconds=12)).replace(tzinfo=None))

        queue = SimpleNamespace(name="stream", connection=None, serializer=None,
            get_job_ids=lambda *_: ["stale", "moved", "job"], job_class=SimpleNamespace(fetch=fetch))
        self.assertEqual(stream_metrics.drain_wait_seconds(queue, now=stamp), 12)
        self.assertEqual(stream_metrics.drain_wait_seconds(
            SimpleNamespace(get_job_ids=lambda *_: []), now=stamp), 0)


if __name__ == "__main__":
    unittest.main()
