"""Public Twitch Clips snapshots and candidate-level weak signals.

The collector intentionally uses the same unauthenticated public GraphQL
endpoint as the chat analyzer.  A failed refresh never destroys the previous
snapshot and, importantly, an incomplete response is never interpreted as
"this candidate has no clips".
"""
from __future__ import annotations

import json
import math
import os
import time
import uuid
from datetime import datetime, timezone

import requests

from config import CACHE_DIR

GQL_URL = "https://gql.twitch.tv/gql"
INTEGRITY_URL = "https://gql.twitch.tv/integrity"
GQL_HEADERS = {"Client-Id": "kimne78kx3ncx6brgo4mv6wki5h1ko"}
CLIP_SNAPSHOT_VERSION = 1
TWITCH_FEATURE_VERSION = "twitch-clips-v1"
MATURE_AFTER_SECONDS = 6 * 60 * 60
EARLY_CACHE_TTL_SECONDS = 15 * 60
MATURE_CACHE_TTL_SECONDS = 6 * 60 * 60

_CLIPS_QUERY = """
query PeakclipVideoClips($videoID: ID!, $after: Cursor, $first: Int!) {
  video(id: $videoID) {
    id
    createdAt
    clips(first: $first, after: $after) {
      edges {
        cursor
        node {
          id
          slug
          title
          viewCount
          createdAt
          durationSeconds
          videoOffsetSeconds
          curator { login }
        }
      }
      pageInfo { hasNextPage }
    }
  }
}
"""


