import argparse
import glob
import json
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import pandas as pd
import matplotlib.pyplot as plt
from datetime import timedelta
import re

import progress
from config import BASE_DIR
from utils import get_output_dir, get_vod_info

# High-value "funny" signals: laughter emotes & words across supported languages
# (EN, DE, ES, FR, PL, RU, UK).
# \b and repeat minimums matter: single 'ja' is German for 'yes', 'ah' is generic.
# Repeats like (?:ja){2,} or (?:ha){2,} correctly match laughter without false positives.
_LAUGH_PATTERN = re.compile(
    r'\b(?:'
    # Global / Twitch emotes
    r'kekw+|omegalul|lulw?|kekl|lmf?ao+|rofl|rotfl|icant|pepelaugh|4head|xd+|xdd+'
    # Latin laughter (EN/DE/FR/ES/PL)
    r'|(?:ha){2,}\w*|(?:ah){2,}\w*|(?:ja){2,}\w*|(?:je){2,}\w*|(?:he){2,}\w*'
    # French
    r'|mdr+|ptdr+|xptdr+'
    # Polish
    r'|beka|smieszne'
    # Cyrillic laughter (RU/UK)
    r'|(?:ах){2,}\w*|(?:ха){2,}\w*|(?:гх){2,}\w*'
    r'|ор+у|пха+ха*|ржу|ржак\w*|уга+р\w*|кек\w*|ло+л+|жиза|смешн\w*|смішн\w*'
    r')\b',
    re.IGNORECASE,
)
_LAUGH_EMOJI = ('😂', '🤣', '💀', '☠', '😹', '😭')

# Lower-value "hype / surprise" signals across languages.
_HYPE_PATTERN = re.compile(
    r'\b(?:'
    # EN / Global
    r'pog+(?:ers|u)?|omg+|wtf+|wth+|letsgo+|sheesh+|holy\s+shit'
    # ES
    r'|ostia+|madre\s+mia|increible|lpm'
    # FR
    r'|ouah+|dingue|incroyable'
    # DE
    r'|krass+|wahnsinn|heftig|alter'
    # PL
    r'|masakra|kozak|niezle'
    # RU / UK
    r'|о[гб]о+|ниче[сг]е\w*|нічого\s+собі|ва+у|вот\s+это|капець|капєц|пздц'
    r')\b',
    re.IGNORECASE,
)


def message_weight(text, reaction_weight=4):
    """Graded weight for one chat message from its laughter/emote intensity.

    Plain message -> 1.0. The more (and the funnier) the reactions, the closer
    to (1 + reaction_weight). Laughter counts double vs generic hype, and the
    score saturates so a single spam message can't dominate a window.
    """
    if not text:
        return 1.0
    laugh_hits = len(_LAUGH_PATTERN.findall(text))
    laugh_hits += sum(text.count(e) for e in _LAUGH_EMOJI)
    hype_hits = len(_HYPE_PATTERN.findall(text))
    intensity = min(1.0, (2 * laugh_hits + hype_hits) / 4.0)
    return 1.0 + reaction_weight * intensity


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
_thread_local = threading.local()


def _session():
    """One pooled Session per worker thread (connection reuse, thread-safe)."""
    s = getattr(_thread_local, "session", None)
    if s is None:
        s = requests.Session()
        s.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=16))
        _thread_local.session = s
    return s


