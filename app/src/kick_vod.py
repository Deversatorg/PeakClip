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


def _pause(seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        progress.check_cancelled()
        time.sleep(max(0, min(1.0, until - time.monotonic())))


def _get(url, *, params=None):
    last = None
    for attempt in range(7):
        progress.check_cancelled()
        try:
            response = _SESSION.get(url, params=params, headers=_HEADERS,
                                    timeout=(8, 30), allow_redirects=False)
            if response.status_code in (403, 423):
                raise KickSourceError("Kick ограничил доступ к записи или архиву чата")
            if response.status_code == 404:
                raise KickVideoNotFound("Запись Kick не найдена или больше не доступна")
            if response.status_code == 429 or response.status_code >= 500:
                last = f"HTTP {response.status_code}"
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        delay = float(retry_after)
                    except ValueError:
                        delay = 0
                    _pause(min(60, max(delay, min(30, 2 ** attempt * 2))))
                    continue
            elif response.status_code != 200:
                raise KickSourceError(f"Kick не отдал данные записи (HTTP {response.status_code})")
            else:
                data = response.json()
                if isinstance(data, dict):
                    return data
                raise KickSourceError("Kick вернул данные неожиданного формата")
        except (requests.RequestException, ValueError) as exc:
            if isinstance(exc, KickSourceError):
                raise
            last = type(exc).__name__
        if attempt < 6:
            _pause(min(8, 0.5 * 2 ** attempt))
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
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=folder, prefix=".kick-",
                suffix=".json", delete=False) as handle:
            temporary = handle.name
            json.dump(value, handle, ensure_ascii=False)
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
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def metadata(url, *, use_cache=True):
    """Validated metadata with a stable recording-relative clock."""
    channel, video_id = _parts(url)
    path = _metadata_cache_path(video_id)
    if use_cache and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                cached = json.load(handle)
            if (cached.get("id") == video_id and cached.get("channel", "").lower() == channel.lower()
                    and cached.get("duration") and cached.get("start_time")):
                return cached
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    source = ""
    try:
        legacy = _get(f"https://kick.com/api/v1/video/{video_id}")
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
        channel_data = _get(f"https://kick.com/api/v2/channels/{channel}")
        channel_id = channel_data.get("id")
        if channel_data.get("slug", "").lower() != channel.lower() or not str(channel_id).isdigit():
            raise KickSourceError("Kick вернул данные другого канала")
        payload = _get(f"https://web.kick.com/api/v1/channels/{channel_id}/videos/{video_id}")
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


def _page(channel_id, cursor):
    try:
        payload = _get(f"https://kick.com/api/v2/channels/{channel_id}/messages",
                       params={"cursor": cursor})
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
        try:
            with open(path, encoding="utf-8") as handle:
                cached = json.load(handle)
            if (cached.get("complete") is True and cached.get("start_time") == info["start_time"]
                    and cached.get("duration") == info["duration"] and
                    isinstance(cached.get("messages"), list)):
                return cached["messages"]
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    started = _date(info["start_time"])
    end = started + timedelta(seconds=info["duration"])
    cursor = str(int((end.timestamp() + 1) * 1_000_000))
    seen_cursors, seen_pages, messages = set(), set(), {}
    pages = 0
    progress.set_stage("scanning")
    while True:
        progress.check_cancelled()
        if cursor in seen_cursors:
            raise KickSourceError("Архив чата Kick повторил страницу; выгрузка неполная")
        seen_cursors.add(cursor)
        rows, next_cursor = _page(info["channel_id"], cursor)
        pages += 1
        if pages % 100 == 0:
            print(f"Kick chat: {pages} pages, {len(messages)} messages")
        if pages > 100_000:
            raise KickSourceError("Архив чата Kick превысил безопасный предел страниц")
        ids = frozenset(str(row.get("id")) for row in rows if isinstance(row, dict))
        if ids and ids in seen_pages:
            raise KickSourceError("Архив чата Kick повторил страницу; выгрузка неполная")
        if ids:
            seen_pages.add(ids)
        oldest = None
        for raw in rows:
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
