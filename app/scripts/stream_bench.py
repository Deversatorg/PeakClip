"""Measure local 1080p ASR and wide plus vertical render on a 45 s window."""

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cutter
import encoder
import progress
import speech
import timings
from config import FFPROBE


def media_info(path):
    probe = subprocess.run(
        [FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return json.loads(probe.stdout)


def tree_bytes(directory):
    total = 0
    for folder, _, files in os.walk(directory):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(folder, name))
            except FileNotFoundError:
                pass
    return total


def cut(path, duration, model, directory):
    start = max(0, (duration - 45) / 2)
    window = {"start": start, "end": start + 45, "source": "manual"}
    marker = {"event_seconds": start + 15, "final_window": window, "vod_duration": duration}
    stop = threading.Event()
    peak = [0]

    def sample_disk():
        while not stop.wait(0.1):
            peak[0] = max(peak[0], tree_bytes(directory))

    observer = threading.Thread(target=sample_disk)
    observer.start()
    progress.reset()
    timings.reset()
    try:
        before = time.perf_counter()
        recordings = cutter.create_clips(
            "local-stage0", [marker], output_dir=str(directory), max_duration=45,
            local_source=str(path), use_asr=True, asr_model=model, auto_title=False,
            vertical_mode="smart", subtitles=True, burn_subs=False, write_index=False,
        )
        elapsed = time.perf_counter() - before
    finally:
        stop.set()
        observer.join()
    if len(recordings or []) != 1 or not recordings[0].get("vertical_file"):
        raise ValueError("wide_and_vertical_output_required")
    final = tree_bytes(directory)
    return {"wall_s": round(elapsed, 3), "sampled_peak_bytes": max(peak[0], final),
            "final_bytes": final, "timings": timings.snapshot()}


def benchmark(path, model, require_gpu):
    meta = media_info(path)
    video = next(item for item in meta["streams"] if item["codec_type"] == "video")
    duration = float(meta["format"]["duration"])
    if video["width"] != 1920 or video["height"] != 1080 or duration < 45:
        raise ValueError("expected a 1920x1080 local video at least 45 s long")
    if not any(item["codec_type"] == "audio" for item in meta["streams"]):
        raise ValueError("expected an input audio stream")
    if not speech.is_available():
        raise ValueError("faster-whisper is unavailable")
    with contextlib.redirect_stdout(io.StringIO()):
        encoding = encoder.name()
        cuda = speech._gpu_available()
        if require_gpu and (not cuda or encoding != "h264_nvenc"):
            raise ValueError("CUDA and NVENC are required for a GPU measurement")
        started = time.perf_counter()
        cold = speech._get_model(model)
        cold_load = time.perf_counter() - started
        started = time.perf_counter()
        warm = speech._get_model(model)
        warm_load = time.perf_counter() - started
        device = getattr(warm.model, "device", "unknown")
        if require_gpu and device != "cuda":
            raise ValueError("ASR fell back to CPU")
        with tempfile.TemporaryDirectory(prefix="peakclip-stage0-bench-") as temporary:
            result = cut(path, duration, model, Path(temporary))
    return {"input_width": video["width"], "input_height": video["height"], "input_fps": video["r_frame_rate"],
            "input_duration_s": round(duration, 3), "clip_duration_s": 45,
            "time_seconds": {"cold_model_lookup_s": round(cold_load, 3),
                             "warm_model_lookup_s": round(warm_load, 6)},
            "model_reused": cold is warm, "asr_model": Path(model).name, "asr_device": device,
            "encoder": encoding, "cuda_visible": cuda, "cut_with_warm_model": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--model", default="large-v3-turbo")
    parser.add_argument("--require-gpu", action="store_true")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    result = benchmark(args.input, args.model, args.require_gpu)
    serialized = json.dumps(result, indent=2, allow_nan=False)
    args.report.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)


if __name__ == "__main__":
    main()
