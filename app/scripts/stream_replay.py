"""Compare the causal detector with the packaged VOD scorer on cached chat."""

import argparse
import contextlib
import heapq
import io
import json
import math
import os
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("MPLBACKEND", "Agg")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import analyzer
from chat_scoring import keep_best_vote
from stream.detector import (
    DENSITY_PERCENTILE, ID_RETENTION_SECONDS, MAX_PEAK_SECONDS, STAGE0_CONFIG, WINDOW, DetectorConfig, StreamDetector,
)

WARMUP = 300
DELAY = 15
EXPERIMENTS = {
    "a": {"percentile_basis": "off", "token_capacity": None},
    "b": {"token_capacity": None},
    "c": {},
    "peak_percentile": {"percentile_basis": "peaks"},
    "bucket_3": {"token_capacity": 3},
    "bucket_4": {"token_capacity": 4},
    "history_20m": {"percentile_history_seconds": 1200},
}


def read_cache(path, platform, cache_dir, min_coverage):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if platform == "kick":
        duration = float(data["duration"])
        intervals = [(0.0, duration)] if data.get("complete") is True else []
    else:
        vod = path.stem.removeprefix("chat_")
        metadata = json.loads((cache_dir / f"meta_{vod}.json").read_text(encoding="utf-8-sig"))
        duration = float(metadata["duration"])
        intervals = [(max(0.0, float(start)), min(duration, float(end)))
                     for start, end in data["intervals"]]
    if not math.isfinite(duration) or duration <= WARMUP:
        return None, "too_short"
    intervals = analyzer._merge_intervals([(start, end) for start, end in intervals if end > start])
    coverage = (sum(max(0.0, end - max(start, WARMUP)) for start, end in intervals)
                / (duration - WARMUP))
    if coverage < min_coverage:
        return None, "partial_coverage"
    rows = []
    for position, item in enumerate(data["messages"]):
        t = float(item["t"])
        if math.isfinite(t) and 0 <= t < duration and item.get("uid"):
            rows.append({"t": t, "text": item.get("text") or "", "uid": str(item["uid"]),
                         "id": str(item.get("id") or f"cache-{position}")})
    if not rows:
        return None, "no_messages"
    return (duration, intervals, coverage, rows), None


def causal(source, duration, intervals, rows, density, max_peak_seconds=MAX_PEAK_SECONDS):
    config = replace(STAGE0_CONFIG, density=density, warmup=WARMUP, delay_compensation=DELAY,
                     max_peak_seconds=max_peak_seconds)
    detector = StreamDetector(source, config)
    # Boundary events precede messages at that timestamp; clock ticks close
    # bins on schedule even during prolonged silence.
    boundaries = ((at, priority, None) for start, end in intervals
                  for at, priority in ((start, 0), (end, 1)))
    messages = ((row["t"], 2, row) for row in sorted(rows, key=lambda row: row["t"]))
    ticks = ((start + config.allowed_lateness, 3, None)
             for start in range(WINDOW, math.ceil(duration), WINDOW)
             if start + config.allowed_lateness < duration)
    moments = []
    for at, kind, row in heapq.merge(boundaries, messages, ticks, key=lambda event: event[:2]):
        if kind in (0, 1):
            moments.extend(detector.set_connected(kind == 0, at))
        elif kind == 2:
            moments.extend(detector.weighted_message(row["id"], row["uid"], row["weight"], at, at))
        else:
            moments.extend(detector.advance(at))
    moments.extend(detector.finish(duration))
    return moments


