"""Shared capacity for uploads and footage preparation across API workers."""
import os
import sys
import uuid
from threading import BoundedSemaphore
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


with patch.object(footage_slots.settings, "redis_url", ""):
    with patch.object(footage_slots, "_local_slots", BoundedSemaphore(2)):
        with footage_slots.slot(), footage_slots.slot():
            refused()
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
    with patch.object(footage_slots, "KEY_PREFIX", prefix):
        keys = [f"{prefix}:{number}" for number in range(footage_slots.SLOTS)]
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
        finally:
            connection.delete(*keys)

print("footage capacity: local slots, busy response" +
      (", shared Redis lease and release" if redis_url else "; Redis portion skipped"))
