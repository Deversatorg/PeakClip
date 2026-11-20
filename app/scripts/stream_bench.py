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
from urllib.parse import urlsplit
from urllib.request import url2pathname

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cutter
import encoder
import progress
import speech
import timings
from config import FFPROBE
from stream.hls import MAX_INIT, MAX_SEGMENT, parse_media_playlist
from stream.segments import SegmentKey, SegmentStore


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


def local_hls_store(playlist_path, directory):
    """Seed the segment ring from the complete HLS files of an offline fixture."""
    playlist_path = playlist_path.resolve()
    root = playlist_path.parent

    def local(uri):
        parsed = urlsplit(uri)
        if parsed.scheme != "file" or parsed.netloc:
            raise ValueError("expected a local HLS fixture")
        path = Path(url2pathname(parsed.path)).resolve()
        if not path.is_relative_to(root):
            raise ValueError("HLS fixture references a file outside its directory")
        return path

    media = parse_media_playlist(playlist_path.read_text(encoding="utf-8"), playlist_path.as_uri())
    if not media.endlist or not media.segments:
        raise ValueError("expected a complete HLS fixture")
    store = SegmentStore(directory, "synthetic-stage3")
    init_files = {}
    cursor = 0.0
    for segment in media.segments:
        init = None
        if segment.init:
            if segment.init not in init_files:
                with local(segment.init).open("rb") as handle:
                    init = handle.read(MAX_INIT + 1)
                if len(init) > MAX_INIT:
                    raise ValueError("HLS fixture init exceeds its byte limit")
                init_files[segment.init] = init
            init = init_files[segment.init]
        end = cursor + segment.duration
        store.advance(end)
        with store.stage(MAX_SEGMENT) as blob, local(segment.url).open("rb") as source:
            while chunk := source.read(256 * 1024):
                blob.write(chunk)
            store.commit(blob, SegmentKey(store.broadcast_id, 0, segment.seq),
                         cursor, end, segment.discontinuity, init=init)
        cursor = end
    return store


def cut(path, duration, model, directory, *, store=None):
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
        source = ({"source_provider": store.provide, "source_metadata": {
            "title": "Synthetic fixture", "platform": "local", "broadcast_id": store.broadcast_id,
        }} if store is not None else {"local_source": str(path)})
        recordings = cutter.create_clips(
            None if store is not None else "local-stage0", [marker],
            output_dir=str(directory), max_duration=45,
            use_asr=True, asr_model=model, auto_title=False,
            vertical_mode="smart", subtitles=True, burn_subs=False, write_index=False,
            **source,
        )
        elapsed = time.perf_counter() - before
    finally:
        stop.set()
        observer.join()
    if len(recordings or []) != 1 or not recordings[0].get("vertical_file"):
        raise ValueError("wide_and_vertical_output_required")
    final = tree_bytes(directory)
    result = {"wall_s": round(elapsed, 3), "sampled_peak_bytes": max(peak[0], final),
              "final_bytes": final, "timings": timings.snapshot()}
    if store is not None:
        record = recordings[0]
        result.update(render_window=record["clip_version"]["render_window"],
                      vertical_mode=record["vertical_mode"], subtitle_lines=record["subtitle_lines"])
        result["outputs"] = {}
        for label, file in (("wide", record["clip"]), ("vertical", record["vertical_file"])):
            media = media_info(directory / file)
            video = next(track for track in media["streams"] if track["codec_type"] == "video")
            result["outputs"][label] = {"width": video["width"], "height": video["height"],
                                        "duration_s": float(media["format"]["duration"])}
    return result


def benchmark(path, model, require_gpu, *, hls_playlist=None):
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
        with tempfile.TemporaryDirectory(prefix="peakclip-cut-bench-") as temporary:
            root = Path(temporary)
            if hls_playlist is None:
                result = cut(path, duration, model, root)
            else:
                output = root / "clips"
                output.mkdir()
                store = local_hls_store(hls_playlist, root / "ring")
                result = cut(path, duration, model, output, store=store)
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
    parser.add_argument("--hls-playlist", type=Path,
                        help="use a complete local HLS fixture through the segment provider")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    result = benchmark(args.input, args.model, args.require_gpu, hls_playlist=args.hls_playlist)
    serialized = json.dumps(result, indent=2, allow_nan=False)
    args.report.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)


if __name__ == "__main__":
    main()
