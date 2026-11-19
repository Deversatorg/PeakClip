"""Incremental chat peak detection on a caller-supplied broadcast clock."""

import math
from bisect import bisect_left, bisect_right, insort
from collections import deque
from dataclasses import asdict, dataclass
from datetime import timedelta
from statistics import median

from analyzer import _candidate_id, message_weight

WINDOW = 5
BASELINE_SECONDS = 180
RANK_SECONDS = 3600
MAX_PEAK_SECONDS = 120
ID_RETENTION_SECONDS = 300
DENSITY_PERCENTILE = {2: 0.96, 5: 0.90, 10: 0.80}


@dataclass(frozen=True)
class DetectorConfig:
    density: int = 5
    warmup: int = 300
    allowed_lateness: float = 2
    clip_gap: int = 30
    delay_compensation: float = 15
    min_authors: int = 3
    min_coverage: float = 0.5
    min_z: float = 2.5
    mad_floor: float = 1.0
    max_peak_seconds: int = MAX_PEAK_SECONDS
    window_seconds: int = WINDOW
    percentile_basis: str = "windows"
    token_capacity: int | None = 2
    percentile_history_seconds: int = 0
    early_min_z: float = 4.0

    def __post_init__(self):
        if (self.density not in DENSITY_PERCENTILE or self.warmup < 0
                or not 0 <= self.allowed_lateness <= 60 or self.clip_gap < 0
                or not math.isfinite(self.delay_compensation) or self.delay_compensation < 0
                or self.min_authors < 2 or not 0 < self.min_coverage <= 1
                or self.window_seconds not in (5, 15)
                or not self.window_seconds <= self.max_peak_seconds <= MAX_PEAK_SECONDS
                or self.percentile_basis not in ("windows", "peaks", "off")
                or self.token_capacity not in (None, 2, 3, 4)
                or not 0 <= self.percentile_history_seconds <= RANK_SECONDS
                or not math.isfinite(self.early_min_z) or self.early_min_z <= 0
                or not math.isfinite(self.min_z) or self.min_z <= 0
                or not math.isfinite(self.mad_floor) or self.mad_floor <= 0):
            raise ValueError("invalid detector configuration")


@dataclass
class Peak:
    opened: int
    end: int
    best: int
    raw: float
    z: float
    rank: float
    percentile: float
    baseline: float
    coverage: float
    authors: int
    reaction_users: int

    @property
    def continuation(self):
        return self.baseline + 0.25 * (self.raw - self.baseline)


