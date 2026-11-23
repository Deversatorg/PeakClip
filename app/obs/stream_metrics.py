"""Live metrics derived from retained Postgres rows and the shared RQ queue."""
from datetime import datetime, timezone

from rq.exceptions import NoSuchJobError
from sqlalchemy import text as sql

from jobs.stream_status import CAPTURE_PAUSE_REASONS

STATUSES = ("detected", "ready", "cutting", "staged", "published", "skipped", "failed")
SKIP_REASONS = frozenset({
    "aborted", "advertisement", "attempts_exhausted", "event_outside_window",
    "moment_expired", "publication_skipped", "queue_limit", "stop_deadline",
    "watcher_lost", "window_gap", "window_too_short",
})


def drain_wait_seconds(queue, *, now=None):
    """Age of the oldest queued drain, skipping stale Redis entries."""
    now = now or datetime.now(timezone.utc)
    for job_id in queue.get_job_ids(0, 16):
        # Queue.fetch_job() removes missing IDs. Scraping metrics only reads Redis.
        try:
            job = queue.job_class.fetch(job_id, connection=queue.connection, serializer=queue.serializer)
        except NoSuchJobError:
            continue
        if job.origin != queue.name or job.enqueued_at is None:
            continue
        entered = job.enqueued_at
        if entered.tzinfo is None:
            entered = entered.replace(tzinfo=timezone.utc)
        return max(0.0, (now - entered).total_seconds())
    return 0.0


def render_stream(out, db):
    active, stale, low, budget, gaps = db.execute(sql("""
        SELECT count(*) FILTER (WHERE j.status IN ('queued','running','publishing')),
               count(*) FILTER (WHERE recording
                                AND (s.lease_until IS NULL OR s.lease_until <= now())
                                AND coalesce(s.heartbeat_at, j.queued_at) <= now() - interval '2 minutes'),
               count(*) FILTER (WHERE recording AND s.lease_until > now()
                                AND j.progress->>'capture_pause_reason' = 'disk_low'),
               count(*) FILTER (WHERE recording AND s.lease_until > now()
                                AND j.progress->>'capture_pause_reason' = 'budget_exceeded'),
               coalesce(sum(CASE WHEN jsonb_typeof(j.progress->'chat_gaps') = 'number'
                                 THEN (j.progress->>'chat_gaps')::bigint END), 0)
        FROM stream_sessions s JOIN jobs j ON j.id = s.job_id
        CROSS JOIN LATERAL (
            SELECT j.status IN ('queued','running') AND s.stop_requested_at IS NULL
                   AND s.record_end_s IS NULL AS recording
        ) AS state
        WHERE j.kind = 'stream'
    """)).one()
    out.gauge("peakclip_stream_sessions_active", active, "Незавершённые лайв-сессии")
    out.gauge("peakclip_stream_watcher_overdue", stale, "Сессии записи с просроченной арендой")
    for reason, count in zip(CAPTURE_PAUSE_REASONS, (low, budget), strict=True):
        out.gauge("peakclip_stream_capture_paused", count,
                  "Сессии с паузой записи по последнему heartbeat", reason=reason)
    out.gauge("peakclip_stream_chat_gaps_total", int(gaps),
              "Разрывы чата по сохранённым лайв-сессиям")

    counts = dict.fromkeys(STATUSES, 0)
    skipped = dict.fromkeys(sorted(SKIP_REASONS | {"other"}), 0)
    for status, reason, count in db.execute(sql("""
        SELECT m.status, m.reason, count(*)
        FROM stream_moments m JOIN jobs j ON j.id = m.job_id
        WHERE j.kind = 'stream'
        GROUP BY m.status, m.reason
    """)):
        counts[status] += count
        if status in ("skipped", "failed"):
            skipped[reason if reason in SKIP_REASONS else "other"] += count
    for status, count in counts.items():
        out.gauge("peakclip_stream_moments_total", count,
                  "Сохранённые лайв-моменты по текущему состоянию", status=status)
    for reason, count in skipped.items():
        out.gauge("peakclip_stream_moments_skipped_total", count,
                  "Пропущенные и неудачные моменты по сохранённым лайв-сессиям", reason=reason)

    # updated_at records confirmation while status is published. Anchor the
    # media timestamp to the same UTC timeline before computing event lag.
    clip, cut, samples, published, missed = db.execute(sql("""
        WITH recent AS (
            SELECT m.status, m.updated_at, s.end_reason, coalesce(m.reason, '') AS reason,
                   CASE WHEN m.status = 'published'
                         AND jsonb_typeof(j.facts->'stream'->'capture_origin_at') = 'number'
                        THEN extract(epoch FROM m.updated_at) -
                             ((j.facts->'stream'->>'capture_origin_at')::double precision + m.event_s)
                   END AS clip_lag,
                   CASE WHEN m.status = 'published' AND m.ready_at <= m.updated_at
                        THEN extract(epoch FROM m.updated_at - m.ready_at)
                   END AS cut_lag
            FROM stream_moments m
            JOIN stream_sessions s ON s.job_id = m.job_id
            JOIN jobs j ON j.id = m.job_id
            WHERE j.kind = 'stream' AND m.updated_at > now() - interval '1 hour'
              AND m.status IN ('published','skipped','failed')
        )
        SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY clip_lag)
                        FILTER (WHERE updated_at > now() - interval '30 minutes' AND clip_lag >= 0),
               percentile_cont(0.95) WITHIN GROUP (ORDER BY cut_lag)
                        FILTER (WHERE updated_at > now() - interval '30 minutes'),
               count(*) FILTER (WHERE updated_at > now() - interval '30 minutes' AND clip_lag >= 0),
               count(*) FILTER (WHERE status = 'published'),
               count(*) FILTER (WHERE status IN ('skipped','failed') AND reason <> 'aborted'
                              AND NOT (coalesce(end_reason, '') = 'user_stop'
                                       AND reason IN ('stop_deadline','event_outside_window')))
        FROM recent
    """)).one()
    if clip is not None:
        out.gauge("peakclip_stream_clip_lag_seconds", round(float(clip), 3),
                  "p95 от времени события в видео до подтверждения публикации за 30 минут")
    if cut is not None:
        out.gauge("peakclip_stream_cut_lag_seconds", round(float(cut), 3),
                  "p95 от готовности буфера до подтверждения публикации за 30 минут")
    out.gauge("peakclip_stream_clip_lag_samples", samples, "Опубликованные клипы с измеримым лагом за 30 минут")
    out.gauge("peakclip_stream_outcomes_window", published + missed, "Исходы лайв-моментов за час для алерта")
    out.gauge("peakclip_stream_skip_ratio", missed / (published + missed) if published + missed else 0,
              "Доля пропусков среди лайв-исходов за час без ручной отмены")
