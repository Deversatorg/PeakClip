"""Measure the real live cut on local 1080p60 HLS, with a cached Whisper model."""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "src")]
os.environ.setdefault("PEAKCLIP_ASR_DEVICE", "cpu")

import cutter
import progress
import speech
from config import FFMPEG
from jobs.stream_cut import Cut, MIB, _render
from stream.segments import SegmentKey, SegmentStore


def fixture(root, speech_file, duration):
    subprocess.run([
        FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=1920x1080:rate=60",
        "-stream_loop", "-1", "-i", str(speech_file),
        "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000",
        "-filter_complex", "[2:a]volume=0.05[tone];[1:a][tone]amix=inputs=2:normalize=0[a]",
        "-map", "0:v", "-map", "[a]", "-t", str(duration),
        "-c:v", "libx264", "-threads", "4", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-r", "60", "-g", "300", "-sc_threshold", "0", "-b:v", "9400k",
        "-minrate", "9400k", "-maxrate", "9400k", "-bufsize", "9400k", "-x264-params", "nal-hrd=cbr",
        "-c:a", "aac", "-b:a", "160k", "-f", "hls", "-hls_time", "5", "-hls_list_size", "0",
        "-hls_segment_filename", str(root / "segment-%04d.ts"), str(root / "source.m3u8"),
    ], check=True, timeout=900)
    store = SegmentStore(root / "ring", "synthetic-broadcast")
    with store.batch_index():
        for i, segment in enumerate(sorted(root.glob("segment-*.ts"))):
            size = segment.stat().st_size
            with store.stage(size) as output, segment.open("rb") as file:
                while data := file.read(256 * 1024):
                    output.write(data)
                store.commit(output, SegmentKey(store.broadcast_id, 0, i), i * 5, (i + 1) * 5, 0)
            segment.unlink()
    return store


def measure(root, store, max_duration, model, vertical):
    folder = root / uuid.uuid4().hex
    folder.mkdir()
    candidate = {"event_seconds": 30, "clip_start": 20, "clip_end": 20 + max_duration,
                 "candidate_id": folder.name, "file_token": folder.name}
    # Exercise the actual render and both kinds of output on the longest accepted window.
    from clip_contract import with_final_window
    candidate = with_final_window(candidate, 20, 20 + max_duration)
    cut = Cut(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), candidate,
              {"max_duration": max_duration, "asr_model": str(model), "subtitle_style": "classic",
               "vertical": vertical, "burn_subs": True, "auto_title": False},
              "en", [], "twitch", "Synthetic 1080p60")
    done = threading.Event()
    peak = 0

    def sample():
        nonlocal peak
        while not done.wait(.03):
            size = 0
            for path in folder.rglob("*"):
                try:
                    if path.is_file():
                        size += path.stat().st_size
                except FileNotFoundError:
                    pass
            peak = max(peak, size)

    monitor = threading.Thread(target=sample, daemon=True)
    monitor.start()
    progress.reset()
    start = time.monotonic()
    try:
        record = _render(cut, folder, SegmentStore(store.root, read_only=True))
        seconds = time.monotonic() - start
    finally:
        done.set()
        monitor.join()
        cutter.sweep_work_files(folder)
    names = [path.name for path in folder.iterdir() if path.is_file()]
    result = {"seconds": round(seconds, 3), "peak_bytes": peak,
              "duration_s": record.get("duration_s"), "subtitle_lines": record.get("subtitle_lines"),
              "horizontal": bool(record.get("clip")), "vertical": bool(record.get("vertical_file")),
              "burned": record.get("subtitles", {}).get("burned", False),
              "clean_copies": sum(".bare." in name or ".clean." in name for name in names),
              "ass": any(name.endswith(".ass") for name in names),
              "words": any(name.endswith(".words.json") for name in names)}
    if not (result["horizontal"] and result["vertical"] and result["ass"] and result["words"]
            and result["burned"] and result["subtitle_lines"] and result["clean_copies"] == 2):
        raise RuntimeError(f"Benchmark did not produce all required outputs: {result}")
    shutil.rmtree(folder)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--speech", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--duration", type=int, choices=(45, 60, 90, 180), default=180)
    parser.add_argument("--vertical", choices=("crop", "smart"), default="crop")
    args = parser.parse_args()
    if not (args.model / "model.bin").is_file() or not speech.is_available():
        raise ValueError("A local faster-whisper model is required")
    with tempfile.TemporaryDirectory(prefix="peakclip-cut-bench-") as path:
        root = Path(path)
        store = fixture(root, args.speech, args.duration + 50)
        print(f"synthetic_spool_built bytes={store.bytes_used}", flush=True)
        cold = measure(root, store, args.duration, args.model, args.vertical)
        print("cold_cut", json.dumps(cold), flush=True)
        warm = measure(root, store, args.duration, args.model, args.vertical)
        reserve_mib = math.ceil(1.5 * max(cold["peak_bytes"], warm["peak_bytes"]) / MIB)
        timeout_s = 60 * math.ceil((2 * max(cold["seconds"], warm["seconds"]) + 60) / 60)
        result = {"format": "1080p60", "clip_duration_s": args.duration, "vertical": args.vertical,
                  "source_bytes": store.bytes_used, "cold": cold, "warm": warm,
                  "reserve_mib": reserve_mib, "drain_timeout_s": timeout_s}
        args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
