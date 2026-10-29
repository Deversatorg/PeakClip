"""Shared capacity for uploads and footage preparation across API workers."""
import os
import sys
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
