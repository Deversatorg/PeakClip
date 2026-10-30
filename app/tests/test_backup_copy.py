"""The off-host database dump must match the dump used by restore-check."""
import io
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli
from cli import verify_backup_copy


class FakeS3:
    def __init__(self, data):
        self.data = data
        self.requests = []

    def get_object(self, **kwargs):
        self.requests.append(kwargs)
        if self.data is None:
            raise FileNotFoundError("remote dump missing")
        return {"Body": io.BytesIO(self.data)}


class BackupCopyTests(unittest.TestCase):
    def test_sync_deletes_old_dumps_through_checked_storage_helper(self):
        keys = [f"backups/db/peakclip-202610{day:02d}T000000Z.dump"
                for day in range(1, 16)]

        class Remote:
            def get_paginator(self, _name):
                return self

            def paginate(self, **_kwargs):
                yield {"Contents": [{"Key": key} for key in keys]}

        with tempfile.TemporaryDirectory() as folder, \
             patch.object(cli, "BACKUP_DIR", folder), \
             patch.object(cli.settings, "storage_bucket", "pilot"), \
             patch("blobs.enabled", return_value=True), \
             patch("blobs.client", return_value=Remote()), \
             patch("blobs.delete_keys", return_value=1) as checked_delete:
            cli.sync_backups()

        checked_delete.assert_called_once_with([keys[0]])

    def test_sync_does_not_delete_unrelated_bucket_objects(self):
        keys = [f"backups/db/peakclip-202610{day:02d}T000000Z.dump"
                for day in range(1, 15)]
        keys.append("backups/db/zzzz-operator-note.txt")

        class Remote:
            deleted = []

            def get_paginator(self, name):
                self.name = name
                return self

            def paginate(self, **_kwargs):
                yield {"Contents": [{"Key": key} for key in keys]}

            def delete_object(self, **kwargs):
                self.deleted.append(kwargs)

        remote = Remote()
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(cli, "BACKUP_DIR", folder), \
             patch.object(cli.settings, "storage_bucket", "pilot"), \
             patch("blobs.enabled", return_value=True), \
             patch("blobs.client", return_value=remote):
            cli.sync_backups()
        self.assertEqual(remote.deleted, [])

    def test_latest_remote_dump_must_match_local_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            older = "peakclip-20261008T000000Z.dump"
            latest = "peakclip-20261009T000000Z.dump"
            Path(folder, older).write_bytes(b"old dump")
            Path(folder, latest).write_bytes(b"valid dump bytes")
            Path(folder, "peakclip-not-a-dump.dump").write_bytes(b"ignore")
            remote = FakeS3(b"valid dump bytes")
            self.assertEqual(verify_backup_copy(folder, remote, "pilot"), latest)
            self.assertEqual(remote.requests, [{
                "Bucket": "pilot", "Key": "backups/db/" + latest}])

            with self.assertRaisesRegex(RuntimeError, "не совпадает"):
                verify_backup_copy(folder, FakeS3(b"corrupted"), "pilot")
            with self.assertRaises(FileNotFoundError):
                verify_backup_copy(folder, FakeS3(None), "pilot")

    def test_no_local_dump_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "Нет локального дампа"):
                verify_backup_copy(folder, FakeS3(b"remote"), "pilot")

    @unittest.skipUnless(os.environ.get("PEAKCLIP_TEST_STORAGE_ENDPOINT"),
                         "MinIO integration endpoint not configured")
    def test_real_bucket_copy_is_read_and_corruption_is_detected(self):
        import boto3

        s3 = boto3.client(
            "s3", endpoint_url=os.environ["PEAKCLIP_TEST_STORAGE_ENDPOINT"],
            aws_access_key_id=os.environ.get("PEAKCLIP_TEST_STORAGE_KEY", "peakclip"),
            aws_secret_access_key=os.environ.get("PEAKCLIP_TEST_STORAGE_SECRET",
                                                "peakclip-dev-secret"),
            region_name="us-east-1")
        bucket = "peakclip-backup-test-" + uuid.uuid4().hex[:8]
        name = "peakclip-20261009T000000Z.dump"
        key = "backups/db/" + name
        s3.create_bucket(Bucket=bucket)
        try:
            with tempfile.TemporaryDirectory() as folder:
                Path(folder, name).write_bytes(b"database dump fixture")
                s3.put_object(Bucket=bucket, Key=key, Body=b"database dump fixture")
                self.assertEqual(verify_backup_copy(folder, s3, bucket), name)
                s3.put_object(Bucket=bucket, Key=key, Body=b"corrupted remote")
                with self.assertRaisesRegex(RuntimeError, "не совпадает"):
                    verify_backup_copy(folder, s3, bucket)
        finally:
            s3.delete_object(Bucket=bucket, Key=key)
            s3.delete_bucket(Bucket=bucket)


if __name__ == "__main__":
    unittest.main()
