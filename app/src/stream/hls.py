"""Parse and record the complete-segment subset of live HLS."""

from __future__ import annotations

import asyncio
import inspect
import math
import re
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from urllib.parse import urljoin, urlsplit

import httpx

from .segments import TIME_EPSILON, SegmentKey, on_disk

MAX_BITRATE = 10_000_000
MAX_PLAYLIST = 2 * 1024**2
MAX_SEGMENT = 16 * 1024**2
MAX_INIT = 1024**2
HOSTS = {"twitch": ("ttvnw.net",), "kick": ("live-video.net", "kick.com")}
ATTR = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')
AD_TITLE = re.compile(r"\b(?:amazon|advertisement|stitched-ad)\b", re.IGNORECASE)


class HlsError(RuntimeError):
    def __init__(self, code, *, status=None):
        self.code, self.status = code, status
        super().__init__(code)


@dataclass(frozen=True)
class Variant:
    url: str
    width: int
    height: int
    bitrate: int
    fps: float
    codecs: tuple[str, ...]

    def signature(self):
        return [self.width, self.height, self.bitrate, self.fps, list(self.codecs)]


@dataclass(frozen=True)
class MediaSegment:
    seq: int
    duration: float
    url: str
    pdt: float | None
    discontinuity: int
    init: str | None
    ad_title: bool
    gap: bool


@dataclass(frozen=True)
class MediaPlaylist:
    sequence: int
    target: float
    segments: tuple[MediaSegment, ...]
    dateranges: tuple[dict, ...]
    endlist: bool


@dataclass(frozen=True)
class PollResult:
    next_delay: float
    endlist: bool = False
    written: int = 0
    ad_seconds: float = 0.0
    gaps: int = 0
    undated: int = 0
    error: str | None = None


def checked_url(url, platform):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        allowed = (parsed.scheme == "https" and parsed.port in (None, 443)
                   and parsed.username is None and parsed.password is None
                   and not parsed.fragment and "\\" not in url
                   and not any(ord(char) < 33 for char in url)
                   and any(host == base or host.endswith("." + base) for base in HOSTS[platform]))
    except (ValueError, KeyError):
        allowed = False
    if not allowed:
        raise HlsError("unexpected_hls_host")
    return url


def _attributes(value):
    return {key: val.strip('"') for key, val in ATTR.findall(value)}


