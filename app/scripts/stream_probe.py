"""Read-only Twitch/Kick chat and HLS diagnostics. Output is aggregate only."""

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import socket
import ssl
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter, deque
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analyzer import _GQL_HEADERS, _GQL_URL, message_weight

ATTR = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')
MAX_MANIFEST = 2 * 1024**2
MAX_SEGMENT = 16 * 1024**2
MAX_TRACE = 200_000
DEFAULT_PUSHER_KEY = "32cbd69e4b950bf97679"
HOSTS = {"twitch": ("ttvnw.net",), "kick": ("live-video.net", "kick.com")}


class ProbeError(Exception):
    """A sanitized reason suitable for sharing in a report."""


def checked_url(url, platforms):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (parsed.scheme != "https" or parsed.username or parsed.password
            or parsed.port not in (None, 443) or parsed.fragment
            or not any(host == base or host.endswith("." + base) for base in platforms)):
        raise ProbeError("unexpected_hls_host")
    return url


def bounded_get(session, url, limit):
    with session.get(url, timeout=(6, 6), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise ProbeError(f"http_{response.status_code}")
        chunks = bytearray()
        deadline = time.monotonic() + 12
        for chunk in response.iter_content(64 * 1024):
            if time.monotonic() > deadline or len(chunks) + len(chunk) > limit:
                raise ProbeError("response_budget")
            chunks.extend(chunk)
        return bytes(chunks)


def attributes(line):
    return {key: value.strip('"') for key, value in ATTR.findall(line)}


def variants(text, base):
    pending = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            pending = attributes(line.partition(":")[2])
        elif pending is not None and line and not line.startswith("#"):
            try:
                bandwidth = int(pending["BANDWIDTH"])
                height = int(pending.get("RESOLUTION", "x0").split("x", 1)[1])
            except (ValueError, KeyError, IndexError):
                pending = None
                continue
            fps = positive_number(pending.get("FRAME-RATE"))
            yield {"url": urljoin(base, line), "bitrate": bandwidth, "height": height, "fps": fps,
                   "codecs": pending.get("CODECS", "")}
            pending = None


def epoch(value):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.timestamp() if stamp.tzinfo else None
    except (TypeError, ValueError, AttributeError):
        return None


def positive_number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    except (TypeError, ValueError):
        return None


def media_playlist(text, base):
    playlist = {"sequence": 0, "target": 5.0, "segments": [], "end": False,
                "dated_ranges": 0, "ad_ranges": 0, "ad_tags": [], "unsupported": set()}
    seq, duration, pdt, init, discontinuity = 0, None, None, None, False
    ad_title = False
    for line in text.splitlines():
        line = line.strip()
        tag, _, value = line.partition(":")
        if tag == "#EXT-X-MEDIA-SEQUENCE":
            seq = playlist["sequence"] = int(value)
        elif tag == "#EXT-X-TARGETDURATION":
            playlist["target"] = max(1.0, min(15.0, float(value)))
        elif tag == "#EXT-X-PROGRAM-DATE-TIME":
            pdt = epoch(value)
        elif tag == "#EXTINF":
            length, _, title = value.partition(",")
            duration = float(length)
            ad_title = bool(re.search(r"\b(?:amazon|advertisement|stitched-ad)\b",
                                      title, re.IGNORECASE))
        elif tag == "#EXT-X-MAP":
            meta = attributes(value)
            init = urljoin(base, meta["URI"])
            if "BYTERANGE" in meta:
                playlist["unsupported"].add("map_byterange")
        elif tag == "#EXT-X-DISCONTINUITY":
            discontinuity = True
            pdt = None
        elif tag == "#EXT-X-DATERANGE":
            playlist["dated_ranges"] += 1
            meta = attributes(value)
            if (meta.get("CLASS") in ("twitch-stitched-ad", "live-video-net-stitched-ad")
                    or meta.get("ID", "").startswith("stitched-ad-")):
                playlist["ad_ranges"] += 1
                playlist["ad_tags"].append(meta)
        elif tag == "#EXT-X-ENDLIST":
            playlist["end"] = True
        elif tag == "#EXT-X-BYTERANGE":
            playlist["unsupported"].add("byterange")
        elif tag == "#EXT-X-KEY" and attributes(value).get("METHOD") != "NONE":
            playlist["unsupported"].add("encrypted")
        elif line and not line.startswith("#") and duration is not None:
            if not math.isfinite(duration) or duration <= 0:
                raise ProbeError("invalid_segment_duration")
            playlist["segments"].append({
                "seq": seq, "duration": duration, "pdt": pdt, "init": init,
                "discontinuity": discontinuity, "url": urljoin(base, line), "ad_title": ad_title,
            })
            seq += 1
            pdt = pdt + duration if pdt is not None else None
            duration, discontinuity = None, False
    return playlist


class AdMeasurement:
    """Compare HLS ad markers on unique downloaded segments, including late range updates."""

    def __init__(self):
        self.tags = {}
        self.segments = []

    def update(self, tags):
        for tag in tags:
            key = tag.get("ID")
            if key:
                self.tags.setdefault(key, {}).update(tag)

    def record(self, segment):
        self.segments.append((segment["pdt"], segment["duration"], segment["ad_title"]))

    def summary(self):
        spans = []
        unknown_ranges = 0
        for tag in self.tags.values():
            start = epoch(tag.get("START-DATE"))
            end = epoch(tag.get("END-DATE"))
            duration = positive_number(tag.get("DURATION"))
            if start is not None and end is None and duration is not None:
                end = start + duration
            if start is not None and end is not None and end > start:
                spans.append((start, end))
            else:
                unknown_ranges += 1
        # Multiple ads/ranges can overlap. Count their union only once.
        merged = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1] = merged[-1][0], max(merged[-1][1], end)
            else:
                merged.append((start, end))
        counts = dict.fromkeys(("both", "daterange_only", "extinf_only", "neither", "unknown_pdt"), 0)
        seconds = dict.fromkeys(counts, 0.0)
        range_seconds = title_seconds = observed = 0.0
        for stamp, duration, title in self.segments:
            observed += duration
            if title:
                title_seconds += duration
            if stamp is None:
                key = "unknown_pdt"
            else:
                overlap = sum(max(0.0, min(stamp + duration, end) - max(stamp, start))
                              for start, end in merged)
                range_seconds += overlap
                key = ("both" if title else "daterange_only") if overlap > 0.001 else (
                    "extinf_only" if title else "neither")
            counts[key] += 1
            seconds[key] += duration
        return {
            "closed_ranges": len(spans), "unresolved_ranges": unknown_ranges,
            "segment_counts": counts,
            "segment_seconds": {key: round(value, 3) for key, value in seconds.items()},
            "daterange_overlap_seconds": round(range_seconds, 3),
            "extinf_marked_seconds": round(title_seconds, 3),
            "daterange_seconds_per_observed_hour": round(3600 * range_seconds / observed, 3)
            if observed else None,
            "extinf_seconds_per_observed_hour": round(3600 * title_seconds / observed, 3)
            if observed else None,
        }


