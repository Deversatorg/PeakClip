import argparse
import glob
import json
import math
import os
import random
import re
import tempfile
import threading
import time
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from queue import Empty, Queue

import matplotlib.pyplot as plt
import pandas as pd
import progress
import requests
from candidate_cache_store import vod_lease
from chat_scoring import candidate_id as _candidate_id
from chat_scoring import keep_best_vote, message_weight
from chat_transport import ChatSession
from config import CACHE_DIR
from utils import get_output_dir, get_vod_info

# Fine-grained chat evidence for the optional post-selection timing stage.
TIMING_TRACE_VERSION = "chat-timing-trace-v1"
TIMING_TRACE_STRIDE = 5

_GQL_URL = "https://gql.twitch.tv/gql"
_GQL_HEADERS = {"Client-Id": "kimne78kx3ncx6brgo4mv6wki5h1ko"}
_GQL_QUERY = """
query VideoCommentsByOffsetOrCursor($videoID: ID!, $contentOffsetSeconds: Int) {
  video(id: $videoID) {
    id
    comments(contentOffsetSeconds: $contentOffsetSeconds) {
      edges {
        node {
          contentOffsetSeconds
          commenter { id }
          message { fragments { text } }
        }
      }
      pageInfo { hasNextPage }
    }
  }
}
"""


_SKIPPED = object()   # worker result meaning "not attempted" (scan is stopping)
_COVERED = object()   # already inside a successfully read page
_thread_local = threading.local()
# Inactivity limits supplement the killable transport's wall-clock deadline.
_CHAT_REQUEST_TIMEOUT = (5, 5)  # connect / read inactivity, in seconds
CHAT_CACHE_VERSION = 4


class TwitchChatIncomplete(RuntimeError):
    """Twitch did not return enough of the requested chat scan to find moments."""


def _session():
    """One isolated, pooled HTTP session per worker thread."""
    s = getattr(_thread_local, "session", None)
    if s is None or s._proc.poll() is not None:
        if s is not None:
            s.close()
        s = ChatSession(getattr(_thread_local, "should_stop", progress.is_cancelled))
        _thread_local.session = s
        sessions = getattr(_thread_local, "sessions", None)
        if sessions is not None:
            sessions.append(s)
    return s


def _fetch_page(video_id, offset, retries=4):
    """One page of chat starting at `offset` seconds. Returns a list of
    {'t', 'uid', 'text'} dicts, None on failure, or _SKIPPED on cancellation.

    Retries transient failures with exponential backoff + jitter. GraphQL
    errors are retried too. Twitch can return an empty page in the middle
    of active chat, so a second consecutive empty response must confirm it.
    """
    payload = {"query": _GQL_QUERY,
               "variables": {"videoID": video_id, "contentOffsetSeconds": int(offset)}}
    # A scan's stop event survives progress.reset() when the next job starts.
    should_stop = getattr(_thread_local, "should_stop", progress.is_cancelled)
    previous_empty = False

    for attempt in range(retries):
        if should_stop():
            return _SKIPPED
        if attempt:
            deadline = time.monotonic() + min(8.0, 0.5 * 2 ** attempt) + random.uniform(0, 0.3)
            while time.monotonic() < deadline:
                if should_stop():
                    return _SKIPPED
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        if should_stop():
            return _SKIPPED
        confirm_empty = previous_empty
        previous_empty = False
        try:
            r = _session().post(_GQL_URL, headers=_GQL_HEADERS, json=payload,
                                timeout=_CHAT_REQUEST_TIMEOUT)
            if should_stop():
                return _SKIPPED
            if r.status_code != 200:
                continue
            jd = r.json()
            if not isinstance(jd, dict) or jd.get("errors"):
                continue
            data = jd.get("data")
            video = data.get("video") if isinstance(data, dict) else None
            comments = video.get("comments") if isinstance(video, dict) else None
            edges = comments.get("edges") if isinstance(comments, dict) else None
            if not isinstance(edges, list):
                continue  # Twitch withheld this page; an empty edges list is valid.
            rows = []
            for edge in edges:
                node = edge["node"]
                t = node.get("contentOffsetSeconds")
                if type(t) not in (int, float) or not math.isfinite(t) or t < 0:
                    raise ValueError("Invalid chat offset")
                commenter = node.get("commenter")
                uid = commenter.get("id") if commenter else None
                if uid is not None and type(uid) not in (int, str):
                    raise ValueError("Invalid chat author")
                rows.append({
                    "t": t,
                    "uid": uid if commenter else "unknown",
                    "text": "".join(f.get("text", "")
                                    for f in node.get("message", {}).get("fragments", [])),
                })
            if rows or confirm_empty:
                return rows
            previous_empty = True
        except (requests.RequestException, AttributeError, KeyError, TypeError, ValueError, OverflowError):
            continue
    return None


# --- Adaptive concurrency for the chat scan ----------------------------------
# The scan is ~100% network-bound (see _scan_offsets docstring below), so
# wall-clock time is governed almost entirely by how many requests are in
# flight at once. A fixed worker count forces a guess made once, up front,
# with no way to know whether Twitch will tolerate it on THIS run: a value
# that's safe when the API is quiet can start failing when it's busy, and a
# value conservative enough to always be safe leaves real speed on the table
# on a normal day. AIMD — the same congestion-control idea TCP uses — sidesteps
# the guess entirely: concurrency creeps up while requests keep succeeding,
# and drops hard (halved) the instant one fails. No number needs to be right
# in advance; the scan finds its own ceiling.
#
# First version of this did the ramp in BATCHES: a fixed-size pool per batch,
# waiting for the whole batch before adjusting and starting the next. That
# imposed a barrier — one slow offset (a retry with backoff, or a timeout)
# stalled every other slot in that batch instead of the pool picking up new
# work immediately, the way a single continuously-fed pool always could.
# Measured on a synthetic scan (1500 offsets, 3% needing a slow retry): the
# batched version ran 1.4x SLOWER than the old fixed pool it was meant to
# beat. The fix below keeps every offset in ONE pool, submitted once, and
# throttles real concurrency with a semaphore-like limiter that workers
# themselves wait on — adjusting the limit never blocks anyone already
# running. Same synthetic scan: 0.26x of the old fixed pool (i.e. ~4x faster),
# because — with no barrier — the ramp can push concurrency past the old
# fixed workers count on a clean stretch of network instead of just matching it.
#
# Fully backward compatible: with a clean network the ramp only goes up, so a
# short scan behaves like the old fixed-`workers` pool, just started a little
# more cautiously. Disabled entirely (ADAPTIVE_SCAN_CONCURRENCY=False) falls
# straight back to the original single fixed-size pool, no limiter involved.
ADAPTIVE_SCAN_CONCURRENCY = True
SCAN_MAX_WORKERS_MULTIPLE = 4    # ceiling relative to the requested `workers`


