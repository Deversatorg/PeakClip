"""Safe telemetry and archive metadata for live jobs."""
import math
import re
from urllib.parse import urlsplit

from sqlalchemy import func, or_, select

import sources
from models import Job, StreamMoment, StreamSession

TERMINAL = ("done", "error", "cancelled")
HEALTH = ("ok", "reconnecting", "offline")
CAPTURE_PAUSE_REASONS = ("disk_low", "budget_exceeded")


def chat_gap_count(value):
    return value if type(value) is int and 0 <= value <= 2**31 - 1 else 0


def deletion_requested(job):
    return job.kind == "stream" and (job.facts or {}).get("stream_delete_requested") is True


def visible_job():
    return or_(Job.kind != "stream", Job.facts["stream_delete_requested"].as_boolean().is_not(True))


def _numeric(value):
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return value
    return None


def _key(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) else None


def _archive_url(job, value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value)
        clean = sources.normalize(parsed._replace(query="", fragment="").geturl(), job.platform)
    except ValueError:
        return None
    if job.platform == "kick" and urlsplit(clean).path.split("/")[1] != urlsplit(job.source_url).path.strip("/"):
        return None
    return clean if job.platform in ("kick", "twitch") else None


def record_source(job, source, origin=None):
    if source is None or not _key(source.broadcast_id):
        return
    facts = dict(job.facts or {})
    data = dict(facts.get("stream") or {})
    if data.get("broadcast_id") not in (None, source.broadcast_id):
        return
    data["broadcast_id"] = source.broadcast_id
    if (started := _numeric(source.started_at)) is not None:
        data["broadcast_started_at"] = started
    if (anchor := _numeric(origin)) is not None:
        data["capture_origin_at"] = anchor
    if archive := _archive_url(job, source.archive_url):
        data["archive_url"] = archive
    facts["stream"] = data
    job.facts = facts


def add_archive(job, broadcast_id, url):
    facts = dict(job.facts or {})
    data = dict(facts.get("stream") or {})
    if data.get("broadcast_id") == broadcast_id and (archive := _archive_url(job, url)):
        data["archive_url"] = archive
        job.facts = {**facts, "stream": data}


def _quality(value):
    if not isinstance(value, dict):
        return None
    width, height = _numeric(value.get("width")), _numeric(value.get("height"))
    reason = value.get("reason")
    if not width or not height or reason not in ("full_hd", "no_eligible_1080p"):
        return None
    return {"width": width, "height": height, "fps": _numeric(value.get("fps")),
            "bitrate": _numeric(value.get("bitrate")), "codec": "h264", "reason": reason}


def telemetry(value):
    """Only counters, known states and rendition metadata cross the API boundary."""
    value = value if isinstance(value, dict) else {}
    return {
        "elapsed_s": _numeric(value.get("elapsed_s")) or 0,
        "broadcast_elapsed_s": _numeric(value.get("broadcast_elapsed_s")),
        "messages_per_minute": _numeric(value.get("messages_per_minute")) or 0,
        "source": value["source"] if value.get("source") in HEALTH else "reconnecting",
        "chat": value["chat"] if value.get("chat") in HEALTH else "reconnecting",
        "disk_low": value.get("disk_low") is True,
        "quality": _quality(value.get("quality")),
    }


def stage(job, session):
    if job.status in TERMINAL:
        return "done"
    if job.status == "publishing" or (session is not None and session.stop_requested_at is not None):
        return "finishing"
    return "watching"


def _archive(job):
    facts = (job.facts or {}).get("stream") or {}
    link = _archive_url(job, facts.get("archive_url"))
    if not link:
        return None
    started = _numeric(facts.get("broadcast_started_at"))
    origin = _numeric(facts.get("capture_origin_at"))
    return {"url": link, "broadcast_id": _key(facts.get("broadcast_id")),
            "capture_offset_s": round(origin - started, 3)
            if started is not None and origin is not None and origin >= started else None}


def public_progress(db, job):
    session = db.get(StreamSession, job.id)
    current = telemetry(job.progress)
    current.update(stage=stage(job, session), recorded_s=session.record_head_s if session else 0)
    if current["stage"] == "done":
        current["end_reason"] = _key(session.end_reason) if session else None
        current["archive"] = _archive(job)
        current.update(source="offline", chat="offline", disk_low=False)
    counts = {"found": 0, "waiting": 0, "cutting": 0, "publishing": 0, "ready": 0, "skipped": 0}
    status_groups = {"detected": "waiting", "ready": "waiting", "cutting": "cutting",
                     "staged": "publishing", "published": "ready", "skipped": "skipped",
                     "failed": "skipped"}
    reasons = {}
    for status, reason, count in db.execute(
        select(StreamMoment.status, StreamMoment.reason, func.count()).where(
            StreamMoment.job_id == job.id).group_by(StreamMoment.status, StreamMoment.reason)
    ):
        counts["found"] += count
        counts[status_groups[status]] += count
        if status in ("skipped", "failed"):
            code = _key(reason) or "unspecified"
            reasons[code] = reasons.get(code, 0) + count
    current["moments"] = {**counts, "skip_reasons": reasons}
    return current
