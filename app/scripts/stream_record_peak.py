"""Evaluate record-peak token debt on a fixed Twitch training and control split."""

import argparse
import json
import math
import tempfile
from collections import Counter, deque
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path

from stream_replay import (
    WARMUP, analyzer, batch, match_count, observed_bins, replay_bins,
)
from stream_tune import (
    DENSITIES, acceptance_summary, admit, best_cache, corpus, fixed_split, main_moment_positions,
    pool_config, release_summary, split_metadata, write_report,
)
from stream.detector import DetectorConfig, PeakAdmission


@dataclass(frozen=True)
class RecordRule:
    method: str
    history_minutes: int
    max_debt: int

    @property
    def label(self):
        return f"{self.method}-{self.history_minutes}m-debt{self.max_debt}"


RULES = {rule.label: rule for rule in (
    RecordRule(method, minutes, limit)
    for method, minutes, limit in product(("max", "p98"), (30, 60), (1, 2))
)}


class RecordAdmission(PeakAdmission):
    """Keep the original selector, with an offline-only exception for spending."""

    def __init__(self, config, rule):
        super().__init__(config)
        self.rule = rule
        self.history = deque()
        self.borrowed = 0

    def offer(self, candidate):
        now, rank = candidate["confirmed_at"], candidate["rank_score"]
        cutoff = now - self.rule.history_minutes * 60
        while self.history and self.history[0][0] < cutoff:
            self.history.popleft()
        record = False
        if self.history:
            if self.rule.method == "max":
                record = rank > max(previous for _, previous in self.history)
            else:
                strictly_below = sum(previous < rank for _, previous in self.history)
                record = strictly_below >= math.ceil(len(self.history) * 0.98)
        self.history.append((now, rank))
        return super().offer({**candidate, "record_peak": record})

    def _can_borrow(self, candidate):
        if candidate["record_peak"] and self.tokens - 1 >= -self.rule.max_debt:
            self.borrowed += 1
            return True
        return False


def paired_positions(baseline, changed):
    old, new = baseline["matched"], changed["matched"]
    recovered = new - old
    return {
        "recovered_withheld": len(recovered & baseline["withheld_peak"]),
        "recovered_other": len(recovered - baseline["withheld_peak"]),
        "new_misses": len(old - new),
    }


class RecordMetrics:
    def __init__(self):
        self.hours = 0.0
        self.clips = 0
        self.lag = Counter()
        self.counts = {name: Counter() for name in ("precision", "top1", "top2")}
        self.paired = {name: Counter() for name in ("top1", "top2")}
        self.bucket = Counter(borrowed=0, added=0, displaced=0)

    def count(self, chosen, positions, reference, precision_target, hours):
        self.hours += hours
        self.clips += len(chosen)
        self.lag.update(moment["confirmed_at"] - moment["event_seconds"] for moment in chosen)
        precision_reference = reference[:precision_target]
        self.counts["precision"].update(matched=match_count(chosen, precision_reference),
                                        reference=len(precision_reference))
        for top, length in (("top1", 1), ("top2", 2)):
            counts = self.counts[top]
            counts["target"] += len(reference[:length])
            counts.update({name: len(indices) for name, indices in positions[top].items()})

    def compare(self, old, new, original, chosen, borrowed):
        for top, counts in self.paired.items():
            counts.update(paired_positions(old[top], new[top]))
        original_ids = {moment["candidate_id"] for moment in original}
        chosen_ids = {moment["candidate_id"] for moment in chosen}
        self.bucket.update(borrowed=borrowed, added=len(chosen_ids - original_ids),
                           displaced=len(original_ids - chosen_ids))

    def summary(self, density, experimental):
        replay = release_summary(self.clips, self.hours, self.lag, density)
        result = acceptance_summary(self.counts, replay)
        if experimental:
            result["paired"] = {top: dict(counts) for top, counts in self.paired.items()}
            result["bucket"] = dict(self.bucket)
        return result


def top_positions(chosen, candidates, reference):
    return {top: main_moment_positions(chosen, candidates, reference[:length])
            for top, length in (("top1", 1), ("top2", 2))}


