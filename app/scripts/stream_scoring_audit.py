"""Compare cached VOD scores and candidates against a local Git revision."""

import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("MPLBACKEND", "Agg")
APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "src"))

import analyzer


def baseline_at(ref):
    repo = APP.parent
    revision = subprocess.check_output(
        ["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=repo, text=True,
    ).strip()
    source = subprocess.check_output(
        ["git", "show", f"{revision}:app/src/analyzer.py"], cwd=repo,
    )
    module = ModuleType("baseline_analyzer")
    module.__file__ = analyzer.__file__
    exec(compile(source, module.__file__, "exec"), vars(module))
    return revision, module


def normalize(value):
    if isinstance(value, float):
        return (round(value, 8) or 0.0) if math.isfinite(value) else None
    if isinstance(value, list):
        return [normalize(item) for item in value]
    if isinstance(value, dict):
        return {key: normalize(item) for key, item in value.items()}
    return value


def fingerprint(value):
    payload = json.dumps(normalize(value), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def paths_in(directories):
    for index, directory in enumerate(directories, 1):
        for platform, prefix in (("twitch", "chat_"), ("kick", "kick_chat_")):
            for path in sorted(directory.glob(f"{prefix}*.json")):
                yield platform, path.stem.removeprefix(prefix), index, path


def load(platform, identity, path):
    cached = json.loads(path.read_text(encoding="utf-8-sig"))
    if platform == "kick":
        rows = cached["messages"]
        duration = float(cached["duration"])
        cache = SimpleNamespace(
            messages={row["id"]: row for row in rows}, intervals=[(0, duration)],
        )
    else:
        meta = json.loads(path.with_name(f"meta_{identity}.json").read_text(encoding="utf-8-sig"))
        duration = float(meta["duration"])
        cache = SimpleNamespace(
            messages={(row["t"], row["uid"], row["text"]): row for row in cached["messages"]},
            intervals=cached["intervals"],
        )
        rows = list(cache.messages.values())
    return rows, cache, duration


def score(module, inputs, width):
    rows, cache, duration = inputs
    return module.score_windows(rows, cache.intervals, duration, 300, window_seconds=width)


def finish(module, case, inputs, scores, timing, width):
    if scores is None:
        return []
    platform, identity, _, _ = case
    _, cache, duration = inputs
    if platform == "kick":
        scores = {**scores, "ranking": scores["ranking"].where(scores["unique_chatters"] >= 3, 0.0)}
    # Run the candidate builder, but do not plot, publish or persist chat text.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.ExitStack() as patches:
        for name in ("figure", "plot", "axvspan", "scatter", "annotate", "title",
                     "xlabel", "ylabel", "legend", "grid", "savefig"):
            patches.enter_context(patch.object(module.plt, name, lambda *args, **kwargs: None))
        patches.enter_context(patch.object(module.pd.DataFrame, "to_csv", lambda *args, **kw: None))
        patches.enter_context(patch.object(module, "open", lambda *args, **kw: io.StringIO(), create=True))
        patches.enter_context(patch.object(module.progress, "set_signal", lambda signal: None))
        return module.finish_chat_analysis(identity, duration, cache, scores, timing, 5, width,
                                           15, 180, "spike", ".", 0)


def attempt(function, *args):
    try:
        return function(*args), None
    except (ArithmeticError, KeyError, TypeError, ValueError) as error:
        return None, type(error).__name__


def compare_case(case, inputs, modules):
    results = [{width: attempt(score, module, inputs, width) for width in (5, 15)}
               for module in modules]
    comparisons = {}
    for width in (5, 15):
        signatures = []
        for module, scores_by_width in zip(modules, results):
            scores, error = scores_by_width[width]
            if error:
                signatures.append({"score_error": error})
                continue
            series = {} if scores is None else {
                key: fingerprint({
                    "name": series.name,
                    "grid": series.index.total_seconds().tolist(), "values": series.tolist(),
                })
                for key, series in scores.items()
            }
            timing, timing_error = scores_by_width[5]
            candidates, finish_error = attempt(finish, module, case, inputs, scores, timing, width)
            signatures.append({
                "series": series, "timing_error": timing_error, "finish_error": finish_error,
                "candidate_count": len(candidates) if candidates is not None else None,
                "candidates": fingerprint(candidates),
            })
        before, after = signatures
        comparisons[str(width)] = {
            "baseline": before, "stage1": after, "equal": before == after,
        }
    return comparisons


def benchmark(case, inputs, modules):
    timings = {str(width): [{"score": [], "candidates": []} for _ in modules] for width in (5, 15)}
    for order in ((0, 1), (1, 0), (0, 1)):
        for side in order:
            timing = None
            for width in (5, 15):
                module = modules[side]
                start = perf_counter()
                scores = score(module, inputs, width)
                scored = perf_counter()
                if width == 5:
                    timing = scores
                finish(module, case, inputs, scores, timing, width)
                done = perf_counter()
                timings[str(width)][side]["score"].append(scored - start)
                timings[str(width)][side]["candidates"].append(done - scored)
    return {width: {name: {phase: round(median(values), 5) for phase, values in record.items()}
                    for name, record in zip(("baseline", "stage1"), records)}
            for width, records in timings.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--cache-dir", action="append", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    revision, legacy = baseline_at(args.baseline)
    modules = legacy, analyzer
    files = list(paths_in(args.cache_dir))
    if not files:
        parser.error("no cache files")
    counts = Counter()
    cases = []
    largest = None
    for number, case in enumerate(files, 1):
        platform, identity, source, path = case
        inputs = load(platform, identity, path)
        rows = inputs[0]
        if largest is None or len(rows) > largest[0]:
            largest = len(rows), case
        detail = compare_case(case, inputs, modules)
        counts[platform] += 1
        cases.append({"platform": platform, "id": identity, "cache_dir_index": source,
                      "messages": len(rows), "widths": detail})
        if number % 10 == 0 or number == len(files):
            print(f"{number}/{len(files)} cache files compared", flush=True)
    largest_count, largest_case = largest
    measurements = benchmark(largest_case, load(largest_case[0], largest_case[1], largest_case[3]), modules)
    report = {
        "baseline": revision, "files": dict(counts), "cases": cases,
        "unique_vods": {platform: len({case["id"] for case in cases if case["platform"] == platform})
                        for platform in counts},
        "largest": {"platform": largest_case[0], "id": largest_case[1],
                    "cache_dir_index": largest_case[2], "messages": largest_count, "seconds": measurements},
    }
    args.report.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    mismatches = sum(not width["equal"] for case in cases for width in case["widths"].values())
    print(f"{len(files) * 2} comparisons, {mismatches} mismatches", flush=True)


if __name__ == "__main__":
    main()
