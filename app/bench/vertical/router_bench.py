"""Measure Smart 9:16 template decisions without rendering output video.

Usage from app/:

    python bench/vertical/router_bench.py "output/<run folder>"

Only horizontal ``*.clean.mp4`` files are considered. The script is useful for
guarding the framing budget independently of encoder speed.
"""
import argparse
import json
import os
import re
import sys
import time

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(APP_DIR, "src"))

import vertical  # noqa: E402


def _natural_key(path):
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", os.path.basename(path))]


def benchmark(directory):
    paths = []
    for name in os.listdir(directory):
        if not name.endswith(".clean.mp4") or "_vertical" in name:
            continue
        paths.append(os.path.join(directory, name))
    paths.sort(key=_natural_key)

    total = 0.0
    results = []
    for path in paths:
        started = time.monotonic()
        geom = vertical.probe_geometry(path)
        crop = vertical.crop_geometry(geom)
        analysis = vertical.BasicSceneAnalysis(
            path, 0.0, geom.duration, crop, geom,
            focus_time=geom.duration / 2.0)
        decision = vertical.choose_auto_template(analysis, crop)
        speaker_ran = decision.needs_speaker
        if speaker_ran:
            analysis.ensure_speaker(include_asd=True)
            decision = vertical.choose_auto_template(
                analysis, crop, after_speaker=True)
        seconds = time.monotonic() - started
        total += seconds
        row = {
            "file": os.path.basename(path),
            "template": decision.template,
            "confidence": round(decision.confidence, 3),
            "participants": len(analysis.logical_tracks),
            "speaker_ran": speaker_ran,
            "seconds": round(seconds, 2),
            "timing": analysis.timing_breakdown,
        }
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    print(json.dumps({"clips": len(results), "total_seconds": round(total, 2)},
                     ensure_ascii=False), flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(
        description="Benchmark Smart 9:16 scene routing without video encoding")
    parser.add_argument("directory", help="PeakClip output directory")
    args = parser.parse_args()
    benchmark(args.directory)


if __name__ == "__main__":
    main()