def gql(session, query, variables):
    with session.post(_GQL_URL, headers=_GQL_HEADERS, json={"query": query, "variables": variables},
                      timeout=(6, 8), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ProbeError(f"graphql_http_{response.status_code}")
        payload = response.json()
    errors = payload.get("errors") or []
    if errors:
        if any("integrity" in str(error.get("message", "")).lower() for error in errors):
            raise ProbeError("integrity_required")
        raise ProbeError("graphql_error")
    return payload.get("data") or {}


def twitch_source(session, channel):
    data = gql(session, """query($name:String!) {
      user(login:$name){stream {id createdAt}}
      streamPlaybackAccessToken(channelName:$name,
        params:{platform:"web",playerBackend:"mediaplayer",playerType:"site"}){value signature}
    }""", {"name": channel})
    live = (data.get("user") or {}).get("stream")
    token = data.get("streamPlaybackAccessToken")
    if not live or not token:
        raise ProbeError("not_live_or_playback_unavailable")
    url = requests.Request("GET", f"https://usher.ttvnw.net/api/channel/hls/{channel}.m3u8",
                           params={"token": token["value"], "sig": token["signature"],
                                   "allow_source": "true", "supported_codecs": "h264"}).prepare().url
    return url, None, live["id"], epoch(live["createdAt"])


def kick_source(session, channel):
    raw = bounded_get(session, f"https://kick.com/api/v2/channels/{channel}", MAX_MANIFEST)
    data = json.loads(raw)
    live = data.get("livestream") or {}
    if not live:
        raise ProbeError("not_live")
    url = live.get("playback_url") or data.get("playback_url")
    if not url:
        raise ProbeError("playback_url_missing")
    room = (data.get("chatroom") or {}).get("id")
    return url, (room, data.get("id")), live.get("id"), epoch(live.get("created_at"))


class ChatStats:
    def __init__(self, trace=False):
        self.counts = Counter()
        self.last = None
        self.trace = [] if trace else None
        self.key = secrets.token_bytes(32)

    def fingerprint(self, message_id):
        return hmac.new(self.key, message_id.encode(), hashlib.sha256).hexdigest()[:32]

    def message(self, stamp, author, message_id, text):
        self.counts.update({"messages": 1, "has_timestamp": int(stamp is not None),
                            "has_user_id": int(bool(author)), "has_message_id": int(bool(message_id))})
        if stamp is not None:
            self.last = stamp
        if self.trace is not None and stamp is not None and message_id and len(self.trace) < MAX_TRACE:
            self.trace.append((self.fingerprint(message_id), stamp, message_weight(text)))


def irc_chat(channel, stop, stats):
    login = os.environ.get("PEAKCLIP_TWITCH_IRC_LOGIN")
    token = os.environ.get("PEAKCLIP_TWITCH_IRC_TOKEN")
    oauth = bool(login and token)
    if oauth and (not re.fullmatch(r"[A-Za-z0-9_]+", login) or re.search(r"\s", token)):
        raise ProbeError("invalid_irc_credentials")
    stats.counts["oauth_configured"] = int(oauth)
    while not stop.is_set():
        try:
            with socket.create_connection(("irc.chat.twitch.tv", 6697), timeout=6) as tcp:
                with ssl.create_default_context().wrap_socket(tcp, server_hostname="irc.chat.twitch.tv") as wire:
                    def send(line):
                        wire.sendall((line + "\r\n").encode())

                    if oauth:
                        send(f"PASS oauth:{token.removeprefix('oauth:')}")
                    send(f"NICK {login if oauth else 'justinfan' + str(secrets.randbelow(10**8))}")
                    send("CAP REQ :twitch.tv/tags twitch.tv/commands")
                    send(f"JOIN #{channel}")
                    wire.settimeout(1)
                    stats.counts["tls_connections"] += 1
                    buffer = b""
                    while not stop.is_set():
                        try:
                            chunk = wire.recv(16_384)
                        except socket.timeout:
                            continue
                        if not chunk:
                            break
                        buffer += chunk
                        if len(buffer) > 256 * 1024:
                            raise ProbeError("irc_frame_budget")
                        while b"\r\n" in buffer:
                            raw, buffer = buffer.split(b"\r\n", 1)
                            line = raw.decode("utf-8", "replace")
                            if line.startswith("PING "):
                                stats.counts["ping"] += 1
                                send("PONG " + line[5:])
                                continue
                            if " RECONNECT" in line or line == "RECONNECT":
                                stats.counts["reconnect"] += 1
                                raise ConnectionError
                            if " 001 " in line:
                                stats.counts["welcome"] += 1
                            if " 366 " in line or f" JOIN #{channel}" in line:
                                stats.counts["join"] += 1
                            if "Login authentication failed" in line:
                                raise ProbeError("irc_authentication_failed")
                            if line.startswith("@") and " PRIVMSG " in line:
                                tags, _, rest = line.partition(" ")
                                values = dict(tag.split("=", 1) for tag in tags[1:].split(";") if "=" in tag)
                                t = values.get("tmi-sent-ts", "")
                                stamp = int(t) / 1000 if t.isdigit() else None
                                stats.message(stamp, values.get("user-id"), values.get("id"),
                                              rest.partition(" :")[2])
        except (OSError, ssl.SSLError):
            stats.counts["disconnect"] += 1
        stop.wait(2)


def pusher_chat(room, stop, stats):
    if not room or not str(room).isdigit():
        raise ProbeError("kick_chatroom_missing")
    import websocket

    key = os.environ.get("PEAKCLIP_KICK_PUSHER_KEY", DEFAULT_PUSHER_KEY)
    if not re.fullmatch(r"[A-Za-z0-9]+", key):
        raise ProbeError("kick_pusher_key_invalid")
    stats.counts["pusher_key_override"] = int(key != DEFAULT_PUSHER_KEY)
    while not stop.is_set():
        wire = None
        try:
            wire = websocket.create_connection(
                f"wss://ws-us2.pusher.com/app/{key}?protocol=7&client=js&version=8.4.0",
                origin="https://kick.com", timeout=6, redirect_limit=0,
            )
            wire.settimeout(1)
            while not stop.is_set():
                try:
                    raw = wire.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                if not raw:
                    break
                if len(raw) > 256 * 1024:
                    raise ProbeError("pusher_frame_budget")
                event = json.loads(raw)
                kind, data = event.get("event", ""), event.get("data")
                if kind == "pusher:connection_established":
                    stats.counts["pusher_connected"] += 1
                    wire.send(json.dumps({"event": "pusher:subscribe",
                                          "data": {"channel": f"chatrooms.{room}.v2"}}))
                elif kind == "pusher:ping":
                    stats.counts["ping"] += 1
                    wire.send(json.dumps({"event": "pusher:pong", "data": {}}))
                elif kind == "pusher:error":
                    error = json.loads(data) if isinstance(data, str) else data or {}
                    code = error.get("code")
                    if isinstance(code, int) and 4000 <= code <= 4999:
                        stats.counts["pusher_error_code"] = code
                    raise ProbeError("pusher_rejected")
                elif kind.endswith("subscription_succeeded"):
                    stats.counts["subscribed"] += 1
                elif kind.endswith("ChatMessageEvent"):
                    body = json.loads(data) if isinstance(data, str) else data or {}
                    sender = body.get("sender") or {}
                    stats.message(epoch(body.get("created_at")), sender.get("id") or sender.get("user_id"),
                                  str(body.get("id") or ""), body.get("content") or "")
        except websocket.WebSocketException:
            stats.counts["disconnect"] += 1
        finally:
            if wire:
                wire.close(timeout=1)
        stop.wait(2)


def centrifugo_chat(room, channel_id, stop, stats):
    """Probe the web client's guest feed, independent of the official webhook."""
    if not room or not str(room).isdigit() or not channel_id or not str(channel_id).isdigit():
        raise ProbeError("kick_chat_identity_missing")
    import websocket

    origin = "https://kick.com"
    base = "https://web.kick.com/api/v1/realtime"
    client = str(uuid.uuid4())
    with requests.Session() as session:
        def post(path, body):
            with session.post(base + path, json=body, headers={"Origin": origin},
                              timeout=(6, 6), allow_redirects=False) as response:
                if response.status_code != 200:
                    raise ProbeError(f"kick_chat_http_{response.status_code}")
                return response.json().get("data") or {}

        options = post(f"/channels/{channel_id}/chat/connection", {
            "client": {"id": client, "type": "web"},
            "capabilities": {"accepted_providers": [{"provider": "centrifugo"}]},
        })
        credentials = next((item.get("credentials", {}) for item in options.get("connections", [])
                            if item.get("provider") == "centrifugo"), {})
        url = credentials.get("url", "")
        parsed = urlsplit(url)
        if (parsed.scheme != "wss" or parsed.username or parsed.password
                or parsed.port not in (None, 443) or parsed.fragment
                or not re.fullmatch(r"realtime\.[a-z0-9-]+\.platform\.kick\.com", parsed.hostname or "")):
            raise ProbeError("kick_chat_unexpected_websocket")
        token = post("/auth/connection", {"client_id": client}).get("token")
        if not token:
            raise ProbeError("kick_chat_guest_grant_missing")
    try:
        wire = websocket.create_connection(url, origin=origin, timeout=6, redirect_limit=0)
    except websocket.WebSocketException as exc:
        raise ProbeError("centrifugo_connect_failed") from exc
    try:
        wire.send(json.dumps({"id": 1, "connect": {"token": token, "name": "js"}}))
        wire.settimeout(1)
        while not stop.is_set():
            try:
                frame = wire.recv()
            except websocket.WebSocketTimeoutException:
                continue
            if not frame:
                stats.counts["disconnect"] += 1
                break
            if len(frame) > 256 * 1024:
                raise ProbeError("centrifugo_frame_budget")
            for line in frame.splitlines():
                reply = json.loads(line)
                if not reply:
                    stats.counts["ping"] += 1
                    wire.send("{}")
                    continue
                if reply.get("error"):
                    code = reply["error"].get("code")
                    if isinstance(code, int):
                        stats.counts["centrifugo_error_code"] = code
                    raise ProbeError("centrifugo_rejected")
                if reply.get("id") == 1 and "connect" in reply:
                    stats.counts["centrifugo_connected"] += 1
                    wire.send(json.dumps({"id": 2, "subscribe": {"channel": f"chatrooms.{room}.v2"}}))
                if reply.get("id") == 2 and "subscribe" in reply:
                    stats.counts["subscribed"] += 1
                event = ((reply.get("push") or {}).get("pub") or {}).get("data") or {}
                if event.get("event", "").endswith("ChatMessageEvent"):
                    body = event.get("data") or {}
                    body = json.loads(body) if isinstance(body, str) else body
                    sender = body.get("sender") or {}
                    stats.message(epoch(body.get("created_at")), sender.get("id") or sender.get("user_id"),
                                  str(body.get("id") or ""), body.get("content") or "")
    except websocket.WebSocketException as exc:
        raise ProbeError("centrifugo_transport_failed") from exc
    finally:
        wire.close(timeout=1)


def capture(session, url, platform, seconds, bitrate, directory, max_spool, trace):
    hosts = HOSTS[platform]
    checked_url(url, hosts)
    for attempt in range(2):
        try:
            text = bounded_get(session, url, MAX_MANIFEST).decode("utf-8")
            break
        except requests.ConnectionError:
            if attempt:
                raise
            time.sleep(1)
    if not text.startswith("#EXTM3U"):
        raise ProbeError("not_hls")
    choices = list(variants(text, url))
    selected = max((v for v in choices if 0 < v["bitrate"] <= bitrate
                    and 0 < v["height"] <= 1080 and "avc1" in v["codecs"].lower()),
                   key=lambda v: (v["height"], v["bitrate"]), default=None)
    if choices and selected is None:
        raise ProbeError("no_h264_variant_under_cap")
    playlist_url = checked_url(selected["url"] if selected else url, hosts)
    stats = Counter()
    ads = AdMeasurement()
    segments = deque()
    init = set()
    disk = generation = 0
    spooled_seconds = 0.0
    last = None
    previous_sequence = None
    first_stamp = last_stamp = None
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        if stats["playlists"] or choices:
            try:
                text = bounded_get(session, playlist_url, MAX_MANIFEST).decode("utf-8")
            except (ProbeError, requests.RequestException, UnicodeError) as exc:
                stats["playlist_errors"] += 1
                if isinstance(exc, ProbeError):
                    stats[f"playlist_error_{exc}"] += 1
                if not stats["playlists"] and stats["playlist_errors"] >= 4:
                    raise
                time.sleep(min(3, max(0, seconds - (time.monotonic() - started))))
                continue
        playlist = media_playlist(text, playlist_url)
        ads.update(playlist["ad_tags"])
        stats["playlists"] += 1
        stats["dated_ranges_max"] = max(stats["dated_ranges_max"], playlist["dated_ranges"])
        stats["ad_ranges_max"] = max(stats["ad_ranges_max"], playlist["ad_ranges"])
        sequence = playlist["sequence"]
        if previous_sequence is not None and sequence < previous_sequence:
            generation += 1
            last = None
            stats["sequence_resets"] += 1
        if last is not None and sequence > last + 1:
            stats["sequence_missing"] += sequence - last - 1
        previous_sequence = sequence
        if playlist["unsupported"]:
            raise ProbeError("unsupported_" + "_".join(sorted(playlist["unsupported"])))
        for segment in playlist["segments"]:
            seq = segment["seq"]
            if last is not None and seq <= last:
                continue
            try:
                if segment["init"] and segment["init"] not in init:
                    bounded_get(session, checked_url(segment["init"], hosts), MAX_SEGMENT)
                    init.add(segment["init"])
                body = bounded_get(session, checked_url(segment["url"], hosts), MAX_SEGMENT)
                if len(body) > max_spool:
                    raise ProbeError("segment_exceeds_spool")
            except (ProbeError, requests.RequestException):
                stats["segment_errors"] += 1
                break  # retry while the missing segment is still in the sliding window
            while segments and (disk + len(body) > max_spool
                                or spooled_seconds + segment["duration"] > 360):
                old, size, old_duration = segments.popleft()
                old.unlink()
                disk -= size
                spooled_seconds -= old_duration
            target = directory / f"{generation}_{seq}.segment"
            target.write_bytes(body)
            segments.append((target, len(body), segment["duration"]))
            disk += len(body)
            spooled_seconds += segment["duration"]
            last = seq
            stats.setdefault("first_sequence", seq)
            stats["last_sequence"] = seq
            stats["segments"] += 1
            ads.record(segment)
            stats["bytes"] += len(body)
            stats["peak_disk_bytes"] = max(stats["peak_disk_bytes"], disk)
            stats["media_duration_s"] += segment["duration"]
            stats["discontinuities"] += int(segment["discontinuity"])
            stats["container_fmp4"] += int(bool(segment["init"]) or body[4:8] in (b"styp", b"moof"))
            stats["container_ts"] += int(len(body) > 188 and body[:1] == b"G" and body[188] == 0x47)
            stamp = segment["pdt"]
            if stamp is not None:
                first_stamp = stamp if first_stamp is None else first_stamp
                last_stamp = stamp + segment["duration"]
                stats["segments_with_pdt"] += 1
            if trace is not None and len(trace) < MAX_TRACE:
                trace.append((generation, seq, stamp, segment["duration"], segment["discontinuity"]))
            if time.monotonic() - started >= seconds:
                break
        if playlist["end"]:
            stats["endlist"] += 1
            break
        time.sleep(min(playlist["target"] / 2, max(0, seconds - (time.monotonic() - started))))
    elapsed = time.monotonic() - started
    return {**stats, "elapsed_s": round(elapsed, 3), "init_maps": len(init),
            "variant_bitrate": selected["bitrate"] if selected else None,
            "variant_height": selected["height"] if selected else None,
            "variant_fps": selected["fps"] if selected else None,
            "variant_codecs": selected["codecs"] if selected else None,
            "master_variants": [{key: v[key] for key in ("height", "fps", "bitrate", "codecs")}
                                | {"selected": v is selected} for v in choices],
            "ads": ads.summary(),
            "observed_bitrate": round(stats["bytes"] * 8 / stats["media_duration_s"])
            if stats["media_duration_s"] else None,
            "first_pdt": first_stamp, "last_pdt_end": last_stamp}


def channel_name(value, platform):
    if "://" in value:
        parsed = urlsplit(value)
        valid_hosts = {"twitch": ("twitch.tv", "www.twitch.tv"), "kick": ("kick.com", "www.kick.com")}
        if parsed.scheme != "https" or parsed.netloc.lower() not in valid_hosts[platform]:
            raise ProbeError("invalid_channel")
        value = parsed.path.strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,40}", value):
        raise ProbeError("invalid_channel")
    return value.lower()


