"""Additive contracts; all times are absolute seconds in the source video.

Legacy candidate dictionaries remain the input to the trained ranker. Contracts
live on clip records, not in the model feature dictionary. Renderers may consume
an explicit final window, but must never promote a timing proposal implicitly.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math

SCHEMA_VERSION = "clip-contract-v1"


def window(start, end):
    if isinstance(start, bool) or isinstance(end, bool):
        raise ValueError("Bounds must be numbers, not booleans")
    start, end = float(start), float(end)
    if not all(math.isfinite(v) for v in (start, end)) or start < 0 or end <= start:
        raise ValueError("Bounds require finite 0 <= start < end")
    return {"start": start, "end": end}


def moment(candidate, source_url, *, source_metadata=None):
    """Describe event identity without copying/changing model features."""

    event = candidate.get("event_seconds", candidate.get("event_sec"))
    if event is None and candidate.get("time"):
        event = 0.0
        for part in candidate["time"].split(":"):
            event = event * 60 + float(part)
    if event is None:
        raise ValueError("Moment requires event_seconds")
    event = float(event)
    if not math.isfinite(event) or event < 0:
        raise ValueError("Invalid event_seconds")
    if source_metadata is not None:
        platform = source_metadata.get("platform") or "unknown"
        source_id = str(source_metadata.get("broadcast_id") or candidate.get("vod_id") or "")
    else:
        from urllib.parse import urlsplit
        from utils import extract_vod_id

        host = (urlsplit(source_url).hostname or "").lower()
        platform = ("kick" if host in {"kick.com", "www.kick.com"} else
                    "twitch" if host == "twitch.tv" or host.endswith(".twitch.tv")
                    else "youtube" if host in {"youtu.be", "youtube.com"}
                    or host.endswith(".youtube.com") else "unknown")
        source_id = extract_vod_id(source_url)
    return {"schema_version": SCHEMA_VERSION, "platform": platform,
            "source_id": source_id,
            "candidate_id": candidate.get("candidate_id", ""),
            "event_seconds": event}


def with_final_window(candidate, start, end, *, source="manual", parent_version_id=None):
    """Return a copy. Original candidate, ML features and proposals stay intact."""
    result = deepcopy(candidate)
    result["final_window"] = {**window(start, end), "source": source,
                              "parent_version_id": parent_version_id}
    return result


def final_window(candidate, max_duration):
    value = candidate.get("final_window")
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("final_window must be an object")
    bounds = window(value["start"], value["end"])
    if bounds["end"] - bounds["start"] > max_duration + 1e-6:
        raise ValueError("Final window exceeds max_duration; explicit change required")
    duration = candidate.get("vod_duration")
    if duration is not None and bounds["end"] > float(duration) + 1e-6:
        raise ValueError("Final window exceeds source duration")
    return {**bounds, "source": value.get("source", "manual"),
            "parent_version_id": value.get("parent_version_id")}


def clip_version(candidate, source_url, requested, rendered, *, boundary_source,
                 settings, verification="unverified", measured_duration=None, source_metadata=None):
    """Version identity excludes filenames and never claims inferred times measured.

    `rendered` is the window passed to the encoder. A probed duration alone does
    not prove absolute source alignment; verification explicitly says what was
    checked. IDs identify a recipe, not an ownership/security boundary.
    """
    identity = moment(candidate, source_url, source_metadata=source_metadata)
    payload = {"schema_version": SCHEMA_VERSION, "moment": identity,
               "requested_window": window(**requested),
               "render_window": window(**rendered),
               "boundary_source": boundary_source, "settings": deepcopy(settings),
               "parent_version_id": (candidate.get("final_window") or {}).get("parent_version_id")}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                      allow_nan=False).encode()).hexdigest()[:24]
    return {**payload, "version_id": digest, "verification": verification,
            "measured_duration": measured_duration}


def save_version(output_dir, version):
    """Persist recipe separately from legacy CSV and dataset; atomic JSON write."""
    import os
    import tempfile

    path = os.path.join(output_dir, f"clip-version-{version['version_id']}.json")
    fd, temporary = tempfile.mkstemp(prefix='.clip-version-', suffix='.tmp', dir=output_dir)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(version, handle, ensure_ascii=False, allow_nan=False, indent=2)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    return os.path.basename(path)


PRE_ROLL = 25
POST_ROLL = 15


def highlight_buffer_window(event, start, end, max_duration, *,
                            pre_roll=PRE_ROLL, post_roll=POST_ROLL):
    """Media needed on either side of a highlight for phrase snapping."""
    return max(0, min(event - pre_roll, start - 10)), max(event + max_duration, end) + post_roll
