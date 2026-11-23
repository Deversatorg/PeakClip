"""Correlate finished VOD clips with published clips from the same live session."""
import asyncio
import math
import re
from datetime import datetime
from urllib.parse import urlencode, urlsplit

from jobs.stream_status import deletion_requested

MATCH_SECONDS = 15
TOKEN_QUERY = """query($id:ID!) {
  videoPlaybackAccessToken(id:$id,
    params:{platform:"web",playerBackend:"mediaplayer",playerType:"site"}){value signature}
}"""


def source_job(db, job_id, user_id, platform, archive_url):
    from models import Job

    job = db.get(Job, job_id)
    if (job is None or job.kind != "stream" or job.user_id != user_id or job.status != "done"
            or job.platform != platform or deletion_requested(job)):
        return None
    archive = ((job.facts or {}).get("stream") or {}).get("archive_url")
    # Both URLs were canonicalized at admission. Host aliases and Twitch's
    # player offset do not change the identity of the VOD.
    if not archive or urlsplit(archive).path.rstrip("/") != urlsplit(archive_url).path.rstrip("/"):
        return None
    return job


def _clip_times(clip):
    version = clip.get("clip_version") or {}
    moment = version.get("moment") or {}
    window = version.get("render_window") or {}
    times = (moment.get("event_seconds"), window.get("start"), window.get("end"))
    if (all(type(value) in (int, float) and math.isfinite(value) for value in times)
            and 0 <= times[1] < times[2] and times[0] >= 0):
        return times
    return None


def match_clips(live_clips, vod_clips, capture_origin, vod_start):
    """Maximum-cardinality one-to-one matching, preferring closer events."""
    offset = capture_origin - vod_start
    live = [tuple(value + offset for value in times)
            for clip in live_clips if (times := _clip_times(clip)) and times[2] + offset > 0]
    links = {}
    for index, clip in enumerate(vod_clips):
        times = _clip_times(clip)
        if times is None:
            continue
        event, start, end = times
        candidates = []
        for i, (other, lo, hi) in enumerate(live):
            overlap = min(end, hi) - max(start, lo)
            delta = abs(event - other)
            if overlap > 0 or delta <= MATCH_SECONDS:
                candidates.append((delta, -overlap, i))
        if candidates:
            links[index] = sorted(candidates)
    owners = {}

    def attach(index, visited):
        for _, _, target in links[index]:
            if target in visited:
                continue
            visited.add(target)
            if target not in owners or attach(owners[target], visited):
                owners[target] = index
                return True
        return False

    for index in sorted(links, key=lambda i: (len(links[i]), links[i][0], i)):
        attach(index, set())
    return set(owners.values())


def first_media_time(playlist):
    """Require a completed VOD with a continuous, dated media timeline."""
    if not playlist.endlist or not playlist.segments or playlist.sequence != 0:
        return None
    first = playlist.segments[0]
    if first.pdt is None:
        return None
    elapsed = 0.0
    for segment in playlist.segments:
        if (segment.gap or segment.discontinuity != first.discontinuity or
                segment.pdt is not None and abs(segment.pdt - first.pdt - elapsed) > 2):
            return None
        elapsed += segment.duration
    return first.pdt


async def _twitch_media_start(url):
    import httpx

    from stream.chat import object_at, post_json
    from stream.hls import HlsHttp, parse_media_playlist, select_variant
    from stream.twitch_live import CLIENT_ID, GQL_URL

    match = re.fullmatch(r"/videos/([0-9]{1,24})/?", urlsplit(url).path)
    if not match:
        return None
    video_id = match[1]
    async with asyncio.timeout(6), httpx.AsyncClient(trust_env=False, timeout=4) as client:
        payload = await post_json(client, GQL_URL, {"query": TOKEN_QUERY, "variables": {"id": video_id}},
                                  headers={"Client-Id": CLIENT_ID}, reason="twitch_archive_graphql")
        token = object_at(object_at(payload, "data"), "videoPlaybackAccessToken")
        value, signature = token.get("value"), token.get("signature")
        if not isinstance(value, str) or not isinstance(signature, str) or not value or not signature:
            return None
        params = urlencode({"token": value, "sig": signature, "supported_codecs": "h264"})
        master = f"https://usher.ttvnw.net/vod/{video_id}.m3u8?{params}"
        async with HlsHttp("twitch") as media:
            rendition, _ = select_variant(await media.playlist(master), master)
            return first_media_time(parse_media_playlist(await media.playlist(rendition.url), rendition.url))


def _archive_start(url, platform):
    from stream.chat import ChatError
    from stream.hls import HlsError

    try:
        if platform == "kick":
            # The production Kick replay resolves and caches this start time
            # while analyzing the same public recording.
            from kick_vod import metadata

            stamp = datetime.fromisoformat(metadata(url)["start_time"])
            return stamp.timestamp() if stamp.tzinfo is not None else None
        return asyncio.run(_twitch_media_start(url))
    except (ChatError, HlsError, OSError, ValueError, KeyError):
        return None


def mark_archive_clips(job_id, request, clips):
    from db import session_factory
    from models import Job

    with session_factory()() as db:
        current = db.get(Job, job_id)
        if current is None:
            return
        live = source_job(db, request.source_stream_job_id, current.user_id, request.platform, request.url)
        if live is None or live.retention_state != "live":
            return
        facts = (live.facts or {}).get("stream") or {}
        origin = facts.get("capture_origin_at")
        live_clips = (live.result or {}).get("clips") or []
    if type(origin) not in (int, float) or not math.isfinite(origin) or not live_clips:
        return
    start = _archive_start(request.url, request.platform)
    if start is not None:
        for index in match_clips(live_clips, clips, origin, start):
            clips[index]["already_from_live"] = True
