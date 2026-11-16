"""Shared capacity for uploads and footage preparation across API workers."""
import os
import sys
import threading
import uuid
from threading import BoundedSemaphore
from types import SimpleNamespace
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

from fastapi import HTTPException  # noqa: E402
from api import footage_slots  # noqa: E402
from jobs import bus  # noqa: E402


def refused():
    try:
        with footage_slots.slot():
            raise AssertionError("a third footage operation was admitted")
    except HTTPException as exc:
        assert exc.status_code == 503
        assert exc.detail == "footage_busy"
        assert exc.headers.get("Retry-After") == "15"


with patch.object(footage_slots.settings, "redis_url", ""), patch.object(
        footage_slots.settings, "database_url", ""):
    with patch.object(footage_slots, "_local_slots", BoundedSemaphore(2)):
        with footage_slots.slot(), footage_slots.slot():
            refused()

        with footage_slots.owner_slot("alice"):
            try:
                with footage_slots.owner_slot("alice"):
                    raise AssertionError("a second upload for one owner was admitted")
            except HTTPException as exc:
                assert exc.status_code == 503
                assert exc.detail == "footage_busy"
            with footage_slots.owner_slot("bob"):
                pass
        with footage_slots.owner_slot("alice"):
            pass

        admitted = footage_slots.capacity(SimpleNamespace(id="alice"))
        next(admitted)
        try:
            blocked = footage_slots.capacity(SimpleNamespace(id="alice"))
            try:
                next(blocked)
                raise AssertionError("capacity admitted concurrent work for one owner")
            except HTTPException as exc:
                assert exc.status_code == 503
                assert exc.detail == "footage_busy"
        finally:
            admitted.close()
        with footage_slots.slot():
            pass
        try:
            with footage_slots.slot():
                raise RuntimeError("simulated preparation failure")
        except RuntimeError:
            pass
        with footage_slots.slot(), footage_slots.slot():
            refused()

    # Audit 2026-11-13, item 8: a client still sending its body must not hold
    # the encode slots that preparation, links and teasers of others need.
    with patch.object(footage_slots, "_local_slots", BoundedSemaphore(2)), patch.object(
            footage_slots, "_local_upload_slots", BoundedSemaphore(4)):
        receiving = [footage_slots.upload_capacity(SimpleNamespace(id=f"slow{number}"))
                     for number in range(4)]
        try:
            for lease in receiving:
                next(lease)
            with footage_slots.slot(), footage_slots.slot():
                pass
            fifth = footage_slots.upload_capacity(SimpleNamespace(id="slow4"))
            try:
                next(fifth)
                raise AssertionError("a fifth unfinished upload body was admitted")
            except HTTPException as exc:
                assert exc.status_code == 503 and exc.detail == "footage_busy"
        finally:
            for lease in receiving:
                lease.close()

        # A received body waits briefly for an encode slot instead of being lost.
        first = footage_slots.slot()
        second = footage_slots.slot()
        first.__enter__()
        second.__enter__()
        threading.Timer(0.3, lambda: first.__exit__(None, None, None)).start()
        try:
            with patch.object(footage_slots, "ENCODE_RETRY_SECONDS", 0.05):
                with footage_slots.encode_slot(wait=2):
                    pass
                with footage_slots.slot():   # the pool is full again
                    try:
                        with footage_slots.encode_slot(wait=0.1):
                            raise AssertionError("a busy encode pool admitted work")
                    except HTTPException as exc:
                        assert exc.status_code == 503
        finally:
            second.__exit__(None, None, None)

from api.routers import public  # noqa: E402

upload_route = next(route for route in public.router.routes
                    if getattr(route, "path", "") == "/api/footage/upload")
upload_dependencies = [dependency.call for dependency in upload_route.dependant.dependencies]
assert footage_slots.upload_capacity in upload_dependencies, upload_dependencies
assert footage_slots.capacity not in upload_dependencies, \
    "the upload route reserves an encode slot before reading the body"

with patch.object(footage_slots.settings, "redis_url", "redis://unused"):
    with patch.object(bus, "raw_client", return_value=None):
        refused()

redis_url = os.environ.get("PEAKCLIP_REDIS_URL", "").strip()
if redis_url:
    connection = bus.raw_client()
    assert connection is not None, "configured Redis is unavailable"
    prefix = f"test-footage-slots:{uuid.uuid4().hex}"
    with patch.object(footage_slots, "KEY_PREFIX", prefix), patch.object(
            footage_slots, "OWNER_PREFIX", prefix + ":owner"):
        keys = [f"{prefix}:{number}" for number in range(footage_slots.SLOTS)]
        owner_key = prefix + ":owner:alice"
        try:
            with footage_slots.slot(), footage_slots.slot():
                assert all(connection.ttl(key) > 0 for key in keys)
                refused()
            assert not any(connection.exists(key) for key in keys)
            try:
                with footage_slots.slot():
                    raise RuntimeError("simulated preparation failure")
            except RuntimeError:
                pass
            assert not any(connection.exists(key) for key in keys)
            with footage_slots.slot():
                assert any(connection.exists(key) for key in keys)
            with footage_slots.slot():
                held = next(key for key in keys if connection.exists(key))
                connection.set(held, "replacement", ex=footage_slots.LEASE_SECONDS)
            assert connection.get(held) == b"replacement"
            with footage_slots.owner_slot("alice"):
                assert connection.ttl(owner_key) > 0
                try:
                    with footage_slots.owner_slot("alice"):
                        raise AssertionError("Redis admitted two uploads for one owner")
                except HTTPException as exc:
                    assert exc.status_code == 503
                with footage_slots.owner_slot("bob"):
                    pass
            assert not connection.exists(owner_key)
            with footage_slots.owner_slot("alice"):
                connection.set(owner_key, "replacement", ex=footage_slots.LEASE_SECONDS)
            assert connection.get(owner_key) == b"replacement"
        finally:
            connection.delete(*keys, owner_key, prefix + ":owner:bob")

print("footage capacity: local slots, busy response" +
      (", shared Redis lease and release" if redis_url else "; Redis portion skipped"))
