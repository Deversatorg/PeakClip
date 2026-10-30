"""Deferred deletion must never be redirected to a different S3 provider."""
import os
import sys
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import blobs
from jobs import deletion_tasks
from settings import settings


class DeletionStorageTargetTests(unittest.TestCase):
    def task(self, kind, target=True):
        payload = {"bucket": "clips", "keys": ["users/u/runs/j/clip.mp4"]}
        if target:
            payload["target_id"] = blobs.target_id()
        return SimpleNamespace(id=uuid.uuid4(), kind=kind, user_id=uuid.uuid4(),
                               job_id=uuid.uuid4(), payload=payload)

    def test_same_bucket_endpoint_switch_preserves_every_delete_target(self):
        with mock.patch.object(settings, "storage_bucket", "clips"), \
             mock.patch.object(settings, "storage_endpoint", "https://original.example"):
            tasks = [self.task(kind) for kind in ("clip", "run", "objects")]
        with mock.patch.object(settings, "storage_bucket", "clips"), \
             mock.patch.object(settings, "storage_endpoint", "https://replacement.example"), \
             mock.patch.object(blobs, "delete_prefix") as prefix, \
             mock.patch.object(blobs, "delete_keys") as keys, \
             mock.patch("jobs.cleanup.remove_run_folder") as folder, \
             mock.patch.object(deletion_tasks.clip_files, "remove_clip_files") as files:
            for task in tasks:
                with self.subTest(kind=task.kind), self.assertRaisesRegex(RuntimeError, "target changed"):
                    deletion_tasks._remove(task)
            for operation in (prefix, keys, folder, files):
                operation.assert_not_called()

    def test_legacy_bucket_without_identity_fails_closed(self):
        with mock.patch.object(settings, "storage_bucket", "clips"), \
             mock.patch.object(blobs, "delete_keys") as keys:
            with self.assertRaisesRegex(RuntimeError, "no storage target identity"):
                deletion_tasks._remove(self.task("objects", target=False))
            keys.assert_not_called()

    def test_matching_target_deletes_requested_keys(self):
        with mock.patch.object(settings, "storage_bucket", "clips"), \
             mock.patch.object(blobs, "delete_keys", return_value=1) as keys:
            task = self.task("objects")
            result = deletion_tasks._remove(task)
            keys.assert_called_once_with(task.payload["keys"])
            self.assertEqual(result["removed_objects"], 1)

    def test_failed_legacy_task_is_retained_with_operator_diagnostic(self):
        task = self.task("objects", target=False)
        db = mock.MagicMock()
        db.__enter__.return_value = db
        db.execute.return_value.scalar_one_or_none.return_value = task
        with mock.patch.object(settings, "storage_bucket", "clips"), \
             mock.patch("db.session_factory", return_value=lambda: db), \
             mock.patch.object(blobs, "delete_keys") as keys, \
             mock.patch("builtins.print") as diagnostic:
            self.assertIsNone(deletion_tasks.process_one(task.id))
            db.delete.assert_not_called()
            db.commit.assert_called_once()
            self.assertIsNotNone(task.last_attempt_at)
            keys.assert_not_called()
            self.assertIn("backfilling payload.target_id", diagnostic.call_args.args[0])

    def test_local_legacy_task_does_not_need_storage_identity(self):
        task = self.task("run", target=False)
        task.payload["bucket"] = ""
        with mock.patch("jobs.cleanup.remove_run_folder", return_value=True) as folder, \
             mock.patch.object(blobs, "delete_prefix") as prefix:
            deletion_tasks._remove(task)
            folder.assert_called_once_with(task.job_id)
            prefix.assert_not_called()

    def test_redis_cache_task_fails_closed_until_purge_succeeds(self):
        task = self.task("redis")
        with mock.patch("jobs.bus.clear", return_value=False) as clear:
            with self.assertRaisesRegex(RuntimeError, "Redis job cache"):
                deletion_tasks._remove(task)
            clear.assert_called_once_with(str(task.job_id))
        with mock.patch("jobs.bus.clear", return_value=True) as clear:
            result = deletion_tasks._remove(task)
            clear.assert_called_once_with(str(task.job_id))
        self.assertEqual(result, {"removed_objects": 0,
                                  "removed_folder": False,
                                  "removed_files": 0})

    def test_clip_and_run_scheduling_record_current_storage_identity(self):
        db = mock.Mock()
        job = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
        with mock.patch.object(settings, "storage_bucket", "clips"):
            deletion_tasks.schedule_clip(db, job, ["key"], {"clip": "clip.mp4"})
            deletion_tasks.schedule_run(db, job, [])
            for call in db.add.call_args_list:
                task = call.args[0]
                self.assertEqual(task.payload["target_id"], blobs.target_id())
                self.assertEqual(task.payload["bucket"], "clips")


if __name__ == "__main__":
    unittest.main()
