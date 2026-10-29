"""Bounded, subtitle-only PNG preview when browser libass is unavailable.

The source image is transparent. This lets the same frame sit above either a
plain clip or the browser's footage composite without replacing the video.
"""
import math
import os
import subprocess
import tempfile
from contextlib import contextmanager
from secrets import token_hex
from threading import BoundedSemaphore

from fastapi import HTTPException

import cutter
import subtitles as subs
from config import FFMPEG
from jobs import bus
from settings import settings


SLOTS = 2
LEASE_SECONDS = 20  # ffmpeg itself is limited to eight seconds.
MAX_PNG_BYTES = 4 * 1024 * 1024
_KEY_PREFIX = "subtitle-frame:slot"
_local_slots = BoundedSemaphore(SLOTS)
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


def _busy():
    return HTTPException(503, "Предпросмотр занят. Повторите через несколько секунд",
                         headers={"Retry-After": "5"})


@contextmanager
def slot():
    """Reserve a shared service slot, expiring after worker loss."""
    if not settings.redis_url:
        if not _local_slots.acquire(blocking=False):
            raise _busy()
        try:
            yield
        finally:
            _local_slots.release()
        return

    try:
        connection = bus.raw_client()
    except Exception as exc:
        raise _busy() from exc
    if connection is None:
        raise _busy()
    token = token_hex(16)
    key = None
    try:
        for number in range(SLOTS):
            candidate = f"{_KEY_PREFIX}:{number}"
            if connection.set(candidate, token, nx=True, ex=LEASE_SECONDS):
                key = candidate
                break
    except Exception as exc:
        raise _busy() from exc
    if key is None:
        raise _busy()
    try:
        yield
    finally:
        try:
            connection.eval(_RELEASE, 1, key, token)
        except Exception:
            # Lease expiry releases the slot if Redis fails during cleanup.
            pass


def preview_time(value, doc):
    """Validate and quantize seek time; do not pass arbitrary floats to ffmpeg."""
    try:
        duration = float(doc.get("duration") or 0)
    except (TypeError, ValueError, OverflowError):
        duration = 0
    if not math.isfinite(value) or value < 0 or value > 36000:
        raise HTTPException(422, "Некорректное время предпросмотра")
    if not math.isfinite(duration) or duration <= 0 or value > duration:
        raise HTTPException(422, "Время вне клипа")
    return min(math.floor(value * 4 + 0.5) / 4, duration)


def render(doc, style, target, position, seconds):
    """Render one transparent ASS frame using fixed arguments and fonts."""
    width, height = (1280, 720) if target == "horizontal" else (720, 1280)
    ass = subs.subtitles_ass(doc, style, target, position)
    if not ass:
        raise HTTPException(404, {"code": "no_words",
                                  "message": "У этого клипа нет слов для субтитров"})
    with tempfile.TemporaryDirectory(prefix="peakclip-subtitle-frame-") as folder:
        track = os.path.join(folder, "track.ass")
        with open(track, "w", encoding="utf-8-sig") as handle:
            handle.write(ass)
        filter_expr, _staged = cutter.prepare_subtitle_burn(
            track, folder, style, tag="preview")
        filter_expr = ("format=rgba,colorchannelmixer=aa=0,"
                       f"setpts=PTS+{seconds:.2f}/TB,{filter_expr}:alpha=1")
        output = os.path.join(folder, "frame.png")
        command = [FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y",
                   "-filter_threads", "1", "-threads", "1", "-f", "lavfi",
                   "-i", f"color=c=black:s={width}x{height}:r=1:d=1",
                   "-vf", filter_expr, "-frames:v", "1", "-an",
                   "-compression_level", "3", output]
        try:
            subprocess.run(command, cwd=folder, capture_output=True,
                           timeout=8, check=True)
            size = os.path.getsize(output)
            if size <= 0 or size > MAX_PNG_BYTES:
                raise ValueError("PNG size out of bounds")
            with open(output, "rb") as handle:
                return handle.read()
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise HTTPException(503, "Не удалось построить кадр предпросмотра",
                                headers={"Retry-After": "5"}) from exc
