"""Admission guard for work that writes to the output and cache volumes.

This is a low-water stop, not a reservation: already accepted work may keep
writing, so the pilot still needs disk monitoring and a real-host load test.
"""
import os
import shutil

from config import CACHE_DIR, OUTPUT_DIR
from settings import settings


class DiskCapacityError(RuntimeError):
    code = "disk_space_low"

    def __init__(self, path, required_bytes, free_bytes=None):
        self.path = path
        self.required_bytes = required_bytes
        self.free_bytes = free_bytes
        super().__init__("На сервере недостаточно свободного места для новой задачи. "
                         "Попробуйте позже.")


def require_free_disk(paths=None, min_free_bytes=None):
    """Fail closed when a configured write volume is missing or below reserve."""
    reserve = (int(settings.min_free_disk_gib * 1024 ** 3)
               if min_free_bytes is None else int(min_free_bytes))
    if reserve <= 0:
        return
    for path in dict.fromkeys(paths or (OUTPUT_DIR, CACHE_DIR)):
        try:
            if not os.path.isdir(path) or not os.access(path, os.W_OK):
                raise OSError("volume missing or not writable")
            free = shutil.disk_usage(path).free
        except OSError as exc:
            print(f"Disk admission: cannot measure writable volume {path}: "
                  f"{type(exc).__name__}", flush=True)
            raise DiskCapacityError(path, reserve) from exc
        if free < reserve:
            print(f"Disk admission: {path} has {free} bytes free, "
                  f"requires {reserve}", flush=True)
            raise DiskCapacityError(path, reserve, free)
