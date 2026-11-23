"""Provider-neutral event stream for the causal detector."""

from __future__ import annotations

import asyncio
import json
import math
import time
from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

KNOWN_BOTS = frozenset({
    "nightbot", "moobot", "streamelements", "streamlabs", "fossabot", "botrix",
    "sery_bot", "wizebot", "commanderroot",
})
MAX_JSON = 2 * 1024**2


class ChatError(RuntimeError):
    def __init__(self, code, *, permanent=False):
        self.code, self.permanent = code, permanent
        super().__init__(code)


@dataclass(frozen=True)
class LiveSource:
    broadcast_id: str
    master_url: str = field(repr=False)
    started_at: float | None = None
    channel_id: str | None = None
    room_id: str | None = None
    archive_url: str | None = None


@dataclass(frozen=True)
class ChatMessage:
    id: str
    t_server: float
    uid: str
    text: str = field(repr=False)


@dataclass(frozen=True)
class Coverage:
    connected: bool


@dataclass(frozen=True)
class Raid:
    id: str
    t_server: float


def epoch(value, *, assume_utc=False):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if assume_utc and stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.timestamp() if stamp.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def object_at(value, key):
    item = value.get(key) if isinstance(value, dict) else None
    return item if isinstance(item, dict) else {}


def identity(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    return str(value)


async def post_json(client, url, body, *, headers, reason):
    """Bound public bootstrap requests without including URLs or data in errors."""
    try:
        async with asyncio.timeout(12):
            async with client.stream("POST", url, json=body, headers=headers,
                                     follow_redirects=False) as response:
                if response.status_code != 200:
                    raise ChatError(f"{reason}_http_{response.status_code}")
                data = bytearray()
                async for chunk in response.aiter_bytes(64 * 1024):
                    if len(data) + len(chunk) > MAX_JSON:
                        raise ChatError(f"{reason}_body_limit")
                    data.extend(chunk)
        payload = json.loads(data)
    except (httpx.HTTPError, TimeoutError):
        raise ChatError(f"{reason}_unavailable") from None
    except (UnicodeError, ValueError):
        raise ChatError(f"{reason}_invalid_json") from None
    if not isinstance(payload, dict):
        raise ChatError(f"{reason}_invalid_json")
    return payload


class ChatClient(ABC):
    """One subscription with reconnects. The synchronous event sink runs on its loop."""

    def __init__(self, *, bots=(), retry_base=1, retention=1800, max_ids=100_000):
        if not math.isfinite(retry_base) or not 0 <= retry_base <= 30 or retention <= 0 or max_ids <= 0:
            raise ValueError("invalid chat limits")
        self.retry_base, self.retention, self.max_ids = retry_base, retention, max_ids
        self.bots = KNOWN_BOTS | {str(bot).casefold() for bot in bots}
        self._seen = OrderedDict()
        self._sink = None
        self.connected = False
        self.connections = self.reconnects = self.errors = 0
        self.last_error = None

    async def run(self, emit):
        if self._sink is not None:
            raise RuntimeError("chat subscription already running")
        self._sink = emit
        failures = 0
        try:
            while True:
                previous = self.connections
                try:
                    await self._session()
                except ChatError as error:
                    self.errors += 1
                    self.last_error = error.code
                    if error.permanent:
                        raise
                finally:
                    self._coverage(False)
                failures = 0 if self.connections > previous else min(failures + 1, 6)
                await asyncio.sleep(min(30, self.retry_base * 2**failures))
        finally:
            self._sink = None

    @abstractmethod
    async def _session(self):
        ...

    def _coverage(self, connected):
        if self.connected == connected:
            return
        self.connected = connected
        if connected:
            self.connections += 1
            self.reconnects = self.connections - 1
        self._sink(Coverage(connected))

    def _emit(self, event, *, login="", bot=False):
        if not self.connected or not event.id or not math.isfinite(event.t_server):
            return
        if isinstance(event, ChatMessage) and (
                not event.uid or bot or login.casefold() in self.bots or event.uid.casefold() in self.bots):
            return
        now = time.monotonic()
        while self._seen and next(iter(self._seen.values())) <= now - self.retention:
            self._seen.popitem(last=False)
        if event.id in self._seen:
            return
        self._seen[event.id] = now
        if len(self._seen) > self.max_ids:
            self._seen.popitem(last=False)
        self._sink(event)


async def refresh_master(source_lookup, broadcast_id):
    source = await source_lookup()
    if source is None:
        raise ChatError("broadcast_offline", permanent=True)
    if source.broadcast_id != broadcast_id:
        raise ChatError("broadcast_changed", permanent=True)
    return source.master_url


async def lookup_source(platform, channel):
    if platform == "twitch":
        from . import twitch_live

        async with httpx.AsyncClient(trust_env=False, timeout=8) as client:
            return await twitch_live.get_source(client, channel)
    if platform == "kick":
        from . import kick_live

        return await kick_live.get_source(channel)
    raise ValueError("invalid_stream_platform")
