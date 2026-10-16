"""Completed Kick VOD metadata and replay chat.

Kick's public developer API does not expose VOD replay. These are the website's
read-only endpoints; all URL components come from the strict sources.normalize
contract. A failed or incomplete history is never treated as a quiet chat.
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests

import progress
from config import CACHE_DIR
from utils import extract_vod_id


class KickSourceError(ValueError):
    """A completed, public recording or its complete replay is unavailable."""


class KickVideoNotFound(KickSourceError):
    """Only this error permits the current website metadata fallback."""


_HEADERS = {"Accept": "application/json", "User-Agent": "Mozilla/5.0 Peakclip/1.0"}
_SESSION = requests.Session()
_EMOTE = re.compile(r"\[emote:[^:\]]+:([^\]]+)\]")

# A Kick replay page is normally only a few hundred chat messages. These caps
# leave room for that shape while preventing one active VOD from monopolizing
# the worker or cache volume. Pilot plans allow up to 12-hour recordings.
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_REPLAY_PAGES = 5_000
MAX_REPLAY_MESSAGES = 250_000
MAX_REPLAY_BYTES = 64 * 1024 * 1024
MAX_REPLAY_SECONDS = 15 * 60
MAX_CACHE_FILE_BYTES = 64 * 1024 * 1024
MAX_KICK_CACHE_BYTES = 1024 * 1024 * 1024
KICK_CACHE_TTL_SECONDS = 14 * 24 * 60 * 60
_CACHE_LOCK = threading.RLock()


class KickReplayLimitError(KickSourceError):
    """The replay exceeded a pilot safety bound; a partial replay is unusable."""


class _ReplayBudget:
    def __init__(self):
        self.deadline = time.monotonic() + MAX_REPLAY_SECONDS
        self.bytes_read = 0
        self.messages_read = 0

    def check_time(self):
        progress.check_cancelled()
        if time.monotonic() >= self.deadline:
            raise KickReplayLimitError(
                "Архив чата Kick обрабатывается слишком долго. Попробуйте более короткую запись.")

    def add_bytes(self, count):
        self.check_time()
        if count > MAX_RESPONSE_BYTES:
            raise KickReplayLimitError(
                "Ответ Kick слишком велик для безопасной обработки. Попробуйте другую запись.")
        self.bytes_read += count
        if self.bytes_read > MAX_REPLAY_BYTES:
            raise KickReplayLimitError(
                "Архив чата Kick слишком велик для безопасной обработки. Попробуйте более короткую запись.")

    def add_messages(self, count):
        self.check_time()
        self.messages_read += count
        if self.messages_read > MAX_REPLAY_MESSAGES:
            raise KickReplayLimitError(
                "В архиве чата Kick слишком много сообщений для безопасной обработки. "
                "Попробуйте менее активную или более короткую запись.")


class _BoundedTextWriter:
    """Count encoded output bytes while json.dump streams to its temp file."""

    def __init__(self, handle, limit):
        self.handle = handle
        self.limit = limit
        self.size = 0

    def write(self, value):
        encoded_size = len(value.encode("utf-8"))
        self.size += encoded_size
        if self.size > self.limit:
            raise KickReplayLimitError(
                "Архив чата Kick слишком велик для безопасного кэширования. "
                "Попробуйте более короткую запись.")
        if self.size % (1024 * 1024) < encoded_size:
            progress.check_cancelled()
        return self.handle.write(value)


def _active_vod_ids():
    """Return active source ids; None means the DB could not be checked safely."""
    from settings import settings
    if not settings.database_url:
        return set()
    try:
        from sqlalchemy import select
        from db import session_factory
        from models import Job
        with session_factory()() as db:
            return {str(value).lower() for value in db.scalars(select(Job.vod_id).where(
                Job.status.in_(("queued", "running")), Job.platform == "kick")) if value}
    except Exception:
        # A failed active-run check must not delete a cache another worker may
        # be reading. Cache writes can be skipped until the DB is reachable.
        return None


def _cache_entries():
    try:
        names = os.listdir(CACHE_DIR)
    except OSError:
        return []
    found = []
    for name in names:
        match = re.fullmatch(r"kick_(?:meta|chat)_([0-9a-fA-F-]{36})\.json", name)
        if not match:
            continue
        path = os.path.join(CACHE_DIR, name)
        try:
            stat = os.stat(path)
        except OSError:
            continue
        found.append((path, match.group(1).lower(), stat.st_size, stat.st_mtime))
    return found


def _prune_kick_cache(*, required_bytes=0, replacing=None, now=None, active_vods=None):
    """Expire old Kick cache and make room without removing an active VOD."""
    if active_vods is None:
        active_vods = _active_vod_ids()
    if active_vods is None:
        return False
    now = time.time() if now is None else now
    active_vods = {str(value).lower() for value in active_vods}
    replacing = os.path.abspath(replacing) if replacing else None
    with _CACHE_LOCK:
        entries = _cache_entries()
        for path, vod_id, _size, modified in entries:
            if now - modified > KICK_CACHE_TTL_SECONDS and vod_id not in active_vods:
                try:
                    os.remove(path)
                except OSError:
                    pass
        entries = _cache_entries()
        total = sum(size for _path, _vod, size, _modified in entries)
        replacing_size = next((size for path, _vod, size, _mtime in entries
                               if os.path.abspath(path) == replacing), 0)
        projected = total - replacing_size + required_bytes
        for path, vod_id, size, _modified in sorted(entries, key=lambda item: item[3]):
            if projected <= MAX_KICK_CACHE_BYTES:
                break
            if vod_id in active_vods or os.path.abspath(path) == replacing:
                continue
            try:
                os.remove(path)
                projected -= size
            except OSError:
                pass
        return projected <= MAX_KICK_CACHE_BYTES


def _read_cache(path, vod_id):
    """Read only bounded, fresh cache entries; leave active files alone."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    active = _active_vod_ids()
    is_active = active is None or vod_id.lower() in active
    if stat.st_size > MAX_CACHE_FILE_BYTES:
        if not is_active:
            try:
                os.remove(path)
            except OSError:
                pass
        return None
    if time.time() - stat.st_mtime > KICK_CACHE_TTL_SECONDS:
        if not is_active:
            try:
                os.remove(path)
            except OSError:
                pass
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return None