def run_probe(args, channel):
    report = {"platform": args.platform, "probe_seconds": args.seconds,
              "environment": "developer_machine", "hls": {}, "chat": {}}
    stats = ChatStats(trace=args.trace is not None)
    stop = threading.Event()
    trace = [] if args.trace else None
    thread = None
    broadcast, started = None, None
    with tempfile.TemporaryDirectory(prefix="peakclip-stream-probe-") as spool, requests.Session() as session:
        try:
            source = twitch_source if args.platform == "twitch" else kick_source
            url, room, broadcast, started = source(session, channel)
            report["source"] = "available"
        except (ProbeError, requests.RequestException, ValueError, KeyError) as exc:
            report["source"] = str(exc) if isinstance(exc, ProbeError) else type(exc).__name__
            room, url = None, None

        def chat_worker():
            try:
                if args.platform == "twitch":
                    irc_chat(channel, stop, stats)
                elif args.kick_chat == "pusher":
                    pusher_chat(room[0], stop, stats)
                else:
                    centrifugo_chat(*room, stop, stats)
            except (ProbeError, ImportError, OSError, requests.RequestException,
                    ValueError, KeyError, TypeError) as exc:
                report["chat_error"] = str(exc) if isinstance(exc, ProbeError) else type(exc).__name__

        if args.platform == "twitch" or room:
            thread = threading.Thread(target=chat_worker, daemon=True)
            thread.start()
        try:
            if url:
                report["hls"] = capture(session, url, args.platform, args.seconds, args.max_bitrate,
                                        Path(spool), args.spool_mib * 1024**2, trace)
            elif thread:
                stop.wait(min(args.seconds, 30))
        except (ProbeError, requests.RequestException, OSError, ValueError, KeyError) as exc:
            report["hls_error"] = str(exc) if isinstance(exc, ProbeError) else type(exc).__name__
        finally:
            stop.set()
            if thread:
                thread.join(timeout=14)
    report["chat"] = dict(stats.counts)
    report["temporary_spool_removed"] = not Path(spool).exists()
    report["broadcast_started_epoch"] = started
    if args.trace:
        args.trace.write_text(json.dumps({"platform": args.platform, "started": started,
            "broadcast": broadcast, "hash_key": stats.key.hex(), "chat": stats.trace,
            "segments": trace}, allow_nan=False), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", help="live channel slug or HTTPS channel URL")
    parser.add_argument("--platform", choices=tuple(HOSTS), required=True)
    parser.add_argument("--seconds", type=int, default=300)
    parser.add_argument("--max-bitrate", type=int, default=8_000_000)
    parser.add_argument("--spool-mib", type=int, default=512)
    parser.add_argument("--kick-chat", choices=("centrifugo", "pusher"), default="centrifugo")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--trace", type=Path, help="optional private timing trace, keep outside Git")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 3600 or not 1 <= args.spool_mib <= 2048 or args.max_bitrate <= 0:
        parser.error("invalid duration, bitrate, or spool budget")
    try:
        channel = channel_name(args.channel, args.platform)
    except ProbeError as exc:
        parser.error(str(exc))
    report = run_probe(args, channel)
    serialized = json.dumps(report, indent=2, allow_nan=False)
    args.report.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)


if __name__ == "__main__":
    main()
