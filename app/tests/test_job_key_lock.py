"""An expired idempotency lock must not turn a completed request into 500."""
import os
import sys
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402
from api.routers import public  # noqa: E402
from jobs import bus  # noqa: E402
from redis.exceptions import LockNotOwnedError  # noqa: E402


class LostLock:
    def acquire(self, **_kwargs):
        return True

    def release(self):
        raise LockNotOwnedError("lock expired during request")


class Connection:
    def __init__(self):
        self.timeout = None

    def lock(self, _key, timeout):
        self.timeout = timeout
        return LostLock()


class TestKeyLockRelease(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=uuid.uuid4())
        self.connection = Connection()
        self.patches = [patch.object(bus, "raw_client", return_value=self.connection),
                        patch.object(public, "accounts_enabled", return_value=True)]
        for active in self.patches:
            active.start()
        self.addCleanup(lambda: [active.stop() for active in reversed(self.patches)])

    def test_job_response_survives_expired_key_lock(self):
        with public._job_key_slot(self.user, "same-request"):
            answer = {"job_id": "accepted"}
        self.assertEqual(answer, {"job_id": "accepted"})
        # Metadata lookup can spend 120 s before DB admission starts.
        self.assertGreaterEqual(self.connection.timeout, 150)

    def test_render_response_survives_expired_key_lock(self):
        with public._render_key_slot(self.user, ("same-request", "payload")):
            answer = {"render_id": "accepted"}
        self.assertEqual(answer, {"render_id": "accepted"})


if __name__ == "__main__":
    unittest.main()
