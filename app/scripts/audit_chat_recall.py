"""Standalone, isolated audit. Run --help; never opens the production database."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chat_recall_sources import (collect_listing_links, collect_vod, read_jsonl, review_markdown, shortlist,
                                 write_json, write_jsonl, write_review_packet)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("collect", help="Public Twitch proposals; no automatic labels")
    collect.add_argument("--vod-ids", nargs="+", required=True)
    collect.add_argument("--output-dir", type=Path, required=True)
    collect.add_argument("--per-vod", type=int, choices=range(1, 9), default=6)
    collect.add_argument("--max-pages", type=int, default=100)
    supplement = commands.add_parser("collect-links", help="Public catalog links + individual Twitch mappings")
    supplement.add_argument("--listing-urls", nargs="+", required=True)
    supplement.add_argument("--output-dir", type=Path, required=True)
    supplement.add_argument("--merge-collection", type=Path)
    supplement.add_argument("--per-vod", type=int, choices=range(1, 9), default=6)
    prepare = commands.add_parser("prepare", help="Freeze chat, replay 120/40, compare frozen models")
    prepare.add_argument("--references", type=Path, required=True)
    prepare.add_argument("--cache-dir", type=Path, required=True)
    prepare.add_argument("--output-dir", type=Path, required=True)
    prepare.add_argument("--media", choices=["cached", "fetch"], default="cached")
    prepare.add_argument("--asr-model", default="base")
    prepare.add_argument("--language", default=None)
    evaluate = commands.add_parser("evaluate", help="Evaluate confirmed references, leaving inputs intact")
    evaluate.add_argument("--references", type=Path, required=True)
    evaluate.add_argument("--prepared", type=Path, required=True)
    evaluate.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "collect":
            if args.max_pages < 1 or not all(v.isdigit() for v in args.vod_ids):
                raise ValueError("Positive max-pages and numeric VOD IDs required")
            args.output_dir.mkdir(parents=True, exist_ok=False)
            snapshots = []
            for vod in dict.fromkeys(args.vod_ids):
                print(f"Collecting public clips for {vod}...", flush=True)
                snapshot = collect_vod(vod, args.output_dir / "sources" / vod,
                                       max_pages=args.max_pages)
                snapshots.append(snapshot)
                print(f"{vod}: {snapshot['status']}, {len(snapshot['clips'])} clips", flush=True)
                write_json(args.output_dir / "collection.json", snapshots)
            rows = shortlist(snapshots, per_vod=args.per_vod)
            write_jsonl(args.output_dir / "references.jsonl", rows)
            write_review_packet(args.output_dir, rows, snapshots)
            print(f"Proposals: {len(rows)}; user-confirmed: 0. {args.output_dir / 'REVIEW_RU.md'}")
        elif args.command == "collect-links":
            import json
            snapshots = collect_listing_links(args.listing_urls, args.output_dir)
            if args.merge_collection:
                originals = json.loads(args.merge_collection.read_text(encoding="utf-8-sig"))
                by_vod = {s["vod_id"]: s for s in originals}
                for snapshot in snapshots:
                    if snapshot["vod_id"] not in by_vod:
                        by_vod[snapshot["vod_id"]] = snapshot
                    else:
                        old = by_vod[snapshot["vod_id"]]
                        clips = {c["slug"]: c for c in old["clips"]}
                        clips.update({c["slug"]: c for c in snapshot["clips"]})
                        old["clips"] = list(clips.values())
                        old["status"] = "supplemented_public_subset"
                snapshots = list(by_vod.values())
            write_json(args.output_dir / "combined_collection.json", snapshots)
            rows = shortlist(snapshots, per_vod=args.per_vod)
            write_jsonl(args.output_dir / "references.jsonl", rows)
            write_review_packet(args.output_dir, rows, snapshots)
            print(f"Proposals: {len(rows)}; user-confirmed: 0. {args.output_dir / 'REVIEW_RU.md'}")
        elif args.command == "prepare":
            from chat_recall_audit import prepare_audit
            prepare_audit(args.references, args.cache_dir, args.output_dir, media=args.media,
                          asr_model=args.asr_model, language=args.language)
        else:
            from chat_recall_audit import evaluate_audit
            evaluate_audit(args.references, args.prepared, args.output_dir)
    except (ValueError, FileExistsError) as exc:
        parser.exit(2, f"Audit refused: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
