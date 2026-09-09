"""Frozen diagnostic timing experiment; never updates DB, model, or serving.

Known mode replays six reviewed regressions against the best previously chosen
window. Blind mode freezes 30 candidates across VODs before loading new media.
Both variants always have equal duration.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

import requests
import yt_dlp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from analyzer import TIMING_TRACE_VERSION, rebuild_timing_trace
from candidate_media import CandidateMediaCache, attach_timing_diagnostic
from media_timing import (
    cut_exact_media, file_sha256, save_timing,
    verified_timing,
)
from timing_experiment import (
    ERROR_CATEGORIES, EXPERIMENT_VERSION, load_chat_snapshot,
    parse_hls_media_playlist, same_duration_bounds, select_blind_candidates,
    select_blind_candidates_from_db, select_hls_fragments,
)
from timing_refinement import DELAY_OPTIONS, TIMING_PROPOSAL_VERSION, timing_context_bounds
from training import preview_bounds

KNOWN = [
    ("031", "Наташа", "2861625404", "712d40771fc539b8eb25", "a", "baseline"),
    ("043", "Приход гостей", "2865095913", "d525281cfff6d3a42a30", "a", "proposal"),
    ("045", "Шутка на теннисе", "2854332317", "45597398a4d736aaece3", "b", "proposal"),
    ("049", "Перепалка с Марком", "2842369291", "4d283c07b6409105c31b", "a", "proposal"),
    ("control-1", "Слабый контроль", "2863314107", "7d8b161e355c70da6905", "a", "baseline"),
    ("control-2", "Игровой момент", "2820628406", "6a58211b64201eb74a4e", "b", "proposal"),
]


def dump(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def candidate_trace(candidate, chat_path):
    messages, intervals = load_chat_snapshot(chat_path)
    return rebuild_timing_trace(
        candidate, messages, intervals, float(candidate["vod_duration"]),
        ignore_start=300, ignore_end=0, reaction_weight=4,
        baseline_seconds=180, method="spike",
    )


def known_specs(args):
    root_a, root_b = Path(args.known_a), Path(args.known_b)
    specs = []
    for case_id, title, vod_id, cid, origin, variant in KNOWN:
        root = root_a if origin == "a" else root_b
        row = json.loads((root/"results.json").read_text(encoding="utf-8"))
        previous = next(item for item in row["cases"] if item["case_id"] == case_id)
        specs.append({
            "case_id": case_id, "title": title, "vod_id": vod_id,
            "candidate_id": cid, "cohort": "known_control",
            "candidate_path": str(root_a/case_id/"candidate.input.json"),
            "context_path": str(root_a/case_id/"context.mp4"),
            "context_features_path": str(root_a/case_id/"context.features.json"),
            "baseline_bounds": previous["variants"][variant]["requested_bounds"],
            "baseline_basis": f"previous-{origin}:{variant}",
        })
    return specs


def blind_specs(args):
    if args.selection_file:
        payload = json.loads(Path(args.selection_file).read_text(encoding="utf-8"))
        if payload.get("version") != EXPERIMENT_VERSION:
            raise ValueError("Frozen timing selection has an incompatible version")
        return payload["cases"]
    excluded = {item[3] for item in KNOWN}
    # Also exclude the two development controls generated after the first six.
    excluded.update({"f667afcd0a8a1a8c1465", "7bb45fb256779782dd1a"})
    for selection_path in args.exclude_selection_file or []:
        previous = json.loads(Path(selection_path).read_text(encoding="utf-8"))
        excluded.update(
            item["candidate_id"] for item in previous.get("cases") or []
        )
    if args.candidate_db:
        rows = select_blind_candidates_from_db(
            args.candidate_db, args.count, excluded, args.vod_id,
        )
    elif args.frozen_root:
        rows = select_blind_candidates(
            args.frozen_root, args.count, excluded, args.vod_id,
        )
    else:
        raise ValueError("Blind selection requires --candidate-db or --frozen-root")
    for row in rows:
        row.update(title="Новый кандидат", cohort="blind_new",
                   baseline_bounds=list(preview_bounds(row["candidate"], args.max_duration)),
                   baseline_basis="production_preview_bounds")
    return rows


def copy_with_receipt(source, destination, bounds):
    record = verified_timing(source, *bounds, "video")
    if not record:
        raise ValueError("Source comparison media has no valid exact-timing receipt")
    shutil.copyfile(source, destination)
    copied = dict(record, size=destination.stat().st_size, sha256=file_sha256(destination))
    save_timing(destination, copied)
    return copied


def _download_fragment(item):
    last_error = None
    for _attempt in range(3):
        try:
            response = requests.get(
                item["url"], timeout=(10, 60),
                headers={"User-Agent": "Mozilla/5.0 PeakClip timing audit"},
            )
            response.raise_for_status()
            if not response.content:
                raise ValueError("Empty HLS fragment")
            return response.content
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
    raise ValueError("HLS fragment download failed") from last_error


def download_twitch_context(url, start, end, destination, height=360, workers=6):
    """Download only nearby HLS fragments, then publish an exact measured context."""
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    formats = [
        item for item in info.get("formats") or []
        if str(item.get("protocol", "")).startswith("m3u8")
        and item.get("vcodec") not in {None, "none"}
        and item.get("acodec") not in {None, "none"}
        and float(item.get("height") or 0) <= float(height)
    ]
    if not formats:
        raise ValueError("No bounded Twitch HLS format available")
    chosen_format = max(formats, key=lambda item: (
        float(item.get("height") or 0), float(item.get("tbr") or 0),
    ))
    playlist = requests.get(
        chosen_format["url"], timeout=(10, 30),
        headers={"User-Agent": "Mozilla/5.0 PeakClip timing audit"},
    )
    playlist.raise_for_status()
    segments = parse_hls_media_playlist(playlist.text, chosen_format["url"])
    selected, source_start, source_end = select_hls_fragments(segments, start, end)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hls-context-", dir=destination.parent) as tmp:
        transport = Path(tmp)/"context.ts"
        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
            payloads = list(pool.map(_download_fragment, selected))
        init_payload = (
            _download_fragment({"url": selected[0]["init_url"]})
            if selected[0].get("init_url") else b""
        )
        with transport.open("wb") as output:
            output.write(init_payload)
            for payload in payloads:
                output.write(payload)
        timing = cut_exact_media(
            transport, start, end, destination, kind="video",
            source_start=source_start, height=int(height),
        )
    return {
        "method": "bounded-twitch-hls-fragments",
        "format_height": int(chosen_format.get("height") or 0),
        "fragment_count": len(selected),
        "download_bytes": len(init_payload) + sum(map(len, payloads)),
        "source_bounds": [round(source_start, 3), round(source_end, 3)],
        "timing": timing,
    }


def write_reports(output, manifest, host):
    report = [
        "# Уточнение таймкодов после чатового поиска", "",
        "Алгоритм диагностический: рабочие границы, оценки и модели не изменены.",
        "Оба варианта в каждой паре имеют одинаковую измеренную длину.", "",
        "| Случай | Статус | Старое окно → предложение | Уверенность |",
        "|---|---|---|---|",
    ]
    review_title = (
        "# Контрольная A/B-проверка таймкодов"
        if manifest.get("cohort") == "known"
        else "# Слепая A/B-проверка таймкодов"
    )
    review = [
        review_title, "",
        "Для каждого изменённого случая выбери A, B, одинаково или оба плохие.",
        "Отдельно отметь: потеря подводки, отсутствие события, оборванная концовка, лишнее время.",
        "Буквы не показывают, где старый, а где новый алгоритм.", "",
    ]
    template = {"schema_version": 1, "experiment": EXPERIMENT_VERSION,
                "allowed_errors": list(ERROR_CATEGORIES), "cases": []}
    for row in manifest["cases"]:
        if row.get("status") != "ready_for_review":
            report.append(f"| {row['case_id']} | {row.get('status')} | — | — |")
            continue
        proposal = row["timing_proposal"]
        old = row["variants"]["baseline"]["requested_bounds"]
        new = row["variants"]["new"]["requested_bounds"]
        report.append(
            f"| {row['case_id']} | {'изменён' if row['changed'] else 'без изменения'} "
            f"| {old[0]:.1f}–{old[1]:.1f} → {new[0]:.1f}–{new[1]:.1f} "
            f"| {proposal['timing_confidence']} |"
        )
        if not row["changed"]:
            continue
        order = ["baseline", "new"]
        if hashlib.sha256(f"{EXPERIMENT_VERSION}:{row['case_id']}".encode()).digest()[0] % 2:
            order.reverse()
        row["review_mapping"] = dict(zip("AB", order))
        review += [f"## {row['case_id']}: {row['title']}", ""]
        for letter, variant in zip("AB", order):
            review.append(f"- [{letter}: полный клип]({(host/row['variants'][variant]['file']).as_posix()})")
        review += [f"- [Контекст]({(host/row['context_file']).as_posix()})", ""]
        template["cases"].append({
            "case_id": row["case_id"], "cohort": row["cohort"],
            "choice": None, "preferred": None, "new_errors": [],
            "important_event_lost": None,
            "note": "",
        })
    dump(output/"results.json", manifest)
    dump(output/"review-template.json", template)
    (output/"REPORT_RU.md").write_text("\n".join(report), encoding="utf-8")
    (output/"REVIEW_RU.md").write_text("\n".join(review), encoding="utf-8")


def run(args):
    output = Path(args.output_dir).resolve()
    output.mkdir(parents=True, exist_ok=False)
    chat_root = Path(args.chat_cache_root)
    fallback_chat_root = Path(args.fallback_chat_cache_root) if args.fallback_chat_cache_root else None
    specs = known_specs(args) if args.cohort == "known" else blind_specs(args)
    # Freeze all case IDs before reading any new context or computing proposals.
    source_files = [
        Path(__file__),
        Path(__file__).resolve().parents[1]/"src"/"analyzer.py",
        Path(__file__).resolve().parents[1]/"src"/"timing_refinement.py",
        Path(__file__).resolve().parents[1]/"src"/"timing_experiment.py",
    ]
    manifest = {
        "version": EXPERIMENT_VERSION,
        "timing_proposal_version": TIMING_PROPOSAL_VERSION,
        "timing_trace_version": TIMING_TRACE_VERSION,
        "cohort": args.cohort, "planned_count": len(specs),
        "selection_frozen_before_media": True,
        "same_duration_variants": True,
        "max_duration": args.max_duration,
        "parameters": {
            "chat_trace_stride_seconds": 5,
            "chat_delay_options_seconds": list(DELAY_OPTIONS),
            "reaction_weight": 4,
            "baseline_seconds": 180,
            "chat_scoring_method": "spike",
        },
        "source_sha256": {
            path.name: file_sha256(path) for path in source_files
        },
        "selection_file_sha256": (
            file_sha256(Path(args.selection_file)) if args.selection_file else None
        ),
        "excluded_selection_sha256": [
            file_sha256(Path(path)) for path in args.exclude_selection_file or []
        ],
        "models_trained_or_activated": False,
        "working_output_changed": False,
        "planned_cases": [
            {key: row[key] for key in ("case_id", "vod_id", "candidate_id", "cohort")}
            for row in specs
        ],
        "cases": [],
    }
    dump(output/"results.json", manifest)
    if args.cohort == "blind":
        dump(output/"selection.json", {"version": EXPERIMENT_VERSION, "cases": specs})
    if args.freeze_only:
        (output/"REPORT_RU.md").write_text(
            "# Замороженная слепая выборка\n\n"
            f"До просмотра нового медиа зафиксировано кандидатов: {len(specs)}.\n"
            "Для запуска передай selection.json через --selection-file.\n",
            encoding="utf-8",
        )
        print(output/"selection.json", flush=True)
        return
    host = Path(args.host_output_root)

    for spec in specs:
        started = time.monotonic()
        folder = output/spec["case_id"]
        folder.mkdir()
        row = {key: spec[key] for key in
               ("case_id", "title", "vod_id", "candidate_id", "cohort", "baseline_basis")}
        stage = "input"
        print(f"[{row['case_id']}] loading frozen inputs", flush=True)
        try:
            if args.cohort == "known":
                candidate = json.loads(Path(spec["candidate_path"]).read_text(encoding="utf-8"))
                context = json.loads(Path(spec["context_features_path"]).read_text(encoding="utf-8"))
                context_path = Path(spec["context_path"])
            elif args.reuse_context_root:
                reuse_folder = Path(args.reuse_context_root)/spec["case_id"]
                candidate = spec["candidate"]
                context = json.loads(
                    (reuse_folder/"context.features.json").read_text(encoding="utf-8")
                )
                context_path = reuse_folder/"context.mp4"
                row["context_reused_from_sha256"] = file_sha256(context_path)
            else:
                candidate = spec["candidate"]
                context = None
                context_path = folder/"context.mp4"

            baseline = tuple(map(float, spec["baseline_bounds"]))
            candidate = dict(candidate, timing_baseline={
                "start": baseline[0], "end": baseline[1],
                "source": spec["baseline_basis"],
            })

            stage = "chat_trace"
            chat_path = chat_root/f"chat_{row['vod_id']}.json"
            if not chat_path.exists() and fallback_chat_root is not None:
                chat_path = fallback_chat_root/f"chat_{row['vod_id']}.json"
            trace = candidate_trace(candidate, chat_path)
            candidate = dict(candidate, timing_trace=trace)
            dump(folder/"candidate.input.json", candidate)
            row["chat_snapshot_sha256"] = file_sha256(chat_path)

            max_duration = baseline[1]-baseline[0]
            required = timing_context_bounds(candidate, max_duration)
            if context is None:
                stage = "download_context"
                url = f"https://www.twitch.tv/videos/{row['vod_id']}"
                row["context_download"] = download_twitch_context(
                    url, *required, context_path, height=args.video_height,
                    workers=args.fragment_workers,
                )
                stage = "asr"
                cache = CandidateMediaCache(
                    url, row["vod_id"], model_size="base",
                    cache_root=str(folder/"media"),
                )
                context = cache.enrich(
                    candidate, media_path=str(context_path), bounds=required,
                    max_duration=max_duration,
                )
            else:
                context = dict(
                    context, timing_trace=trace,
                    timing_baseline=candidate["timing_baseline"],
                )
                context = attach_timing_diagnostic(context, max_duration=max_duration)

            stage = "propose"
            loaded = context["analysis_window"]
            loaded_bounds = (float(loaded["start"]), float(loaded["end"]))
            if not verified_timing(context_path, *loaded_bounds, "video"):
                raise ValueError("Context video failed exact timing verification")
            proposal = context.get("timing_proposal")
            if not proposal:
                raise ValueError("Timing proposal was not attached")
            preferred = (proposal["start"], proposal["end"])
            baseline, new = same_duration_bounds(baseline, preferred, loaded_bounds)
            changed = any(abs(a-b) >= .5 for a, b in zip(baseline, new))
            if not changed:
                # A sub-half-second numerical difference is intentionally the
                # same variant. Keep the exact baseline receipt and requested
                # bounds identical so the audit cannot claim a phantom shift.
                new = baseline
            row.update(
                status="ready_for_review", changed=changed,
                timing_trace=trace, timing_proposal=proposal,
                required_context=list(required), loaded_context=list(loaded_bounds),
                context_file=str((folder/"context.mp4").relative_to(output)).replace("\\", "/"),
                context_sha256=file_sha256(context_path), variants={},
            )
            dump(folder/"context.features.json", context)
            if args.diagnostics_only:
                row["status"] = "diagnostic_only"
                row["variants"] = {
                    "baseline": {"requested_bounds": list(baseline)},
                    "new": {"requested_bounds": list(new)},
                }
            else:
                local_context = folder/"context.mp4"
                if context_path.resolve() != local_context.resolve():
                    copy_with_receipt(context_path, local_context, loaded_bounds)
                    context_path = local_context

                stage = "render"
                for name, bounds in (("baseline", baseline), ("new", new)):
                    path = folder/f"{name}.mp4"
                    if name == "new" and not changed:
                        timing = copy_with_receipt(folder/"baseline.mp4", path, baseline)
                    else:
                        timing = cut_exact_media(
                            context_path, *bounds, path, kind="video",
                            source_start=loaded_bounds[0],
                        )
                    row["variants"][name] = {
                        "file": path.relative_to(output).as_posix(),
                        "requested_bounds": list(bounds), "timing": timing,
                    }
        except Exception as exc:
            row.update(status="unavailable", error_stage=stage,
                       error_type=type(exc).__name__)
            print(f"[{row['case_id']}] unavailable at {stage}: {type(exc).__name__}", flush=True)
        row["elapsed_seconds"] = round(time.monotonic()-started, 2)
        manifest["cases"].append(row)
        dump(folder/"result.json", row)
        write_reports(output, manifest, host)
    print(output/"REVIEW_RU.md", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", choices=("known", "blind"), required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--host-output-root", required=True)
    parser.add_argument("--chat-cache-root", required=True)
    parser.add_argument("--fallback-chat-cache-root")
    parser.add_argument("--known-a")
    parser.add_argument("--known-b")
    parser.add_argument("--frozen-root")
    parser.add_argument("--candidate-db")
    parser.add_argument("--vod-id", action="append", default=[])
    parser.add_argument("--exclude-selection-file", action="append", default=[])
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--max-duration", type=float, default=40)
    parser.add_argument("--video-height", type=int, default=360)
    parser.add_argument("--fragment-workers", type=int, default=6)
    parser.add_argument("--diagnostics-only", action="store_true")
    parser.add_argument("--selection-file")
    parser.add_argument("--reuse-context-root")
    parser.add_argument("--freeze-only", action="store_true")
    run(parser.parse_args())