def _utc_now(now=None):
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_datetime(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _seconds_since(value, now=None):
    parsed = _parse_datetime(value)
    if parsed is None:
        return None
    return max(0.0, (_utc_now(now) - parsed).total_seconds())


def resolve_signal_mode(requested, snapshot, now=None):
    """Resolve auto without pretending stale/incomplete views are mature."""
    if requested not in {"auto", "early", "mature"}:
        raise ValueError("signal_mode must be auto, early, or mature")
    if requested != "auto":
        return requested
    vod_age = _seconds_since(snapshot.get("vod_created_at"), now)
    cache_age = _seconds_since(snapshot.get("fetched_at"), now)
    fresh = cache_age is not None and cache_age <= MATURE_CACHE_TTL_SECONDS
    if (
        vod_age is not None
        and vod_age >= MATURE_AFTER_SECONDS
        and snapshot.get("complete") is True
        and snapshot.get("status") in {"ok", "cached"}
        and fresh
    ):
        return "mature"
    return "early"


def _candidate_bounds(candidate):
    window = candidate.get("analysis_window") or {}
    start = window.get("start", candidate.get("clip_start"))
    end = window.get("end", candidate.get("clip_end"))
    event = float(candidate.get("event_seconds", 0.0))
    if start is None:
        start = max(0.0, event - 12.0)
    if end is None:
        end = event + 20.0
    start, end = float(start), float(end)
    if end <= start:
        start, end = max(0.0, event - 6.0), event + 6.0
    return start, end


def _percentiles(values):
    """Average-rank percentiles with missing/zero evidence anchored at zero."""
    result = []
    for value in values:
        if value is None or not math.isfinite(float(value)) or float(value) <= 0:
            result.append(0.0)
            continue
        lower = sum(float(other or 0) < float(value) for other in values)
        equal = sum(float(other or 0) == float(value) for other in values)
        result.append(round((lower + 0.5 * equal) / max(1, len(values)), 6))
    return result


def annotate_candidates(candidates, snapshot, signal_mode="auto", now=None):
    """Attach deterministic Twitch features to copies of candidate dicts."""
    effective_mode = resolve_signal_mode(signal_mode, snapshot, now=now)
    collection_available = bool(
        snapshot.get("complete") and snapshot.get("status") in {"ok", "cached"}
    )
    clips = snapshot.get("clips") or []
    enriched = []
    for candidate in candidates:
        item = dict(candidate)
        start, end = _candidate_bounds(item)
        duration = max(0.001, end - start)
        event = float(item.get("event_seconds", (start + end) / 2.0))
        matches = []
        for clip in clips:
            clip_start = float(clip.get("video_offset_seconds") or 0.0)
            clip_duration = max(0.0, float(clip.get("duration_seconds") or 0.0))
            clip_end = clip_start + clip_duration
            overlap = max(0.0, min(end, clip_end) - max(start, clip_start))
            if overlap <= 0:
                continue
            matches.append((clip, overlap, abs(event - (clip_start + clip_end) / 2.0)))

        curators = {
            str(clip.get("curator") or "").casefold()
            for clip, _overlap, _distance in matches
            if clip.get("curator")
        }
        views = [max(0, int(clip.get("view_count") or 0)) for clip, *_rest in matches]
        overlap_seconds = sum(overlap for _clip, overlap, _distance in matches)
        feature = {
            "feature_version": TWITCH_FEATURE_VERSION,
            "requested_mode": signal_mode,
            "effective_mode": effective_mode,
            "collection_status": snapshot.get("status", "missing"),
            "collection_complete": collection_available,
            "snapshot_fetched_at": snapshot.get("fetched_at"),
            "clip_count": len(matches),
            "distinct_curators": len(curators),
            "views_sum_log": round(math.log1p(sum(views)), 6),
            "views_max_log": round(math.log1p(max(views, default=0)), 6),
            "overlap_score": round(min(1.0, overlap_seconds / duration), 6),
            "best_distance": round(min((distance for *_head, distance in matches), default=-1.0), 3),
            "views_used": effective_mode == "mature" and collection_available,
            "matched_clip_ids": [str(clip.get("id") or clip.get("slug") or "")
                                 for clip, _overlap, _distance in matches],
            "matched_intervals": [
                {
                    "start": float(clip.get("video_offset_seconds") or 0.0),
                    "end": float(clip.get("video_offset_seconds") or 0.0)
                           + max(0.0, float(clip.get("duration_seconds") or 0.0)),
                }
                for clip, _overlap, _distance in matches
            ],
        }
        item["twitch"] = feature
        item["signal_mode"] = effective_mode
        enriched.append(item)

    percentile_fields = {
        "clip_count_percentile": "clip_count",
        "distinct_curators_percentile": "distinct_curators",
        "views_sum_percentile": "views_sum_log",
        "views_max_percentile": "views_max_log",
        "overlap_percentile": "overlap_score",
    }
    for output_name, source_name in percentile_fields.items():
        values = [item["twitch"][source_name] for item in enriched]
        for item, percentile in zip(enriched, _percentiles(values), strict=True):
            item["twitch"][output_name] = percentile
    return enriched, {
        "requested_mode": signal_mode,
        "effective_mode": effective_mode,
        "status": snapshot.get("status", "missing"),
        "complete": collection_available,
        "fetched_at": snapshot.get("fetched_at"),
        "vod_created_at": snapshot.get("vod_created_at"),
        "clip_count": len(clips),
        "error": snapshot.get("error", ""),
        "feature_version": TWITCH_FEATURE_VERSION,
    }


class TwitchClipCollector:
    def __init__(self, cache_root=None, session=None, page_size=100, max_pages=100):
        self.cache_root = cache_root or os.path.join(CACHE_DIR, "twitch_clips")
        self.session = session or requests.Session()
        self.page_size = int(page_size)
        self.max_pages = int(max_pages)
        self._integrity_token = None
        self._integrity_expires_at = 0.0

    def _refresh_integrity(self):
        """Fetch Twitch's anonymous short-lived anti-bot token in memory."""
        response = self.session.post(
            INTEGRITY_URL, headers=GQL_HEADERS, data=b"", timeout=30,
        )
        response.raise_for_status()
        body = response.json()
        token = str(body.get("token") or "")
        if not token:
            raise RuntimeError("Twitch integrity endpoint returned no token")
        expiration = float(body.get("expiration") or 0.0)
        if expiration > 10_000_000_000:  # Twitch currently returns milliseconds.
            expiration /= 1000.0
        self._integrity_token = token
        self._integrity_expires_at = expiration

    @staticmethod
    def _needs_integrity(errors):
        return any(
            (error.get("extensions") or {}).get("code") == "IntegrityCheckFailed"
            or "failed integrity check" in str(error.get("message", "")).casefold()
            for error in (errors or [])
        )

    def _headers(self):
        headers = dict(GQL_HEADERS)
        if self._integrity_token and self._integrity_expires_at > time.time() + 30:
            headers["Client-Integrity"] = self._integrity_token
        return headers

    def cache_path(self, vod_id):
        return os.path.join(self.cache_root, f"{vod_id}.json")

    def load(self, vod_id):
        path = self.cache_path(vod_id)
        if not os.path.exists(path):
            return None
        try:
            with open(path, encoding="utf-8") as handle:
                payload = json.load(handle)
            return payload if payload.get("vod_id") == str(vod_id) else None
        except (OSError, ValueError, TypeError):
            return None

    def _save(self, snapshot):
        os.makedirs(self.cache_root, exist_ok=True)
        path = self.cache_path(snapshot["vod_id"])
        temporary = f"{path}.{uuid.uuid4().hex}.tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, path)

    def _request_page(self, vod_id, cursor):
        payload = {
            "query": _CLIPS_QUERY,
            "variables": {
                "videoID": str(vod_id), "after": cursor, "first": self.page_size,
            },
        }
        last_error = None
        for attempt in range(3):
            try:
                response = self.session.post(
                    GQL_URL, headers=self._headers(), json=payload, timeout=30,
                )
                response.raise_for_status()
                body = response.json()
                errors = body.get("errors")
                if errors:
                    if self._needs_integrity(errors):
                        self._refresh_integrity()
                        last_error = RuntimeError(str(errors))
                        continue
                    raise RuntimeError(str(errors))
                return body
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(0.25 * (attempt + 1))
        raise RuntimeError(f"Twitch Clips request failed: {last_error}")

    def fetch(self, vod_id, now=None):
        clips = {}
        cursor = None
        vod_created_at = None
        complete = False
        for _page_index in range(self.max_pages):
            body = self._request_page(vod_id, cursor)
            video = (body.get("data") or {}).get("video")
            if not video:
                raise RuntimeError(f"Twitch VOD {vod_id} is unavailable")
            vod_created_at = vod_created_at or video.get("createdAt")
            connection = video.get("clips") or {}
            edges = connection.get("edges") or []
            for edge in edges:
                node = edge.get("node") or {}
                clip_id = str(node.get("id") or node.get("slug") or "")
                if not clip_id:
                    continue
                curator = node.get("curator") or {}
                clips[clip_id] = {
                    "id": clip_id,
                    "slug": str(node.get("slug") or ""),
                    "title": str(node.get("title") or ""),
                    "view_count": int(node.get("viewCount") or 0),
                    "created_at": node.get("createdAt"),
                    "duration_seconds": float(node.get("durationSeconds") or 0.0),
                    "video_offset_seconds": float(node.get("videoOffsetSeconds") or 0.0),
                    "curator": str(curator.get("login") or ""),
                }
            has_next = bool((connection.get("pageInfo") or {}).get("hasNextPage"))
            if not has_next:
                complete = True
                break
            if not edges or not edges[-1].get("cursor"):
                break
            cursor = edges[-1]["cursor"]

        return {
            "schema_version": CLIP_SNAPSHOT_VERSION,
            "vod_id": str(vod_id),
            "vod_created_at": vod_created_at,
            "fetched_at": _utc_now(now).isoformat(),
            "status": "ok" if complete else "partial",
            "complete": complete,
            "clips": sorted(
                clips.values(), key=lambda clip: (clip["video_offset_seconds"], clip["id"])
            ),
            "error": "" if complete else "pagination did not complete",
        }

    def get(self, vod_id, use_cache=True, force=False, now=None):
        now = _utc_now(now)
        cached = self.load(vod_id) if use_cache else None
        if cached and not force:
            vod_age = _seconds_since(cached.get("vod_created_at"), now)
            ttl = (
                MATURE_CACHE_TTL_SECONDS
                if vod_age is not None and vod_age >= MATURE_AFTER_SECONDS
                else EARLY_CACHE_TTL_SECONDS
            )
            cache_age = _seconds_since(cached.get("fetched_at"), now)
            if cache_age is not None and cache_age <= ttl:
                result = dict(cached)
                result["status"] = "cached" if cached.get("complete") else "partial"
                return result
        try:
            snapshot = self.fetch(vod_id, now=now)
            self._save(snapshot)
            return snapshot
        except Exception as exc:
            if cached:
                stale = dict(cached)
                stale["status"] = "stale"
                stale["error"] = str(exc)
                return stale
            return {
                "schema_version": CLIP_SNAPSHOT_VERSION,
                "vod_id": str(vod_id),
                "vod_created_at": None,
                "fetched_at": now.isoformat(),
                "status": "error",
                "complete": False,
                "clips": [],
                "error": str(exc),
            }