def evaluate(cases, ids, configs, rules):
    metrics = {density: {name: RecordMetrics() for name in ("baseline", *rules[density])}
               for density in DENSITIES}
    with tempfile.TemporaryDirectory(prefix="peakclip-record-") as directory:
        for index, identity in enumerate(ids, 1):
            duration, intervals, _, rows = best_cache(cases[identity])
            hours = (duration - WARMUP) / 3600
            targets = {density: math.ceil(hours * (2 * density)) for density in DENSITIES}
            source = f"twitch-record-{index}"
            reference = batch(source, "twitch", duration, intervals, rows,
                              max(2, *targets.values()), directory)
            for row in rows:
                row["weight"] = analyzer.message_weight(row["text"])
            ordered = sorted(rows, key=lambda row: row["t"])
            bins = {width: observed_bins(duration, intervals, ordered, width)
                    for width in {config.window_seconds for config in configs.values()}}
            for density, config in configs.items():
                candidates = replay_bins(source, duration, bins[config.window_seconds],
                                         pool_config(config))
                original = admit(candidates, config, duration)
                baseline = top_positions(original, candidates, reference)
                metrics[density]["baseline"].count(original, baseline, reference,
                                                   targets[density], hours)
                for name in rules[density]:
                    selector = RecordAdmission(config, RULES[name])
                    chosen = admit(candidates, config, duration, selector=selector)
                    positions = top_positions(chosen, candidates, reference)
                    row = metrics[density][name]
                    row.count(chosen, positions, reference, targets[density], hours)
                    row.compare(baseline, positions, original, chosen, selector.borrowed)
            if index % 5 == 0 or index == len(ids):
                print(f"{index}/{len(ids)} VOD processed", flush=True)
    return {str(density): {name: row.summary(density, name != "baseline")
                          for name, row in entries.items()}
            for density, entries in metrics.items()}


def select(rows):
    eligible = [name for name, row in rows.items() if name != "baseline"
                and row["feasible"] and row["precision"]["value"] is not None
                and row["precision"]["matched"] / row["precision"]["live_clips"] >= 0.8]
    if not eligible:
        return None

    def priority(name):
        row = rows[name]
        top1, top2 = (row[top]["recall"] for top in ("top1", "top2"))
        return (-min(top1, top2), -top1, -top2, -row["precision"]["value"],
                RULES[name].max_debt, name)

    return min(eligible, key=priority)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("train", "control"))
    parser.add_argument("--cache-dir", action="append", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    baseline = json.loads(args.audit.read_text(encoding="utf-8"))["followup"]["acceptance"]
    configs = {density: DetectorConfig(**baseline["selection"][f"{density}:winner"]["config"])
               for density in DENSITIES}
    cases = corpus(args.cache_dir)
    split = fixed_split(cases)
    identity = split_metadata(split)
    if baseline["split"] != identity:
        parser.error("baseline does not match VOD split")
    manifest = {"split": identity, "configs": {str(d): asdict(cfg) for d, cfg in configs.items()}}
    if args.phase == "train":
        rules = dict.fromkeys(DENSITIES, tuple(RULES))
    else:
        frozen = json.loads(args.frozen.read_text(encoding="utf-8"))
        if any(value != frozen[key] for key, value in manifest.items()):
            parser.error("frozen experiment does not match baseline")
        rules = {density: (frozen["selection"][str(density)],)
                 if frozen["selection"][str(density)] else () for density in DENSITIES}
    rows = evaluate(cases, split[args.phase], configs, rules)
    for density, results in rows.items():
        if results["baseline"] != baseline["selection"][f"{density}:winner"][args.phase]:
            raise ValueError(f"{args.phase} replay differs from the prior baseline for {density}/h")
    if args.phase == "train":
        frozen = {**manifest, "selection": {density: select(entries)
                                           for density, entries in rows.items()}}
        write_report(args.frozen, frozen)
    write_report(args.report, {**frozen, "phase": args.phase, "metrics": rows})
    print(json.dumps(frozen["selection"], indent=2))


if __name__ == "__main__":
    main()
