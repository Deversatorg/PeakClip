"""Tune experimental Twitch features on a fixed VOD split, then evaluate frozen policies."""

import argparse
import hashlib
import json
import math
import tempfile
from collections import Counter
from dataclasses import asdict, replace
from itertools import product
from pathlib import Path

from stream_replay import (
    WARMUP, analyzer, batch, match_options, observed_bins, percentiles, rate, read_cache,
    reference_options, replay_bins,
)

from stream.detector import STAGE0_CONFIG, PeakAdmission

DENSITIES = (5, 10)
P95_LIMIT = 120
DEFAULT_CONFIG = replace(STAGE0_CONFIG, window_seconds=15, max_peak_seconds=60)


def fixed_split(ids):
    ordered = sorted(ids, key=lambda identity: hashlib.sha256(identity.encode()).digest())
    boundary = round(len(ordered) * 2 / 3)
    return {"train": ordered[:boundary], "control": ordered[boundary:]}


def best_cache(paths):
    eligible = []
    for path in paths:
        try:
            case, _ = read_cache(path, "twitch", path.parent, 0.95)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if case:
            eligible.append(case)
    return max(eligible, key=lambda case: (case[2], len(case[3])), default=None)


def corpus(directories):
    paths = {}
    for directory in directories:
        for path in directory.glob("chat_*.json"):
            vod = path.stem.removeprefix("chat_")
            if vod.isdigit():
                paths.setdefault(vod, []).append(path)
    return {vod: files for vod, files in paths.items() if best_cache(files)}


def split_metadata(split):
    text = "\n".join(f"{group}:{vod}" for group, ids in split.items() for vod in ids)
    return {"sha256": hashlib.sha256(text.encode()).hexdigest(),
            "train": len(split["train"]), "control": len(split["control"])}


def features():
    for sliding, scale, min_z in product((False, True), ("mad", "std", "std_coverage"), (2.5, 1.5)):
        width = 5 if sliding else 15
        yield replace(DEFAULT_CONFIG, window_seconds=width, sliding_window=sliding,
                      scale_model=scale, min_z=min_z, percentile_basis="off")
    for sliding, scale in product((False, True), ("std", "std_coverage")):
        width = 5 if sliding else 15
        yield replace(DEFAULT_CONFIG, window_seconds=width, sliding_window=sliding,
                      scale_model=scale, min_z=1.5, clip_gap=15, percentile_basis="off")


def policies(feature, density):
    # Every gate is tested with the same refill rate and the same holds. The
    # higher initial balances deliberately test a burst in the first hour.
    for gate, hold, (capacity, initial) in product(
            ("off", "peak_rate"), (0, 30, 60, 90), ((2, 1), (3, 1), (4, 1), (3, 3), (4, 4))):
        yield replace(feature, density=density, percentile_basis=gate, hold_seconds=hold,
                      token_capacity=capacity, starting_tokens=float(initial))


def pool_config(config):
    return replace(config, density=5, percentile_basis="off", token_capacity=None,
                   starting_tokens=1.0, hold_seconds=0, decision_budget_seconds=None, record_debt_limit=0)


def admit(pool, config, duration, *, selector=None):
    if selector is None:
        selector = PeakAdmission(config)
    chosen = []
    for candidate in pool:
        stamp = candidate["confirmed_at"]
        while selector.deadline < stamp:
            chosen.extend(selector.release(selector.deadline))
        chosen.extend(selector.offer(candidate))
    while selector.deadline < duration:
        chosen.extend(selector.release(selector.deadline))
    chosen.extend(selector.release(duration, finish=True))
    return chosen


def features_name(config):
    width = "slide15x5" if config.sliding_window else f"bin{config.window_seconds}"
    return f"{width}/{config.scale_model}/z{config.min_z:g}/gap{config.clip_gap}"


def variant_name(config):
    budget = f"/deadline{config.decision_budget_seconds}" if config.decision_budget_seconds else ""
    return (f"{features_name(config)}/{config.percentile_basis}/H{config.hold_seconds}"
            f"/{config.token_capacity or 0}+{config.starting_tokens:g}{budget}")


