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
from candidate_media import CandidateMediaCache
from config import FFMPEG, OUTPUT_DIR, YT_DLP, missing_tools
from cutter import format_time_int
from storage import PeakclipStore
from twitch_clips import TwitchClipCollector, annotate_candidates
from utils import acquire_run_lock, extract_vod_id, get_vod_info, release_run_lock
from weak_supervision import persist_twitch_weak_labels

TRAINING_ALGORITHM_VERSION = "training-context-v2"
PREVIEW_HEIGHT = 720


def training_output_dir(vod_id):
    path = os.path.join(OUTPUT_DIR, "training", vod_id)
    os.makedirs(path, exist_ok=True)
    return path


def preview_bounds(candidate, max_duration=40):
    """Readable rough bounds around the chat event, in absolute VOD seconds."""
    suggested = candidate.get("suggested_bounds") or {}
    if suggested.get("start") is not None and suggested.get("end") is not None:
        start, end = float(suggested["start"]), float(suggested["end"])
        if 5 <= end - start <= max_duration:
            return round(start, 3), round(end, 3)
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
                         refine=True, fine_stride=5, store=None, job_id=None,
                         signal_mode="auto", collect_twitch=True, enrich_media=True,
                         asr_model="base", language=None, clip_collector=None):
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
        "signal_mode": signal_mode,
        "collect_twitch": bool(collect_twitch),
        "enrich_media": bool(enrich_media),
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
            start, end = preview_bounds(candidate, max_duration=max_duration)
            candidate["analysis_window"] = {
                "start": start, "end": end, "version": "training-preview-v1",
            }

        if not candidates:
            store.finish_run(run_id, "empty")
            progress.finish()
            return {
                "run_id": run_id, "vod_id": vod_id, "title": title,
                "output_dir": output_dir, "candidates": [], "clips": [], "status": "empty",
            }

        twitch_status = {
            "requested_mode": signal_mode, "effective_mode": "early",
            "status": "disabled", "complete": False,
        }
        if collect_twitch:
            print("Collecting public Twitch Clips context...")
            clip_collector = clip_collector or TwitchClipCollector()
            snapshot = clip_collector.get(vod_id, use_cache=use_cache)
            candidates, twitch_status = annotate_candidates(
                candidates, snapshot, signal_mode=signal_mode,
            )

        print(f"Creating {len(candidates)} cached 720p training previews...")
        clips = create_training_previews(
            url, candidates, output_dir, max_duration=max_duration,
        )
        visible_ids = {clip["candidate_id"] for clip in clips}
        visible_candidates = [
            candidate for candidate in candidates if candidate["candidate_id"] in visible_ids
        ]
        if enrich_media and visible_candidates:
            print("Extracting acoustic and local transcript features from cached previews...")
            clip_lookup = {clip["candidate_id"]: clip for clip in clips}
            media_paths = {
                candidate["candidate_id"]: os.path.join(
                    output_dir, clip_lookup[candidate["candidate_id"]]["clip"],
                )
                for candidate in visible_candidates
            }
            media = CandidateMediaCache(
                url, vod_id, model_size=asr_model, language=language,
            )
            visible_candidates = media.enrich_all(
                visible_candidates, media_paths=media_paths, max_duration=max_duration,
            )
        store.save_candidates(
            run_id, visible_candidates,
            [candidate["candidate_id"] for candidate in visible_candidates], [],
        )
        roles = {row["vod_id"]: row["role"] for row in store.vod_roles()}
        if vod_id not in roles:
            store.mark_vod_role(vod_id, "training", "manual training-page VOD")
        weak_labels = []
        if twitch_status.get("effective_mode") == "mature" and roles.get(vod_id) not in {
            "evaluation", "excluded",
        }:
            try:
                from ml_inference import LocalCandidateRanker
                model_status = LocalCandidateRanker(signal_mode="mature").status("mature")
                if model_status.get("deployment_eligible"):
                    weak_labels = persist_twitch_weak_labels(
                        store, vod_id, visible_candidates, "mature",
                    )
            except Exception as exc:
                print(f"Weak labels skipped: {exc}")
        status = "ok" if len(clips) == len(candidates) else "partial"
        store.finish_run(run_id, status)
        progress.finish()
        manifest = {
            "schema_version": 2,
            "run_id": run_id,
            "vod_id": vod_id,
            "title": title,
            "algorithm_version": TRAINING_ALGORITHM_VERSION,
            "preview_count": len(clips),
            "context": {
                "twitch": twitch_status,
                "media_enabled": bool(enrich_media),
                "asr_model": asr_model if enrich_media else None,
                "weak_label_count": len(weak_labels),
            },
            "candidates": visible_candidates,
            "clips": clips,
        }
        with open(os.path.join(output_dir, "training_manifest.json"), "w", encoding="utf-8") as file:
            json.dump(manifest, file, ensure_ascii=False, indent=2)
        return {
            "run_id": run_id, "vod_id": vod_id, "title": title,
            "output_dir": output_dir, "candidates": visible_candidates, "clips": clips,
            "status": status,
            "context": manifest["context"],
        }
    except Exception:
        store.finish_run(run_id, "error")
        raise
    finally:
        release_run_lock(lock_path)