class StreamDetector:
    """Accept event time separately from arrivals and close bins at a watermark.

    A caller advances the clock even during silence and marks connection
    changes explicitly. Only bins with sufficient known coverage enter the
    baseline. A gap drops a pending peak before detection resumes.
    """

    def __init__(self, source_id, config=None, *, connected=False):
        self.source_id = source_id
        self.config = config or DetectorConfig()
        self.connected = connected
        self.clock = 0.0
        self.next_bin = 0
        self.suppressed_until = 0.0
        self.votes = {}
        self.covered = {}
        self.seen = {}
        self.history = deque()
        self.ranks = []
        self.confirmed_ranks = deque()
        self.peak = None
        self.tokens = 1.0
        self.token_at = float(self.config.warmup)
        self.last_end = float("-inf")

    def advance(self, now):
        if not math.isfinite(now) or now < self.clock:
            raise ValueError("detector clock must be finite and monotonic")
        cursor = self.clock
        width = self.config.window_seconds
        while self.connected and cursor < now:
            number = int(cursor // width)
            end = min(now, (number + 1) * width)
            self.covered[number] = self.covered.get(number, 0.0) + end - cursor
            cursor = end
        self.clock = now
        while self.seen:
            first_id = next(iter(self.seen))
            if self.seen[first_id] > now - ID_RETENTION_SECONDS:
                break
            del self.seen[first_id]
        return self._close_until(now - self.config.allowed_lateness)

    def set_connected(self, connected, now):
        emitted = self.advance(now)
        self.connected = connected
        return emitted

    def suppress(self, now, seconds=90):
        """Discard an in-flight reaction and ignore the provider's raid window."""
        emitted = self.advance(now)
        self.peak = None
        self.suppressed_until = max(self.suppressed_until, now + seconds)
        return emitted

    def message(self, message_id, author, text, event_at, received_at):
        return self.weighted_message(message_id, author, message_weight(text), event_at, received_at)

    def weighted_message(self, message_id, author, weight, event_at, received_at):
        emitted = self.advance(received_at)
        if (not message_id or not author or message_id in self.seen
                or not math.isfinite(event_at) or event_at < 0
                or not math.isfinite(weight) or weight < 1
                or event_at > received_at + self.config.allowed_lateness):
            return emitted
        number = int(event_at // self.config.window_seconds)
        if number >= self.next_bin:
            self.seen[message_id] = received_at
            window = self.votes.setdefault(number, {})
            window[author] = max(window.get(author, 0.0), weight)
        return emitted

    def finish(self, now):
        """Close fully observed bins and flush a peak at a known broadcast end."""
        emitted = self.advance(now)
        emitted.extend(self._close_until(now))
        candidate = self._confirm()
        if candidate:
            emitted.append(candidate)
        return emitted

    def _close_until(self, watermark):
        emitted = []
        width = self.config.window_seconds
        while (self.next_bin + 1) * width <= watermark:
            number = self.next_bin
            self.next_bin += 1
            candidate = self._close(number, self.votes.pop(number, {}),
                                    self.covered.pop(number, 0.0) / width)
            if candidate:
                emitted.append(candidate)
        return emitted

    def _close(self, number, votes, coverage):
        width = self.config.window_seconds
        start = number * width
        end = start + width
        if start < self.suppressed_until or coverage < self.config.min_coverage:
            self.peak = None
            return None
        while self.history and self.history[0][0] < number - RANK_SECONDS // width:
            _, _, old_rank = self.history.popleft()
            self.ranks.pop(bisect_left(self.ranks, old_rank))
        raw = sum(votes.values())
        local = []
        for index, score, _ in reversed(self.history):
            if index < number - BASELINE_SECONDS // width:
                break
            local.append(score)
        baseline = median(local) if local else 0.0
        mad = median(abs(score - baseline) for score in local) if local else 0.0
        z = (raw - baseline) / max(self.config.mad_floor, 1.4826 * mad)
        rank = max(0.0, z) * math.sqrt(raw)
        percentile = bisect_right(self.ranks, rank) / len(self.ranks) if self.ranks else 0.0
        minimum_history = self.config.percentile_history_seconds
        enough_history = len(self.history) * width >= minimum_history
        threshold = DENSITY_PERCENTILE[self.config.density]
        min_z = self.config.min_z if enough_history else max(self.config.min_z, self.config.early_min_z)
        passes_window_rank = (self.config.percentile_basis != "windows"
                              or not enough_history or percentile >= threshold)
        self.history.append((number, raw, rank))
        insort(self.ranks, rank)
        qualifies = (start >= self.config.warmup and len(local) >= 3
                     and len(votes) >= self.config.min_authors and z >= min_z
                     and passes_window_rank)

        previous = self.peak
        confirmed = None
        if previous and (start - previous.opened >= self.config.max_peak_seconds
                         or end - previous.end >= self.config.clip_gap
                         and raw < previous.continuation and not qualifies):
            confirmed = self._confirm()
            previous = None
        if previous and (raw >= previous.continuation or qualifies):
            previous.end = end
        if qualifies and (previous is None or rank > previous.rank):
            opened = previous.opened if previous else start
            if previous or start >= self.last_end + self.config.clip_gap:
                self.peak = Peak(opened, end, start, raw, z, rank, percentile, baseline,
                                 coverage, len(votes), sum(v > 1 for v in votes.values()))
        if self.peak and end - self.peak.opened >= self.config.max_peak_seconds:
            return confirmed or self._confirm()
        return confirmed

    def _confirm(self):
        peak, self.peak = self.peak, None
        if peak is None:
            return None
        self.last_end = peak.end
        if self.config.percentile_basis == "peaks":
            while self.confirmed_ranks and self.confirmed_ranks[0][0] < self.clock - RANK_SECONDS:
                self.confirmed_ranks.popleft()
            previous = self.confirmed_ranks
            peak.percentile = (sum(rank <= peak.rank for _, rank in previous) / len(previous)
                               if previous else 1.0)
            previous.append((self.clock, peak.rank))
            if peak.percentile < DENSITY_PERCENTILE[self.config.density]:
                return None
        if self.config.token_capacity is not None:
            self.tokens = min(self.config.token_capacity,
                              self.tokens + max(0.0, self.clock - self.token_at)
                              * self.config.density / 3600)
            self.token_at = self.clock
            if self.tokens < 1:
                return None
            self.tokens -= 1
        delay = self.config.delay_compensation
        event = max(0.0, peak.best - delay)
        return {
            "candidate_id": _candidate_id(self.source_id, peak.best, self.config.window_seconds),
            "vod_id": self.source_id,
            "vod_duration": None,
            "time": str(timedelta(seconds=int(event))),
            "event_seconds": event,
            "peak_seconds": peak.best,
            "clip_start": max(0.0, peak.opened - delay),
            "clip_end": max(event, peak.end - delay),
            "raw_score": peak.raw,
            "z_score": peak.z,
            "z": peak.z,
            "rank_score": peak.rank,
            "rank_percentile": peak.percentile,
            "percentile": peak.percentile,
            "coverage": peak.coverage,
            "local_baseline": peak.baseline,
            "unique_chatters": peak.authors,
            "reaction_users": peak.reaction_users,
            "reaction_share": peak.reaction_users / peak.authors,
            "timing_trace": None,
            "chat_messages": [],
            "confirmed_at": self.clock,
        }

    def snapshot(self):
        return {
            "version": 1,
            "source_id": self.source_id,
            "config": asdict(self.config),
            "connected": self.connected,
            "clock": self.clock,
            "next_bin": self.next_bin,
            "suppressed_until": self.suppressed_until,
            "votes": {number: dict(votes) for number, votes in self.votes.items()},
            "covered": dict(self.covered),
            "seen": list(self.seen.items()),
            "history": list(self.history),
            "confirmed_ranks": list(self.confirmed_ranks),
            "peak": asdict(self.peak) if self.peak else None,
            "tokens": self.tokens,
            "token_at": self.token_at,
            "last_end": self.last_end if math.isfinite(self.last_end) else None,
        }

    @classmethod
    def restore(cls, state):
        if state["version"] != 1:
            raise ValueError("unsupported detector snapshot")
        detector = cls(state["source_id"], DetectorConfig(**state["config"]),
                       connected=state["connected"])
        detector.clock = state["clock"]
        detector.next_bin = state["next_bin"]
        detector.suppressed_until = state["suppressed_until"]
        detector.votes = {int(number): dict(votes) for number, votes in state["votes"].items()}
        detector.covered = {int(number): seconds for number, seconds in state["covered"].items()}
        detector.seen = dict(state["seen"])
        detector.history.extend(tuple(row) for row in state["history"])
        detector.ranks = sorted(row[2] for row in detector.history)
        detector.confirmed_ranks.extend(tuple(row) for row in state.get("confirmed_ranks", ()))
        detector.peak = Peak(**state["peak"]) if state["peak"] else None
        detector.tokens = state["tokens"]
        detector.token_at = state["token_at"]
        if state["last_end"] is not None:
            detector.last_end = state["last_end"]
        return detector
