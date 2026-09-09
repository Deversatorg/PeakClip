"""Backfill automatic context for existing training previews.

This command is intentionally resumable: candidate media and Twitch snapshots
are versioned caches, while SQLite rows are updated in place by deterministic
run/candidate IDs.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "src"))

import speech
from candidate_media import CandidateMediaCache
from config import CACHE_DIR, OUTPUT_DIR
from storage import PeakclipStore
from twitch_clips import TwitchClipCollector, annotate_candidates


def manifests(output_root):
    training_root = os.path.join(output_root, "training")
    for folder, _directories, files in os.walk(training_root):
        if "training_manifest.json" in files:
            yield os.path.join(folder, "training_manifest.json")


def enrich_manifest(path, store, do_media=True, do_twitch=True,
                    signal_mode="auto", asr_model="base", language=None,
                    candidate_cache_root=None, twitch_cache_root=None):
    with open(path, encoding="utf-8") as handle:
        manifest = json.load(handle)
    vod_id = str(manifest["vod_id"])
    run_id = str(manifest["run_id"])
    folder = os.path.dirname(path)
    candidates = [dict(item) for item in manifest.get("candidates", [])]
    clips = {item["candidate_id"]: item for item in manifest.get("clips", [])}
    for candidate in candidates:
        preview = clips.get(candidate["candidate_id"]) or {}
        if preview.get("preview_start") is not None and preview.get("preview_end") is not None:
            candidate["analysis_window"] = {
                "start": float(preview["preview_start"]),
                "end": float(preview["preview_end"]),
                "version": "training-preview",
            }

    twitch_status = {"status": "disabled", "effective_mode": signal_mode}
    if do_twitch:
        collector = TwitchClipCollector(cache_root=twitch_cache_root)
        snapshot = collector.get(vod_id)
        candidates, twitch_status = annotate_candidates(
            candidates, snapshot, signal_mode=signal_mode,
        )

    if do_media:
        media_paths = {
            candidate_id: os.path.join(folder, clip["clip"])
            for candidate_id, clip in clips.items()
            if clip.get("clip")
        }
        media_root = (
            os.path.join(candidate_cache_root, vod_id)
            if candidate_cache_root else None
        )
        media = CandidateMediaCache(
            f"https://www.twitch.tv/videos/{vod_id}", vod_id,
            model_size=asr_model, language=language, cache_root=media_root,
        )
        candidates = media.enrich_all(candidates, media_paths=media_paths)

    saved = 0
    errors = []
    for candidate in candidates:
        try:
            store.update_candidate_features(run_id, candidate["candidate_id"], candidate)
            saved += 1
        except KeyError:
            errors.append(candidate["candidate_id"])
    return {
        "run_id": run_id,
        "vod_id": vod_id,
        "candidates": len(candidates),
        "saved": saved,
        "missing_database_rows": errors,
        "twitch": twitch_status,
        "media": "enabled" if do_media else "disabled",
    }


def main():
    parser = argparse.ArgumentParser(
        description="Backfill transcript, acoustic and Twitch context for training previews",
    )
    parser.add_argument("--output-root", default=OUTPUT_DIR)
    parser.add_argument("--cache-root", default=CACHE_DIR)
    parser.add_argument("--database", default=None)
    parser.add_argument("--media", action="store_true", help="Backfill media only")
    parser.add_argument("--twitch", action="store_true", help="Backfill Twitch only")
    parser.add_argument("--signal-mode", choices=["auto", "early", "mature"], default="auto")
    parser.add_argument("--asr-model", default="base")
    parser.add_argument("--language", default=None)
    args = parser.parse_args()
    do_media = args.media or not args.twitch
    do_twitch = args.twitch or not args.media
    store = PeakclipStore(args.database)
    candidate_root = os.path.join(args.cache_root, "candidates")
    twitch_root = os.path.join(args.cache_root, "twitch_clips")
    found = list(manifests(args.output_root))
    print(
        f"Found {len(found)} training manifests. ASR: "
        f"{'available' if speech.is_available() else 'unavailable (acoustic only)'}"
    )
    reports = []
    for index, path in enumerate(found, 1):
        print(f"[{index}/{len(found)}] {path}")
        reports.append(enrich_manifest(
            path, store, do_media=do_media, do_twitch=do_twitch,
            signal_mode=args.signal_mode, asr_model=args.asr_model,
            language=args.language, candidate_cache_root=candidate_root,
            twitch_cache_root=twitch_root,
        ))
    print(json.dumps({
        "manifests": len(reports),
        "candidates": sum(item["candidates"] for item in reports),
        "saved": sum(item["saved"] for item in reports),
        "reports": reports,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