def _fetch_page(video_id, offset, retries=4):
    """One page of chat starting at `offset` seconds. Returns a list of
    {'t', 'uid', 'text'} dicts, or None if it could not be fetched.

    Retries transient failures with exponential backoff + jitter. GraphQL
    errors are retried too: Twitch answers rate limiting and integrity checks
    that way, and giving up on the first one silently loses that sample.
    """
    payload = {"query": _GQL_QUERY,
               "variables": {"videoID": video_id, "contentOffsetSeconds": int(offset)}}

    for attempt in range(retries):
        if attempt:
            time.sleep(min(8.0, 0.5 * 2 ** attempt) + random.uniform(0, 0.3))
        try:
            r = _session().post(_GQL_URL, headers=_GQL_HEADERS, json=payload, timeout=30)
            if r.status_code != 200:
                continue
            jd = r.json()
            if "errors" in jd:
                continue
            video = jd.get("data", {}).get("video")
            if not video or not video.get("comments"):
                return []            # genuinely nothing here, not a failure
            rows = []
            for edge in video["comments"].get("edges", []):
                node = edge.get("node", {})
                t = node.get("contentOffsetSeconds")
                if t is None:
                    continue
                commenter = node.get("commenter")
                rows.append({
                    "t": t,
                    "uid": commenter.get("id") if commenter else "unknown",
                    "text": "".join(f.get("text", "")
                                    for f in node.get("message", {}).get("fragments", [])),
                })
            return rows
        except (requests.RequestException, ValueError):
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
            self._limit = (max(self._min, self._limit // 2) if not success
                          else min(self._max, self._limit + 1))
            self._cond.notify_all()


def _scan_offsets(video_id, grid, workers=5, messages=None, intervals=None,
                  attempted=None, save=None, abort_after=12, phase="scan"):
    """Fetch many chat samples concurrently and merge them into the given stores.

    Every offset is independent, so requests run in parallel — the scan is
    ~100% network-bound, so this is where all the time goes.

    Mutates and returns (messages, intervals, attempted). `intervals` records
    which parts of the timeline were really sampled, so windows can be compared
    fairly regardless of how much of them we saw. `attempted` records which grid
    points were already tried, so an interrupted scan can resume.

    Concurrency itself adapts within the scan — see ADAPTIVE_SCAN_CONCURRENCY
    above; `workers` is the starting point (and, with it off, the fixed pool
    size) rather than a hard cap.
    """
    messages = {} if messages is None else messages
    intervals = [] if intervals is None else intervals
    attempted = set() if attempted is None else attempted

    if not grid:
        return messages, intervals, attempted

    done = 0
    consecutive_failures = 0
    lock = threading.Lock()
    stop = threading.Event()

    def should_stop():
        return stop.is_set() or progress.is_cancelled()

    if ADAPTIVE_SCAN_CONCURRENCY:
        max_pool_size = max(workers, workers * SCAN_MAX_WORKERS_MULTIPLE)
        limiter = _AdaptiveLimiter(workers, 1, max_pool_size)

        def worker(offset):
            # Checked before AND inside acquire() because cancelling a future
            # does nothing once the pool has already started running it.
            if should_stop():
                return _SKIPPED
            if not limiter.acquire(should_stop):
                return _SKIPPED
            try:
                rows = _fetch_page(video_id, offset)
            except BaseException:
                limiter.release(success=False)
                raise
            limiter.release(success=(rows is not None))
            return rows
    else:
        max_pool_size = workers

        def worker(offset):
            if should_stop():
                return _SKIPPED
            return _fetch_page(video_id, offset)

    try:
        with ThreadPoolExecutor(max_workers=max_pool_size) as pool:
            futures = {pool.submit(worker, o): o for o in grid}
            for future in as_completed(futures):
                if progress.is_cancelled():
                    stop.set()
                    for f in futures:
                        f.cancel()
                    raise InterruptedError("Chat scan cancelled by user")

                offset = futures[future]
                rows = future.result()

                if rows is _SKIPPED:
                    continue  # never attempted -> a later resume will retry it

                done += 1

                with lock:
                    attempted.add(offset)

                    if rows is None:
                        # Count only *consecutive* failures: scattered transient
                        # errors across a long scan must not abort the whole run
                        # (that would silently truncate coverage again).
                        consecutive_failures += 1
                        if consecutive_failures >= abort_after:
                            print(f"  {abort_after} failures in a row — Twitch is refusing "
                                  f"requests; stopping (progress is kept).")
                            stop.set()
                            for f in futures:
                                f.cancel()
                            break
                        continue

                    consecutive_failures = 0

                    if rows:
                        first_t = min(r["t"] for r in rows)
                        last_t = max(r["t"] for r in rows)
                        # Everything between where we asked and the last message
                        # we got was served contiguously => that span is observed.
                        intervals.append((min(offset, first_t), last_t))
                        for r in rows:
                            messages[(r["t"], r["uid"], r["text"])] = r

                progress.set_scan(done, len(grid), len(messages), phase)

                if done % 50 == 0:
                    print(f"  {done}/{len(grid)} samples ({done/len(grid)*100:4.1f}%) "
                          f"| {len(messages)} unique messages")
                    if save:
                        save()  # checkpoint, so an interrupt doesn't lose the scan
    finally:
        if save:
            save()

    print(f"Scan done: {len(messages)} unique messages from {done} requests.")
    return messages, intervals, attempted


def fetch_chat_sampled(video_id, duration, stride=15, ignore_start=0, workers=5,
                       messages=None, intervals=None, attempted=None, save=None):
    """Sample chat across the WHOLE VOD on a fixed grid.

    Twitch only serves ~59 messages per request and blocks cursor paging, so
    walking a long stream sequentially never reaches the end (measured: 14% of
    a 3.6h VOD before exhausting a 300-page budget). Instead we seek to points
    across the entire stream: each page is a contiguous sample whose *time span*
    reveals the local chat rate (busy chat -> 59 messages in 8s, quiet -> 66s).
    """
    attempted_set = set() if attempted is None else attempted
    grid = [o for o in range(int(ignore_start), int(duration), stride)
            if o not in attempted_set]

    if grid:
        print(f"Scanning chat across the full VOD ({duration/60:.0f} min, stride {stride}s, "
              f"{len(grid)} samples, {workers} parallel workers)...")

    return _scan_offsets(video_id, grid, workers=workers, messages=messages,
                         intervals=intervals, attempted=attempted, save=save)


CACHE_DIR = os.path.join(BASE_DIR, "cache")


class ChatCache:
    """Resumable, stride-independent store of a VOD's sampled chat.

    Keyed by VOD only (not by stride), so samples taken at different strides —
    a coarse pass, a finer pass, a targeted refinement — all accumulate into one
    file instead of forcing a fresh download whenever a parameter changes.
    Raw message text is stored (not computed weights) so scoring can be
    re-tuned without re-downloading, and `attempted` records which grid points
    were already tried so an interrupted scan resumes.
    """

    def __init__(self, video_id):
        self.video_id = video_id
        self.path = os.path.join(CACHE_DIR, f"chat_{video_id}.json")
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
            for m in payload.get("messages", []):
                self.messages[(m["t"], m["uid"], m["text"])] = m
            self.intervals.extend(tuple(i) for i in payload.get("intervals", []))
            self.attempted.update(payload.get("attempted", []))
        except (OSError, ValueError, KeyError, TypeError):
            print(f"Ignoring unreadable cache file {os.path.basename(path)}")

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"messages": list(self.messages.values()),
                           "intervals": self.intervals,
                           "attempted": sorted(self.attempted)}, f)
            os.replace(tmp, self.path)   # atomic: never leave a half-written cache
        except OSError:
            pass