def observed_bins(duration, intervals, ordered_rows, width):
    """Prepare sealed bins for replay variants that share the same on-time input."""
    count = int(duration // width)
    votes = [{} for _ in range(count)]
    covered = [0.0] * count
    seen = {}
    for row in ordered_rows:
        at = row["t"]
        number = int(at // width)
        if number >= count:
            break
        identity = row["id"]
        if at - seen.get(identity, -math.inf) < ID_RETENTION_SECONDS:
            continue
        seen[identity] = at
        author = row["uid"]
        keep_best_vote(votes[number], author, row["weight"])
    for start, end in intervals:
        for number in range(int(start // width), min(count, math.ceil(end / width))):
            begin = number * width
            covered[number] += min(end, begin + width) - max(start, begin)
    return list(zip(votes, (seconds / width for seconds in covered)))


def replay_bins(source, duration, bins, config):
    detector = StreamDetector(source, config)
    moments = []
    for number, (votes, coverage) in enumerate(bins):
        detector.clock = min(duration, (number + 1) * config.window_seconds + config.allowed_lateness)
        while detector.admission.deadline < detector.clock:
            moments.extend(detector.admission.release(detector.admission.deadline))
        candidate = detector._close(number, votes, coverage)
        if candidate:
            moments.extend(detector.admission.offer(candidate))
        else:
            moments.extend(detector.admission.release(detector.clock))
    detector.clock = duration
    while detector.admission.deadline < duration:
        moments.extend(detector.admission.release(detector.admission.deadline))
    if candidate := detector._confirm():
        moments.extend(detector.admission.offer(candidate))
    moments.extend(detector.admission.release(duration, finish=True))
    return moments


def experimental_runs(source, duration, intervals, rows, peak_limit):
    """Return chronological or retrospective selections plus their candidate pools."""
    ordered = sorted(rows, key=lambda row: row["t"])
    for width in (5, 15):
        bins = observed_bins(duration, intervals, ordered, width)
        for density in (5, 10):
            target = math.ceil((duration - WARMUP) * density / 3600)
            for name, overrides in EXPERIMENTS.items():
                config = replace(STAGE0_CONFIG, density=density, window_seconds=width,
                                 max_peak_seconds=peak_limit, **overrides)
                pool = replay_bins(source, duration, bins, config)
                moments = (sorted(pool, key=lambda moment: -moment["rank_score"])[:target]
                           if name in ("a", "b") else pool)
                yield f"twitch:{width}s:{density}:{name}", target, moments, pool


def batch(source, platform, duration, intervals, rows, top_n, directory):
    window = 5 if platform == "kick" else 15
    if not top_n or not any(row["t"] >= WARMUP for row in rows):
        return []
    scores = analyzer.score_windows(rows, intervals, duration, WARMUP, window_seconds=window)
    if scores is None:
        return []
    if platform == "kick":
        scores["ranking"] = scores["ranking"].where(scores["unique_chatters"] >= 3, 0.0)
    timing = scores if window == analyzer.TIMING_TRACE_STRIDE else analyzer.score_windows(
        rows, intervals, duration, WARMUP, window_seconds=analyzer.TIMING_TRACE_STRIDE)
    # Cached chat is already used for both scores. Skip extracting raw text
    # into candidate artifacts, which is irrelevant to this timing comparison.
    cache = SimpleNamespace(messages={}, intervals=intervals)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return analyzer.finish_chat_analysis(source, duration, cache, scores, timing, top_n,
                                                 window, DELAY, 180, "spike", directory, 0)
    finally:
        analyzer.plt.close("all")


def match_count(live, reference):
    """Maximum one-to-one matches under window overlap or a 15 s event tolerance."""
    return len(matched_reference(live, reference))


def matched_reference(live, reference):
    return match_options(reference_options(live, reference)).keys()


def reference_options(live, reference):
    options = []
    for moment in live:
        candidates = []
        for index, other in enumerate(reference):
            delta = abs(moment["event_seconds"] - other["event_seconds"])
            overlap = min(moment["clip_end"], other["clip_end"]) > max(
                moment["clip_start"], other["clip_start"])
            if overlap or delta <= 15:
                candidates.append((delta, index))
        options.append([index for _, index in sorted(candidates)])
    return options


def match_options(options):
    owners = {}

    def assign(left, visited):
        for right in options[left]:
            if right in visited:
                continue
            visited.add(right)
            if right not in owners or assign(owners[right], visited):
                owners[right] = left
                return True
        return False

    for left in range(len(options)):
        assign(left, set())
    return owners


def percentiles(values):
    ordered = sorted(values)
    if not ordered:
        return {"p50": None, "p95": None}
    return {f"p{p}": round(ordered[math.ceil(len(ordered) * p / 100) - 1], 3)
            for p in (50, 95)}


def rate(numerator, denominator):
    return round(numerator / denominator, 5) if denominator else None


def evaluate(cache_dirs, min_coverage, max_peak_seconds=MAX_PEAK_SECONDS, ablation=False):
    totals = {}
    cases = []
    examined = Counter()
    exclusions = Counter()
    duplicate_files = Counter()
    with tempfile.TemporaryDirectory(prefix="peakclip-replay-") as temp:
        platforms = [("twitch", "chat_*.json")]
        if not ablation:
            platforms.append(("kick", "kick_chat_*.json"))
        for platform, pattern in platforms:
            sources = {}
            for directory in cache_dirs:
                for path in directory.glob(pattern):
                    if platform == "twitch" and not path.stem.removeprefix("chat_").isdigit():
                        continue
                    sources.setdefault(path.stem, []).append(path)
            for name in sorted(sources):
                examined[platform] += 1
                case_id = f"{platform}-{examined[platform]:03d}"
                paths = sources[name]
                duplicate_files[platform] += len(paths) - 1
                versions = []
                excluded = []
                for path in paths:
                    try:
                        case, reason = read_cache(path, platform, path.parent, min_coverage)
                    except (OSError, ValueError, KeyError, TypeError):
                        case, reason = None, "missing_or_invalid_cache"
                    if reason:
                        excluded.append(reason)
                    else:
                        versions.append(case)
                if not versions:
                    reason = "partial_coverage" if "partial_coverage" in excluded else excluded[0]
                    exclusions[f"{platform}:{reason}"] += 1
                    continue
                duration, intervals, coverage, rows = max(
                    versions, key=lambda version: (version[2], len(version[3])))
                for row in rows:
                    row["weight"] = analyzer.message_weight(row["text"])
                if ablation:
                    runs = list(experimental_runs(case_id, duration, intervals, rows, max_peak_seconds))
                else:
                    runs = []
                    for density in DENSITY_PERCENTILE:
                        moments = causal(case_id, duration, intervals, rows, density, max_peak_seconds)
                        target = math.ceil((duration - WARMUP) * density / 3600)
                        runs.append((f"{platform}:{density}", target, moments, moments))
                top_n = max(max(target, len(moments)) for _, target, moments, _ in runs)
                reference = batch(case_id, platform, duration, intervals, rows, top_n, temp)
                metrics = {}
                for key, target, moments, pool in runs:
                    metric_key = key if ablation else int(key.rsplit(":", 1)[1])
                    aggregate = totals.setdefault(key, {"cases": 0, "live": 0, "reference": 0,
                        "matched": 0, "target_reference": 0, "target_matched": 0,
                        "candidates": 0, "pool_target_matched": 0, "hours": 0.0,
                        "event_lag": [], "confirmation_delay": []})
                    equal = reference[:len(moments)]
                    fixed = reference[:target]
                    measured = {"live": len(moments), "reference": len(equal),
                        "matched": match_count(moments, equal), "target_reference": len(fixed),
                        "target_matched": match_count(moments, fixed)}
                    measured["candidates"] = len(pool)
                    measured["pool_target_matched"] = (measured["target_matched"] if pool is moments
                                                        else match_count(pool, fixed))
                    metrics[metric_key] = measured
                    for name, value in measured.items():
                        aggregate[name] += value
                    aggregate["cases"] += 1
                    aggregate["hours"] += (duration - WARMUP) / 3600
                    aggregate["event_lag"].extend(m["confirmed_at"] - m["event_seconds"]
                                                  for m in moments)
                    aggregate["confirmation_delay"].extend(m["confirmed_at"] - m["peak_seconds"]
                                                           for m in moments)
                cases.append({"case": case_id, "coverage": round(coverage, 5),
                              "duration_seconds": duration, "messages": len(rows),
                              "by_density": metrics})
    for total in totals.values():
        total.update({
            "recall": rate(total["matched"], total["reference"]),
            "extra_fraction": rate(total["live"] - total["matched"], total["live"]),
            "target_recall": rate(total["target_matched"], total["target_reference"]),
            "pool_target_recall": rate(total["pool_target_matched"], total["target_reference"]),
            "clips_per_hour": rate(total["live"], total["hours"]),
            "event_to_confirmation_s": percentiles(total.pop("event_lag")),
            "peak_to_confirmation_s": percentiles(total.pop("confirmation_delay")),
            "hours": round(total["hours"], 4),
        })
    return {"min_coverage": min_coverage, "max_peak_seconds": max_peak_seconds, "ablation": ablation,
            "examined": dict(examined), "duplicate_cache_files": dict(duplicate_files),
            "exclusions": dict(exclusions), "by_platform_density": totals, "cases": cases}


def pilot_control(cache_directories):
    from stream_tune import corpus, fixed_split, replay_cases, split_metadata

    cases = corpus(cache_directories)
    split = fixed_split(cases)
    identity = split_metadata(split)
    expected = {
        "sha256": "6fc5368f112bd3e09bdc94c033b0e2ee8479ce8848e33c7efa7049a7a1f142dc",
        "train": 45,
        "control": 22,
    }
    if identity != expected:
        raise ValueError("pilot regression requires the original 45/22 Twitch VOD split")
    config = DetectorConfig()
    result = replay_cases(cases, split["control"], {"pilot": config}, acceptance=True)
    return {"split": identity, "config": asdict(config), "metrics": result["pilot"]["acceptance"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", required=True, type=Path, action="append",
                        help="cache directory, repeat to include legacy data")
    parser.add_argument("--min-coverage", default=0.95, type=float)
    parser.add_argument("--peak-limit", default=MAX_PEAK_SECONDS, type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ablation", action="store_true", help="compare historical Twitch variants")
    mode.add_argument("--pilot-control", action="store_true", help="replay pilot defaults on the frozen split")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    if (not all(path.is_dir() for path in args.cache_dir) or not 0 < args.min_coverage <= 1
            or not (15 if args.ablation else WINDOW) <= args.peak_limit <= MAX_PEAK_SECONDS):
        parser.error("invalid cache directory, coverage or peak limit")
    if args.pilot_control:
        if args.min_coverage != 0.95 or args.peak_limit != MAX_PEAK_SECONDS:
            parser.error("the pilot regression uses frozen coverage and detector defaults")
        report = pilot_control(args.cache_dir)
    else:
        report = evaluate(args.cache_dir, args.min_coverage, args.peak_limit, args.ablation)
    args.report.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "cases"}, indent=2))


if __name__ == "__main__":
    main()
