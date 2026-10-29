"""Bucket setup must preserve lifecycle rules owned by the storage provider."""
import os
import sys
import types
import unittest
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import blobs


class ClientError(Exception):
    def __init__(self, response, operation):
        super().__init__(operation)
        self.response = response


def client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "GetBucketLifecycleConfiguration")


class FakeS3:
    def __init__(self, lifecycle=None, *, get_error=None, put_error=None):
        self.lifecycle = lifecycle
        self.get_error = get_error
        self.put_error = put_error
        self.puts = []

    def head_bucket(self, **_kwargs):
        pass

    def get_bucket_lifecycle_configuration(self, **_kwargs):
        if self.get_error:
            raise self.get_error
        if self.lifecycle is None:
            raise client_error("NoSuchLifecycleConfiguration")
        return self.lifecycle

    def put_bucket_lifecycle_configuration(self, **kwargs):
        self.puts.append(kwargs)
        if self.put_error:
            raise self.put_error
        self.lifecycle = kwargs["LifecycleConfiguration"]


class StorageLifecycleTests(unittest.TestCase):
    def ensure(self, s3):
        fake_botocore = types.ModuleType("botocore")
        fake_exceptions = types.ModuleType("botocore.exceptions")
        fake_exceptions.ClientError = ClientError
        fake_botocore.exceptions = fake_exceptions
        with patch.dict(sys.modules, {"botocore": fake_botocore,
                                     "botocore.exceptions": fake_exceptions}), \
             patch.object(blobs.settings, "storage_bucket", "pilot-bucket"), \
             patch.object(blobs, "client", return_value=s3), \
             patch.object(blobs, "_longest_retention", return_value=30):
            blobs.ensure_bucket()

    def test_provider_noncurrent_and_backup_rules_survive_bucket_setup(self):
        provider_rules = [
            {"ID": "provider-users-noncurrent", "Status": "Enabled",
             "Filter": {"Prefix": "users/"},
             "NoncurrentVersionExpiration": {"NoncurrentDays": 14}},
            {"ID": "provider-backup-noncurrent", "Status": "Enabled",
             "Filter": {"Prefix": "backups/db/"},
             "NoncurrentVersionExpiration": {"NoncurrentDays": 45}},
        ]
        s3 = FakeS3({"Rules": provider_rules})

        self.ensure(s3)

        rules = s3.puts[0]["LifecycleConfiguration"]["Rules"]
        by_id = {rule["ID"]: rule for rule in rules}
        for rule in provider_rules:
            self.assertEqual(by_id[rule["ID"]], rule)
        self.assertEqual(by_id["peakclip-retention-safety-net"], {
            "ID": "peakclip-retention-safety-net", "Status": "Enabled",
            "Filter": {"Prefix": "users/"}, "Expiration": {"Days": 31},
        })

    def test_missing_lifecycle_configuration_installs_peakclip_rule(self):
        s3 = FakeS3()

        self.ensure(s3)

        self.assertEqual(s3.puts[0]["LifecycleConfiguration"]["Rules"], [{
            "ID": "peakclip-retention-safety-net", "Status": "Enabled",
            "Filter": {"Prefix": "users/"}, "Expiration": {"Days": 31},
        }])

    def test_matching_rule_does_not_rewrite_provider_policy_on_restart(self):
        s3 = FakeS3({"Rules": [{
            "ID": "peakclip-retention-safety-net", "Status": "Enabled",
            "Filter": {"Prefix": "users/"}, "Expiration": {"Days": 31},
        }, {
            "ID": "provider-backup", "Status": "Enabled",
            "Filter": {"Prefix": "backups/"},
            "NoncurrentVersionExpiration": {"NoncurrentDays": 45},
        }]})

        self.ensure(s3)

        self.assertEqual(s3.puts, [])

    def test_lifecycle_read_error_fails_without_replacing_configuration(self):
        s3 = FakeS3(get_error=client_error("AccessDenied"))

        with self.assertRaisesRegex(RuntimeError, "lifecycle"):
            self.ensure(s3)

        self.assertEqual(s3.puts, [])

    def test_unrecognized_lifecycle_response_fails_closed(self):
        s3 = FakeS3({"Unexpected": []})

        with self.assertRaisesRegex(RuntimeError, "lifecycle"):
            self.ensure(s3)

        self.assertEqual(s3.puts, [])

    def test_lifecycle_write_error_fails_closed(self):
        s3 = FakeS3(put_error=client_error("AccessDenied"))

        with self.assertRaises(ClientError):
            self.ensure(s3)

        self.assertEqual(len(s3.puts), 1)


if __name__ == "__main__":
    unittest.main()
