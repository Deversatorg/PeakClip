"""Prepare cached previews for a baseline versus local-ML comparison."""
from __future__ import annotations

import json
import os
import uuid

import progress
from analyzer import analyze_twitch_vod
from config import OUTPUT_DIR, missing_tools
from ml_inference import LocalCandidateRanker
from training import create_training_previews
from utils import acquire_run_lock, extract_vod_id, get_vod_info, release_run_lock

COMPARISON_VERSION = "baseline-vs-local-lightgbm-v1"


def comparison_output_dir(vod_id):
    path = os.path.join(OUTPUT_DIR, "model-comparison", str(vod_id))
    os.makedirs(path, exist_ok=True)
    return path


def unique_candidates(*groups):
    seen = set()
    result = []
    for group in groups:
        for candidate in group:
            candidate_id = candidate["candidate_id"]
            if candidate_id not in seen:
                seen.add(candidate_id)
                result.append(candidate)
    return result


def prepare_model_comparison(
    url,
    output_count=10,
    candidate_count=20,
    max_duration=40,
    ignore_start=300,
    ignore_end=0,
    reaction_weight=4,
    delay_compensation=15,
    use_cache=True,
    workers=5,
    refine=True,
    fine_stride=5,
    model=None,
):
    """Analyze once, rerank the same pool, and cut each unique preview once."""
    if not 1 <= output_count <= 10:
        raise ValueError("output_count must be between 1 and 10")
    if candidate_count < output_count:
        raise ValueError("candidate_count must be at least output_count")
    missing = missing_tools()
    if missing:
        raise RuntimeError(f"Missing required tool(s): {', '.join(missing)}")

    model = model or LocalCandidateRanker()
    model_status = model.status()
    if not model_status["available"]:
        raise RuntimeError(model_status["reason"])

    vod_id = extract_vod_id(url)
    title, _duration = get_vod_info(url)
    output_dir = comparison_output_dir(vod_id)
    run_id = f"compare-{vod_id}-{uuid.uuid4().hex[:12]}"
    seen_in_training = model.has_seen(vod_id)
    lock_path = acquire_run_lock(output_dir)
    try:
        print(
            f"Comparison VOD {vod_id}: selecting {candidate_count} chat candidates..."
        )
        candidates = analyze_twitch_vod(
            url,
            top_k=candidate_count,
            ignore_start=ignore_start,
            reaction_weight=reaction_weight,
            delay_compensation=delay_compensation,
            output_dir=output_dir,
            use_cache=use_cache,
            workers=workers,
            ignore_end=ignore_end,
            refine=refine,
            fine_stride=fine_stride,
            refinement_count=min(15, candidate_count),
        ) or []
        for rank, candidate in enumerate(candidates, 1):
            candidate["baseline_rank"] = rank

        baseline = candidates[:output_count]
        model_ranked = model.rerank(candidates)
        model_lookup = {item["candidate_id"]: item for item in model_ranked}
        for candidate in candidates:
            ranked = model_lookup[candidate["candidate_id"]]
            candidate["ml_rank"] = ranked["ml_rank"]
            candidate["ml_score"] = ranked["ml_score"]
        model_top = model_ranked[:output_count]
        selected = unique_candidates(baseline, model_top)
        progress.set_moments(selected)
        print(
            f"Creating {len(selected)} unique 720p previews for two top-"
            f"{output_count} lists..."
        )
        clips = create_training_previews(
            url,
            selected,
            output_dir,
            max_duration=max_duration,
        )
        visible_ids = {clip["candidate_id"] for clip in clips}
        baseline = [item for item in baseline if item["candidate_id"] in visible_ids]
        model_top = [item for item in model_top if item["candidate_id"] in visible_ids]
        overlap_ids = sorted(
            {item["candidate_id"] for item in baseline}
            & {item["candidate_id"] for item in model_top}
        )
        status = "ok" if len(clips) == len(selected) else "partial"
        progress.finish()
        manifest = {
            "schema_version": 1,
            "comparison_version": COMPARISON_VERSION,
            "run_id": run_id,
            "vod_id": vod_id,
            "title": title,
            "model": model_status,
            "seen_in_training": seen_in_training,
            "output_count": output_count,
            "candidate_count": candidate_count,
            "overlap_ids": overlap_ids,
            "baseline": baseline,
            "model_top": model_top,
            "clips": clips,
        }
        with open(
            os.path.join(output_dir, "model_comparison_manifest.json"),
            "w",
            encoding="utf-8",
        ) as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2)
        return {
            **manifest,
            "output_dir": output_dir,
            "status": status,
            "unique_preview_count": len(clips),
        }
    finally:
        release_run_lock(lock_path)
