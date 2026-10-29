"""A cancelled but still unwinding worker must keep its liveness witness."""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

from jobs import runner  # noqa: E402


class FourTicks:
    def __init__(self):
        self.calls = 0

    def wait(self, _seconds):
        self.calls += 1
        return self.calls > 4


with patch.object(runner.bus, "touch_worker") as touch, \
        patch.object(runner.bus, "is_cancelled", return_value=True), \
        patch.object(runner.progress, "request_cancel") as cancel, \
        patch.object(runner, "STATUS_POLL_INTERVAL", 100):
    runner._supervisor("still-unwinding", FourTicks())

assert cancel.call_count == 1, "cancellation should be signalled once"
assert touch.call_count == 4, (
    "the lease must keep renewing until the pipeline stops, even after cancel")

print("cancelled pipeline keeps its worker lease during unwind")


class FakeSession:
    def __init__(self):
        self.job = SimpleNamespace(status="running", heartbeat_at=None)
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def get(self, _model, _job_id):
        return self.job

    def commit(self):
        self.commits += 1


import db  # noqa: E402

session = FakeSession()
with patch.object(runner.bus, "touch_worker") as touch, \
        patch.object(runner.bus, "is_cancelled", return_value=True), \
        patch.object(runner.progress, "request_cancel") as cancel, \
        patch.object(db, "session_factory", return_value=lambda: session), \
        patch.object(runner, "STATUS_POLL_INTERVAL", 1), \
        patch.object(runner, "HEARTBEAT_INTERVAL", 1):
    runner._supervisor("still-unwinding", FourTicks())

assert cancel.call_count == 1
assert touch.call_count == 4
assert session.commits == 4 and session.job.heartbeat_at is not None, (
    "database heartbeat must continue during cancellation unwind")

print("cancelled pipeline keeps its database heartbeat during unwind")
