"""Public Kick stream state and the guest Centrifugo subscription."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .chat import ChatClient, ChatError, ChatMessage, LiveSource, Raid, epoch, identity, object_at, post_json
from .hls import checked_url

ORIGIN = "https://kick.com"
REALTIME = "https://web.kick.com/api/v1/realtime"
CHANNEL = re.compile(r"[a-z0-9_-]{1,50}\Z", re.IGNORECASE | re.ASCII)
WS_HOST = re.compile(r"realtime\.[a-z0-9-]+\.platform\.kick\.com\Z")
MAX_FRAME = 256 * 1024
_METADATA_LOCK = threading.Lock()


def channel_name(channel):
    if not CHANNEL.fullmatch(channel):
        raise ChatError("invalid_kick_channel", permanent=True)
    return channel.lower()


def _numeric_id(value):
    value = identity(value)
    return value if value.isascii() and value.isdecimal() and len(value) <= 20 else ""


def _archive_url(live, channel):
    if not channel:
        return None
    video_id = identity(object_at(live, "video").get("uuid"))
    try:
        parsed = uuid.UUID(video_id)
    except ValueError:
        return None
    return f"{ORIGIN}/{channel}/videos/{parsed}" if str(parsed) == video_id.lower() else None


def parse_source(payload, channel_slug=None):
    live = object_at(payload, "livestream")
    if not live or live.get("is_live") is False:
        return None
    broadcast, room, channel = (identity(live.get("id")), _numeric_id(object_at(payload, "chatroom").get("id")),
                                _numeric_id(payload.get("id")))
    playback = live.get("playback_url") or payload.get("playback_url")
    if not broadcast or not room or not channel or not isinstance(playback, str) or not playback:
        raise ChatError("kick_live_metadata_incomplete")
    checked_url(playback, "kick")
    started_at = (epoch(live.get("start_time"), assume_utc=True) or
                  epoch(live.get("created_at"), assume_utc=True))
    return LiveSource(broadcast, playback, started_at, channel, room,
                      _archive_url(live, channel_slug))


def _metadata(channel):
    # Reuse the bounded website GET and headers of the existing VOD adapter.
    from kick_vod import KickSourceError, KickVideoNotFound, _get, _ReplayBudget

    with _METADATA_LOCK:
        budget = _ReplayBudget()
        budget.deadline = time.monotonic() + 18
        try:
            return _get(f"{ORIGIN}/api/v2/channels/{channel}", budget=budget)
        except KickVideoNotFound:
            return {}
        except KickSourceError:
            raise ChatError("kick_metadata_unavailable") from None


async def get_source(channel):
    channel = channel_name(channel)
    return parse_source(await asyncio.to_thread(_metadata, channel), channel)


async def get_archive(channel, broadcast_id):
    channel = channel_name(channel)
    payload = await asyncio.to_thread(_metadata, channel)
    for field in ("livestream", "previous_livestream"):
        live = object_at(payload, field)
        if identity(live.get("id")) == broadcast_id:
            if archive := _archive_url(live, channel):
                return archive
    return None


def _check_socket(url):
    if isinstance(url, str):
        try:
            parsed = urlsplit(url)
            if (parsed.scheme == "wss" and parsed.port in (None, 443)
                    and parsed.username is None and parsed.password is None
                    and not parsed.fragment and "\\" not in url and not any(ord(c) < 33 for c in url)
                    and WS_HOST.fullmatch(parsed.hostname or "")):
                return url
        except ValueError:
            pass
    raise ChatError("kick_chat_unexpected_websocket", permanent=True)


class _DirectSocket(connect):
    def process_redirect(self, exc):
        return exc


async def guest_credentials(client, channel_id):
    client_id = str(uuid.uuid4())
    async def post(path, payload):
        response = await post_json(client, REALTIME + path, payload,
                                   headers={"Origin": ORIGIN}, reason="kick_chat")
        return object_at(response, "data")

    options = await post(f"/channels/{channel_id}/chat/connection", {
        "client": {"id": client_id, "type": "web"},
        "capabilities": {"accepted_providers": [{"provider": "centrifugo"}]},
    })
    connections = options.get("connections")
    if not isinstance(connections, list):
        raise ChatError("kick_chat_centrifugo_missing")
    credentials = next((object_at(item, "credentials") for item in connections
                        if isinstance(item, dict) and item.get("provider") == "centrifugo"), {})
    url = _check_socket(credentials.get("url"))
    token = (await post("/auth/connection", {"client_id": client_id})).get("token")
    if not isinstance(token, str) or not token:
        raise ChatError("kick_chat_guest_grant_missing")
    return url, token


class KickChat(ChatClient):
    def __init__(self, channel_id, room_id, *, client=None, credentials=None, opener=None, **limits):
        super().__init__(**limits)
        self.channel_id, self.room_id = _numeric_id(channel_id), _numeric_id(room_id)
        if not self.channel_id or not self.room_id:
            raise ChatError("kick_chat_identity_missing", permanent=True)
        if client is None and credentials is None:
            raise ValueError("a guest HTTP client is required")
        self.subscription = f"chatrooms.{self.room_id}.v2"
        self._credentials = credentials or (lambda: guest_credentials(client, self.channel_id))
        self._open = opener or self._open_socket

    @staticmethod
    def _open_socket(url):
        return _DirectSocket(_check_socket(url), origin=ORIGIN, proxy=None, compression=None,
                             open_timeout=10, close_timeout=2, max_size=MAX_FRAME, max_queue=16)

    async def _session(self):
        try:
            url, token = await self._credentials()
            async with self._open(url) as socket:
                try:
                    await self._send(socket, {"id": 1, "connect": {"token": token, "name": "js"}})
                    await self._read(socket)
                finally:
                    self._coverage(False)
        except (TimeoutError, WebSocketException, OSError):
            raise ChatError("kick_chat_transport") from None
        except (UnicodeError, ValueError):
            raise ChatError("kick_chat_invalid_frame") from None

    @staticmethod
    async def _send(socket, message):
        async with asyncio.timeout(5):
            await socket.send(json.dumps(message, separators=(",", ":")))

    async def _read(self, socket):
        loop = asyncio.get_running_loop()
        subscribe_deadline = loop.time() + 15
        idle_timeout = 75
        requested = False
        while True:
            async with asyncio.timeout(idle_timeout if self.connected else max(0, subscribe_deadline - loop.time())):
                frame = await socket.recv()
            for raw in frame.splitlines():
                if not raw:
                    continue
                reply = json.loads(raw)
                if not isinstance(reply, dict):
                    raise ChatError("kick_chat_invalid_frame")
                if not reply:
                    await self._send(socket, {})
                elif reply.get("error"):
                    raise ChatError("kick_chat_subscription_rejected")
                elif reply.get("id") == 1 and "connect" in reply and not requested:
                    period = object_at(reply, "connect").get("ping")
                    if isinstance(period, int) and not isinstance(period, bool) and period > 0:
                        idle_timeout = min(180, max(10, 2 * period + 5))
                    await self._send(socket, {"id": 2, "subscribe": {"channel": self.subscription}})
                    requested = True
                elif reply.get("id") == 2 and "subscribe" in reply and requested:
                    self._coverage(True)
                else:
                    push = object_at(reply, "push")
                    if "disconnect" in push or push.get("channel") == self.subscription and "unsubscribe" in push:
                        return
                    if push.get("channel") in (None, self.subscription):
                        self._publication(object_at(object_at(push, "pub"), "data"))

    def _publication(self, publication):
        event = publication.get("event")
        if not isinstance(event, str):
            return
        body = publication.get("data")
        if isinstance(body, str):
            body = json.loads(body)
        if not isinstance(body, dict):
            return
        stamp = epoch(body.get("created_at"), assume_utc=True)
        if stamp is None:
            return
        message_id = identity(body.get("id"))
        if event.endswith("ChatMessageEvent"):
            sender = object_at(body, "sender")
            uid = identity(sender.get("id") or sender.get("user_id"))
            login = identity(sender.get("username") or sender.get("slug"))
            text = body.get("content")
            badges = object_at(sender, "identity").get("badges")
            bot = isinstance(badges, list) and any(isinstance(badge, dict) and badge.get("type") == "bot"
                                                  for badge in badges)
            if isinstance(text, str):
                self._emit(ChatMessage(message_id, stamp, uid, text), login=login, bot=bot)
        elif event.endswith(("RaidEvent", "ChannelRaidEvent")):
            self._emit(Raid(message_id, stamp))
