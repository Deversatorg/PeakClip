"""Read-only reconciliation of current S3 objects and recorded clip sizes.

The account endpoint and Prometheus metric sum Clip.bytes. They cannot see an
upload whose database transaction failed, or an object awaiting deletion. This
snapshot is for the small closed pilot, not a billing API: provider invoices may
also include noncurrent object versions, requests, and transfer.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

import blobs
from db import session_factory
from models import Clip
from settings import settings


def snapshot(*, at=None):
    """Count current objects without exposing filenames or changing the bucket."""
    if not blobs.enabled():
        raise RuntimeError("PEAKCLIP_STORAGE_BUCKET is not configured")

    with session_factory()() as db:
        recorded = db.execute(select(Clip.storage_key, Clip.bytes)).all()

    expected = {}
    for key, size in recorded:
        expected.setdefault(key, int(size or 0))
    missing = set(expected)
    moment = at or datetime.now(timezone.utc)
    cutoff = moment - timedelta(hours=1)
    result = {
        "dbBytes": sum(int(size or 0) for _, size in recorded),
        "dbObjects": len(recorded),
        "duplicateDbKeys": len(recorded) - len(expected),
        "bucketBytes": 0,
        "userBytes": 0,
        "backupBytes": 0,
        "otherBytes": 0,
        "untrackedUserBytes": 0,
        "untrackedUserObjects": 0,
        "recentUntrackedUserBytes": 0,
        "recentUntrackedUserObjects": 0,
        "sizeMismatchObjects": 0,
        "missingDbObjects": 0,
    }
    pages = blobs.client().get_paginator("list_objects_v2").paginate(
        Bucket=settings.storage_bucket)
    for page in pages:
        for item in page.get("Contents", []):
            key = item["Key"]
            size = int(item.get("Size") or 0)
            result["bucketBytes"] += size
            if key.startswith("backups/"):
                result["backupBytes"] += size
            elif not key.startswith("users/"):
                result["otherBytes"] += size
            else:
                result["userBytes"] += size
                if key in expected:
                    missing.discard(key)
                    if expected[key] != size:
                        result["sizeMismatchObjects"] += 1
                else:
                    modified = item.get("LastModified")
                    recent = modified is None or modified > cutoff
                    prefix = "recentUntrackedUser" if recent else "untrackedUser"
                    result[prefix + "Bytes"] += size
                    result[prefix + "Objects"] += 1
    result["missingDbObjects"] = len(missing)
    return result