def load_or_fetch_chat(video_id, duration, stride, ignore_start, use_cache=True, workers=5):
    """Scan a VOD's chat, reusing and extending the on-disk cache."""
    cache = ChatCache(video_id)
    if use_cache:
        cache.load()

    grid = range(int(ignore_start), int(duration), stride)
    remaining = sum(1 for o in grid if o not in cache.attempted)

    if cache.messages and not remaining:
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
    data = [{
        'time_in_seconds': m['t'],
        'weight': message_weight(m['text'], reaction_weight),
        'user_id': m['uid'],
    } for m in raw]

    df = pd.DataFrame(data)
    end_limit = duration - ignore_end
    df = df[(df['time_in_seconds'] >= ignore_start) & (df['time_in_seconds'] < end_limit)]
    if df.empty:
        return None

    df['time'] = pd.to_timedelta(df['time_in_seconds'], unit='s')

    # One vote per user per window (at their best message), so a single spammer
    # can't manufacture a peak.
    grouped = df.groupby([pd.Grouper(key='time', freq=f'{window_seconds}s'), 'user_id'])['weight'].max()
    resampled = grouped.groupby('time').sum().sort_index()

    full_grid = pd.timedelta_range(
        start=pd.to_timedelta(ignore_start, unit='s'),
        end=pd.to_timedelta(end_limit, unit='s'),
        freq=f'{window_seconds}s',
    )
    resampled = resampled.reindex(full_grid, fill_value=0.0)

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
    }