class Aggregate:
    def __init__(self):
        self.target = self.matched = self.clips = self.pool_matches = 0
        self.hours = 0.0
        self.lag = Counter()

    def count(self, chosen, matched, target, pool_matches, hours):
        self.target += target
        self.matched += matched
        self.clips += len(chosen)
        self.pool_matches += pool_matches
        self.hours += hours
        self.lag.update(moment["confirmed_at"] - moment["event_seconds"] for moment in chosen)

    def summary(self, density):
        return {"target_recall": rate(self.matched, self.target), "matched": self.matched,
                "target": self.target,
                "pool_target_recall": rate(self.pool_matches, self.target),
                **release_summary(self.clips, self.hours, self.lag, density)}


def release_summary(clips, hours, lag, density):
    latency = percentiles(lag.elements())
    clip_rate = clips / hours if hours else 0
    return {"clips": clips, "clips_per_hour": round(clip_rate, 5), "event_to_confirmation_s": latency,
            "feasible": clip_rate <= density and latency["p95"] is not None and latency["p95"] <= P95_LIMIT}


def match_pool(pool, reference):
    options = dict(zip((moment["candidate_id"] for moment in pool), reference_options(pool, reference)))
    return options, len(match_options(list(options.values())))


def diagnostic_losses(reference, original, no_gap, longer, both):
    """Classify residual matches under fixed-order, paired counterfactuals."""
    remaining = set(range(len(reference)))
    used = set()
    counts = {}
    for name, pool in (("matched", original), ("gap_or_last_end", no_gap),
                       ("peak_cap", longer), ("requires_both_relaxations", both)):
        candidates = [moment for moment in pool if moment["candidate_id"] not in used]
        options = [[index for index in edges if index in remaining]
                   for edges in reference_options(candidates, reference)]
        pairs = match_options(options)
        counts[name] = len(pairs)
        remaining.difference_update(pairs)
        used.update(candidates[left]["candidate_id"] for left in pairs.values())
    counts["no_matching_peak_after_relaxation"] = len(remaining)
    return counts


def main_moment_positions(chosen, candidates, reference):
    """Explain unmatched references with the original live assignments held fixed."""
    chosen_options = reference_options(chosen, reference)
    matches = match_options(chosen_options)
    missed = set(range(len(reference))) - matches.keys()
    chosen_ids = {moment["candidate_id"] for moment in chosen}
    withheld = [moment for moment in candidates if moment["candidate_id"] not in chosen_ids]
    options = [[right for right in edges if right in missed]
               for edges in reference_options(withheld, reference)]
    recoverable = match_options(options).keys()
    has_peak = {right for edges in options for right in edges}
    has_peak.update(right for edges in chosen_options for right in edges if right in missed)
    return {"matched": matches.keys(), "withheld_peak": recoverable,
            "shared_peak": has_peak - recoverable, "no_matching_peak": missed - has_peak}


def main_moment_counts(chosen, candidates, reference):
    return {"target": len(reference), **{name: len(positions) for name, positions in
                                        main_moment_positions(chosen, candidates, reference).items()}}


def acceptance_summary(counts, replay):
    top = {name: {"recall": rate(row["matched"], row["target"]), **row}
           for name, row in counts.items() if name != "precision"}
    accuracy = counts["precision"]
    clips = replay["clips"]
    return {
        "precision": {"value": rate(accuracy["matched"], clips), **accuracy, "live_clips": clips},
        **top,
        "clips_per_hour": replay["clips_per_hour"],
        "event_to_confirmation_s": replay["event_to_confirmation_s"],
        "feasible": replay["feasible"],
        "passes": replay["feasible"] and clips > 0 and accuracy["matched"] / clips >= 0.8
        and all(row["target"] > 0 and row["matched"] / row["target"] >= 0.9
                for row in top.values()),
    }