def _lines(text):
    lines = [line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U":
        raise HlsError("invalid_playlist")
    return lines[1:]


def _number(value, error, *, minimum=0.0):
    try:
        result = float(value)
    except (ValueError, TypeError):
        raise HlsError(error) from None
    if not math.isfinite(result) or result <= minimum:
        raise HlsError(error)
    return result


def _counter(value):
    if not value.isascii() or not value.isdecimal() or len(value) > 18:
        raise HlsError("invalid_playlist_sequence")
    return int(value)


def _epoch(value):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is not None:
            return stamp.timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    raise HlsError("invalid_program_date_time")


def _join(base, target):
    try:
        return urljoin(base, target)
    except ValueError:
        raise HlsError("invalid_playlist_uri") from None


def select_variant(text, base, max_bitrate=MAX_BITRATE):
    lines = _lines(text)
    groups = {}
    for line in lines:
        if line.startswith("#EXT-X-MEDIA:"):
            value = _attributes(line.partition(":")[2])
            if value.get("TYPE") == "AUDIO":
                groups.setdefault(value.get("GROUP-ID"), []).append(value.get("URI"))

    variants = []
    h264, capped, external_audio = False, False, False
    pending = None
    for line in lines:
        tag, _, value = line.partition(":")
        if tag == "#EXT-X-SESSION-KEY" and _attributes(value).get("METHOD") != "NONE":
            raise HlsError("encrypted_hls")
        if tag == "#EXT-X-STREAM-INF":
            pending = _attributes(value)
        elif pending is not None and not line.startswith("#"):
            attrs, pending = pending, None
            codecs = tuple(part.strip().lower() for part in attrs.get("CODECS", "").split(","))
            video = [part for part in codecs if part.split(".", 1)[0] in ("avc1", "avc3")]
            if not video or any(part not in video and not part.startswith("mp4a.40.")
                                and part not in ("mp4a.66", "mp4a.67", "mp4a.68") for part in codecs):
                continue
            h264 = True
            try:
                bandwidth = int(attrs["BANDWIDTH"])
                width, height = map(int, attrs.get("RESOLUTION", "0x0").lower().split("x"))
                fps = float(attrs.get("FRAME-RATE", "0"))
            except (KeyError, ValueError, OverflowError):
                continue
            if bandwidth <= 0 or min(width, height) < 0 or not (math.isfinite(fps) and fps >= 0):
                continue
            audio = groups.get(attrs.get("AUDIO"))
            if audio and all(audio):
                external_audio = True
                continue
            if bandwidth > max_bitrate:
                capped = True
                continue
            variants.append(Variant(_join(base, line), width, height, bandwidth, fps, codecs))
    if not variants:
        raise HlsError("bitrate_limit" if capped else "external_audio" if external_audio else
                       "invalid_master" if h264 else "unsupported_codec")
    chosen = max(variants, key=lambda v: (v.height == 1080, v.height, v.width, v.fps, v.bitrate))
    return chosen, "full_hd" if chosen.height == 1080 else "no_eligible_1080p"


def _fill_dates(segments):
    # Each discontinuity starts a separate timestamp domain. Backfill only
    # the prefix of that domain before its first explicit/retained anchor.
    resolved = list(segments)
    run, previous = 0, None
    for i, segment in enumerate(resolved):
        if i == 0 or segment.discontinuity != resolved[i - 1].discontinuity:
            run, previous = i, None
        if segment.pdt is not None:
            if previous is None:
                stamp = segment.pdt
                for j in range(i - 1, run - 1, -1):
                    stamp -= resolved[j].duration
                    resolved[j] = replace(resolved[j], pdt=stamp)
            previous = segment.pdt + segment.duration
        elif previous is not None:
            resolved[i] = replace(segment, pdt=previous)
            previous += segment.duration
    return tuple(resolved)


def parse_media_playlist(text, base):
    sequence, disc, target = 0, 0, None
    segments, ranges = [], []
    duration = stamp = init = None
    ad_title = gap = endlist = False
    for line in _lines(text):
        tag, _, value = line.partition(":")
        if tag == "#EXT-X-MEDIA-SEQUENCE" and not segments:
            sequence = _counter(value)
        elif tag == "#EXT-X-DISCONTINUITY-SEQUENCE" and not segments:
            disc = _counter(value)
        elif tag == "#EXT-X-TARGETDURATION":
            target = _number(value, "invalid_target_duration")
        elif tag == "#EXT-X-PROGRAM-DATE-TIME":
            stamp = _epoch(value)
        elif tag == "#EXTINF":
            length, _, title = value.partition(",")
            duration = _number(length, "invalid_segment_duration")
            ad_title = bool(AD_TITLE.search(title))
        elif tag == "#EXT-X-MAP":
            attrs = _attributes(value)
            if "BYTERANGE" in attrs:
                raise HlsError("byterange_not_supported")
            if not attrs.get("URI"):
                raise HlsError("invalid_map")
            init = _join(base, attrs["URI"])
        elif tag == "#EXT-X-DISCONTINUITY":
            disc += 1
            stamp = None
        elif tag == "#EXT-X-DATERANGE":
            ranges.append(_attributes(value))
        elif tag == "#EXT-X-ENDLIST":
            endlist = True
        elif tag == "#EXT-X-GAP":
            gap = True
        elif tag == "#EXT-X-BYTERANGE" or (
                tag in ("#EXT-X-PART", "#EXT-X-PRELOAD-HINT") and "BYTERANGE" in value):
            raise HlsError("byterange_not_supported")
        elif tag in ("#EXT-X-KEY", "#EXT-X-SESSION-KEY") and _attributes(value).get("METHOD") != "NONE":
            raise HlsError("encrypted_hls")
        elif tag == "#EXT-X-I-FRAMES-ONLY":
            raise HlsError("unsupported_playlist")
        elif not line.startswith("#"):
            if duration is None or endlist:
                raise HlsError("invalid_media_playlist")
            segments.append(MediaSegment(sequence + len(segments), duration, _join(base, line),
                                         stamp, disc, init, ad_title, gap))
            duration = stamp = None
            ad_title = gap = False
    if target is None or duration is not None:
        raise HlsError("invalid_media_playlist")
    return MediaPlaylist(sequence, target, _fill_dates(segments), tuple(ranges), endlist)


class HlsHttp:
    """Async GET with a total deadline and compressed/redirected responses disabled."""

    def __init__(self, platform, *, timeout=12.0, validate=None):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("invalid HLS timeout")
        self.timeout = timeout
        self.validate = validate if validate is not None else lambda url: checked_url(url, platform)
        self._client = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(headers={"Accept-Encoding": "identity"}, trust_env=False,
                                         follow_redirects=False, timeout=self.timeout)
        return self

    async def __aexit__(self, *args):
        await self._client.aclose()
        self._client = None

    @asynccontextmanager
    async def body(self, url, limit):
        self.validate(url)
        for try_number in range(2):
            try:
                async with asyncio.timeout(self.timeout):
                    async with self._client.stream("GET", url) as response:
                        status = response.status_code
                        if status == 404 and try_number == 0:
                            await asyncio.sleep(1)
                            continue
                        if 300 <= status < 400:
                            raise HlsError("redirect_not_allowed", status=status)
                        if status != 200:
                            raise HlsError(f"http_{status}", status=status)
                        if response.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
                            raise HlsError("unsupported_content_encoding")
                        try:
                            size = int(response.headers.get("Content-Length", "0"))
                        except ValueError:
                            raise HlsError("invalid_content_length") from None
                        if size > limit:
                            raise HlsError("response_too_large")
                        yield self._bounded(response, limit)
                        return
            except (TimeoutError, httpx.TimeoutException):
                raise HlsError("http_timeout") from None
            except httpx.HTTPError:
                raise HlsError("http_connection_error") from None

    @staticmethod
    async def _bounded(response, limit):
        total = 0
        async for chunk in response.aiter_raw(64 * 1024):
            total += len(chunk)
            if total > limit:
                raise HlsError("response_too_large")
            yield chunk

    async def read(self, url, limit):
        data = bytearray()
        async with self.body(url, limit) as chunks:
            async for chunk in chunks:
                data.extend(chunk)
        return bytes(data)

    async def playlist(self, url):
        try:
            return (await self.read(url, MAX_PLAYLIST)).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HlsError("invalid_playlist_encoding") from None


def _ad_spans(tags, previous):
    # An update may omit attributes already present on a range with the same ID.
    current = {}
    for tag in tags:
        if identity := tag.get("ID"):
            current.setdefault(identity, dict(previous.get(identity, {}))).update(tag)
    dated = [(tag, _epoch(tag["START-DATE"])) for tag in current.values() if tag.get("START-DATE")]
    spans = []
    for tag, start in dated:
        if not (tag.get("CLASS") in ("twitch-stitched-ad", "live-video-net-stitched-ad")
                or tag["ID"].startswith("stitched-ad-")):
            continue
        end = math.inf
        if tag.get("END-DATE"):
            end = _epoch(tag["END-DATE"])
        elif "DURATION" in tag:
            try:
                duration = float(tag["DURATION"])
            except ValueError:
                raise HlsError("invalid_ad_duration") from None
            if not math.isfinite(duration) or duration < 0:
                raise HlsError("invalid_ad_duration")
            end = start + duration
        elif tag.get("END-ON-NEXT") == "YES":
            end = min((when for other, when in dated
                       if when > start and other.get("CLASS") == tag.get("CLASS")), default=math.inf)
        spans.append((start, end))
    return current, spans


def _is_ad(start, end, spans):
    return any(min(end, right) - max(start, left) > 0.001 for left, right in spans)


def _validate_container(head, init):
    if init is None:
        if len(head) < 188 or head[0] != 0x47 or len(head) > 188 and head[188] != 0x47:
            raise HlsError("unsupported_media_container")
    elif len(head) < 8 or head[4:8] not in (b"styp", b"moof", b"sidx", b"emsg", b"prft", b"free"):
        raise HlsError("unsupported_media_container")


def _validate_init(data):
    offset, kinds = 0, set()
    while offset + 8 <= len(data):
        size = int.from_bytes(data[offset:offset + 4], "big")
        kinds.add(data[offset + 4:offset + 8])
        if size < 8 or offset + size > len(data):
            raise HlsError("unsupported_init_container")
        offset += size
    if offset != len(data) or not {b"ftyp", b"moov"} <= kinds:
        raise HlsError("unsupported_init_container")


class HlsRecorder:
    """Poll one broadcast; authentication is delegated to the supplied callback."""

    def __init__(self, store, http, master_url, *, refresh=None, t0=None, max_bitrate=MAX_BITRATE,
                 segment_limit=MAX_SEGMENT):
        if t0 is not None and not math.isfinite(t0):
            raise ValueError("invalid t0")
        if min(max_bitrate, segment_limit) <= 0:
            raise ValueError("invalid capture limits")
        self.store, self.http = store, http
        self.master_url, self.refresh = master_url, refresh
        self.max_bitrate, self.segment_limit = max_bitrate, segment_limit
        self.state = store.timeline
        if t0 is not None:
            if "t0" in self.state and self.state["t0"] != t0:
                raise HlsError("t0_changed")
            self.state["t0"] = t0
        self.variant = self.selection_reason = None
        self._target, self._failures = 6.0, 0
        self._ranges, self._init = {}, None
        self._poll_lock = asyncio.Lock()
        self.ended = self.state.get("endlist", False)

    @property
    def t0(self):
        return self.state.get("t0")

    async def polls(self):
        while not self.ended:
            result = await self.poll_once()
            yield result
            if not result.endlist:
                await asyncio.sleep(result.next_delay)

    async def poll_once(self):
        async with self._poll_lock:
            return await self._poll_once()

    async def _poll_once(self):
        if self.ended:
            return PollResult(0, endlist=True)
        metrics = Counter()
        refreshed = False
        while True:
            try:
                ended = await self._poll(metrics)
            except HlsError as error:
                if error.status == 403 and not refreshed and self.refresh is not None:
                    source = self.refresh()
                    self.master_url = await source if inspect.isawaitable(source) else source
                    self.variant = None
                    refreshed = True
                    continue
                if (error.status not in (403, 404, 408, 429) and not
                        (error.status is not None and 500 <= error.status < 600)
                        and error.code not in ("http_timeout", "http_connection_error")):
                    raise
                self._failures = min(self._failures + 1, 8)
                delay = min(60.0, self._target / 2 * (2 ** self._failures))
                return self._result(metrics, delay, error=error.code)
            self._failures = 0
            self.ended = ended
            return self._result(metrics, 0 if ended else self._target / 2, endlist=ended)

    @staticmethod
    def _result(metrics, delay, *, endlist=False, error=None):
        return PollResult(delay, endlist, metrics["written"], metrics["ad_seconds"],
                          metrics["gaps"], metrics["undated"], error)

    def _dated_segments(self, playlist, generation, records):
        known = {item.key.seq: (item.continuity, item.start + self.t0)
                 for item in records if item.key.rendition_gen == generation} if self.t0 is not None else {}
        anchor = self.state.get("anchor")
        items = []
        for pos, segment in enumerate(playlist.segments):
            stamp = segment.pdt
            previous = known.get(segment.seq)
            if stamp is None and previous and previous[0] == segment.discontinuity:
                stamp = previous[1]
            if (stamp is None and pos == 0 and anchor and
                    anchor[0] + 1 == segment.seq and anchor[1] == segment.discontinuity):
                stamp = anchor[2] + anchor[3]
            items.append(replace(segment, pdt=stamp))
        return _fill_dates(items)

    def _generation(self, playlist):
        generation = self.state.get("generation", 0)
        first = self.state.get("first_sequence")
        signature = self.variant.signature()
        anchor = self.state.get("anchor")
        dated = [segment for segment in playlist.segments if segment.pdt is not None]
        changed = first is not None and signature != self.state["variant"]
        reset = first is not None and playlist.sequence < first
        if (not reset and anchor and dated and dated[0].seq <= anchor[0]
                and dated[0].pdt >= anchor[2] + anchor[3] - TIME_EPSILON):
            reset = True  # The sequence may restart at the same value.
        if reset and anchor and (not dated or dated[-1].pdt + dated[-1].duration
                                 <= anchor[2] + anchor[3] + TIME_EPSILON) and not changed:
            return None  # Regressed, stale CDN snapshot rather than a fresh generation.
        if changed or reset:
            generation += 1
            if anchor:
                self.state["generation_cutoff"] = anchor[2] + anchor[3]
            self.state.pop("anchor", None)
            self._init = None
        self.state.update(generation=generation, first_sequence=playlist.sequence, variant=signature)
        return generation

    async def _poll(self, metrics):
        if self.variant is None:
            source, reason = select_variant(await self.http.playlist(self.master_url),
                                            self.master_url, self.max_bitrate)
            self.http.validate(source.url)
            self.variant, self.selection_reason = source, reason
        playlist = parse_media_playlist(await self.http.playlist(self.variant.url), self.variant.url)
        self._target = playlist.target
        if not playlist.segments:
            if playlist.endlist:
                self.state["endlist"] = True
                await self._checkpoint()
            return playlist.endlist
        for segment in playlist.segments:
            self.http.validate(segment.url)
            if segment.init:
                self.http.validate(segment.init)
        generation = self._generation(playlist)
        if generation is None:
            return False
        records = await on_disk(lambda: self.store.records)
        items = self._dated_segments(playlist, generation, records)
        if self.t0 is None:
            origin = next((item.pdt for item in items if item.pdt is not None), None)
            if origin is not None:
                self.state["t0"] = origin
        # Save generation/t0 before the first write so a partial poll can resume.
        await self._checkpoint()
        self._ranges, ads = _ad_spans(playlist.dateranges, self._ranges)
        if self.t0 is not None and ads:
            for stored in records:
                if stored.gap != "advertisement" and _is_ad(stored.start + self.t0, stored.end + self.t0, ads):
                    await on_disk(self.store.gap, stored.key, stored.start, stored.end,
                                  stored.continuity, "advertisement")
                    metrics["ad_seconds"] += stored.end - stored.start
                    metrics["gaps"] += 1
        cutoff = self.state.get("generation_cutoff", -math.inf)
        eligible = []
        for item in items:
            if item.pdt is None:
                metrics["undated"] += 1
            elif item.pdt >= cutoff - TIME_EPSILON:
                eligible.append(item)
                await self._ingest(item, generation, ads, metrics)
        last = eligible[-1] if eligible else None
        anchor = self.state.get("anchor")
        if last and (anchor is None or last.seq >= anchor[0]):
            self.state["anchor"] = [last.seq, last.discontinuity, last.pdt, last.duration]
        if playlist.endlist:
            self.state["endlist"] = True
        await self._checkpoint()
        return playlist.endlist

    async def _checkpoint(self):
        def save():
            if self.state != self.store.timeline:
                self.store.checkpoint(self.state)
        await on_disk(save)

    @asynccontextmanager
    async def _stage(self):
        stage = self.store.stage(self.segment_limit)
        try:
            yield await on_disk(stage.__enter__)
        finally:
            await on_disk(stage.__exit__, None, None, None)

    async def _ingest(self, item, generation, ads, metrics):
        key = SegmentKey(self.store.broadcast_id, generation, item.seq)
        start = item.pdt - self.t0
        end = start + item.duration
        wanted, existing = await on_disk(lambda: (self.store.wanted(start, end), self.store.get(key)))
        if not wanted:
            return
        if item.ad_title or _is_ad(item.pdt, item.pdt + item.duration, ads):
            if not existing or existing.gap != "advertisement":
                await on_disk(self.store.advance, end)
                await on_disk(self.store.gap, key, start, end, item.discontinuity, "advertisement")
                metrics["ad_seconds"] += item.duration
                metrics["gaps"] += 1
            return
        if existing:
            return
        await on_disk(self.store.advance, end)
        reason = "playlist_gap" if item.gap else None
        if not reason:
            try:
                init = await self._read_init(item, generation)
                async with self._stage() as output:
                    async with self.http.body(item.url, self.segment_limit) as chunks:
                        async for chunk in chunks:
                            await on_disk(output.write, chunk)
                    _validate_container(output.head, init)
                    await on_disk(self.store.commit, output, key, start, end, item.discontinuity, init=init)
                metrics["written"] += 1
                return
            except HlsError as error:
                if error.status != 404:
                    raise
                reason = "segment_missing"
        await on_disk(self.store.gap, key, start, end, item.discontinuity, reason)
        metrics["gaps"] += 1

    async def _read_init(self, item, generation):
        if item.init is None:
            return None
        identity = generation, item.discontinuity, item.init
        if self._init is None or self._init[0] != identity:
            init = await self.http.read(item.init, MAX_INIT)
            _validate_init(init)
            self._init = identity, init
        return self._init[1]