def _pause(seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        progress.check_cancelled()
        time.sleep(max(0, min(1.0, until - time.monotonic())))


def _response_body(response, budget=None):
    headers = getattr(response, "headers", {}) or {}
    try:
        content_length = int(headers.get("Content-Length", ""))
    except (TypeError, ValueError):
        content_length = 0
    if content_length > MAX_RESPONSE_BYTES:
        raise KickReplayLimitError(
            "Ответ Kick слишком велик для безопасной обработки. Попробуйте другую запись.")

    body = bytearray()
    total = 0
    iterator = getattr(response, "iter_content", None)
    if callable(iterator):
        for chunk in iterator(chunk_size=getattr(budget, "response_chunk_size", 64 * 1024)):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                raise KickReplayLimitError(
                    "Ответ Kick слишком велик для безопасной обработки. Попробуйте другую запись.")
            if budget is not None:
                budget.add_bytes(len(chunk))
            body.extend(chunk)
            if budget is not None:
                budget.check_time()
        return bytes(body)

    # Keeps small fake responses and older adapters usable; production
    # requests always uses stream=True and the bounded byte reader above.
    data = response.json()
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    if len(body) > MAX_RESPONSE_BYTES:
        raise KickReplayLimitError(
            "Ответ Kick слишком велик для безопасной обработки. Попробуйте другую запись.")
    if budget is not None:
        budget.add_bytes(len(body))
    return body


def _get(url, *, params=None, budget=None):
    last = None
    for attempt in range(3):
        progress.check_cancelled()
        if budget is not None:
            budget.check_time()
        response = None
        try:
            timeout = (5, 15)
            if budget is not None:
                remaining = max(0.001, budget.deadline - time.monotonic())
                timeout = (min(5, remaining), min(15, remaining))
            response = _SESSION.get(url, params=params, headers=_HEADERS,
                                    timeout=timeout, allow_redirects=False, stream=True)
            if response.status_code in (403, 423):
                raise KickSourceError("Kick ограничил доступ к записи или архиву чата")
            if response.status_code == 404:
                raise KickVideoNotFound("Запись Kick не найдена или больше не доступна")
            if response.status_code == 429 or response.status_code >= 500:
                last = f"HTTP {response.status_code}"
                if attempt < 2:
                    delay = min(15, 2 ** (attempt + 1))
                    if response.status_code == 429:
                        try:
                            retry_after = float(response.headers.get("Retry-After", ""))
                        except (TypeError, ValueError):
                            retry_after = 0
                        delay = min(15, max(delay, retry_after))
                    if budget is not None:
                        delay = min(delay, max(0, budget.deadline - time.monotonic()))
                    _pause(delay)
                    continue
            elif response.status_code != 200:
                raise KickSourceError(f"Kick не отдал данные записи (HTTP {response.status_code})")
            else:
                data = json.loads(_response_body(response, budget=budget))
                if isinstance(data, dict):
                    return data
                raise KickSourceError("Kick вернул данные неожиданного формата")
        except (requests.RequestException, ValueError) as exc:
            if isinstance(exc, KickSourceError):
                raise
            last = type(exc).__name__
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
        if attempt < 2:
            delay = min(4, 0.5 * 2 ** attempt)
            if budget is not None:
                delay = min(delay, max(0, budget.deadline - time.monotonic()))
            _pause(delay)
    raise KickSourceError(f"Kick не ответил после повторных запросов ({last})")


def _parts(url):
    parts = [p for p in urlsplit(url).path.split("/") if p]
    if len(parts) != 3 or parts[1] != "videos":
        raise KickSourceError("Нужна ссылка на завершённую запись Kick")
    return parts[0], extract_vod_id(url)


def _date(value):
    if not isinstance(value, str):
        raise KickSourceError("Kick не отдал время начала записи")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise KickSourceError("Kick отдал неверное время начала записи") from exc
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _positive_duration(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise KickSourceError("Kick не отдал длительность записи")
    duration = float(value)
    if not math.isfinite(duration) or duration <= 0:
        raise KickSourceError("Kick не отдал длительность записи")
    return duration


def _metadata_cache_path(video_id):
    return os.path.join(CACHE_DIR, f"kick_meta_{video_id}.json")


def _chat_cache_path(video_id):
    return os.path.join(CACHE_DIR, f"kick_chat_{video_id}.json")


def _atomic_json(path, value):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    temporary = None
    try:
        with _CACHE_LOCK:
            with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=folder, prefix=".kick-",
                    suffix=".json", delete=False) as handle:
                temporary = handle.name
                writer = _BoundedTextWriter(handle, MAX_CACHE_FILE_BYTES)
                json.dump(value, writer, ensure_ascii=False)
                handle.flush()
            if not _prune_kick_cache(required_bytes=writer.size, replacing=path):
                return False
            for attempt in range(10):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if attempt == 9:
                        raise
                    # Windows can briefly deny replacement while another request
                    # publishes the same cache entry.
                    time.sleep(0.02 * (attempt + 1))
        return True
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def metadata(url, *, use_cache=True, budget=None):
    """Validated metadata with a stable recording-relative clock."""
    channel, video_id = _parts(url)
    path = _metadata_cache_path(video_id)
    if use_cache and os.path.exists(path):
        cached = _read_cache(path, video_id)
        if (isinstance(cached, dict) and cached.get("id") == video_id
                and str(cached.get("channel", "")).lower() == channel.lower()
                and cached.get("duration") and cached.get("start_time")):
            return cached

    source = ""
    try:
        legacy = _get(f"https://kick.com/api/v1/video/{video_id}", budget=budget)
    except KickVideoNotFound:
        legacy = None
    if legacy is not None:
        stream = legacy.get("livestream") or {}
        owner = stream.get("channel") or {}
        if (str(legacy.get("uuid", video_id)).lower() != video_id or
                owner.get("slug", "").lower() != channel.lower()):
            raise KickSourceError("Kick вернул метаданные другой записи")
        if stream.get("is_live") is True or legacy.get("is_live") is True:
            raise KickSourceError("Дождитесь завершения трансляции Kick")
        duration = _positive_duration(stream.get("duration")) / 1000
        started = _date(stream.get("start_time"))
        channel_id = owner.get("id")
        title = stream.get("session_title") or channel
        source = legacy.get("source") or ""
    else:
        channel_data = _get(f"https://kick.com/api/v2/channels/{channel}", budget=budget)
        channel_id = channel_data.get("id")
        if channel_data.get("slug", "").lower() != channel.lower() or not str(channel_id).isdigit():
            raise KickSourceError("Kick вернул данные другого канала")
        payload = _get(f"https://web.kick.com/api/v1/channels/{channel_id}/videos/{video_id}", budget=budget)
        video = payload.get("data") or {}
        owner = video.get("channel") or {}
        if (str(video.get("id", "")).lower() != video_id or
                str(owner.get("id", "")) != str(channel_id) or
                owner.get("slug", "").lower() != channel.lower()):
            raise KickSourceError("Kick вернул метаданные другой записи")
        if video.get("status") != "public" or video.get("is_live") is not False:
            raise KickSourceError("Нужна публичная завершённая запись Kick")
        duration = _positive_duration(video.get("duration"))
        started = _date(video.get("start_time"))
        title = video.get("title") or channel
        source = video.get("source") or video.get("playback_url") or ""

    if not str(channel_id).isdigit():
        raise KickSourceError("Kick не отдал идентификатор канала")
    result = {"id": video_id, "channel": channel, "channel_id": str(channel_id),
              "title": title, "duration": duration,
              "start_time": started.isoformat(),
              "source": source if isinstance(source, str) and source.startswith("https://") else ""}
    _atomic_json(path, result)
    return result


def _page(channel_id, cursor, budget=None):
    try:
        payload = _get(f"https://kick.com/api/v2/channels/{channel_id}/messages",
                       params={"cursor": cursor}, budget=budget)
    except KickVideoNotFound as exc:
        raise KickSourceError("Архив чата Kick недоступен для этой записи") from exc
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
        raise KickSourceError("Kick изменил формат архива чата")
    next_cursor = data.get("cursor")
    if next_cursor is not None and (not isinstance(next_cursor, str) or not next_cursor.isdigit()):
        raise KickSourceError("Kick отдал неверный указатель архива чата")
    return data["messages"], next_cursor


def _message(raw, started, duration):
    if not isinstance(raw, dict) or raw.get("id") is None:
        return None
    try:
        offset = (_date(raw.get("created_at")) - started).total_seconds()
    except KickSourceError:
        return None
    if offset < 0 or offset >= duration:
        return None
    sender = raw.get("sender") or raw.get("user") or {}
    if not isinstance(sender, dict):
        sender = {}
    content = raw.get("content") or raw.get("message") or ""
    if not isinstance(content, str):
        return None
    content = _EMOTE.sub(lambda m: m.group(1), content).strip()
    if not content:
        return None
    return {"t": offset, "uid": str(sender.get("user_id") or sender.get("id") or "unknown"),
            "text": content, "id": str(raw["id"])}


def chat(url, info=None, *, use_cache=True):
    """Fetch all replay pages before returning any messages to the scorer."""
    info = info or metadata(url)
    path = _chat_cache_path(info["id"])
    if use_cache and os.path.exists(path):
        cached = _read_cache(path, info["id"])
        if (isinstance(cached, dict) and cached.get("complete") is True
                and cached.get("start_time") == info["start_time"]
                and cached.get("duration") == info["duration"]
                and isinstance(cached.get("messages"), list)):
            return cached["messages"]

    started = _date(info["start_time"])
    end = started + timedelta(seconds=info["duration"])
    cursor = str(int((end.timestamp() + 1) * 1_000_000))
    seen_cursors, seen_pages, messages = set(), set(), {}
    budget = _ReplayBudget()
    pages = 0
    progress.set_stage("scanning")
    while True:
        budget.check_time()
        if pages >= MAX_REPLAY_PAGES:
            raise KickReplayLimitError(
                "Архив чата Kick состоит из слишком большого числа страниц. "
                "Попробуйте более короткую запись.")
        if cursor in seen_cursors:
            raise KickSourceError("Архив чата Kick повторил страницу; выгрузка неполная")
        seen_cursors.add(cursor)
        rows, next_cursor = _page(info["channel_id"], cursor, budget=budget)
        pages += 1
        if pages % 100 == 0:
            print(f"Kick chat: {pages} pages, {len(messages)} messages")
        budget.add_messages(len(rows))
        ids = frozenset(str(row.get("id")) for row in rows if isinstance(row, dict))
        if ids and ids in seen_pages:
            raise KickSourceError("Архив чата Kick повторил страницу; выгрузка неполная")
        if ids:
            seen_pages.add(ids)
        oldest = None
        for index, raw in enumerate(rows):
            if index % 1000 == 0:
                budget.check_time()
            if not isinstance(raw, dict):
                continue
            try:
                timestamp = _date(raw.get("created_at"))
            except KickSourceError:
                continue
            oldest = timestamp if oldest is None else min(oldest, timestamp)
            item = _message(raw, started, info["duration"])
            if item:
                messages[item["id"]] = item
        progress.set_scan(min(int((end - oldest).total_seconds()), int(info["duration"]))
                          if oldest else 0, int(info["duration"]), len(messages))
        if oldest is not None and oldest < started:
            break
        if next_cursor is None:
            break
        if int(next_cursor) >= int(cursor):
            raise KickSourceError("Архив чата Kick перестал переходить к началу записи")
        cursor = next_cursor
    if not messages:
        raise KickSourceError("Kick не отдал сообщения чата для этой записи")
    ordered = sorted(messages.values(), key=lambda item: (item["t"], item["id"]))
    _atomic_json(path, {"complete": True, "start_time": info["start_time"],
                        "duration": info["duration"], "messages": ordered})
    progress.set_scan(int(info["duration"]), int(info["duration"]), len(ordered))
    return ordered