def replay_cases(cases, identities, configurations, diagnostics=False, acceptance=False):
    summaries = {key: Aggregate() for key in configurations}
    losses = {key: Counter() for key in configurations} if diagnostics else {}
    acceptance_counts = {key: {name: Counter() for name in ("precision", "top1", "top2")}
                         for key in configurations} if acceptance else {}
    with tempfile.TemporaryDirectory(prefix="peakclip-tune-") as temp:
        for ordinal, identity in enumerate(identities, 1):
            duration, intervals, _, rows = best_cache(cases[identity])
            hours = (duration - WARMUP) / 3600
            targets = {density: math.ceil(hours * density) for density in DENSITIES}
            accuracy_targets = ({density: math.ceil(hours * (2 * density)) for density in DENSITIES}
                                if acceptance else {})
            top_n = max(2, *accuracy_targets.values()) if acceptance else max(targets.values())
            source = f"twitch-tune-{ordinal}"
            reference = batch(source, "twitch", duration, intervals, rows, top_n, temp)
            references = {density: reference[:target] for density, target in targets.items()}
            for row in rows:
                row["weight"] = analyzer.message_weight(row["text"])
            ordered = sorted(rows, key=lambda row: row["t"])
            bins = {width: observed_bins(duration, intervals, ordered, width) for width in (5, 15)}
            pools = {}
            matched = {}

            def pool(config):
                if config not in pools:
                    pools[config] = replay_bins(source, duration, bins[config.window_seconds], config)
                return pools[config]

            for key, config in configurations.items():
                density = config.density
                fixed = references[density]
                proposal_config = pool_config(config)
                candidates = pool(proposal_config)
                if (proposal_config, density) not in matched:
                    matched[proposal_config, density] = match_pool(candidates, fixed)
                options, ceiling = matched[proposal_config, density]
                if config.percentile_basis == "windows" or config.record_debt_limit:
                    chosen = pool(config)
                    count = len(match_options(reference_options(chosen, fixed)))
                else:
                    chosen = admit(candidates, config, duration)
                    count = len(match_options([options[moment["candidate_id"]] for moment in chosen]))
                summaries[key].count(chosen, count, len(fixed), ceiling, hours)
                if acceptance:
                    accuracy_reference = reference[:accuracy_targets[density]]
                    accuracy_matches = match_options(reference_options(chosen, accuracy_reference))
                    counts = acceptance_counts[key]
                    counts["precision"].update(matched=len(accuracy_matches),
                                               reference=len(accuracy_reference))
                    counts["top1"].update(main_moment_counts(chosen, candidates, reference[:1]))
                    counts["top2"].update(main_moment_counts(chosen, candidates, reference[:2]))
                if diagnostics:
                    no_gap = replace(proposal_config, clip_gap=0, enforce_last_end=False)
                    losses[key].update(diagnostic_losses(
                        fixed, candidates, pool(no_gap),
                        pool(replace(proposal_config, max_peak_seconds=120)),
                        pool(replace(no_gap, max_peak_seconds=120)),
                    ))
            if ordinal % 5 == 0:
                print(f"{ordinal}/{len(identities)} VOD processed", flush=True)
    results = {key: value.summary(configurations[key].density) for key, value in summaries.items()}
    if diagnostics:
        for key, result in results.items():
            result["pool_losses"] = dict(losses[key])
    if acceptance:
        for key, result in results.items():
            result["acceptance"] = acceptance_summary(acceptance_counts[key], result)
    return results


def training_configurations():
    configs = {f"{density}:baseline": replace(DEFAULT_CONFIG, density=density) for density in DENSITIES}
    for density in DENSITIES:
        for feature in features():
            for config in policies(feature, density):
                configs[f"{density}:{variant_name(config)}"] = config
    return configs


def refinement_configurations(configs, results):
    refined = {}
    for density in DENSITIES:
        eligible = {key: config for key, config in configs.items() if config.density == density
                    and config.percentile_basis != "windows"}
        for sliding in (False, True):
            selected_features = {}
            ranked = sorted((key for key, config in eligible.items() if config.sliding_window == sliding),
                            key=lambda key: (not results[key]["feasible"],
                                             -results[key]["target_recall"], key))
            for key in ranked:
                config = eligible[key]
                selected_features.setdefault(features_name(config), config)
                if len(selected_features) == 3:
                    break
            for feature in selected_features.values():
                for config in policies(feature, density):
                    if config.hold_seconds in (60, 90):
                        config = replace(config, decision_budget_seconds=P95_LIMIT)
                        refined[f"{density}:{variant_name(config)}"] = config
    return refined


