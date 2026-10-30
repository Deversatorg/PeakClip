"""Bound the reusable candidate-media cache without deleting in-use VODs.

Production runs on Linux. flock locks live outside evictable VOD folders and
are never unlinked, so a cleaner and a worker always lock the same inode.
"""
from contextlib import contextmanager
import errno
import hashlib
import os
import re
import shutil
import time

from config import CACHE_DIR

if os.name == "posix":
    import fcntl

# Keep the lease namespace bounded. A VOD maps to one stable shard, so workers
# and the pruner still lock the same inode without leaving a permanent file per
# VOD. Collisions only serialize unrelated cache operations.
LEASE_SHARDS = 256


def candidates_root():
    return os.path.join(CACHE_DIR, "candidates")


@contextmanager
def vod_lease(root, vod_id, *, blocking=True):
    """Yield whether this process owns the VOD lock; pruning never waits."""
    if os.name != "posix":
        # Local Windows development never runs the production pruner. Its
        # existing per-run output lock remains the relevant local protection.
        yield True
        return
    locks = os.path.join(root, ".leases")
    os.makedirs(locks, exist_ok=True)
    digest = hashlib.sha256(str(vod_id).encode("utf-8")).hexdigest()
    shard = f"{int(digest, 16) % LEASE_SHARDS:02x}"
    with open(os.path.join(locks, shard + ".lock"), "a+b") as handle:
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(handle.fileno(), flags)
        except OSError as exc:
            if not blocking and exc.errno in (errno.EAGAIN, errno.EACCES):
                yield False
                return
            raise
        try:
            yield True
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _unsafe_entry(entry):
    junction = getattr(os.path, "isjunction", lambda _path: False)
    return entry.is_symlink() or junction(entry.path)


def _tree_stats(path):
    """Return bytes and oldest stored file time; never follow links."""
    total = 0
    oldest = None
    stack = [path]
    while stack:
        current = stack.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                if _unsafe_entry(entry):
                    return None
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    total += stat.st_size
                    oldest = min(oldest, stat.st_mtime_ns) if oldest else stat.st_mtime_ns
    return total, oldest


def prune_candidate_cache(root, max_bytes, active_vod_ids=(), max_age_seconds=0):
    """Evict inactive VODs above a byte budget or stored-media age limit.

    The cap is eventually consistent: an active run may make it temporarily
    higher. A later pass converges once that run becomes idle.
    """
    if os.name != "posix":
        raise RuntimeError("Automatic candidate-cache pruning requires Linux")
    if os.path.basename(os.path.normpath(root)) != "candidates":
        raise ValueError("Expected the candidates cache directory")
    if max_bytes <= 0 and max_age_seconds <= 0:
        return {"before_bytes": 0, "after_bytes": 0, "removed_vods": 0,
                "removed_bytes": 0, "skipped_active": 0, "skipped_locked": 0,
                "skipped_unsafe": 0, "expired_vods": 0}
    os.makedirs(root, exist_ok=True)
    age_cutoff_ns = (time.time_ns() - int(max_age_seconds * 1_000_000_000)
                     if max_age_seconds > 0 else None)
    active = {str(item) for item in active_vod_ids if item}
    records = []
    skipped_unsafe = 0
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.name == ".leases":
                continue
            if (not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", entry.name)
                    or _unsafe_entry(entry) or not entry.is_dir(follow_symlinks=False)):
                skipped_unsafe += 1
                continue
            try:
                stat = entry.stat(follow_symlinks=False)
                stats = _tree_stats(entry.path)
            except OSError:
                skipped_unsafe += 1
                continue
            if stats is None:
                skipped_unsafe += 1
                continue
            size, oldest = stats
            records.append((stat.st_mtime_ns, entry.name, stat.st_ino,
                            size, oldest or stat.st_mtime_ns))
    total = sum(record[3] for record in records)
    before = total
    removed = removed_bytes = skipped_active = skipped_locked = expired_vods = 0
    for mtime, name, inode, measured_size, oldest in sorted(records):
        expired = age_cutoff_ns is not None and oldest < age_cutoff_ns
        if not expired and (max_bytes <= 0 or total <= max_bytes):
            continue
        if name in active:
            skipped_active += 1
            continue
        with vod_lease(root, name, blocking=False) as owned:
            if not owned:
                skipped_locked += 1
                continue
            path = os.path.join(root, name)
            try:
                if os.path.islink(path) or getattr(os.path, "isjunction", lambda _path: False)(path):
                    skipped_unsafe += 1
                    continue
                stat = os.stat(path, follow_symlinks=False)
                # A cache hit since the scan makes this VOD newly recent.
                if not os.path.isdir(path) or stat.st_ino != inode or stat.st_mtime_ns != mtime:
                    continue
                current_stats = _tree_stats(path)
                if current_stats is None:
                    skipped_unsafe += 1
                    continue
                current_size, current_oldest = current_stats
                # Files may change after the initial scan without changing the
                # parent directory's mtime. Use the locked size for the budget
                # and for bytes actually freed by this deletion.
                total += current_size - measured_size
                current_expired = (age_cutoff_ns is not None
                                   and (current_oldest or stat.st_mtime_ns) < age_cutoff_ns)
                if not current_expired and (max_bytes <= 0 or total <= max_bytes):
                    continue
                shutil.rmtree(path)
                total -= current_size
                removed += 1
                removed_bytes += current_size
                expired_vods += int(current_expired)
            except OSError:
                skipped_unsafe += 1
                continue
    return {"before_bytes": before, "after_bytes": max(0, total),
            "removed_vods": removed, "removed_bytes": removed_bytes,
            "skipped_active": skipped_active, "skipped_locked": skipped_locked,
            "skipped_unsafe": skipped_unsafe, "expired_vods": expired_vods}
