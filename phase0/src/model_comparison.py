"""Prepare cached previews for a baseline versus local-ML comparison."""
from __future__ import annotations

import json
import os
import random
import uuid

import progress
from analyzer import analyze_twitch_vod
from candidate_media import CandidateMediaCache
from config import OUTPUT_DIR, missing_tools
from ml_inference import LocalCandidateRanker
from storage import PeakclipStore
from training import create_training_previews, preview_bounds
from twitch_clips import TwitchClipCollector, annotate_candidates
from utils import acquire_run_lock, extract_vod_id, get_vod_info, release_run_lock

COMPARISON_VERSION = "blind-full-pool-lightgbm-v3"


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
    store=None,
    signal_mode="auto",
    collect_twitch=True,
    enrich_media=True,
    asr_model="base",
    language=None,
    clip_collector=None,
    review_all=False,
    streamer_id="buster",
    label_source="validation",
    preview_callback=None,
):
    """Analyze once, rerank the same pool, and cut each unique preview once."""
    if not 1 <= output_count <= 10:
        raise ValueError("output_count must be between 1 and 10")
    if candidate_count < output_count:
        raise ValueError("candidate_count must be at least output_count")
    missing = missing_tools()
    if missing:
        raise RuntimeError(f"Missing required tool(s): {', '.join(missing)}")

    model = model or LocalCandidateRanker(signal_mode=signal_mode)
    store = store or PeakclipStore()
    model_status = model.status()
    if not model_status["available"]:
        raise RuntimeError(model_status["reason"])

    vod_id = extract_vod_id(url)
    title, _duration = get_vod_info(url)
    output_dir = comparison_output_dir(vod_id)
    run_id = f"compare-{vod_id}-{uuid.uuid4().hex[:12]}"
    seen_in_training = model.has_seen(vod_id)
    evaluation_vod = (
        model.is_evaluation_vod(vod_id) if hasattr(model, "is_evaluation_vod") else False
    )
    params = {
        "mode": "model_comparison", "url": url, "output_count": output_count,
        "candidate_count": candidate_count, "max_duration": max_duration,
        "signal_mode": signal_mode, "collect_twitch": bool(collect_twitch),
        "enrich_media": bool(enrich_media),
        "review_all": bool(review_all), "streamer_id": streamer_id,
        "label_source": label_source,
        "model_track": getattr(model, "model_track", "active"),
        "title": title,
    }
    lock_path = acquire_run_lock(output_dir)
    try:
        store.start_run(run_id, run_id, vod_id, params, COMPARISON_VERSION)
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
            start, end = preview_bounds(candidate, max_duration=max_duration)
            candidate["analysis_window"] = {
                "start": start, "end": end, "version": "comparison-preview-v1",
            }

        context_status = {
            "requested_mode": signal_mode, "effective_mode": "early",
            "status": "disabled", "complete": False,
        }
        if collect_twitch:
            print("Collecting public Twitch Clips context...")
            clip_collector = clip_collector or TwitchClipCollector()
            snapshot = clip_collector.get(vod_id, use_cache=use_cache)
            candidates, context_status = annotate_candidates(
                candidates, snapshot, signal_mode=signal_mode,
            )
        else:
            for candidate in candidates:
                candidate["signal_mode"] = "early" if signal_mode == "auto" else signal_mode
            context_status["effective_mode"] = candidates[0]["signal_mode"] if candidates else "early"

        if enrich_media and candidates:
            print("Building local transcript and acoustic features...")
            media = CandidateMediaCache(
                url, vod_id, model_size=asr_model, language=language,
            )
            candidates = media.enrich_all(candidates, max_duration=max_duration)

        effective_mode = context_status["effective_mode"]
        if hasattr(model, "select_mode"):
            model.select_mode(effective_mode, candidates=candidates)
            model_status = model.status(effective_mode)
            if not model_status["available"]:
                raise RuntimeError(model_status["reason"])

        baseline = candidates[:output_count]
        model_ranked = model.rerank(candidates)
        model_lookup = {item["candidate_id"]: item for item in model_ranked}
        for candidate in candidates:
            ranked = model_lookup[candidate["candidate_id"]]
            candidate["ml_rank"] = ranked["ml_rank"]
            candidate["ml_score"] = ranked["ml_score"]
        model_top = model_ranked[:output_count]
        selected = list(candidates) if review_all else unique_candidates(baseline, model_top)
        baseline_ids = [item["candidate_id"] for item in baseline]
        model_top_ids = [item["candidate_id"] for item in model_top]
        comparison = store.create_comparison(run_id, baseline_ids, model_top_ids)
        display_order = [item["candidate_id"] for item in selected]
        random.Random(f"{COMPARISON_VERSION}:{run_id}").shuffle(display_order)
        store.save_candidates(
            run_id, candidates,
            [item["candidate_id"] for item in candidates],
            [item["candidate_id"] for item in model_ranked],
        )
        roles = {row["vod_id"]: row["role"] for row in store.vod_roles()}
        if vod_id not in roles:
            store.mark_vod_role(vod_id, label_source, "blind full-pool review")
        effective_source = roles.get(vod_id, label_source)
        if effective_source == "evaluation":
            effective_source = "validation"
        if effective_source not in {"training", "validation", "test"}:
            effective_source = label_source
        store.create_review_session(
            run_id, comparison["comparison_id"],
            [item["candidate_id"] for item in selected], display_order,
            streamer_id=streamer_id, label_source=effective_source,
        )
        progress.set_moments(selected)
        print(
            f"Creating {len(selected)} unique 720p review previews..."
        )

        completed_clips, preview_failures = [], []

        def on_preview(candidate, record, error):
            store.save_review_preview(
                run_id, candidate["candidate_id"], record=record, error=error or "",
            )
            if record:
                completed_clips.append(record)
            else:
                preview_failures.append({
                    "candidate_id": candidate["candidate_id"],
                    "time": candidate.get("time"), "error": error or "preview failed",
                })
            ready_ids = [item["candidate_id"] for item in completed_clips]
            ready_order = [cid for cid in display_order if cid in set(ready_ids)]
            if preview_callback:
                preview_callback({
                    "run_id": run_id, "vod_id": vod_id, "title": title,
                    "ready": len(completed_clips), "total": len(selected),
                    "candidate": candidate, "clip": record, "error": error,
                    "display_order": ready_order,
                })

        preview_kwargs = {"max_duration": max_duration}
        if preview_callback:
            preview_kwargs["on_result"] = on_preview
        clips = create_training_previews(url, selected, output_dir, **preview_kwargs)
        visible_ids = {clip["candidate_id"] for clip in clips}
        persisted_preview_ids = {
            item["candidate_id"] for item in store.review_previews(run_id)
        }
        for clip in clips:
            if clip["candidate_id"] not in persisted_preview_ids:
                store.save_review_preview(run_id, clip["candidate_id"], record=clip)
        recorded_failures = {item["candidate_id"] for item in preview_failures}
        for candidate in selected:
            if candidate["candidate_id"] not in visible_ids and candidate["candidate_id"] not in recorded_failures:
                preview_failures.append({
                    "candidate_id": candidate["candidate_id"],
                    "time": candidate.get("time"), "error": "preview unavailable",
                })
                store.save_review_preview(
                    run_id, candidate["candidate_id"], error="preview unavailable",
                )
        store.update_review_previews(
            run_id,
            [item["candidate_id"] for item in selected],
            display_order,
            preview_failures,
        )
        baseline = [item for item in baseline if item["candidate_id"] in visible_ids]
        model_top = [item for item in model_top if item["candidate_id"] in visible_ids]
        overlap_ids = sorted(
            {item["candidate_id"] for item in baseline}
            & {item["candidate_id"] for item in model_top}
        )
        disagreement_ids = [
            item["candidate_id"] for item in unique_candidates(baseline, model_top)
            if item["candidate_id"] not in overlap_ids
        ][:6]
        status = "ok" if len(clips) == len(selected) else "partial"
        store.finish_run(run_id, status)
        progress.finish()
        manifest = {
            "schema_version": 2,
            "comparison_version": COMPARISON_VERSION,
            "run_id": run_id,
            "vod_id": vod_id,
            "title": title,
            "model": model_status,
            "seen_in_training": seen_in_training,
            "evaluation_vod": evaluation_vod,
            "comparison_id": comparison["comparison_id"],
            "set_a": comparison["set_a"],
            "set_b": comparison["set_b"],
            "review_all": bool(review_all),
            "review_ids": [item["candidate_id"] for item in selected],
            "display_order": display_order,
            "preview_failures": preview_failures,
            "streamer_id": streamer_id,
            "label_source": effective_source,
            "model_track": getattr(model, "model_track", "active"),
            "context": {
                "twitch": context_status,
                "media_enabled": bool(enrich_media),
                "asr_model": asr_model if enrich_media else None,
            },
            "output_count": output_count,
            "candidate_count": candidate_count,
            "overlap_ids": overlap_ids,
            "key_disagreement_ids": disagreement_ids,
            "baseline": baseline,
            "model_top": model_top,
            "candidates": candidates,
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
    except Exception:
        store.finish_run(run_id, "error")
        raise
    finally:
        release_run_lock(lock_path)


def resume_model_comparison_previews(run_id, store=None, preview_callback=None):
    """Continue only missing preview cuts after an application restart."""
    store = store or PeakclipStore()
    run = store.run(run_id)
    session = store.review_session(run_id)
    if not run or not session:
        raise KeyError(run_id)
    url = run["params"].get("url")
    if not url:
        raise ValueError("this older run has no resumable source URL")
    output_dir = comparison_output_dir(run["vod_id"])
    preview_by_id = {item["candidate_id"]: item for item in store.review_previews(run_id)}
    candidates = {item["candidate_id"]: item for item in store.run_candidates(run_id)}
    pending = [
        candidates[candidate_id] for candidate_id in session["display_order"]
        if candidate_id in candidates
        and preview_by_id.get(candidate_id, {}).get("status") != "ready"
    ]
    if not pending:
        return {"run_id": run_id, "resumed": 0, "status": run["status"]}
    lock_path = acquire_run_lock(output_dir)
    failures = []
    try:
        store.finish_run(run_id, "running")

        def on_preview(candidate, record, error):
            store.save_review_preview(
                run_id, candidate["candidate_id"], record=record, error=error or "",
            )
            if error:
                failures.append({"candidate_id": candidate["candidate_id"], "error": error})
            if preview_callback:
                preview_callback({"run_id": run_id, "candidate": candidate,
                                  "clip": record, "error": error})

        clips = create_training_previews(
            url, pending, output_dir,
            max_duration=int(run["params"].get("max_duration", 40)),
            on_result=on_preview,
        )
        ready = {
            item["candidate_id"] for item in store.review_previews(run_id)
            if item["status"] == "ready"
        }
        failure_by_id = {
            item["candidate_id"]: item for item in session.get("preview_failures", [])
            if item["candidate_id"] not in ready
        }
        failure_by_id.update({item["candidate_id"]: item for item in failures})
        ready_order = [cid for cid in session["display_order"] if cid in ready]
        store.update_review_previews(
            run_id, session["review_ids"], session["display_order"],
            list(failure_by_id.values()),
        )
        status = "ok" if len(ready) == len(candidates) else "partial"
        store.finish_run(run_id, status)
        return {"run_id": run_id, "resumed": len(clips), "status": status}
    except Exception:
        store.finish_run(run_id, "error")
        raise
    finally:
        release_run_lock(lock_path)
