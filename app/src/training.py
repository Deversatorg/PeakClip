"""Dataset collection pipeline: chat candidates -> cached review previews.

Training previews skip subtitles, vertical rendering and production-quality
re-encoding. Optional audio/transcript features support model-based selection;
the readable 720p picture and source audio are retained for human review.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import subprocess
import uuid

import progress
from analyzer import analyze_twitch_vod
from candidate_media import CandidateMediaCache
from media_timing import TIMING_VERSION, download_exact_media, verified_timing
from config import OUTPUT_DIR, missing_tools
from ml_inference import LocalCandidateRanker
from clip_contract import final_window, clip_version, save_version
from ml_features import MEDIA_FEATURES, value_from_payload
from reranker import HeuristicReranker, RerankContext
from storage import LABEL_SCHEMA_VERSION, PeakclipStore
from twitch_clips import TwitchClipCollector, annotate_candidates
from youtube_analyzer import get_heatmap_moments
from utils import acquire_run_lock, extract_vod_id, get_vod_info, release_run_lock
from weak_supervision import persist_twitch_weak_labels

TRAINING_ALGORITHM_VERSION = "training-active-selection-v1"
PREVIEW_HEIGHT = 720
TRAINING_SELECTION_VERSION = "informative-v1"
ACTIVE_SELECTION_VERSION = "active12-v1"
ACTIVE_PREVIEW_COUNT = 12
QUICK_PREVIEW_SECONDS = 12.0
ACTIVE_QUOTAS = {
    "chat_top": 3, "model_top": 2, "rank_disagreement": 3,
    "top10_boundary": 2, "unusual": 1, "random_tail": 1,
}


def training_output_dir(vod_id):
    path = os.path.join(OUTPUT_DIR, "training", vod_id)
    os.makedirs(path, exist_ok=True)
    return path


def preview_bounds(candidate, max_duration=40):
    """Readable rough bounds around the chat event, in absolute VOD seconds."""
    locked = final_window(candidate, max_duration)
    if locked is not None:
        return locked['start'], locked['end']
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


def create_training_previews(url, candidates, output_dir, max_duration=40, runner=None,
                             on_result=None):
    """Create or reuse review-only MP4s at up to 720p."""
    runner = runner or subprocess.run
    records = []
    for index, candidate in enumerate(candidates, 1):
        cid = candidate["candidate_id"]
        start, end = preview_bounds(candidate, max_duration=max_duration)
        bounds_key = hashlib.sha1(
            f"{TIMING_VERSION}:{cid}:{start:.3f}:{end:.3f}:{PREVIEW_HEIGHT}".encode()
        ).hexdigest()[:10]
        filename = f"preview_{cid}_{bounds_key}.mp4"
        output_path = os.path.join(output_dir, filename)
        receipt = verified_timing(output_path, start, end, "video")
        cached = receipt is not None

        progress.set_cutting(index, len(candidates), candidate["time"],
                             "готовлю 720p-превью")
        if not cached:
            try:
                receipt = download_exact_media(url, start, end, output_path,
                                               kind="video", height=PREVIEW_HEIGHT, runner=runner)
            except (subprocess.CalledProcessError, OSError, ValueError) as exc:
                print(f"Training preview failed for {candidate['time']}: {exc}")
                if on_result:
                    on_result(candidate, None, str(exc))
                continue

        record = {
            "clip_version": clip_version(
                candidate, url, {"start": start, "end": end},
                {"start": start, "end": end},
                boundary_source=(candidate.get("final_window") or {}).get("source", "training-legacy"),
                settings={"renderer": TIMING_VERSION, "height": PREVIEW_HEIGHT},
                verification="media_receipt", measured_duration=receipt["duration"]),
            "candidate_id": cid,
            "clip": filename,
            "event_time": candidate["time"],
            "duration_s": round(receipt["duration"], 3),
            "preview_start": start,
            "preview_end": round(start + receipt["duration"], 3),
            "requested_preview_end": end,
            "media_timing": receipt,
            "quality_height": PREVIEW_HEIGHT,
            "cached": cached,
        }
        record['version_manifest'] = save_version(output_dir, record['clip_version'])
        records.append(record)
        if on_result:
            on_result(candidate, dict(record), None)
    return records


def quick_preview_bounds(candidate, preview_start, preview_end):
    """12-second event window, relative to the same full preview media file."""
    duration = max(0.0, float(preview_end) - float(preview_start))
    length = min(QUICK_PREVIEW_SECONDS, duration)
    event = float(candidate.get("event_seconds", preview_start)) - float(preview_start)
    start = min(max(0.0, event - length / 2), duration - length)
    return {"start": round(start, 3), "end": round(start + length, 3)}


def _novelty_scores(pool):
    """Distance to the nearest other example, using available numeric signals.

    Per-VOD range scaling gives each signal equal units. Missing values use the
    observed median; missingness itself must not win the unusual-example slot.
    This is diversity, not a claim that the clip is good or semantically novel.
    """
    names = ["reaction_share", "coverage", "unique_chatters", *MEDIA_FEATURES]
    vectors = [[] for _ in pool]
    for name in names:
        values = [value_from_payload(item, name) for item in pool]
        observed = sorted(value for value in values if math.isfinite(value))
        if len(observed) < 2 or observed[0] == observed[-1]:
            continue
        median = observed[len(observed) // 2]
        width = observed[-1] - observed[0]
        for vector, value in zip(vectors, values):
            vector.append(((value if math.isfinite(value) else median) - observed[0]) / width)
    return {
        item["candidate_id"]: min((
            sum((a - b) ** 2 for a, b in zip(vectors[index], other))
            for other_index, other in enumerate(vectors) if other_index != index
        ), default=0.0)
        for index, item in enumerate(pool)
    }


def _select_active12(candidates, vod_id, signal_mode, model):
    # Keep the chat ordering, deduplicate IDs, and never mutate caller payloads.
    pool = []
    seen = set()
    for item in candidates:
        if item["candidate_id"] not in seen:
            seen.add(item["candidate_id"])
            pool.append(dict(item, training_baseline_rank=len(pool) + 1))
    by_id = {item["candidate_id"]: item for item in pool}
    status = {"available": False, "reason": "empty candidate pool"}
    model_ranked = []
    if pool:
        try:
            model = model or LocalCandidateRanker(signal_mode=signal_mode)
            status = model.status(signal_mode)
            if status.get("available"):
                ranked = model.rerank(pool)
                if (len(ranked) != len(pool)
                        or {item["candidate_id"] for item in ranked} != set(by_id)
                        or {int(item["ml_rank"]) for item in ranked} != set(range(1, len(pool) + 1))
                        or any(not math.isfinite(float(item["ml_score"])) for item in ranked)):
                    raise ValueError("model returned an incomplete or invalid ranking")
                for item in ranked:
                    by_id[item["candidate_id"]].update({key: item.get(key) for key in (
                        "ml_rank", "ml_score", "model_signal_mode", "model_feature_set",
                    )})
                model_ranked = sorted(pool, key=lambda item: item["ml_rank"])
        except Exception as exc:
            status = {"available": False, "reason": str(exc)}

    selected = []
    selected_ids = set()
    target = min(ACTIVE_PREVIEW_COUNT, len(pool))

    def take(items, count, reason):
        added = 0
        for item in items:
            if len(selected) == target or added == count:
                break
            cid = item["candidate_id"]
            if cid in selected_ids:
                continue
            item["selection_reason"] = reason
            if model_ranked:
                item["selection_disagreement"] = abs(item["training_baseline_rank"] - item["ml_rank"])
            selected.append(item)
            selected_ids.add(cid)
            added += 1

    take(pool, 3, "chat_top")
    take(model_ranked, 2, "model_top")

    def boundary_key(item):
        chat_rank = item["training_baseline_rank"]
        ml_rank = item["ml_rank"] if model_ranked else chat_rank
        distance = min(abs(chat_rank - 10.5), abs(ml_rank - 10.5))
        crossing = (chat_rank <= 10) != (ml_rank <= 10)
        return (distance > 2.5, not crossing, distance, -abs(chat_rank - ml_rank), chat_rank)

    # Reserve boundary examples before disagreements consume all such cases.
    # This is a rank-based proxy, never a calibrated model confidence score.
    take(sorted(pool, key=boundary_key), 2, "top10_boundary")
    if model_ranked:
        take(sorted(pool, key=lambda item: (
            -abs(item["training_baseline_rank"] - item["ml_rank"]),
            item["training_baseline_rank"],
        )), 3, "rank_disagreement")

    seed = hashlib.sha256(f"{ACTIVE_SELECTION_VERSION}:{vod_id}".encode()).hexdigest()
    rng = random.Random(seed)
    tail = [item for item in pool[len(pool) // 2:] if item["candidate_id"] not in selected_ids]
    # Reserve a true lower-half example before choosing the unusual example.
    if tail:
        take([rng.choice(tail)], 1, "random_tail")
    novelty = _novelty_scores(pool)
    take(sorted((item for item in pool if novelty[item["candidate_id"]] > 0), key=lambda item: (
        -novelty[item["candidate_id"]], item["training_baseline_rank"],
    )), 1, "unusual")

    # Missing models / very small pools degrade honestly, without invented ML votes.
    remaining = [item for item in pool if item["candidate_id"] not in selected_ids]
    rng.shuffle(remaining)
    take(remaining, target, "diverse_fallback")
    counts = {reason: 0 for reason in ACTIVE_QUOTAS}
    for item in selected:
        reason = item["selection_reason"]
        counts[reason] = counts.get(reason, 0) + 1
    # Hide ordering clues as well as score badges during review.
    rng.shuffle(selected)
    for rank, item in enumerate(selected, 1):
        item["training_selection_rank"] = rank
    return selected, {
        "version": ACTIVE_SELECTION_VERSION, "mode": "active12",
        "pool_count": len(pool), "selected_count": len(selected),
        "model_available": bool(model_ranked),
        "model_feature_set": status.get("feature_set"),
        "model_signal_mode": status.get("signal_mode"),
        "model_reason": status.get("reason", ""),
        "requested_quotas": dict(ACTIVE_QUOTAS), "reason_counts": counts,
        "unfilled_quotas": {key: count - counts[key] for key, count in ACTIVE_QUOTAS.items()
                            if count > counts[key]},
        "boundary_basis": "rank-distance-to-top10-not-confidence",
        "novelty_basis": "nearest-neighbor-numeric-distance",
        "quick_preview_seconds": QUICK_PREVIEW_SECONDS,
    }


def select_training_candidates(candidates, preview_count=10, vod_id="",
                               signal_mode="auto", selection_mode="informative",
                               model=None):
    """Choose a small, diverse labeling batch from a larger candidate pool.

    The selection is intentionally deterministic. It combines strong heuristic
    examples with the current model's choices and hard rank disagreements. If a
    model cannot be loaded, useful baseline and middle-of-the-list examples are
    selected instead, so dataset collection never depends on ML availability.
    """
    if selection_mode == "active12":
        return _select_active12(candidates, vod_id, signal_mode, model)
    if selection_mode not in {"informative", "baseline"}:
        raise ValueError("selection_mode must be active12, informative or baseline")
    pool = [dict(candidate) for candidate in candidates]
    for rank, candidate in enumerate(pool, 1):
        candidate["training_baseline_rank"] = rank

    target = min(int(preview_count), len(pool))
    if selection_mode == "baseline":
        selected = pool[:target]
        for rank, candidate in enumerate(selected, 1):
            candidate["training_selection_rank"] = rank
            candidate["selection_reason"] = "baseline_top"
        return selected, {
            "version": TRAINING_SELECTION_VERSION,
            "mode": "baseline",
            "pool_count": len(pool),
            "selected_count": len(selected),
            "model_available": False,
            "model_feature_set": None,
            "reason_counts": {"baseline_top": len(selected)},
        }

    context = RerankContext(vod_id=str(vod_id), metadata={"purpose": "training"})
    heuristic_ranked = HeuristicReranker().rerank(pool, context)
    by_id = {candidate["candidate_id"]: candidate for candidate in pool}
    for rank, candidate in enumerate(heuristic_ranked, 1):
        original = by_id[candidate["candidate_id"]]
        original["heuristic_rank"] = rank
        original["heuristic_score"] = candidate["rerank"]["final_score"]

    model_status = {"available": False, "reason": "model unavailable"}
    model_ranked = []
    try:
        model = model or LocalCandidateRanker(signal_mode=signal_mode)
        model_status = model.status(signal_mode)
        if model_status.get("available"):
            model_ranked = model.rerank(pool)
            for candidate in model_ranked:
                original = by_id[candidate["candidate_id"]]
                original["ml_rank"] = candidate["ml_rank"]
                original["ml_score"] = candidate["ml_score"]
                original["model_signal_mode"] = candidate.get("model_signal_mode")
                original["model_feature_set"] = candidate.get("model_feature_set")
    except Exception as exc:
        model_status = {"available": False, "reason": str(exc)}
        model_ranked = []

    selected = []
    selected_ids = set()

    def add(candidate_id, reason):
        if len(selected) >= target or candidate_id in selected_ids:
            return False
        candidate = by_id[candidate_id]
        candidate["selection_reason"] = reason
        if candidate.get("ml_rank") is not None:
            candidate["selection_disagreement"] = abs(
                int(candidate["heuristic_rank"]) - int(candidate["ml_rank"])
            )
        selected.append(candidate)
        selected_ids.add(candidate_id)
        return True

    for candidate in heuristic_ranked[:3]:
        add(candidate["candidate_id"], "heuristic_top")

    if model_ranked:
        added = 0
        for candidate in model_ranked:
            if add(candidate["candidate_id"], "model_top"):
                added += 1
            if added == 3:
                break
        disagreement = sorted(
            pool,
            key=lambda candidate: (
                -abs(int(candidate["heuristic_rank"]) - int(candidate["ml_rank"])),
                int(candidate["training_baseline_rank"]),
            ),
        )
        for candidate in disagreement:
            add(candidate["candidate_id"], "rank_disagreement")
    else:
        added = 0
        for candidate in pool:
            if add(candidate["candidate_id"], "baseline_top"):
                added += 1
            if added == 3:
                break

    midpoint = (len(pool) + 1) / 2.0
    middle = sorted(
        pool,
        key=lambda candidate: (
            abs(float(candidate["training_baseline_rank"]) - midpoint),
            int(candidate["training_baseline_rank"]),
        ),
    )
    for candidate in middle:
        add(candidate["candidate_id"], "middle_example")
    for candidate in pool:
        add(candidate["candidate_id"], "stable_fill")

    reason_counts = {}
    for rank, candidate in enumerate(selected, 1):
        candidate["training_selection_rank"] = rank
        reason = candidate["selection_reason"]
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    return selected, {
        "version": TRAINING_SELECTION_VERSION,
        "mode": "informative",
        "pool_count": len(pool),
        "selected_count": len(selected),
        "model_available": bool(model_ranked),
        "model_feature_set": model_status.get("feature_set"),
        "model_signal_mode": model_status.get("signal_mode"),
        "model_reason": model_status.get("reason", ""),
        "reason_counts": reason_counts,
    }


def prepare_training_vod(url, preview_count=10, candidate_count=20, max_duration=40,
                         ignore_start=300, ignore_end=0, reaction_weight=4,
                         delay_compensation=15, use_cache=True, workers=5,
                         refine=True, fine_stride=5, store=None, job_id=None,
                         signal_mode="auto", collect_twitch=True, enrich_media=True,
                         asr_model="base", language=None, clip_collector=None,
                         selection_mode="informative", selection_model=None,
                         platform="twitch"):
    """Analyze one VOD and return a compact human-labeling batch."""
    missing = missing_tools()
    if missing:
        raise RuntimeError(f"Missing required tool(s): {', '.join(missing)}")
    if platform not in {"twitch", "youtube"}:
        raise ValueError("platform must be twitch or youtube")
    if platform == "youtube":
        # На YouTube нет ни чата, ни публичных клипов, а «информативный» отбор
        # внутри пула опирается на текущую модель — она обучена на Twitch и для
        # YouTube неприменима. Поэтому размечаем просто верх пула по перемоткам:
        # это честный baseline, от которого и будет считаться польза модели.
        collect_twitch = False
        selection_mode = "baseline"
    if selection_mode == "active12":
        preview_count = ACTIVE_PREVIEW_COUNT
    if not 8 <= preview_count <= 15:
        raise ValueError("preview_count must be between 8 and 15")
    if not preview_count <= candidate_count <= 60:
        raise ValueError("candidate_count must be between preview_count and 60")

    vod_id = extract_vod_id(url)
    output_dir = training_output_dir(vod_id)
    run_id = f"train-{vod_id}-{uuid.uuid4().hex[:12]}"
    store = store or PeakclipStore()
    title, _duration = get_vod_info(url)
    params = {
        "mode": "training",
        # Платформа прогона: по ней датасет делится на Twitch и YouTube. Модели
        # у них разные (чат против перемоток), и смешивать строки нельзя.
        "platform": platform,
        "label_schema_version": LABEL_SCHEMA_VERSION,
        "preview_count": preview_count,
        "candidate_count": candidate_count,
        "selection_mode": selection_mode,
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
        print(
            f"Training {platform} {vod_id}: finding {candidate_count} candidates "
            f"for {preview_count} review previews..."
        )
        if platform == "youtube":
            pool = get_heatmap_moments(
                url,
                top_k=preview_count,
                window_seconds=15,
                output_dir=output_dir,
                max_duration=max_duration,
                ignore_start=ignore_start,
                ignore_end=ignore_end,
                use_cache=use_cache,
                pool_size=candidate_count,
            ) or []
            sources = {item.get("replay_source") for item in pool}
            if pool and sources != {"heatmap"}:
                # Главы и ровная сетка не несут признаков перемоток: такие
                # метки нечем описать, и в датасет они попасть не должны.
                store.finish_run(run_id, "failed")
                raise ValueError(
                    "У этого видео нет карты перемоток YouTube: моменты взяты из глав "
                    "или ровной сетки, признаки перемоток для них не посчитать"
                )
            candidates = [
                dict(item, candidate_id=f"{vod_id}-youtube-{index}", vod_id=vod_id)
                for index, item in enumerate(pool)
            ]
        else:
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

        if not candidates:
            store.finish_run(run_id, "empty")
            progress.finish()
            return {
                "run_id": run_id, "vod_id": vod_id, "title": title,
                "output_dir": output_dir, "candidates": [], "clips": [], "status": "empty",
            }

        for candidate in candidates:
            start, end = preview_bounds(candidate, max_duration=max_duration)
            candidate["analysis_window"] = {
                "start": start, "end": end, "version": "training-preview-v1",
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

        media_cache = None
        selection_model = selection_model or LocalCandidateRanker(
            signal_mode=signal_mode,
        )
        if selection_mode in {"informative", "active12"} and enrich_media:
            try:
                selection_model_status = selection_model.status(signal_mode)
                if (
                    selection_model_status.get("available")
                    and selection_model_status.get("feature_set") in {"media", "combined"}
                ):
                    print(
                        "Building transcript/acoustic features for the candidate pool "
                        "before informative selection..."
                    )
                    media_cache = CandidateMediaCache(
                        url, vod_id, model_size=asr_model, language=language,
                    )
                    candidates = media_cache.enrich_all(
                        candidates, max_duration=max_duration,
                    )
            except Exception as exc:
                print(f"Pre-selection media enrichment skipped: {exc}")

        candidates, selection = select_training_candidates(
            candidates,
            preview_count=preview_count,
            vod_id=vod_id,
            signal_mode=signal_mode,
            selection_mode=selection_mode,
            model=selection_model,
        )

        print(f"Creating {len(candidates)} cached 720p training previews...")
        clips = create_training_previews(
            url, candidates, output_dir, max_duration=max_duration,
        )
        if selection_mode == "active12":
            selected_by_id = {item["candidate_id"]: item for item in candidates}
            for clip in clips:
                item = selected_by_id[clip["candidate_id"]]
                start, end = preview_bounds(item, max_duration=max_duration)
                clip["quick_preview"] = quick_preview_bounds(
                    item, clip.get("preview_start", start), clip.get("preview_end", end),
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
            media = media_cache or CandidateMediaCache(
                url, vod_id, model_size=asr_model, language=language,
            )
            visible_candidates = media.enrich_all(
                visible_candidates, media_paths=media_paths, max_duration=max_duration,
            )
        baseline_ids = [
            candidate["candidate_id"]
            for candidate in sorted(
                visible_candidates,
                key=lambda item: item.get("training_baseline_rank", 10 ** 9),
            )
        ]
        store.save_candidates(run_id, visible_candidates, baseline_ids, [])
        for clip in clips:
            store.save_clip_version(run_id, clip)
        roles = {row["vod_id"]: row["role"] for row in store.vod_roles()}
        if vod_id not in roles:
            store.mark_vod_role(vod_id, "training", "manual training-page VOD")
        weak_labels = []
        if twitch_status.get("effective_mode") == "mature" and roles.get(vod_id) not in {
            "evaluation", "excluded",
        }:
            try:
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
            "selection": selection,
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
            "selection": selection,
        }
    except Exception:
        store.finish_run(run_id, "error")
        raise
    finally:
        release_run_lock(lock_path)
