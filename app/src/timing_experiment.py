"""Pure helpers for the frozen, blind timing A/B experiment."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urljoin

EXPERIMENT_VERSION = "timing-ab-v1"
ERROR_CATEGORIES = (
    "setup_lost", "event_missing", "ending_cut", "excess_dead_time",
)


def parse_hls_media_playlist(text, base_url):
    """Parse the small HLS subset used by Twitch VOD media playlists."""
    segments = []
    cursor = 0.0
    duration = None
    init_url = None
    for raw_line in str(text).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-MAP"):
            match = re.search(r'URI=(?:"([^"]+)"|([^,]+))', line)
            if not match:
                raise ValueError("Invalid HLS init segment")
            init_url = urljoin(base_url, match.group(1) or match.group(2))
            continue
        if line.startswith("#EXT-X-KEY") and "METHOD=NONE" not in line:
            raise ValueError("Encrypted HLS is not supported by this experiment")
        if line.startswith("#EXTINF:"):
            try:
                duration = float(line.split(":", 1)[1].split(",", 1)[0])
            except (IndexError, ValueError):
                raise ValueError("Invalid HLS segment duration") from None
            if duration <= 0:
                raise ValueError("Invalid HLS segment duration")
            continue
        if line.startswith("#"):
            continue
        if duration is None:
            continue
        segments.append({
            "start": cursor,
            "end": cursor + duration,
            "duration": duration,
            "url": urljoin(base_url, line),
            "init_url": init_url,
        })
        cursor += duration
        duration = None
    if not segments:
        raise ValueError("HLS media playlist contains no segments")
    return segments


def select_hls_fragments(segments, start, end, padding=1):
    """Choose only fragments touching a requested VOD interval plus guard bands."""
    start, end = float(start), float(end)
    if not 0 <= start < end:
        raise ValueError("Invalid requested HLS interval")
    hits = [index for index, item in enumerate(segments)
            if float(item["end"]) > start and float(item["start"]) < end]
    if not hits:
        raise ValueError("Requested interval is outside the HLS playlist")
    first = max(0, hits[0]-int(padding))
    last = min(len(segments), hits[-1]+int(padding)+1)
    chosen = segments[first:last]
    return chosen, float(chosen[0]["start"]), float(chosen[-1]["end"])


def load_chat_snapshot(path):
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    messages = payload.get("messages") or []
    intervals = payload.get("intervals") or []
    if not isinstance(messages, list) or not isinstance(intervals, list):
        raise ValueError("Invalid frozen chat snapshot")
    return messages, [tuple(item) for item in intervals]


def _select_from_pools(pools, count):
    selected = []
    while len(selected) < int(count):
        advanced = False
        for vod_id in sorted(pools):
            if pools[vod_id] and len(selected) < int(count):
                item = pools[vod_id].pop(0)
                selected.append({
                    "case_id": f"blind-{len(selected)+1:02d}",
                    "vod_id": vod_id,
                    "candidate_id": item["candidate_id"],
                    "candidate": item,
                })
                advanced = True
        if not advanced:
            break
    if len(selected) != int(count):
        raise ValueError(f"Requested {count} candidates, found {len(selected)}")
    return selected


def _candidate_pools(rows, excluded_ids=(), vod_ids=()):
    excluded = set(excluded_ids)
    allowed_vods = {str(value) for value in vod_ids}
    pools = {}
    for vod_id, candidates in rows:
        vod_id = str(vod_id)
        if allowed_vods and vod_id not in allowed_vods:
            continue
        eligible = [
            item for item in candidates
            if item.get("candidate_id") not in excluded
            and item.get("clip_start") is not None
            and item.get("clip_end") is not None
        ]
        pools[vod_id] = sorted(
            eligible,
            key=lambda item: hashlib.sha256(
                f"{EXPERIMENT_VERSION}:{vod_id}:{item['candidate_id']}".encode()
            ).hexdigest(),
        )
    return pools


def select_blind_candidates(frozen_root, count=30, excluded_ids=(), vod_ids=()):
    """Freeze a diverse deterministic sample before media/proposals are seen."""
    frozen_root = Path(frozen_root)
    rows = []
    for source in sorted((frozen_root / "vods").glob("*/enriched_40.json")):
        rows.append((source.parent.name, json.loads(source.read_text(encoding="utf-8"))))
    return _select_from_pools(_candidate_pools(rows, excluded_ids, vod_ids), count)


def select_blind_candidates_from_db(db_path, count=30, excluded_ids=(), vod_ids=()):
    """Read the latest completed candidate run per VOD without mutating the DB."""
    db_uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(db_uri, uri=True)
    try:
        records = connection.execute("""
            WITH latest AS (
                SELECT run_id, vod_id,
                       ROW_NUMBER() OVER (
                           PARTITION BY vod_id
                           ORDER BY started_at DESC, run_id DESC
                       ) AS position
                FROM candidate_runs
                WHERE status = 'ok'
            )
            SELECT latest.vod_id, candidates.features_json
            FROM latest
            JOIN candidates USING (run_id)
            WHERE latest.position = 1
            ORDER BY latest.vod_id, candidates.candidate_id
        """).fetchall()
    finally:
        connection.close()
    grouped = {}
    for vod_id, raw in records:
        item = json.loads(raw)
        if not isinstance(item, dict):
            raise ValueError("Candidate database contains invalid features_json")
        grouped.setdefault(str(vod_id), []).append(item)
    return _select_from_pools(
        _candidate_pools(sorted(grouped.items()), excluded_ids, vod_ids), count,
    )


def same_duration_bounds(baseline, proposal, context_bounds, tolerance=.001):
    """Return comparable windows with exactly the baseline duration."""
    base_start, base_end = map(float, baseline)
    new_start, new_end = map(float, proposal)
    context_start, context_end = map(float, context_bounds)
    duration = base_end - base_start
    if duration <= 0 or new_end <= new_start:
        raise ValueError("Invalid comparison bounds")
    if abs((new_end-new_start)-duration) > tolerance:
        # Preserve the proposed leading edge; only compensate for the A/B test.
        new_end = new_start + duration
    if new_end > context_end:
        new_start -= new_end-context_end
        new_end = context_end
    if new_start < context_start:
        new_end += context_start-new_start
        new_start = context_start
    if new_start < context_start-tolerance or new_end > context_end+tolerance:
        raise ValueError("Context cannot contain equal-duration comparison")
    if abs((new_end-new_start)-duration) > tolerance:
        raise ValueError("A/B variants must have equal duration")
    return (
        (round(base_start, 3), round(base_end, 3)),
        (round(new_start, 3), round(new_end, 3)),
    )


def review_metrics(cases, reviews):
    """Calculate the predeclared gate; unchanged/unavailable are transparent."""
    by_id = {item["case_id"]: item for item in reviews}
    changed = [item for item in cases if item.get("status") == "ready_for_review"
               and item.get("changed")]
    counts = {"new": 0, "baseline": 0, "same": 0, "both_bad": 0,
              "unreviewed": 0}
    errors = {name: 0 for name in ERROR_CATEGORIES}
    for item in changed:
        review = by_id.get(item["case_id"])
        if not review:
            counts["unreviewed"] += 1
            continue
        preference = review.get("preferred")
        if preference not in {"new", "baseline", "same", "both_bad"}:
            raise ValueError("Unknown timing review preference")
        counts[preference] += 1
        for name in review.get("new_errors") or []:
            if name not in errors:
                raise ValueError("Unknown timing error category")
            errors[name] += 1
    reviewed = len(changed)-counts["unreviewed"]
    better_rate = counts["new"]/reviewed if reviewed else None
    worse_rate = counts["baseline"]/reviewed if reviewed else None
    known_losses = sum(
        1 for item in reviews
        if item.get("cohort") == "known_control" and item.get("important_event_lost") is True
    )
    accepted = bool(
        reviewed == len(changed) and reviewed
        and better_rate >= .60 and worse_rate <= .15 and known_losses == 0
    )
    return {
        "changed": len(changed), "reviewed": reviewed, "preferences": counts,
        "better_rate": better_rate, "worse_rate": worse_rate,
        "known_important_events_lost": known_losses,
        "errors": errors, "accepted": accepted,
        "gate": {"better_at_least": .60, "worse_at_most": .15,
                 "known_important_events_lost": 0},
    }


def resolve_review_choices(cases, reviews):
    """Reveal A/B mapping only while calculating the completed report."""
    case_by_id = {item["case_id"]: item for item in cases}
    resolved = []
    for raw in reviews:
        item = dict(raw)
        case = case_by_id.get(item.get("case_id"))
        if not case:
            raise ValueError("Review references an unknown case")
        choice = item.get("choice")
        if choice in {"A", "B"}:
            try:
                item["preferred"] = case["review_mapping"][choice]
            except KeyError:
                raise ValueError("Blind mapping is unavailable") from None
        elif choice == "same":
            item["preferred"] = "same"
        elif choice == "both_bad":
            item["preferred"] = "both_bad"
        elif item.get("preferred") not in {"new", "baseline", "same", "both_bad"}:
            raise ValueError("Review choice must be A, B, same, or both_bad")
        item["cohort"] = case.get("cohort")
        resolved.append(item)
    return resolved
