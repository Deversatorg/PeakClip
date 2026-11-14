"""Bound simultaneous footage uploads and preparation across API processes."""
import time
from contextlib import ExitStack, contextmanager
from secrets import token_hex
from threading import BoundedSemaphore, Lock
from uuid import UUID

from fastapi import Depends, HTTPException

from api.deps import verified_user
from jobs import bus
from settings import settings


SLOTS = 2
# Bodies still arriving: each holds up to footage_upload_mb on disk, so the
# pool also bounds disk taken by unfinished uploads.
UPLOAD_SLOTS = 4
# A link download and its ffmpeg preparation can each take up to ten minutes.
# The API upload itself has a ten-minute deadline before the same preparation.
LEASE_SECONDS = 30 * 60
KEY_PREFIX = "footage:slot"
UPLOAD_PREFIX = "footage:upload"
OWNER_PREFIX = "footage:owner"
# After its body arrived, an upload waits this long for an encode slot.
UPLOAD_ENCODE_WAIT = 60
ENCODE_RETRY_SECONDS = 1.0
_local_slots = BoundedSemaphore(SLOTS)
_local_upload_slots = BoundedSemaphore(UPLOAD_SLOTS)
_owner_guard = Lock()
_local_owners = set()
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


def _busy():
    return HTTPException(503, "footage_busy", headers={"Retry-After": "15"})


@contextmanager
def owner_slot(owner):
    """Only one upload/preparation per account, including across API workers.

    This keeps the filesystem count in footage.add_own from admitting two
    simultaneous uploads when the owner is one item below OWN_LIMIT.
    """
    if not settings.redis_url:
        with _owner_guard:
            if owner in _local_owners:
                raise _busy()
            _local_owners.add(owner)
        try:
            yield
        finally:
            with _owner_guard:
                _local_owners.discard(owner)
        return

    try:
        connection = bus.raw_client()
    except Exception as exc:
        raise _busy() from exc
    if connection is None:
        raise _busy()
    token = token_hex(16)
    key = f"{OWNER_PREFIX}:{owner}"
    try:
        if not connection.set(key, token, nx=True, ex=LEASE_SECONDS):
            raise _busy()
    except HTTPException:
        raise
    except Exception as exc:
        raise _busy() from exc
    try:
        yield
    finally:
        try:
            connection.eval(_RELEASE, 1, key, token)
        except Exception:
            # The lease expires even if Redis drops during release.
            pass


@contextmanager
def live_owner_slot(owner):
    """Hold the owner's filesystem-write lease and reject a deleted account.

    Authentication ran before this lease. A request that resolved its session
    just before account deletion must not recreate footage afterward.
    """
    with owner_slot(owner):
        if settings.database_url:
            from db import session_factory
            from models import User

            with session_factory()() as db:
                user = db.get(User, UUID(owner))
                if user is None or user.deleted_at is not None:
                    raise HTTPException(401, "Нужно войти")
        yield


@contextmanager
def slot():
    """Lease one encode slot: FFmpeg work, never a client still sending bytes."""
    with _lease(KEY_PREFIX, SLOTS, _local_slots):
        yield


@contextmanager
def upload_slot():
    """Lease one of the slots for receiving an upload body.

    A slow client may hold it for the whole ten-minute body deadline. It is a
    separate pool, so two slow uploads no longer stop preparation, links and
    teasers for everyone; its size bounds the disk taken by unfinished bodies.
    """
    with _lease(UPLOAD_PREFIX, UPLOAD_SLOTS, _local_upload_slots):
        yield


@contextmanager
def _lease(prefix, count, local_slots):
    """Lease one slot of a pool; a crashed API process cannot hold it forever."""
    if not settings.redis_url:
        if not local_slots.acquire(blocking=False):
            raise _busy()
        try:
            yield
        finally:
            local_slots.release()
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
        for number in range(count):
            candidate = f"{prefix}:{number}"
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
            # An outage must not hide the upload result. The lease expires.
            pass


@contextmanager
def encode_slot(wait=0.0, cancel_event=None):
    """Admit new footage FFmpeg work only while the pilot is open.

    wait > 0 retries a busy pool for that many seconds: an upload that has
    already received its body should not be thrown away by a short peak.
    """
    if settings.pilot_paused:
        raise HTTPException(503, "pilot_paused")
    deadline = time.monotonic() + wait
    with ExitStack() as held:
        while True:
            try:
                held.enter_context(slot())
                break
            except HTTPException:
                if time.monotonic() >= deadline:
                    raise
                if cancel_event is not None:
                    if cancel_event.wait(ENCODE_RETRY_SECONDS):
                        raise
                else:
                    time.sleep(ENCODE_RETRY_SECONDS)
        yield


def capacity(_user=Depends(verified_user)):
    """FastAPI yield dependency: authenticate before reserving capacity."""
    owner = str(getattr(_user, "id", "") or "local").lower()
    with live_owner_slot(owner), encode_slot():
        yield


def upload_capacity(_user=Depends(verified_user)):
    """Upload body phase: one upload per account and one upload slot.

    The encode slot is taken after the body has arrived (footage_upload).
    """
    owner = str(getattr(_user, "id", "") or "local").lower()
    with live_owner_slot(owner), upload_slot():
        yield
