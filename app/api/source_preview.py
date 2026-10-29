"""Limit simultaneous yt-dlp metadata probes made by API workers.

The pilot has three API processes. Redis leases give them one shared capacity;
the local single-process tool uses a small in-memory semaphore instead.
"""
from contextlib import contextmanager
from secrets import token_hex
from threading import BoundedSemaphore

from fastapi import HTTPException

from jobs import bus
from settings import settings


SLOTS = 3
LEASE_SECONDS = 150  # yt-dlp is capped at 120 seconds on both sources.
KEY_PREFIX = "source-preview:slot"
_local_slots = BoundedSemaphore(2)
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


def _busy():
    return HTTPException(
        503, "Проверка видео сейчас занята. Повторите через несколько секунд",
        headers={"Retry-After": "10"})


@contextmanager
def slot():
    """Reserve one probe slot; stale leases expire if an API worker dies."""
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
            candidate = f"{KEY_PREFIX}:{number}"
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
            # Redis failure must not hide the provider result. The lease has TTL.
            pass