def refine_candidates(video_id, cache, ranking, coverage, window_seconds, top_k,
                      fine_stride=5, radius=60, workers=5, max_regions=None):
    """Re-sample the most promising regions at higher resolution.

    A single request returns at most ~59 messages, so the busiest windows —
    exactly the ones that become clips — are only partly observed (measured:
    median 60% coverage in the top windows, some as low as 27%) and their
    scores rest on extrapolation. Re-scanning just those regions with a small
    stride replaces that guesswork with real data, and sharpens the spike
    extents used for clip boundaries.
    """
    max_regions = max_regions or top_k * 3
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
        for o in range(int(max(0, centre - radius)), int(centre + radius), fine_stride):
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
                  attempted=cache.attempted, save=cache.save, phase="refine")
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


def analyze_twitch_vod(url, window_seconds=15, top_k=5, ignore_start=300, reaction_weight=4,
                       delay_compensation=15, output_dir=None, baseline_seconds=180, method="spike",
                       stride=None, use_cache=True, workers=5, ignore_end=0,
                       refine=True, fine_stride=5, clip_gap_seconds=30):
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

    if stride is None:
        stride = window_seconds

    cache = load_or_fetch_chat(video_id, duration, stride, ignore_start,
                               use_cache=use_cache, workers=workers)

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
    if refine and refine_candidates(video_id, cache, s['ranking'], s['coverage'],
                                    window_seconds, top_k, fine_stride=fine_stride,
                                    workers=workers):
        s = rescore()
        if s is None:
            print("No chat messages found after filtering.")
            return
        report_coverage(s)

    scored = s['scored']
    z_scores = s['z_scores']
    ranking = s['ranking']
    rolling_baseline = s['rolling_baseline']
    neutral_baseline = s['neutral_baseline']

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
            'time': time_str,
            'event_seconds': p['event_seconds'],
            'clip_start': p['clip_start'],
            'clip_end': p['clip_end'],
            'z': p['z'],
            'chat_messages': spike_msgs,
        })
        print(f"{i}. Event {time_str} | spike z={p['z']:.1f} | raw={p['raw']:.0f} "
              f"| reaction span {span:.0f}s ({len(spike_msgs)} chat msgs) "
              f"({str(timedelta(seconds=int(p['clip_start'])))} -> "
              f"{str(timedelta(seconds=int(p['clip_end'])))})")
        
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
        plt.annotate(f"{str(timedelta(seconds=int(p['event_td'].total_seconds())))}\nz={p['z']:.1f}",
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
        'raw_score': round(p['raw'], 1),
        'z_score': round(p['z'], 2),
        'rank_score': round(p['rank'], 2),
        'method': method,
    } for i, p in enumerate(top_peaks_list)])
    csv_path = os.path.join(output_dir, "moments.csv")
    eval_df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(f"Moments log saved to {csv_path}")

    progress.set_moments(moments)
    return moments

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
