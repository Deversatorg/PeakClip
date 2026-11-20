"""Incremental chat peak detection on a caller-supplied broadcast clock."""

import math
from bisect import bisect_left, bisect_right, insort
from collections import deque
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from statistics import median

from chat_scoring import candidate_id, keep_best_vote, message_weight

WINDOW = 5
BASELINE_SECONDS = 180
RANK_SECONDS = 3600
MAX_PEAK_SECONDS = 120
ID_RETENTION_SECONDS = 300
DENSITY_PERCENTILE = {2: 0.96, 5: 0.90, 10: 0.80}


@dataclass(frozen=True)
class DetectorConfig:
    density: int = 10
    warmup: int = 300
    allowed_lateness: float = 2
    clip_gap: int = 15
    delay_compensation: float = 15
    min_authors: int = 3
    min_coverage: float = 0.5
    min_z: float = 1.5
    mad_floor: float = 1.0
    max_peak_seconds: int = 60
    window_seconds: int = 15
    percentile_basis: str = "peak_rate"
    token_capacity: int | None = 4
    percentile_history_seconds: int = 0
    early_min_z: float = 4.0
    scale_model: str = "std_coverage"
    sliding_window: bool = False
    hold_seconds: int = 90
    starting_tokens: float = 4.0
    decision_budget_seconds: int | None = 120
    enforce_last_end: bool = True
    record_history_seconds: int = 1800
    record_debt_limit: int = 1
    record_percentile: float | None = None

    def __post_init__(self):
        if (self.density not in DENSITY_PERCENTILE or self.warmup < 0
                or not 0 <= self.allowed_lateness <= 60 or self.clip_gap < 0
                or not math.isfinite(self.delay_compensation) or self.delay_compensation < 0
                or self.min_authors < 2 or not 0 < self.min_coverage <= 1
                or self.window_seconds not in (5, 15)
                or not self.window_seconds <= self.max_peak_seconds <= MAX_PEAK_SECONDS
                or self.percentile_basis not in ("windows", "peaks", "peak_rate", "off")
                or self.token_capacity not in (None, 2, 3, 4)
                or self.scale_model not in ("mad", "std", "std_coverage")
                or (self.sliding_window and self.window_seconds != WINDOW)
                or self.hold_seconds not in (0, 30, 60, 90)
                or (self.decision_budget_seconds is not None and self.decision_budget_seconds <= 0)
                or not 1 <= self.starting_tokens <= (self.token_capacity or 4)
                or not 0 < self.record_history_seconds <= RANK_SECONDS
                or self.record_debt_limit not in (0, 1, 2)
                or (self.record_percentile is not None and not 0 < self.record_percentile <= 1)
                or not 0 <= self.percentile_history_seconds <= RANK_SECONDS
                or not math.isfinite(self.early_min_z) or self.early_min_z <= 0
                or not math.isfinite(self.min_z) or self.min_z <= 0
                or not math.isfinite(self.mad_floor) or self.mad_floor <= 0):
            raise ValueError("invalid detector configuration")


# Prior v1 snapshots and historical offline experiments use these defaults.
STAGE0_CONFIG = DetectorConfig(
    density=5, clip_gap=30, min_z=2.5, window_seconds=WINDOW,
    max_peak_seconds=MAX_PEAK_SECONDS, percentile_basis="windows",
    token_capacity=2, scale_model="mad", hold_seconds=0, starting_tokens=1.0,
    decision_budget_seconds=None, record_debt_limit=0,
)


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


