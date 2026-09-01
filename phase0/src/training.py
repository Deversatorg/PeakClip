"""Dataset collection pipeline: chat candidates -> cached review previews.

Training previews deliberately skip ASR, subtitles, vertical rendering and
production-quality re-encoding. They retain a readable 720p picture and source
audio so a human can judge the moment before any expensive final render.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import subprocess
import uuid

import progress
from analyzer import analyze_twitch_vod
from config import FFMPEG, OUTPUT_DIR, YT_DLP, missing_tools
from cutter import format_time_int
from storage import PeakclipStore
from utils import acquire_run_lock, extract_vod_id, get_vod_info, release_run_lock

TRAINING_ALGORITHM_VERSION = "training-baseline-v1"
PREVIEW_HEIGHT = 720


def training_output_dir(vod_id):
    path = os.path.join(OUTPUT_DIR, "training", vod_id)
    os.makedirs(path, exist_ok=True)
    return path


def preview_bounds(candidate, max_duration=40):
    """Readable rough bounds around the chat event, in absolute VOD seconds."""
    event = float(candidate.get("event_seconds", 0))
    start = candidate.get("clip_start")
    end = candidate.get("clip_end")
    start = max(0.0, float(start) - 8.0) if start is not None else max(0.0, event - 12.0)
    end = float(end) + 3.0 if end is not None else event + 20.0

    if end - start > max_duration:
        start = max(0.0, event - min(10.0, max_duration / 3.0))
        end = start + max_duration
    if end - start < 12.0:
        missing = 12.0 - (end - start)
        start = max(0.0, start - missing / 2.0)
        end = start + 12.0

    vod_duration = candidate.get("vod_duration")
    if vod_duration:
        end = min(float(vod_duration), end)
        start = max(0.0, min(start, end - 5.0))
    return round(start, 3), round(end, 3)


def create_training_previews(url, candidates, output_dir, max_duration=40, runner=None):
    """Create or reuse review-only MP4s at up to 720p."""
    runner = runner or subprocess.run
    records = []
    for index, candidate in enumerate(candidates, 1):
        cid = candidate["candidate_id"]
        start, end = preview_bounds(candidate, max_duration=max_duration)
        bounds_key = hashlib.sha1(
            f"{cid}:{start:.3f}:{end:.3f}:{PREVIEW_HEIGHT}".encode()
        ).hexdigest()[:10]
        filename = f"preview_{cid}_{bounds_key}.mp4"
        output_path = os.path.join(output_dir, filename)
        cached = os.path.exists(output_path) and os.path.getsize(output_path) > 1024

        progress.set_cutting(index, len(candidates), candidate["time"],
                             "готовлю 720p-превью")
        if not cached:
            command = [
                YT_DLP,
                "--ffmpeg-location", FFMPEG,
                "--download-sections", f"*{format_time_int(start)}-{format_time_int(end)}",
                "--merge-output-format", "mp4",
                "-f", (
                    f"bestvideo[height<={PREVIEW_HEIGHT}][ext=mp4]+bestaudio[ext=m4a]/"
                    f"best[height<={PREVIEW_HEIGHT}][ext=mp4]/best[height<={PREVIEW_HEIGHT}]"
                ),
                "-o", output_path,
                url,
            ]
            try:
                runner(command, check=True)
            except (subprocess.CalledProcessError, OSError) as exc:
                print(f"Training preview failed for {candidate['time']}: {exc}")
                for leftover in glob.glob(f"{output_path}*"):
                    try:
                        os.remove(leftover)
                    except OSError:
                        pass
                continue

        records.append({
            "candidate_id": cid,
            "clip": filename,
            "event_time": candidate["time"],
            "duration_s": round(end - start, 1),
            "preview_start": start,
            "preview_end": end,
            "quality_height": PREVIEW_HEIGHT,
            "cached": cached,
        })
    return records


def prepare_training_vod(url, preview_count=12, max_duration=40,
                         ignore_start=300, ignore_end=0, reaction_weight=4,
                         delay_compensation=15, use_cache=True, workers=5,
                         refine=True, fine_stride=5, store=None, job_id=None):
    """Analyze one VOD and return 10-15 baseline-selected review previews."""
    missing = missing_tools()
    if missing:
        raise RuntimeError(f"Missing required tool(s): {', '.join(missing)}")
    if not 10 <= preview_count <= 15:
        raise ValueError("preview_count must be between 10 and 15")

    vod_id = extract_vod_id(url)
    output_dir = training_output_dir(vod_id)
    run_id = f"train-{vod_id}-{uuid.uuid4().hex[:12]}"
    store = store or PeakclipStore()
    title, _duration = get_vod_info(url)
    params = {
        "mode": "training",
        "preview_count": preview_count,
        "max_duration": max_duration,
        "ignore_start": ignore_start,
        "ignore_end": ignore_end,
        "reaction_weight": reaction_weight,
        "delay_compensation": delay_compensation,
        "refine": refine,
    }

    lock_path = acquire_run_lock(output_dir)
    try:
        store.start_run(run_id, job_id or run_id, vod_id, params,
                        TRAINING_ALGORITHM_VERSION)
        print(f"Training VOD {vod_id}: selecting {preview_count} chat moments...")
        candidates = analyze_twitch_vod(
            url,
            top_k=preview_count,
            ignore_start=ignore_start,
            reaction_weight=reaction_weight,
            delay_compensation=delay_compensation,
            output_dir=output_dir,
            use_cache=use_cache,
            workers=workers,
            ignore_end=ignore_end,
            refine=refine,
            fine_stride=fine_stride,
            refinement_count=min(15, preview_count),
        ) or []
        for rank, candidate in enumerate(candidates, 1):
            candidate["training_selection_rank"] = rank

        if not candidates:
            store.finish_run(run_id, "empty")
            progress.finish()
            return {
                "run_id": run_id, "vod_id": vod_id, "title": title,
                "output_dir": output_dir, "candidates": [], "clips": [], "status": "empty",
            }

        print(f"Creating {len(candidates)} cached 720p training previews...")
        clips = create_training_previews(
            url, candidates, output_dir, max_duration=max_duration,
        )
        visible_ids = {clip["candidate_id"] for clip in clips}
        visible_candidates = [
            candidate for candidate in candidates if candidate["candidate_id"] in visible_ids
        ]
        store.save_candidates(
            run_id, visible_candidates,
            [candidate["candidate_id"] for candidate in visible_candidates], [],
        )
        status = "ok" if len(clips) == len(candidates) else "partial"
        store.finish_run(run_id, status)
        progress.finish()
        manifest = {
            "schema_version": 1,
            "run_id": run_id,
            "vod_id": vod_id,
            "title": title,
            "algorithm_version": TRAINING_ALGORITHM_VERSION,
            "preview_count": len(clips),
            "candidates": visible_candidates,
            "clips": clips,
        }
        with open(os.path.join(output_dir, "training_manifest.json"), "w", encoding="utf-8") as file:
            json.dump(manifest, file, ensure_ascii=False, indent=2)
        return {
            "run_id": run_id, "vod_id": vod_id, "title": title,
            "output_dir": output_dir, "candidates": visible_candidates, "clips": clips,
            "status": status,
        }
    except Exception:
        store.finish_run(run_id, "error")
        raise
    finally:
        release_run_lock(lock_path)
