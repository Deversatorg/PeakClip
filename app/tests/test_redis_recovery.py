"""Redis outages at startup must recover without restarting every API worker."""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

from auth import ratelimit  # noqa: E402
from jobs import bus  # noqa: E402
from settings import settings  # noqa: E402


class FakePipeline:
    def incr(self, *_args, **_kwargs):
        return self

    def expire(self, *_args, **_kwargs):
        return self

    def execute(self):
        return [1, True]


class FakeRedis:
    def ping(self):
        return True

    def pipeline(self):
        return FakePipeline()


class FailedPipeline(FakePipeline):
    def execute(self):
        raise ConnectionError("command interrupted")


class FailedRedis(FakeRedis):
    def pipeline(self):
        return FailedPipeline()


previous_url = settings.redis_url
settings.redis_url = "redis://test.invalid/15"
clock = [100.0]
try:
    bus.reset()
    with patch.object(bus, "time", SimpleNamespace(monotonic=lambda: clock[0]), create=True), \
         patch("redis.Redis.from_url", side_effect=[ConnectionError("offline"), FakeRedis(), FakeRedis()]) as connect:
        assert bus.client() is None
        clock[0] = 104.0
        assert bus.client() is None and connect.call_count == 1, \
            "failed Redis connection should pause retries briefly"
        clock[0] = 106.0
        assert bus.client() is not None and connect.call_count == 2, \
            "queue must reconnect after Redis returns"
        assert bus.raw_client() is not None and connect.call_count == 3, \
            "RQ must regain its byte-oriented client after Redis returns"

    ratelimit._redis = None
    ratelimit._redis_retry_at = 0.0
    ratelimit._local_hits.pop("redis-recovery-test", None)
    clock[0] = 200.0
    with patch.object(ratelimit.time, "monotonic", side_effect=lambda: clock[0]), \
         patch("redis.Redis.from_url", side_effect=[ConnectionError("offline"), FakeRedis()]) as connect:
        allowed, backend = ratelimit.charge("redis-recovery-test", 3)
        assert allowed and backend == "local"
        clock[0] = 204.0
        ratelimit.charge("redis-recovery-test", 3)
        assert connect.call_count == 1
        clock[0] = 206.0
        allowed, backend = ratelimit.charge("redis-recovery-test", 3)
        assert allowed and backend == "redis" and connect.call_count == 2, \
            "shared login limits must resume after Redis returns"

    ratelimit._redis = FailedRedis()
    clock[0] = 300.0
    with patch.object(ratelimit.time, "monotonic", side_effect=lambda: clock[0]), \
         patch("redis.Redis.from_url", return_value=FakeRedis()) as connect:
        allowed, backend = ratelimit.charge("redis-command-recovery-test", 3)
        assert allowed and backend == "local"
        clock[0] = 304.0
        ratelimit.charge("redis-command-recovery-test", 3)
        assert connect.call_count == 0
        clock[0] = 306.0
        allowed, backend = ratelimit.charge("redis-command-recovery-test", 3)
        assert allowed and backend == "redis" and connect.call_count == 1, \
            "command failure must also retry shared limits"
finally:
    settings.redis_url = previous_url
    bus.reset()
    ratelimit._redis = None
    ratelimit._redis_retry_at = 0.0
    ratelimit._local_hits.pop("redis-recovery-test", None)
    ratelimit._local_hits.pop("redis-command-recovery-test", None)

print("Redis startup outage: queue and rate limiter recover without API restart")