def freeze(configs, results):
    selected = {}
    for density in DENSITIES:
        baseline = f"{density}:baseline"
        selected[baseline] = baseline
        choices = []
        for sliding in (False, True):
            candidates = [key for key, config in configs.items() if config.density == density
                          and config.sliding_window == sliding and results[key]["feasible"]]
            if not candidates:
                continue
            winner = min(candidates, key=lambda key: (-results[key]["target_recall"],
                         results[key]["event_to_confirmation_s"]["p95"], key))
            selected[f"{density}:{'sliding' if sliding else 'bins'}"] = winner
            choices.append(winner)
        if not choices:
            continue
        selected[f"{density}:winner"] = min(
            choices, key=lambda key: (-results[key]["target_recall"],
                                      results[key]["event_to_confirmation_s"]["p95"], key))
    return selected


def write_report(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def evaluate_acceptance(cases, split, frozen):
    selection = {f"{density}:{name}": frozen["selection"][f"{density}:{name}"]
                 for density in DENSITIES for name in ("baseline", "winner")}
    configurations = {key: replace(STAGE0_CONFIG, **entry["config"]) for key, entry in selection.items()}
    results = {key: {"variant": entry["variant"], "config": entry["config"]}
               for key, entry in selection.items()}
    for group, identities in split.items():
        print(f"Measuring acceptance on {group}: {len(identities)} VOD", flush=True)
        replayed = replay_cases(cases, identities, configurations, acceptance=True)
        for key, metrics in replayed.items():
            checked = metrics.pop("acceptance")
            saved = selection[key].get(group)
            if saved and any(value != saved[field] for field, value in metrics.items()):
                raise ValueError(f"{group} replay differs from previous frozen metrics for {key}")
            results[key][group] = checked
    return {"split": frozen["split"], "selection": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("train", "refine", "control", "acceptance"))
    parser.add_argument("--cache-dir", action="append", required=True, type=Path)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--prior-train", type=Path)
    args = parser.parse_args()
    cases = corpus(args.cache_dir)
    split = fixed_split(cases)
    identity = split_metadata(split)
    if not all(split.values()):
        parser.error("not enough covered VODs for a split")
    if args.phase in ("train", "refine"):
        configs = training_configurations()
        if args.phase == "refine":
            if args.prior_train is None:
                parser.error("--prior-train is required for deadline refinement")
            prior = json.loads(args.prior_train.read_text(encoding="utf-8"))
            if prior["split"] != identity or prior["metrics"].keys() != configs.keys():
                parser.error("prior training report does not match this split and grid")
            extra = refinement_configurations(configs, prior["metrics"])
            results = {**prior["metrics"], **replay_cases(cases, split["train"], extra)}
            configs.update(extra)
        else:
            results = replay_cases(cases, split["train"], configs)
        selected = freeze(configs, results)
        frozen = {key: {"variant": tag, "config": asdict(configs[tag]), "train": results[tag]}
                  for key, tag in selected.items()}
        write_report(args.frozen, {"split": identity, "selection": frozen})
        write_report(args.report, {"split": identity, "configs": len(configs), "metrics": results})
        print(json.dumps({"split": identity, "selection": selected}, indent=2))
    else:
        frozen = json.loads(args.frozen.read_text(encoding="utf-8"))
        if frozen["split"] != identity:
            parser.error("frozen selection does not match this VOD split")
        if args.phase == "acceptance":
            report = evaluate_acceptance(cases, split, frozen)
            write_report(args.report, report)
            return
        configs = {entry["variant"]: replace(STAGE0_CONFIG, **entry["config"])
                   for entry in frozen["selection"].values()}
        results = replay_cases(cases, split["control"], configs, diagnostics=True)
        for entry in frozen["selection"].values():
            entry["control"] = results[entry["variant"]]
        write_report(args.report, frozen)
        print(json.dumps(frozen, indent=2))


if __name__ == "__main__":
    main()
