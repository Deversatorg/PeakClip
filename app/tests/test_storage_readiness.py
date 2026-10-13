"""Focused checks for the bounded storage readiness probe.

Run directly in the application container with:
    python tests/test_storage_readiness.py
"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import Response

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import blobs
from api.routers import public


class FakeS3:
    def __init__(self, *, fail_put=False, fail_delete=False):
        self.calls = []
        self.objects = {}
        self.fail_put = fail_put
        self.fail_delete = fail_delete

    def head_bucket(self, **kwargs):
        self.calls.append(("head", kwargs["Bucket"]))

    def put_object(self, **kwargs):
        self.calls.append(("put", kwargs["Bucket"], kwargs["Key"]))
        if self.fail_put:
            raise PermissionError("put denied")
        self.objects[kwargs["Key"]] = kwargs["Body"]

    def delete_object(self, **kwargs):
        self.calls.append(("delete", kwargs["Bucket"], kwargs["Key"]))
        if self.fail_delete:
            raise PermissionError("delete denied")
        self.objects.pop(kwargs["Key"], None)


class StorageReadinessTests(unittest.TestCase):
    def setUp(self):
        blobs.reset()

    def tearDown(self):
        blobs.reset()

    def test_probe_writes_and_deletes_one_stable_key_then_caches(self):
        s3 = FakeS3()
        now = [100.0]
        clock = SimpleNamespace(monotonic=lambda: now[0])
        with patch.object(blobs.settings, "storage_bucket", "pilot-bucket"), \
             patch.object(blobs, "client", return_value=s3), \
             patch.object(blobs, "time", clock):
            self.assertIs(blobs.probe_write_delete(), True)
            self.assertIs(blobs.probe_write_delete(), True)
            self.assertEqual([call[0] for call in s3.calls], ["head", "put", "delete"])
            self.assertEqual(s3.calls[1][1:], s3.calls[2][1:])
            self.assertEqual(s3.objects, {})

            now[0] += blobs._READINESS_PROBE_TTL_SECONDS + 1
            self.assertIs(blobs.probe_write_delete(), True)
            self.assertEqual(len(s3.calls), 6)

    def test_failed_delete_is_cached_and_leaves_only_the_reserved_object(self):
        s3 = FakeS3(fail_delete=True)
        clock = SimpleNamespace(monotonic=lambda: 100.0)
        with patch.object(blobs.settings, "storage_bucket", "pilot-bucket"), \
             patch.object(blobs, "client", return_value=s3), \
             patch.object(blobs, "time", clock):
            with self.assertRaises(PermissionError):
                blobs.probe_write_delete()

            self.assertIs(blobs.probe_write_delete(), False)
            self.assertEqual([call[0] for call in s3.calls], ["head", "put", "delete"])
            self.assertEqual(list(s3.objects), [blobs._READINESS_PROBE_KEY])

    def test_denied_write_fails_readiness_then_recovers_after_short_retry(self):
        s3 = FakeS3(fail_put=True)
        now = [100.0]
        clock = SimpleNamespace(monotonic=lambda: now[0])
        with patch.object(blobs.settings, "storage_bucket", "pilot-bucket"), \
             patch.object(blobs, "client", return_value=s3), \
             patch.object(blobs, "time", clock):
            with self.assertRaises(PermissionError):
                blobs.probe_write_delete()
            self.assertIs(blobs.probe_write_delete(), False)
            self.assertEqual([call[0] for call in s3.calls], ["head", "put"])

            s3.fail_put = False
            now[0] += blobs._READINESS_PROBE_FAILURE_TTL_SECONDS + 1
            self.assertIs(blobs.probe_write_delete(), True)
            self.assertEqual([call[0] for call in s3.calls],
                             ["head", "put", "head", "put", "delete"])
            self.assertEqual(s3.objects, {})

    def test_ready_preserves_boolean_storage_check(self):
        with patch.object(public.settings, "database_url", ""), \
             patch.object(public.settings, "redis_url", ""), \
             patch.object(public, "require_free_disk"), \
             patch.object(blobs, "enabled", return_value=True), \
             patch.object(blobs, "probe_write_delete", return_value=True):
            response = Response()
            result = public.ready(response)

        self.assertEqual(response.status_code, 200)
        self.assertIs(result["checks"]["storage"], True)

    def test_ready_reports_failed_storage_probe_as_false(self):
        with patch.object(public.settings, "database_url", ""), \
             patch.object(public.settings, "redis_url", ""), \
             patch.object(public, "require_free_disk"), \
             patch.object(blobs, "enabled", return_value=True), \
             patch.object(blobs, "probe_write_delete", return_value=False):
            response = Response()
            result = public.ready(response)

        self.assertEqual(response.status_code, 503)
        self.assertIs(result["checks"]["storage"], False)


if __name__ == "__main__":
    unittest.main()
