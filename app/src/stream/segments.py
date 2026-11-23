"""Restart-safe, single-owner spool for complete HLS segments."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from collections import Counter, deque
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from threading import RLock
from time import perf_counter

RING_SECONDS = 360
SESSION_BYTES = 2 * 1024**3
TIME_EPSILON = 0.050
BLOB = re.compile(r"(?:seg|init)-[0-9a-f]{64}\.bin\Z")


async def on_disk(function, *args, **kwargs):
    """Finish a started disk operation before propagating cancellation."""
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await task
        finally:
            raise


@asynccontextmanager
async def disk_context(manager):
    try:
        yield await on_disk(manager.__enter__)
    finally:
        await on_disk(manager.__exit__, None, None, None)


@contextmanager
def local_owner(folder, lock_name="watcher.lock"):
    """Fence concurrent writes on the spool even if an old process was paused."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / lock_name).open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True



class SegmentError(RuntimeError):
    def __init__(self, code, reason=None):
        self.code, self.reason = code, reason
        super().__init__(code if reason is None else f"{code}: {reason}")


@dataclass(frozen=True, order=True)
class SegmentKey:
    broadcast_id: str
    rendition_gen: int
    seq: int


@dataclass(frozen=True)
class Segment:
    key: SegmentKey
    start: float
    end: float
    continuity: int
    file: str | None = None
    size: int = 0
    init: str | None = None
    init_size: int = 0
    gap: str | None = None


@dataclass(frozen=True)
class Assembly:
    start: float
    end: float
    container: str


def _span(start, end):
    if not (math.isfinite(start) and math.isfinite(end) and start < end):
        raise ValueError("invalid media interval")


def _intersects(start, end, segment):
    return segment.start < end and start < segment.end


def _name(prefix, data):
    return f"{prefix}-{hashlib.sha256(data).hexdigest()}.bin"