class PeakAdmission:
    """Decide which already confirmed, chronologically separated peaks to emit."""

    def __init__(self, config):
        self.config = config
        self.tokens = config.starting_tokens
        self.token_at = float(config.warmup)
        self.pending = []
        self.recent_ranks = deque()
        self.record_ranks = deque()
        self.borrowed = 0

    @property
    def deadline(self):
        return self.pending[0][0] if self.pending else math.inf

    def offer(self, candidate):
        now = candidate["confirmed_at"]
        record = self._record_peak(now, candidate["rank_score"])
        emitted = self.release(now, inclusive=False) if self.deadline < now else []
        if self.config.percentile_basis == "peak_rate":
            horizon = max(self.config.window_seconds, min(RANK_SECONDS, now - self.config.warmup))
            while self.recent_ranks and self.recent_ranks[0][0] < now - horizon:
                self.recent_ranks.popleft()
            rank = candidate["rank_score"]
            earlier = self.recent_ranks
            rate = len(earlier) * 3600 / horizon
            percentile = sum(previous <= rank for _, previous in earlier) / len(earlier) if rate else 1
            threshold = max(0, 1 - self.config.density / rate) if rate else 0
            earlier.append((now, rank))
            if percentile < threshold:
                return emitted + self.release(now)
            candidate = {**candidate, "rank_percentile": percentile, "percentile": percentile}
        deadline = now + self.config.hold_seconds
        if self.config.decision_budget_seconds is not None:
            deadline = max(now, min(deadline, candidate["event_seconds"] + self.config.decision_budget_seconds))
        offset = bisect_right(self.pending, deadline, key=lambda item: item[0])
        self.pending.insert(offset, (deadline, candidate, record))
        return emitted + self.release(now)

    def release(self, now, *, inclusive=True, finish=False):
        if finish:
            emitted = []
            for _, candidate, record in sorted(self.pending, key=lambda item: -item[1]["rank_score"]):
                if self._spend(now, record):
                    emitted.append({**candidate, "confirmed_at": now})
            self.pending.clear()
            return emitted
        if not (self.deadline < now or inclusive and self.deadline == now):
            return []
        winner = max(self.pending, key=lambda item: item[1]["rank_score"])
        chosen = self._spend(now, winner[2])
        self.pending = [item for item in self.pending
                        if (item[0] > now or not inclusive and item[0] == now)
                        and (not chosen or item is not winner)]
        return [{**winner[1], "confirmed_at": now}] if chosen else []

    def _record_peak(self, now, rank):
        if not self.config.record_debt_limit or self.config.token_capacity is None:
            return False
        earlier = self.record_ranks
        cutoff = now - self.config.record_history_seconds
        while earlier and earlier[0][0] < cutoff:
            earlier.popleft()
        is_record = False
        if earlier:
            if self.config.record_percentile is None:
                is_record = rank > max(previous for _, previous in earlier)
            else:
                strictly_below = sum(previous < rank for _, previous in earlier)
                is_record = strictly_below >= math.ceil(len(earlier) * self.config.record_percentile)
        earlier.append((now, rank))
        return is_record

    def _spend(self, now, record):
        if self.config.token_capacity is None:
            return True
        self.tokens = min(self.config.token_capacity,
                          self.tokens + max(0.0, now - self.token_at) * self.config.density / 3600)
        self.token_at = now
        if self.tokens < 1:
            if not record or self.tokens - 1 < -self.config.record_debt_limit:
                return False
            self.borrowed += 1
        self.tokens -= 1
        return True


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
        self.admission = PeakAdmission(self.config)
        self.scored_count = 0
        self.scored_mean = self.scored_m2 = 0.0
        self.recent_windows = deque(maxlen=3)
        self.peak = None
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
        emitted = self._close_until(now - self.config.allowed_lateness)
        emitted.extend(self.admission.release(now))
        return emitted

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
            keep_best_vote(window, author, weight)
        return emitted

    def finish(self, now):
        """Close fully observed bins and flush a peak at a known broadcast end."""
        emitted = self.advance(now)
        emitted.extend(self._close_until(now))
        candidate = self._confirm()
        if candidate:
            emitted.extend(self.admission.offer(candidate))
        emitted.extend(self.admission.release(now, finish=True))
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
                emitted.extend(self.admission.offer(candidate))
        return emitted

    def _close(self, number, votes, coverage):
        width = self.config.window_seconds
        start = number * width
        end = start + width
        if self.config.sliding_window:
            self.recent_windows.append((votes, coverage))
            if len(self.recent_windows) < 3:
                return None
            start = end - 3 * width
            coverage = sum(known for _, known in self.recent_windows) / 3
            votes = {}
            for bucket, _ in self.recent_windows:
                for author, weight in bucket.items():
                    keep_best_vote(votes, author, weight)
        if start < self.suppressed_until or coverage < self.config.min_coverage:
            self.peak = None
            return None
        while self.history and self.history[0][0] < number - RANK_SECONDS // width:
            _, _, old_rank = self.history.popleft()
            self.ranks.pop(bisect_left(self.ranks, old_rank))
        raw = sum(votes.values())
        if self.config.scale_model == "std_coverage":
            raw *= min(1 / coverage, 3)
        local = []
        for index, score, _ in reversed(self.history):
            if index < number - BASELINE_SECONDS // width:
                break
            local.append(score)
        baseline = median(local) if local else 0.0
        if self.config.scale_model == "mad":
            mad = median(abs(score - baseline) for score in local) if local else 0.0
            spread = max(self.config.mad_floor, 1.4826 * mad)
        else:
            global_std = (math.sqrt(max(0.0, self.scored_m2) / (self.scored_count - 1))
                          if self.scored_count > 1 else 0.0)
            local_mean = sum(local) / len(local) if local else 0.0
            local_std = (math.sqrt(sum((score - local_mean)**2 for score in local) / (len(local) - 1))
                         if len(local) > 1 else 0.0)
            spread = max(local_std, 0.3 * (global_std or 1.0), 1e-9)
            if start >= self.config.warmup:
                self.scored_count += 1
                difference = raw - self.scored_mean
                self.scored_mean += difference / self.scored_count
                self.scored_m2 += difference * (raw - self.scored_mean)
        z = (raw - baseline) / spread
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
            if previous or not self.config.enforce_last_end or start >= self.last_end + self.config.clip_gap:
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
        delay = self.config.delay_compensation
        event = max(0.0, peak.best - delay)
        return {
            "candidate_id": candidate_id(self.source_id, peak.best,
                                         15 if self.config.sliding_window else self.config.window_seconds),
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
            "version": 2,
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
            "tokens": self.admission.tokens,
            "token_at": self.admission.token_at,
            "pending_admission": [(at, dict(candidate), record)
                                  for at, candidate, record in self.admission.pending],
            "admission_ranks": list(self.admission.recent_ranks),
            "record_ranks": list(self.admission.record_ranks),
            "borrowed": self.admission.borrowed,
            "score_moments": (self.scored_count, self.scored_mean, self.scored_m2),
            "recent_windows": [(dict(votes), coverage) for votes, coverage in self.recent_windows],
            "last_end": self.last_end if math.isfinite(self.last_end) else None,
        }

    @classmethod
    def restore(cls, state):
        version = state["version"]
        if version == 1:
            config = replace(STAGE0_CONFIG, **state["config"])
        elif version == 2:
            config = DetectorConfig(**state["config"])
        else:
            raise ValueError("unsupported detector snapshot")
        detector = cls(state["source_id"], config, connected=state["connected"])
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
        detector.admission.tokens = state["tokens"]
        detector.admission.token_at = state["token_at"]
        pending = state.get("pending_admission", ())
        if version == 1:
            pending = ((at, candidate, False) for at, candidate in pending)
        detector.admission.pending = [(at, dict(candidate), record) for at, candidate, record in pending]
        detector.admission.recent_ranks.extend(tuple(item) for item in state.get("admission_ranks", ()))
        detector.admission.record_ranks.extend(tuple(item) for item in state.get("record_ranks", ()))
        detector.admission.borrowed = state.get("borrowed", 0)
        detector.scored_count, detector.scored_mean, detector.scored_m2 = state.get("score_moments", (0, 0.0, 0.0))
        detector.recent_windows.extend((dict(votes), coverage)
                                       for votes, coverage in state.get("recent_windows", ()))
        if state["last_end"] is not None:
            detector.last_end = state["last_end"]
        return detector
