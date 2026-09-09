"""Fetch a resumable local chat neighborhood for one timing experiment."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from analyzer import ChatCache, _scan_offsets


def run(args):
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    cache = ChatCache(str(args.vod_id))
    cache.path = str(output)
    cache.load()
    first = max(0, int(args.chat_start-args.baseline_radius))
    last = int(args.chat_end+args.baseline_radius)
    grid = [point for point in range(first, last+1, args.stride)
            if point not in cache.attempted]
    _scan_offsets(
        str(args.vod_id), grid, workers=args.workers,
        messages=cache.messages, intervals=cache.intervals,
        attempted=cache.attempted, save=cache.save,
        abort_after=12, phase="timing-chat",
    )
    if not cache.messages:
        raise RuntimeError("No chat messages fetched")
    print(output, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vod-id", required=True)
    parser.add_argument("--chat-start", type=float, required=True)
    parser.add_argument("--chat-end", type=float, required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--stride", type=int, default=5)
    parser.add_argument("--baseline-radius", type=int, default=180)
    parser.add_argument("--workers", type=int, default=5)
    run(parser.parse_args())