def _sync_directory(path):
    if os.name != "nt":
        try:
            fd = os.open(path, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            # Some filesystems do not support directory fsync.
            pass


class _StagingFile:
    def __init__(self, store, limit):
        self.store, self.limit = store, limit
        self.handle = tempfile.NamedTemporaryFile(
            mode="wb", prefix="ingest-", suffix=".part", dir=store.data, delete=False,
        )
        self.path = Path(self.handle.name)
        self.size = 0
        self.head = bytearray()

    def write(self, chunk):
        if self.size + len(chunk) > self.limit:
            raise SegmentError("segment_too_large")
        with self.store._lock:
            self.store._reserve(len(chunk))
            written = self.handle.write(chunk)
            self.size += written
            self.store._partial += written
            self.store._measure()
        if written != len(chunk):
            raise OSError("short segment write")
        self.head.extend(chunk[:max(0, 512 - len(self.head))])

    def seal(self):
        self.handle.flush()
        os.fsync(self.handle.fileno())
        self.handle.close()


class SegmentStore:
    """Own one session directory. Threads can pin, assemble and prune concurrently.

    One process owns writes to an index. Start a new instance after the previous
    owner has stopped. Paths and the JSON index belong to the spool.
    """

    def __init__(self, root, broadcast_id=None, *, ring_seconds=RING_SECONDS,
                 byte_budget=SESSION_BYTES, read_only=False):
        if ((not broadcast_id and not read_only) or not math.isfinite(ring_seconds)
                or ring_seconds <= 0 or byte_budget <= 0):
            raise ValueError("invalid spool configuration")
        self.root = Path(root).resolve()
        self.data = self.root / "pieces"
        self.index = self.root / "index.json"
        self.read_only = read_only
        self.broadcast_id = broadcast_id
        self.ring_seconds, self.byte_budget = ring_seconds, byte_budget
        self._lock = RLock()
        self._readers = Counter()
        self._index_writes = deque(maxlen=8192)
        self._batch_depth = 0
        self._dirty_index = False
        self._durable_files = set()
        self._partial = self.peak_bytes = 0
        self._records, self._pins, self._timeline = {}, {}, {}
        self._edge = None
        self._durable_head = 0.0
        if read_only:
            self._files = {}
        else:
            self.data.mkdir(parents=True, exist_ok=True)
            self._files = {path.name: path.stat().st_size for path in self.data.iterdir()
                           if BLOB.fullmatch(path.name) and path.is_file()}
        self._bytes = sum(self._files.values())
        self._restore()
        self._measure()

    def _require_writer(self):
        if self.read_only:
            raise SegmentError("read_only")

    @property
    def bytes_used(self):
        with self._lock:
            return self._bytes + self._partial

    @property
    def timeline(self):
        with self._lock:
            return dict(self._timeline)

    @property
    def index_writes_ms(self):
        with self._lock:
            return tuple(self._index_writes)

    @property
    def durable_head(self):
        """Last indexed media or gap endpoint, independent of ring eviction."""
        with self._lock:
            return self._durable_head

    def sync_pins(self, pins, *, discard_unpinned=False):
        """Reconcile the spool with one snapshot of pending database rows."""
        self._require_writer()
        for start, end in pins.values():
            _span(start, end)
        pins = {key: tuple(span) for key, span in pins.items()}
        with self._lock:
            records = self._records
            if discard_unpinned:
                records = {key: row for key, row in records.items()
                           if row.file in self._readers
                           or any(_intersects(start, end, row) for start, end in pins.values())}
            if records != self._records or pins != self._pins:
                self._persist(records=records, pins=pins, force=True)
            if not discard_unpinned:
                self._prune()
            else:
                self._remove_orphans()

    @property
    def records(self):
        with self._lock:
            return tuple(self._records.values())

    def get(self, key):
        with self._lock:
            return self._records.get(key)

    def checkpoint(self, timeline):
        """Save recorder coordinates; this metadata must contain no URLs or secrets."""
        self._require_writer()
        with self._lock:
            if "t0" in self._timeline and timeline.get("t0") != self._timeline["t0"]:
                raise SegmentError("t0_changed")
            self._persist(timeline=dict(timeline))

    @contextmanager
    def batch_index(self):
        """Publish at poll end. Pins and a budget-driven reclaim can flush earlier."""
        self._require_writer()
        with self._lock:
            self._batch_depth += 1
        try:
            yield
        finally:
            with self._lock:
                self._batch_depth -= 1
                if not self._batch_depth:
                    self._flush()

    def advance(self, end):
        self._require_writer()
        if not math.isfinite(end):
            raise ValueError("invalid live edge")
        with self._lock:
            if self._edge is None or end > self._edge:
                self._edge = end
                self._prune()

    def wanted(self, start, end):
        with self._lock:
            return (self._edge is None or end > self._edge - self.ring_seconds
                    or any(start < right and left < end for left, right in self._pins.values()))

    def pin(self, moment_id, start, end):
        self._require_writer()
        _span(start, end)
        if not isinstance(moment_id, str) or not moment_id:
            raise ValueError("invalid moment ID")
        with self._lock:
            self._persist(pins={**self._pins, moment_id: (start, end)}, force=True)
            self._prune()

    def release(self, moment_id):
        self._require_writer()
        with self._lock:
            if moment_id in self._pins:
                pins = dict(self._pins)
                del pins[moment_id]
                self._persist(pins=pins, force=True)
            self._prune()

    @contextmanager
    def stage(self, limit):
        """Write within the session budget, including all in-flight bytes."""
        self._require_writer()
        if limit <= 0:
            raise ValueError("invalid staged segment limit")
        staged = _StagingFile(self, limit)
        try:
            yield staged
        finally:
            staged.handle.close()
            with self._lock:
                staged.path.unlink(missing_ok=True)
                self._partial -= staged.size
                staged.size = 0

    def commit(self, staged, key, start, end, continuity, *, init=None):
        self._require_writer()
        self._check_segment(key, start, end)
        if staged.store is not self or not staged.size or not staged.path.is_file():
            raise SegmentError("empty_segment")
        staged.seal()
        file = _name("seg", json.dumps(asdict(key), sort_keys=True).encode())
        init_file = _name("init", init) if init else None
        item = Segment(key, start, end, continuity, file, staged.size, init_file, len(init or b""))
        with self._lock:
            existing = self._records.get(key)
            if existing is not None:
                return existing
            created = []
            try:
                if init_file and self._files.get(init_file) != len(init):
                    self._reserve(len(init))
                    self._atomic_write(self.data / init_file, init)
                    self._register(init_file, len(init))
                    created.append(init_file)
                os.replace(staged.path, self.data / file)
                self._partial -= staged.size
                self._register(file, staged.size)
                staged.size = 0
                created.append(file)
                _sync_directory(self.data)
                self._persist(records={**self._records, key: item})
            except BaseException:
                for name in created:
                    self._remove(name)
                raise
            return item

    def gap(self, key, start, end, continuity, reason):
        self._require_writer()
        self._check_segment(key, start, end)
        if not reason:
            raise ValueError("missing gap reason")
        with self._lock:
            item = self._records.get(key) or Segment(key, start, end, continuity)
            # A late ad update invalidates the index entry without removing
            # bytes already held by a moment or an in-flight reader.
            if item.gap != reason:
                self._persist(records={**self._records, key: replace(item, gap=reason)})

    def provide(self, start, end, dest):
        """Expose the assembled source interval to cutter.create_clips."""
        result = self.assemble(start, end, dest)
        return result.start, result.end

    def assemble(self, start, end, dest, *, remux_ts=None):
        _span(start, end)
        dest = Path(dest).resolve()
        if dest.is_relative_to(self.root):
            raise ValueError("assembly destination must be outside the spool")
        with self._lock:
            selected = self._window(start, end)
            names = [item.file for item in selected]
            if selected[0].init:
                names.insert(0, selected[0].init)
            self._readers.update(names)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", prefix=".assembly-", suffix=".part",
                                             dir=dest.parent, delete=False) as output:
                temp = Path(output.name)
                if remux_ts is None or selected[0].init:
                    for name in names:
                        with (self.data / name).open("rb") as source:
                            shutil.copyfileobj(source, output, 256 * 1024)
                    output.flush()
                    os.fsync(output.fileno())
            if remux_ts is not None and not selected[0].init:
                remux_ts([self.data / name for name in names], temp)
                with temp.open("rb+") as output:
                    os.fsync(output.fileno())
            os.replace(temp, dest)
        except FileNotFoundError:
            raise SegmentError("window_unavailable", "missing_file") from None
        finally:
            if temp:
                temp.unlink(missing_ok=True)
            with self._lock:
                for name in names:
                    self._readers[name] -= 1
                    if not self._readers[name]:
                        del self._readers[name]
        return Assembly(selected[0].start, selected[-1].end, "fmp4" if selected[0].init else "ts")

    def _window(self, start, end):
        hits = sorted((item for item in self._records.values() if _intersects(start, end, item)),
                      key=lambda item: (item.start, item.key))
        run = []
        boundary = None
        for item in hits:
            if item.gap or not item.file:
                boundary = item.gap or "missing_segment"
                continue
            if run:
                prev = run[-1]
                if boundary:
                    raise SegmentError("window_gap", boundary)
                if (prev.key.rendition_gen != item.key.rendition_gen
                        or prev.continuity != item.continuity or prev.init != item.init):
                    raise SegmentError("window_gap", "discontinuity")
                if (prev.key.seq + 1 != item.key.seq or abs(prev.end - item.start) > TIME_EPSILON):
                    raise SegmentError("window_gap", "missing_segment")
            else:
                boundary = None
            run.append(item)
        if not run:
            raise SegmentError("window_unavailable", boundary or "no_segments")
        return run

    def _check_segment(self, key, start, end):
        _span(start, end)
        if key.broadcast_id != self.broadcast_id or min(key.rendition_gen, key.seq) < 0:
            raise ValueError("invalid segment identity")

    def _measure(self):
        self.peak_bytes = max(self.peak_bytes, self._bytes + self._partial)

    def _reserve(self, count):
        if self._bytes + self._partial + count > self.byte_budget:
            self._prune()
            self._flush()
        if self._bytes + self._partial + count > self.byte_budget:
            raise SegmentError("budget_exceeded")

    def _register(self, name, size):
        self._bytes += size - self._files.get(name, 0)
        self._files[name] = size
        self._measure()

    def _remove(self, name):
        try:
            (self.data / name).unlink(missing_ok=True)
        except OSError:
            return  # Retain the actual bytes in accounting and retry next prune.
        self._bytes -= self._files.pop(name, 0)

    def _prune(self):
        if self._edge is not None:
            cutoff = self._edge - self.ring_seconds
            records = {
                key: item for key, item in self._records.items()
                if item.end > cutoff or item.file in self._readers
                or any(_intersects(start, end, item) for start, end in self._pins.values())
            }
            if len(records) != len(self._records):
                self._persist(records=records)
        self._remove_orphans()

    def _remove_orphans(self):
        referenced = self._references(self._records) | self._durable_files | self._readers.keys()
        for name in self._files.keys() - referenced:
            self._remove(name)

    @staticmethod
    def _references(records):
        return {name for item in records.values() for name in (item.file, item.init) if name}

    def _flush(self):
        if self._dirty_index:
            self._persist(force=True)
        self._remove_orphans()

    def _persist(self, *, records=None, pins=None, timeline=None, force=False):
        records = self._records if records is None else records
        pins = self._pins if pins is None else pins
        timeline = self._timeline if timeline is None else timeline
        defer = self._batch_depth and not force
        if not defer:
            started = perf_counter()
            head = max(self._durable_head, max((row.end for row in records.values()), default=0.0))
            payload = {"version": 1, "broadcast_id": self.broadcast_id, "edge": self._edge, "head": head,
                       "timeline": timeline, "pins": pins, "records": [asdict(item) for item in records.values()]}
            self._atomic_write(self.index, json.dumps(payload, separators=(",", ":"), allow_nan=False).encode())
            self._index_writes.append((perf_counter() - started) * 1000)
            self._durable_files = self._references(records)
            self._durable_head = head
        self._dirty_index = bool(defer)
        self._records, self._pins, self._timeline = records, pins, timeline

    @staticmethod
    def _atomic_write(path, data):
        temp = path.with_suffix(path.suffix + ".part")
        try:
            with temp.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
            _sync_directory(path.parent)
        finally:
            temp.unlink(missing_ok=True)

    def _restore(self):
        if not self.read_only:
            for path in self.data.glob("*.part"):
                if path.name.startswith(("ingest-", "init-")):
                    path.unlink(missing_ok=True)
            self.index.with_suffix(".json.part").unlink(missing_ok=True)
        try:
            payload = json.loads(self.index.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if self.read_only:
                raise SegmentError("window_unavailable", "index_missing") from None
            self._prune()
            return
        if payload["version"] != 1 or not payload["broadcast_id"] or (
                self.broadcast_id is not None and payload["broadcast_id"] != self.broadcast_id):
            raise SegmentError("invalid_index")
        self.broadcast_id = payload["broadcast_id"]
        self._edge, self._pins, self._timeline = payload["edge"], payload["pins"], payload["timeline"]
        records, dirty = {}, False
        for entry in payload["records"]:
            key = SegmentKey(**entry["key"])
            item = Segment(**{**entry, "key": key})
            self._check_segment(key, item.start, item.end)
            if any(name and not BLOB.fullmatch(name) for name in (item.file, item.init)):
                raise SegmentError("invalid_index")
            self._durable_files.update(name for name in (item.file, item.init) if name)
            if not self.read_only and (item.file and self._files.get(item.file) != item.size
                    or item.init and self._files.get(item.init) != item.init_size):
                item = replace(item, file=None, size=0, init=None, init_size=0, gap="missing_segment")
                dirty = True
            records[key] = item
        self._durable_head = payload.get("head", max((row.end for row in records.values()), default=0.0))
        if dirty:
            self._persist(records=records)
        else:
            self._records = records
        if not self.read_only:
            self._prune()