class _AdaptiveLimiter:
    """A concurrency cap that adjusts itself without blocking anyone already
    running — the property batches couldn't offer (see the note above).

    Workers already inside `_fetch_page` never wait on `release()`; only a
    worker about to start waits on `acquire()`, and it wakes as soon as
    either the limit rises or another worker finishes. Raising or lowering
    the limit is just changing a number under the lock, not tearing down and
    recreating a pool.
    """

    def __init__(self, initial, minimum, maximum):
        self._cond = threading.Condition()
        self._limit = initial
        self._active = 0
        self._min = minimum
        self._max = maximum

    def acquire(self, should_stop, poll_interval=0.5):
        """Blocks until a slot is free. Returns False if `should_stop()` came
        true first (checked periodically — there's no other signal that
        would wake a wait()ing thread on cancellation), without taking a slot.
        """
        with self._cond:
            while self._active >= self._limit:
                if should_stop():
                    return False
                self._cond.wait(timeout=poll_interval)
            if should_stop():
                return False
            self._active += 1
            return True

    def release(self, success):
        with self._cond:
            self._active -= 1
            # Multiplicative decrease on failure (never below 1 — some
            # progress beats none), additive increase on success. Halving
            # rather than resetting to the starting point keeps the limit
            # from oscillating between the same two values on a link that's
            # merely a little flaky.
            if success is not None:
                self._limit = (max(self._min, self._limit // 2) if not success
                               else min(self._max, self._limit + 1))
            self._cond.notify_all()


def _grid_points(grid, first, last, margin=0):
    # Keep the final timestamp eligible for another page: Twitch can split
    # messages with the same timestamp across page boundaries.
    return grid[bisect_left(grid, first + margin):bisect_left(grid, last - margin)]


def _cached_grid_points(grid, intervals, messages, margin):
    if not intervals or not messages:
        return set()
    timestamps = (row["t"] for row in messages.values())
    times = sorted({t for t in timestamps if type(t) in (int, float) and 0 <= t < math.inf})
    covered = set()
    for left, right in intervals:
        end = bisect_left(times, right)
        if end == len(times) or times[end] != right or left >= right:
            continue
        first = times[bisect_left(times, left)]
        # Legacy intervals can start at the requested offset, even when the
        # first message actually returned was later. Start at observed data.
        covered.update(_grid_points(grid, first, right, margin))
    return covered


def _scan_offsets(video_id, grid, workers=5, messages=None, intervals=None,
                  attempted=None, save=None, abort_after=12, phase="scan", source_grid=None,
                  skip_covered=False, cover_margin=0):
    """Fetch many chat samples concurrently and merge them into the given stores.

    Offsets are fetched in parallel. The first pass walks adjacent points
    in each worker so a returned page can cover later points.

    Mutates and returns (messages, intervals, attempted). `intervals` records
    which parts of the timeline were really sampled, so windows can be compared
    fairly regardless of how much of them we saw. `attempted` records which grid
    points completed successfully, so interrupted or failed requests can resume.

    Concurrency itself adapts within the scan — see ADAPTIVE_SCAN_CONCURRENCY
    above; `workers` is the starting point (and, with it off, the fixed pool
    size) rather than a hard cap.
    """
    messages = {} if messages is None else messages
    intervals = [] if intervals is None else intervals
    attempted = set() if attempted is None else attempted
    covered = _cached_grid_points(grid, intervals, messages, cover_margin) if skip_covered else set()
    attempted.update(covered)

    if source_grid is not None:
        source_total = len(source_grid)
        confirmed = sum(offset in attempted for offset in source_grid)
        if phase == "scan":
            progress.set_scan(confirmed, source_total, len(messages),
                              source_scan=(confirmed, source_total))

    if not grid:
        return messages, intervals, attempted

    done = 0
    fetched = 0
    consecutive_failures = 0
    lock = threading.Lock()
    stop = threading.Event()
    sessions = []
    completed_results = Queue()

    def report_scan():
        if source_grid is None:
            progress.set_scan(done, len(grid), len(messages), phase)
        else:
            current, total = ((confirmed, source_total) if phase == "scan" else
                              (done, len(grid)))
            progress.set_scan(current, total, len(messages), phase,
                              source_scan=(confirmed, source_total))

    def should_stop():
        return stop.is_set() or progress.is_cancelled()

    def fetch(offset):
        _thread_local.should_stop = should_stop
        _thread_local.sessions = sessions
        try:
            return _fetch_page(video_id, offset)
        finally:
            del _thread_local.should_stop
            del _thread_local.sessions

    def completed(count):
        # `wait()` and `as_completed()` expose completed futures as a set. If
        # several finish between coordinator polls, iterating that set invents
        # an order and can turn interleaved successes/failures into a false
        # run of consecutive failures. Workers publish each outcome to this
        # FIFO as they finish instead.
        pending = count
        while pending:
            progress.check_cancelled()
            try:
                result = completed_results.get(timeout=0.1)
            except Empty:
                continue
            pending -= 1
            yield result

    def publish(offset, rows=None, error=None):
        if skip_covered and isinstance(rows, list) and rows:
            times = [r["t"] for r in rows]
            with lock:
                # Publish the evidence before another worker can skip a
                # point based on it. The coordinator persists both in order.
                completed_results.put((offset, rows, error))
                covered.update(_grid_points(grid, min(times), max(times), cover_margin))
        else:
            completed_results.put((offset, rows, error))

    max_pool_size = max(workers, workers * SCAN_MAX_WORKERS_MULTIPLE) if ADAPTIVE_SCAN_CONCURRENCY else workers
    limiter = _AdaptiveLimiter(workers, 1, max_pool_size) if ADAPTIVE_SCAN_CONCURRENCY else None

    def worker(offset):
        # Cancelling a future does nothing after the pool starts running it.
        if should_stop() or (limiter is not None and not limiter.acquire(should_stop)):
            publish(offset, _SKIPPED)
            return
        success = None
        try:
            read_already = False
            if skip_covered:
                with lock:
                    read_already = offset in covered
            rows = _COVERED if read_already else fetch(offset)
            publish(offset, rows)
            if rows is not _COVERED and rows is not _SKIPPED:
                success = rows is not None
        except BaseException as exc:
            publish(offset, error=exc)
            success = False
            raise
        finally:
            if limiter is not None:
                limiter.release(success)

    def scan_chunk(start, end):
        for offset in grid[start:end]:
            if should_stop():
                break
            worker(offset)

    def confirm(points):
        nonlocal confirmed
        for point in points:
            if point not in attempted:
                attempted.add(point)
                if source_grid is not None and point in source_grid:
                    confirmed += 1

    try:
        pool = ThreadPoolExecutor(max_workers=max_pool_size)
        try:
            if skip_covered:
                chunks = min(len(grid), max_pool_size)
                for i in range(chunks):
                    pool.submit(scan_chunk, i * len(grid) // chunks, (i + 1) * len(grid) // chunks)
            else:
                for offset in grid:
                    pool.submit(worker, offset)
            for offset, rows, error in completed(len(grid)):
                if progress.is_cancelled():
                    stop.set()
                    raise InterruptedError("Chat scan cancelled by user")

                if error is not None:
                    raise error

                if rows is _SKIPPED:
                    continue  # never attempted -> a later resume will retry it

                done += 1
                if rows is not _COVERED:
                    fetched += 1

                with lock:
                    if rows is None:
                        # Count only *consecutive* failures: scattered transient
                        # errors across a long scan must not abort the whole run
                        # (that would silently truncate coverage again).
                        consecutive_failures += 1
                        if consecutive_failures >= abort_after:
                            print(f"  {abort_after} failures in a row — Twitch is refusing "
                                  f"requests; stopping (progress is kept).")
                            stop.set()
                            break
                        continue

                    # A point is complete after its own successful response
                    # or when another confirmed page already covers it.
                    confirm((offset,))
                    if rows is not _COVERED:
                        consecutive_failures = 0

                    if rows is not _COVERED and rows:
                        first_t = min(r["t"] for r in rows)
                        last_t = max(r["t"] for r in rows)
                        if skip_covered:
                            confirm(_grid_points(grid, first_t, last_t, cover_margin))
                        # Everything between where we asked and the last message
                        # we got was served contiguously => that span is observed.
                        intervals.append((min(offset, first_t), last_t))
                        for r in rows:
                            messages[(r["t"], r["uid"], r["text"])] = r

                if rows is not _COVERED or done % 50 == 0:
                    report_scan()

                if done % 50 == 0:
                    print(f"  {done}/{len(grid)} samples ({done/len(grid)*100:4.1f}%) "
                          f"| {len(messages)} unique messages")
                    if save:
                        save()  # checkpoint, so an interrupt doesn't lose the scan
        finally:
            # Stop the isolated HTTP processes and join every scan worker before
            # releasing the job. No DNS/read work survives into the next scan.
            stop.set()
            pool.shutdown(wait=True, cancel_futures=True)
            for session in sessions:
                session.close()
    finally:
        if save:
            save()
        if source_grid is not None:
            merged_count = sum(offset in attempted for offset in source_grid)
            if merged_count != confirmed or skip_covered:
                confirmed = merged_count
                report_scan()

    print(f"Scan done: {len(messages)} unique messages, "
          f"{fetched} page fetches for {done} grid points.")
    return messages, intervals, attempted


def fetch_chat_sampled(video_id, duration, stride=15, ignore_start=0, workers=5,
                       messages=None, intervals=None, attempted=None, save=None):
    """Sample chat across the WHOLE VOD on a fixed grid.

    Workers seek in order within disjoint parts of the same grid. A returned
    page can already cover the next few probes when chat is quiet.
    """
    attempted_set = set() if attempted is None else attempted
    source_grid = range(int(ignore_start), math.ceil(duration), stride)
    grid = [offset for offset in source_grid if offset not in attempted_set]

    if grid:
        print(f"Scanning chat across the full VOD ({duration/60:.0f} min, stride {stride}s, "
              f"{len(grid)} samples, {workers} parallel workers)...")

    return _scan_offsets(video_id, grid, workers=workers, messages=messages,
                         intervals=intervals, attempted=attempted, save=save,
                         source_grid=source_grid, skip_covered=True)




class ChatCache:
    """Resumable, stride-independent store of a VOD's sampled chat.

    Keyed by VOD only (not by stride), so samples taken at different strides —
    a coarse pass, a finer pass, a targeted refinement — all accumulate into one
    file instead of forcing a fresh download whenever a parameter changes.
    Raw message text is stored (not computed weights) so scoring can be
    re-tuned without re-downloading, and `attempted` records which grid points
    were already tried so an interrupted scan resumes.
    """

    def __init__(self, video_id, *, merge_existing=True):
        self.video_id = video_id
        self.path = os.path.join(CACHE_DIR, f"chat_{video_id}.json")
        self.merge_existing = merge_existing
        self.messages = {}
        self.intervals = []
        self.attempted = set()

    def load(self):
        os.makedirs(CACHE_DIR, exist_ok=True)
        if os.path.exists(self.path):
            self._read(self.path)
            return True
        # Migrate the older per-stride caches so their work isn't thrown away.
        legacy = sorted(glob.glob(os.path.join(CACHE_DIR, f"chat_{self.video_id}_s*.json")))
        for old in legacy:
            self._read(old)
        if legacy:
            print(f"Merged {len(legacy)} legacy cache file(s) -> {len(self.messages)} messages")
            self.save()
        return bool(legacy)

    def _read(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                payload = json.load(f)
            if not isinstance(payload, dict):
                raise ValueError("Invalid chat cache")
            for m in payload.get("messages", []):
                self.messages[(m["t"], m["uid"], m["text"])] = m
            loaded_intervals = [tuple(i) for i in payload.get("intervals", [])]
            self.intervals.extend(loaded_intervals)
            # Older formats cannot distinguish valid empty pages from missing
            # GQL branches. Retain their chat evidence and confirm offsets again.
            if payload.get("cache_version") == CHAT_CACHE_VERSION:
                self.attempted.update(payload.get("attempted", []))
        except (OSError, ValueError, KeyError, TypeError):
            print(f"Ignoring unreadable cache file {os.path.basename(path)}")

    def save(self):
        tmp = None
        try:
            # Two workers may scan the same VOD from stale snapshots. Lock the
            # read/merge/write transaction, not the network scan, so neither
            # checkpoint replaces the other's successful samples.
            with vod_lease(CACHE_DIR, f"chat:{self.video_id}"):
                if self.merge_existing and os.path.isfile(self.path):
                    self._read(self.path)
                # In place: the running scan appends to this very list between
                # checkpoints (load_or_fetch_chat passes cache.intervals).
                self.intervals[:] = list(dict.fromkeys(map(tuple, self.intervals)))
                with tempfile.NamedTemporaryFile(
                        "w", encoding="utf-8", dir=CACHE_DIR,
                        prefix=f"chat_{self.video_id}.", suffix=".tmp",
                        delete=False) as f:
                    tmp = f.name
                    json.dump({"cache_version": CHAT_CACHE_VERSION,
                               "messages": list(self.messages.values()),
                               "intervals": self.intervals,
                               "attempted": sorted(self.attempted)}, f)
                os.replace(tmp, self.path)   # same-filesystem atomic replace
                tmp = None
        except OSError:
            pass
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


def load_or_fetch_chat(video_id, duration, stride, ignore_start, use_cache=True, workers=5):
    """Scan a VOD's chat, reusing and extending the on-disk cache."""
    cache = ChatCache(video_id, merge_existing=use_cache)
    if use_cache:
        cache.load()

    grid = range(int(ignore_start), math.ceil(duration), stride)
    remaining = sum(1 for o in grid if o not in cache.attempted)

    if use_cache and not remaining:
        progress.set_scan(len(grid), len(grid), len(cache.messages),
                          source_scan=(len(grid), len(grid)))
        print(f"Using cached chat scan ({len(cache.messages)} messages)")
        return cache

    if cache.messages:
        print(f"Extending cached scan: {len(grid) - remaining}/{len(grid)} samples present, "
              f"{len(cache.messages)} messages so far")

    fetch_chat_sampled(video_id, duration, stride, ignore_start, workers=workers,
                       messages=cache.messages, intervals=cache.intervals,
                       attempted=cache.attempted, save=cache.save)
    return cache


def _merge_intervals(intervals):
    """Merge overlapping [start, end] spans into a minimal sorted list."""
    if not intervals:
        return []
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _observed_seconds(merged, win_start, win_end):
    """How many seconds of [win_start, win_end) were actually sampled."""
    total = 0.0
    for start, end in merged:
        if end <= win_start:
            continue
        if start >= win_end:
            break
        total += min(end, win_end) - max(start, win_start)
    return total

def score_windows(raw, intervals, duration, ignore_start, ignore_end=0, window_seconds=15,
                  reaction_weight=4, baseline_seconds=180, method="spike"):
    """Turn raw messages + observed spans into per-window scores and a ranking.

    Split out from analyze_twitch_vod so it can be run twice: once on the
    initial scan to pick candidates, then again after those candidates have
    been re-sampled at higher resolution.
    """
    end_limit = duration - ignore_end
    has_messages = False
    votes = {}
    for message in raw:
        at = message['t']
        if at is None or at is pd.NA or not ignore_start <= at < end_limit:
            continue
        has_messages = True
        author = message['uid']
        if pd.isna(author):
            continue
        # Anchor bins to ignore_start, including non-aligned offsets.
        window = ignore_start + ((at - ignore_start) // window_seconds) * window_seconds
        weight = message_weight(message['text'], reaction_weight)
        keep_best_vote(votes, (window, author), weight)
    if not has_messages:
        return None

    # Preserve pandas' original group order and summation.
    index = pd.MultiIndex.from_tuples(votes, names=['window_start_seconds', 'user_id'])
    grouped = pd.Series(list(votes.values()), index=index, name="weight", dtype=float).sort_index()
    resampled = grouped.groupby(level=0).sum().sort_index()
    unique_chatters = grouped.groupby(level=0).size().astype(float)
    reaction_users = grouped.gt(1.0).groupby(level=0).sum().astype(float)

    window_count = max(0, int(((end_limit - ignore_start) + window_seconds - 1)
                              // window_seconds))
    full_seconds = [ignore_start + i * window_seconds for i in range(window_count)]
    full_grid = pd.to_timedelta(full_seconds, unit='s')
    resampled.index = pd.to_timedelta(resampled.index, unit='s')
    unique_chatters.index = pd.to_timedelta(unique_chatters.index, unit='s')
    reaction_users.index = pd.to_timedelta(reaction_users.index, unit='s')
    resampled = resampled.reindex(full_grid, fill_value=0.0)
    unique_chatters = unique_chatters.reindex(full_grid, fill_value=0.0)
    reaction_users = reaction_users.reindex(full_grid, fill_value=0.0)
    reaction_share = (reaction_users / unique_chatters.where(unique_chatters > 0)).fillna(0.0)

    # --- Normalize by how much of each window we actually sampled ---
    # Twitch caps a request at ~59 messages, so the BUSIEST windows are the
    # least completely observed — without this the biggest moments would be
    # systematically under-scored.
    merged = _merge_intervals(intervals)
    grid_seconds = resampled.index.total_seconds().values
    coverage = pd.Series(
        [_observed_seconds(merged, s, s + window_seconds) / window_seconds for s in grid_seconds],
        index=resampled.index,
    )
    known = coverage > 0.05
    scale = (1.0 / coverage.where(known)).clip(upper=3.0)
    scored = resampled * scale   # NaN where unsampled: unknown, not silent

    baseline_windows = max(3, int(baseline_seconds / window_seconds))
    rolling_baseline = scored.rolling(baseline_windows, min_periods=3, center=True).median()
    rolling_std = scored.rolling(baseline_windows, min_periods=3, center=True).std()

    global_std = scored.std()
    if pd.isna(global_std) or global_std <= 0:
        global_std = 1.0
    rolling_std = rolling_std.clip(lower=max(global_std * 0.3, 1e-9))

    z_scores = ((scored - rolling_baseline) / rolling_std).fillna(0)

    if method == "volume":
        ranking = scored.fillna(0.0)
    else:
        ranking = z_scores.clip(lower=0) * (scored.fillna(0.0) ** 0.5)
    ranking = ranking.where(known, 0.0)   # no evidence -> can't be a peak

    neutral_baseline = rolling_baseline.fillna(scored.median())
    return {
        'scored': scored.fillna(neutral_baseline),
        'coverage': coverage,
        'known': known,
        'z_scores': z_scores,
        'ranking': ranking,
        'rolling_baseline': rolling_baseline,
        'neutral_baseline': neutral_baseline,
        'unique_chatters': unique_chatters,
        'reaction_users': reaction_users,
        'reaction_share': reaction_share,
    }


def refine_candidates(video_id, cache, ranking, coverage, window_seconds, top_k=None,
                      fine_stride=5, radius=60, workers=5, max_regions=None, source_grid=None):
    """Re-sample the most promising regions at higher resolution.

    A single request returns at most ~59 messages, so the busiest windows —
    exactly the ones that become clips — are only partly observed (measured:
    median 60% coverage in the top windows, some as low as 27%) and their
    scores rest on extrapolation. Re-scanning just those regions with a small
    stride replaces that guesswork with real data, and sharpens the spike
    extents used for clip boundaries. Points deep inside a confirmed page
    do not need another request. A seek near either edge can still add data.
    """
    # top_k is retained for callers of the old public helper. New pipeline
    # code passes max_regions explicitly, decoupling returned candidates from
    # the amount of expensive high-resolution chat refinement.
    max_regions = max_regions or (top_k or 5) * 3
    candidates = ranking.sort_values(ascending=False)

    regions = []
    for time_idx, score in candidates.items():
        if len(regions) >= max_regions or score <= 0:
            break
        centre = time_idx.total_seconds()
        if any(abs(centre - c) < radius for c in regions):
            continue
        regions.append(centre)

    if not regions:
        return False

    offsets = set()
    for centre in regions:
        first, end = max(0, centre - radius), centre + radius
        if source_grid is not None:
            first, end = max(first, source_grid.start), min(end, source_grid.stop)
        for o in range(int(first), int(end), fine_stride):
            if o not in cache.attempted:
                offsets.add(o)

    if not offsets:
        print(f"Refinement: top {len(regions)} regions already fully sampled.")
        return False

    print(f"Refining {len(regions)} candidate regions at {fine_stride}s resolution "
          f"({len(offsets)} extra samples)...")
    before = len(cache.messages)
    _scan_offsets(video_id, sorted(offsets), workers=workers,
                  messages=cache.messages, intervals=cache.intervals,
                  attempted=cache.attempted, save=cache.save, phase="refine",
                  source_grid=source_grid, skip_covered=True, cover_margin=window_seconds)
    gained = len(cache.messages) - before
    print(f"Refinement added {gained} messages in the candidate regions.")
    return gained > 0


def _spike_extent(values, baselines, index_seconds, pos, window_seconds, max_span_seconds=120):
    """Walk out from a peak while chat stays elevated, to find the spike's span.

    Returns (start_seconds, end_seconds) covering the whole audience reaction:
    the rising edge (where chat took off) through the decay back to baseline.
    """
    n = len(values)
    peak_val = values[pos]
    base = baselines[pos]
    excess = peak_val - base
    if excess <= 0:
        return index_seconds[pos], index_seconds[pos] + window_seconds

    # Reaction is "over" once it drops back near its local baseline.
    threshold = base + 0.25 * excess
    max_windows = max(1, int(max_span_seconds / window_seconds))

    left = pos
    while left - 1 >= 0 and values[left - 1] > threshold and (pos - left) < max_windows:
        left -= 1

    right = pos
    while right + 1 < n and values[right + 1] > threshold and (right - pos) < max_windows:
        right += 1

    return index_seconds[left], index_seconds[right] + window_seconds


def _timing_trace(scores, start_chat, end_chat, source_delay,
                  stride=TIMING_TRACE_STRIDE):
    """Serialize complete fine chat evidence inside one reaction region.

    Timestamps stay in chat time. A later stage may test several delays without
    silently rewriting the evidence. Unknown coverage is explicit, never zero.
    """
    keys = ("scored", "z_scores", "ranking", "coverage", "unique_chatters",
            "reaction_users", "reaction_share")
    points = []
    for index in scores["scored"].index:
        second = float(index.total_seconds())
        if second + stride <= start_chat or second >= end_chat:
            continue
        point = {"chat_start": second, "chat_end": second + stride}
        for key in keys:
            value = float(scores[key].loc[index])
            point[key] = value if math.isfinite(value) else None
        point["known"] = bool(scores["known"].loc[index])
        points.append(point)
    previous_ranking = None
    for pos, point in enumerate(points):
        value = point.get("ranking") or 0.0
        left = (points[pos-1].get("ranking") or 0.0) if pos else float("-inf")
        right = ((points[pos+1].get("ranking") or 0.0)
                 if pos+1 < len(points) else float("-inf"))
        point["local_peak"] = bool(point["known"] and value > 0 and value >= left and value >= right)
        if not point["known"] or previous_ranking is None:
            point["ranking_delta"] = None
            point["trend"] = "unknown" if not point["known"] else "flat"
        else:
            delta = value-previous_ranking
            point["ranking_delta"] = round(delta, 6)
            point["trend"] = "rising" if delta > 1e-6 else "falling" if delta < -1e-6 else "flat"
        if point["known"]:
            previous_ranking = value
    return {"version": TIMING_TRACE_VERSION, "stride_seconds": stride,
            "clock": "chat", "source_delay_seconds": float(source_delay),
            "chat_start": float(start_chat), "chat_end": float(end_chat),
            "points": points}


def rebuild_timing_trace(candidate, raw, intervals, duration, ignore_start=300,
                         ignore_end=0, reaction_weight=4,
                         baseline_seconds=180, method="spike"):
    """Recreate the fine trace for a frozen legacy candidate/chat snapshot."""
    source_delay = float(candidate.get("peak_seconds", 0)) - float(
        candidate.get("event_seconds", 0)
    )
    if not math.isfinite(source_delay) or source_delay < 0 or source_delay > 60:
        source_delay = 15.0
    start_chat = float(candidate.get("clip_start", candidate["event_seconds"])) + source_delay
    end_chat = float(candidate.get("clip_end", candidate["event_seconds"] + 15)) + source_delay
    scores = score_windows(
        raw, intervals, duration, ignore_start, ignore_end,
        TIMING_TRACE_STRIDE, reaction_weight, baseline_seconds, method,
    )
    if scores is None:
        return {
            "version": TIMING_TRACE_VERSION,
            "stride_seconds": TIMING_TRACE_STRIDE,
            "clock": "chat",
            "source_delay_seconds": source_delay,
            "chat_start": start_chat,
            "chat_end": end_chat,
            "points": [],
        }
    return _timing_trace(scores, start_chat, end_chat, source_delay)


def finish_chat_analysis(video_id, duration, cache, s, timing_scores, top_k,
                         window_seconds, delay_compensation, baseline_seconds,
                         method, output_dir, preview_count, clip_gap_seconds=30):
    """Build shared chat peaks and candidate records from a source snapshot."""
    scored = s['scored']
    z_scores = s['z_scores']
    ranking = s['ranking']
    rolling_baseline = s['rolling_baseline']
    neutral_baseline = s['neutral_baseline']
    coverage = s['coverage']
    unique_chatters = s['unique_chatters']
    reaction_users = s['reaction_users']
    reaction_share = s['reaction_share']
    rank_percentiles = ranking.rank(method='average', pct=True).fillna(0.0)

    sorted_windows = ranking.sort_values(ascending=False)

    values_arr = scored.values
    baseline_arr = neutral_baseline.values
    index_arr = scored.index.total_seconds().values
    resampled = scored  # used for plotting/reporting below

    top_peaks_list = []
    for time_idx, rank_score in sorted_windows.items():
        if len(top_peaks_list) >= top_k:
            break
        if rank_score <= 0:
            break

        current_seconds = time_idx.total_seconds()

        # --- Level 2: measure how long the audience reaction actually lasted ---
        pos = resampled.index.get_loc(time_idx)
        spike_start_chat, spike_end_chat = _spike_extent(
            values_arr, baseline_arr, index_arr, pos, window_seconds
        )

        # Reject anything whose reaction span touches an already-picked one.
        # A fixed minimum distance isn't enough: spans reach ~4 minutes, so two
        # peaks 2 minutes apart could otherwise yield near-duplicate clips.
        overlaps = any(
            spike_start_chat < p['spike_end_chat'] + clip_gap_seconds
            and spike_end_chat + clip_gap_seconds > p['spike_start_chat']
            for p in top_peaks_list
        )
        if overlaps:
            continue

        # Delay compensation: the event happened ~delay_compensation before chat reacted.
        event_seconds = max(0, current_seconds - delay_compensation)
        top_peaks_list.append({
            'peak_seconds': current_seconds,
            'event_seconds': event_seconds,
            'event_td': pd.to_timedelta(event_seconds, unit='s'),
            # Spike span shifted back into video time = the clip's target window.
            'clip_start': max(0, spike_start_chat - delay_compensation),
            'clip_end': max(0, spike_end_chat - delay_compensation),
            'spike_start_chat': spike_start_chat,
            'spike_end_chat': spike_end_chat,
            'raw': float(resampled.loc[time_idx]),
            'z': float(z_scores.loc[time_idx]),
            'rank': float(rank_score),
            'rank_percentile': float(rank_percentiles.loc[time_idx]),
            'coverage': float(coverage.loc[time_idx]),
            'local_baseline': float(neutral_baseline.loc[time_idx]),
            'unique_chatters': int(unique_chatters.loc[time_idx]),
            'reaction_users': int(reaction_users.loc[time_idx]),
            'reaction_share': float(reaction_share.loc[time_idx]),
            'timing_trace': _timing_trace(
                timing_scores, spike_start_chat, spike_end_chat,
                delay_compensation,
            ) if timing_scores is not None else {
                'version': TIMING_TRACE_VERSION,
                'stride_seconds': TIMING_TRACE_STRIDE,
                'clock': 'chat',
                'source_delay_seconds': float(delay_compensation),
                'chat_start': float(spike_start_chat),
                'chat_end': float(spike_end_chat),
                'points': [],
            },
        })
            
    print(f"\n--- TOP {len(top_peaks_list)} CLIPPABLE MOMENTS "
          f"[method={method}, -{delay_compensation}s chat delay] ---")
    moments = []
    for i, p in enumerate(top_peaks_list, 1):
        total_seconds = int(p['event_td'].total_seconds())
        time_str = str(timedelta(seconds=total_seconds))
        span = p['clip_end'] - p['clip_start']

        # Collect real audience chat reaction messages around the spike
        spike_msgs = []
        if cache and cache.messages:
            s_start = p['spike_start_chat'] - 10
            s_end = p['spike_end_chat'] + 10
            for m_row in cache.messages.values():
                t_msg = m_row.get('t', 0) if isinstance(m_row, dict) else getattr(m_row, 't', 0)
                txt = m_row.get('text', '') if isinstance(m_row, dict) else getattr(m_row, 'text', '')
                if s_start <= t_msg <= s_end and txt:
                    spike_msgs.append({'time': t_msg, 'text': txt})
                    if len(spike_msgs) >= 60:
                        break

        moments.append({
            'candidate_id': _candidate_id(video_id, p['peak_seconds'], window_seconds),
            'vod_id': video_id,
            'vod_duration': duration,
            'time': time_str,
            'event_seconds': p['event_seconds'],
            'peak_seconds': p['peak_seconds'],
            'clip_start': p['clip_start'],
            'clip_end': p['clip_end'],
            'raw_score': p['raw'],
            'z_score': p['z'],
            'z': p['z'],  # compatibility with existing UI/progress payloads
            'rank_score': p['rank'],
            'rank_percentile': p['rank_percentile'],
            'percentile': p['rank_percentile'],
            'coverage': p['coverage'],
            'local_baseline': p['local_baseline'],
            'unique_chatters': p['unique_chatters'],
            'reaction_users': p['reaction_users'],
            'reaction_share': p['reaction_share'],
            'timing_trace': p['timing_trace'],
            'chat_messages': spike_msgs,
        })
        print(f"{i}. Event {time_str} | spike z={p['z']:.1f} | raw={p['raw']:.0f} "
              f"| reaction span {span:.0f}s "
              f"({timedelta(seconds=int(p['clip_start']))!s} -> "
              f"{timedelta(seconds=int(p['clip_end']))!s})")
        
    plt.figure(figsize=(12, 6))
    x = resampled.index.total_seconds()
    plt.plot(x, resampled.values, label=f"Laugh score per {window_seconds}s", color="steelblue", linewidth=1)
    plt.plot(x, rolling_baseline.values, label=f"Local baseline ({baseline_seconds}s median)",
             color="gray", linestyle="--", linewidth=1)

    for p in top_peaks_list:
        peak_x = p['peak_seconds']
        peak_y = p['raw']
        # Shade the measured reaction span used as the clip window (Level 2).
        plt.axvspan(p['spike_start_chat'], p['spike_end_chat'], color='orange', alpha=0.15)
        plt.scatter(peak_x, peak_y, color='red', zorder=5)
        plt.annotate(f"{timedelta(seconds=int(p['event_td'].total_seconds()))!s}\nz={p['z']:.1f}",
                     (peak_x, peak_y),
                     textcoords="offset points",
                     xytext=(0, 10),
                     ha='center',
                     fontsize=8)

    plt.title(f"Peakclip v3.1: Chat Spike Detection (method={method}) - VOD {video_id}")
    plt.xlabel("Video Time (seconds)")
    plt.ylabel("Weighted unique laugh score")
    plt.legend()
    plt.grid(True, alpha=0.3)

    output_filename = os.path.join(output_dir, "engagement_plot.png")
    plt.savefig(output_filename)
    print(f"\nGraph saved to {output_filename}")

    # --- Eval artifact: dump candidates so runs can be compared objectively ---
    eval_df = pd.DataFrame([{
        'rank_order': i + 1,
        'event_time': str(timedelta(seconds=int(p['event_td'].total_seconds()))),
        'peak_time': str(timedelta(seconds=int(p['peak_seconds']))),
        'clip_start': str(timedelta(seconds=int(p['clip_start']))),
        'clip_end': str(timedelta(seconds=int(p['clip_end']))),
        'reaction_span_s': round(p['clip_end'] - p['clip_start'], 1),
        'candidate_id': _candidate_id(video_id, p['peak_seconds'], window_seconds),
        'raw_score': round(p['raw'], 1),
        'z_score': round(p['z'], 2),
        'rank_score': round(p['rank'], 2),
        'rank_percentile': round(p['rank_percentile'], 6),
        'percentile': round(p['rank_percentile'], 6),
        'coverage': round(p['coverage'], 6),
        'local_baseline': round(p['local_baseline'], 2),
        'unique_chatters': p['unique_chatters'],
        'reaction_users': p['reaction_users'],
        'reaction_share': round(p['reaction_share'], 6),
        'method': method,
    } for i, p in enumerate(top_peaks_list)])
    csv_path = os.path.join(output_dir, "moments.csv")
    eval_df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(f"Moments log saved to {csv_path}")

    candidates_path = os.path.join(output_dir, "candidates.json")
    with open(candidates_path, "w", encoding="utf-8") as f:
        json.dump(moments, f, ensure_ascii=False, indent=2)
    print(f"Candidate bundle saved to {candidates_path}")

    # Та же кривая, что на engagement_plot.png, только прорежённая: интерфейс
    # рисует по ней форму записи, а отметки пиков ложатся на неё сверху. Без
    # кривой пики висели бы отдельными штрихами без всякого контекста.
    progress.set_signal(progress.signal_preview(
        zip(resampled.index.total_seconds(), resampled.values), duration))

    # Возвращается пул целиком — он нужен переранжированию. Но в интерфейс
    # уходит столько, сколько станет клипами: пул это внутренняя кухня отбора,
    # а «Найденные пики» человек читает как список того, что он получит.
    # Без среза режим «Модель» показывал 80 пиков при десяти заказанных.
    if preview_count is None:
        progress.set_moments(moments)
    elif preview_count > 0:
        progress.set_moments(moments[:preview_count])
    return moments


def analyze_twitch_vod(url, window_seconds=15, top_k=5, ignore_start=300, reaction_weight=4,
                       delay_compensation=15, output_dir=None, baseline_seconds=180, method="spike",
                       stride=None, use_cache=True, workers=5, ignore_end=0,
                       refine=True, fine_stride=5, clip_gap_seconds=30,
                       refinement_count=15, preview_count=None, *, chat_snapshot=None):
    """preview_count — сколько моментов показать в интерфейсе.

    top_k задаёт ПУЛ кандидатов, и при переранжировании он в разы больше числа
    заказанных клипов (candidate_count до 10x от output_count). Возвращаем пул
    целиком, но публикуем в прогресс только preview_count: остальное — рабочий
    материал отбора, которого пользователь не заказывал. None — публиковать всё
    (так работает CLI, где пул и есть результат). 0 — не публиковать вовсе:
    так делает конвейер, когда пул потом переранжирует модель, — показанный
    сейчас топ по чату всё равно сменился бы другим набором.

    chat_snapshot передаёт аудит офлайн: воспроизводим отбор по готовым
    сообщениям без запросов и без оценки полноты сетевого скана.
    """
    match = re.search(r'videos/(\d+)', url)
    if not match:
        print("Invalid Twitch VOD URL. It should contain /videos/ID")
        return
    video_id = match.group(1)

    if output_dir is None:
        output_dir = get_output_dir(url)

    progress.set_stage("resolving")
    title, duration = get_vod_info(url)
    if not duration:
        print("Could not read the VOD duration; cannot scan the full stream.")
        return
    progress.set_vod(title, duration)
    progress.check_cancelled()

    if stride is None:
        stride = window_seconds

    scan_end = duration - ignore_end
    source_grid = range(int(ignore_start), math.ceil(scan_end), stride)
    cache = chat_snapshot
    if cache is None:
        cache = load_or_fetch_chat(video_id, scan_end, stride, ignore_start,
                                   use_cache=use_cache, workers=workers)
        if source_grid and not any(offset in cache.attempted for offset in source_grid):
            raise TwitchChatIncomplete(
                "Twitch не отдал чат этой записи: чат недоступен или Twitch временно ограничил "
                "запросы. Минуты не списаны.")

    if not cache.messages:
        print("No chat messages found or error occurred.")
        return

    def rescore():
        return score_windows(list(cache.messages.values()), cache.intervals, duration,
                             ignore_start, ignore_end, window_seconds, reaction_weight,
                             baseline_seconds, method)

    progress.set_stage("scoring")
    print(f"Scoring {len(cache.messages)} messages across {duration/60:.0f} min of stream...")
    s = rescore()
    if s is None:
        print("No chat messages found after filtering.")
        return

    def report_coverage(s):
        cov = s['coverage']
        covered = float(s['known'].mean()) * 100
        progress.set_coverage(covered)
        print(f"Coverage: {covered:.1f}% of windows sampled "
              f"(median {cov[cov > 0].median()*100:.0f}% within a window).")

    report_coverage(s)

    # --- Step 3: sharpen the candidates ---
    # A request returns at most ~59 messages, so the busiest windows — the ones
    # that become clips — are the least completely observed. Re-sample just
    # those regions at fine resolution, then score again on the real data.
    if (chat_snapshot is None and refine
            and refine_candidates(video_id, cache, s['ranking'], s['coverage'],
                                  window_seconds, top_k, fine_stride=fine_stride,
                                  workers=workers, max_regions=refinement_count,
                                  source_grid=source_grid)):
        s = rescore()
        if s is None:
            print("No chat messages found after filtering.")
            return
        report_coverage(s)

    # Build one global 5-second view from the same frozen chat snapshot. This
    # adds only local computation; it does not fetch or inspect more VOD media.
    timing_scores = score_windows(
        list(cache.messages.values()), cache.intervals, duration,
        ignore_start, ignore_end, TIMING_TRACE_STRIDE, reaction_weight,
        baseline_seconds, method,
    )

    return finish_chat_analysis(video_id, duration, cache, s, timing_scores, top_k,
                                window_seconds, delay_compensation, baseline_seconds,
                                method, output_dir, preview_count, clip_gap_seconds)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Peakclip MVP 3.0: Twitch Chat Analyzer")
    parser.add_argument("url", help="Twitch VOD URL")
    parser.add_argument("--window", type=int, default=15, help="Time window in seconds for aggregation")
    parser.add_argument("--top", type=int, default=5, help="Number of top peaks to find")
    parser.add_argument("--ignore-start", type=int, default=300, help="Seconds to ignore at the start of the stream")
    parser.add_argument("--reaction-weight", type=int, default=4, help="Max weight multiplier for laughter/reaction messages")
    parser.add_argument("--delay-compensation", type=int, default=15, help="Seconds to offset peak to find actual event")
    parser.add_argument("--baseline", type=int, default=180, help="Local baseline window in seconds for spike detection")
    parser.add_argument("--method", choices=["spike", "volume"], default="spike",
                        help="'spike' = relative jump over baseline (default), 'volume' = old absolute volume")
    parser.add_argument("--stride", type=int, default=None,
                        help="Chat sampling stride in seconds (default: same as --window). "
                             "Larger = faster scan, coarser coverage")
    parser.add_argument("--no-cache", action="store_true", help="Ignore the cached chat scan")
    parser.add_argument("--workers", type=int, default=5,
                        help="Parallel chat requests (default 5). Higher = faster but "
                             "more likely to hit Twitch rate limits")
    parser.add_argument("--ignore-end", type=int, default=0,
                        help="Seconds to ignore at the END of the stream (goodbyes, raids)")
    parser.add_argument("--no-refine", action="store_true",
                        help="Skip high-resolution re-sampling of candidate regions")
    parser.add_argument("--fine-stride", type=int, default=5,
                        help="Stride used when refining candidate regions (default 5s)")

    args = parser.parse_args()
    analyze_twitch_vod(args.url, args.window, args.top, args.ignore_start, args.reaction_weight,
                       args.delay_compensation, baseline_seconds=args.baseline, method=args.method,
                       stride=args.stride, use_cache=not args.no_cache, workers=args.workers,
                       ignore_end=args.ignore_end, refine=not args.no_refine,
                       fine_stride=args.fine_stride)
