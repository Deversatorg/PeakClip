"""Isolated old/new boundary comparison, using no database and no ranking model.

The first four cases are known regressions; two fixed additional cases are
controls not used to design the boundary rule. They are not a fresh quality
benchmark. Source clip alignment is used only for evaluation, never selection.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from boundary_experiment import BOUNDARY_EXPERIMENT_VERSION, context_bounds, propose_bounds
from candidate_media import CandidateMediaCache
from media_timing import TIMING_VERSION, cut_exact_media, download_exact_media, file_sha256
from training import preview_bounds

CASES = [
    ("031", "Наташа", "2861625404", "712d40771fc539b8eb25", "seven", "regression"),
    ("043", "Приход гостей", "2865095913", "d525281cfff6d3a42a30", "seven", "regression"),
    ("045", "Шутка на теннисе", "2854332317", "45597398a4d736aaece3", "seven", "regression"),
    ("049", "Перепалка с Марком", "2842369291", "4d283c07b6409105c31b", "seven", "regression"),
    ("control-1", "Дополнительный момент 1", "2863314107", "7d8b161e355c70da6905", "frozen", "control"),
    ("control-2", "Дополнительный момент 2", "2820628406", "6a58211b64201eb74a4e", "frozen", "control"),
]


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def coverage(bounds, reference):
    start, end = reference["start"], reference["start"] + reference["duration"]
    overlap = max(0, min(bounds[1], end) - max(bounds[0], start))
    return {"seconds": round(overlap, 3), "fraction": round(overlap/(end-start), 4),
            "note": "Temporal source coverage, NOT a semantic quality score"}


def run(args):
    output = Path(args.output_dir).resolve()
    output.mkdir(parents=True, exist_ok=False)
    seven, frozen = Path(args.seven_root), Path(args.frozen_root)
    alignment = json.loads((seven/"alignment/results.json").read_text(encoding="utf-8"))
    selected = [case for case in CASES if not args.cases or case[0] in args.cases]
    if not selected:
        raise ValueError("No matching cases")
    manifest = {"timing_version": TIMING_VERSION, "boundary_version": BOUNDARY_EXPERIMENT_VERSION,
                "asr_model": "base", "language": None, "max_duration": 40,
                "context_limit": 90, "models_trained_or_activated": False,
                "selection": "four known regressions + two preselected fifth-chat-candidate controls",
                "source_alignment_sha256": file_sha256(seven/"alignment/results.json"), "cases": []}
    for case_id, title, vod, cid, origin, cohort in selected:
        started = time.monotonic()
        folder = output/case_id
        folder.mkdir()
        candidate_file = (seven/"ml"/vod/"enriched_40.json" if origin == "seven"
                          else frozen/"vods"/vod/"enriched_40.json")
        candidates = json.loads(candidate_file.read_text(encoding="utf-8"))
        candidate = next(item for item in candidates if item["candidate_id"] == cid)
        row = {"case_id": case_id, "title": title, "vod_id": vod, "candidate_id": cid,
               "cohort": cohort, "candidate_file_sha256": file_sha256(candidate_file)}
        write_json(folder/"candidate.input.json", candidate)
        print(f"[{case_id}] {title}: loading wider exact context", flush=True)
        try:
            old = preview_bounds(candidate, max_duration=40)
            context_start, context_end = context_bounds(candidate)
            # One network video extraction per case; both comparison clips and
            # the speech context are derived locally from this verified file.
            context_path = folder/"context.mp4"
            receipt = download_exact_media(f"https://www.twitch.tv/videos/{vod}",
                                          context_start, context_end, context_path, kind="video")
            media = CandidateMediaCache(f"https://www.twitch.tv/videos/{vod}", vod,
                                        model_size="base", cache_root=str(folder/"media"))
            context = media.enrich(candidate, media_path=str(context_path), bounds=(context_start, context_end))
            if context["media_status"] not in {"ok", "no_speech"}:
                raise ValueError("Measured context unavailable: " + context["media_status"])
            write_json(folder/"context.features.json", context)
            proposal = propose_bounds(candidate, context)
            new = (proposal["start"], proposal["end"])
            row.update(context={"start": context_start, "end": context_end, "timing": receipt},
                       proposal=proposal, variants={})
            print(f"[{case_id}] baseline={old}; proposal={new}; risks={proposal['risks']}", flush=True)
            for variant, bounds in [("baseline", old), ("proposal", new)]:
                variant_path = folder/f"{variant}.mp4"
                timing = cut_exact_media(context_path, *bounds, variant_path,
                                         kind="video", source_start=context_start)
                actual_bounds = (bounds[0], bounds[0]+timing["duration"])
                item = {"file": str(variant_path.relative_to(output)), "requested_bounds": bounds,
                        "measured_bounds": actual_bounds, "timing": timing}
                # Evaluation data enter only AFTER the proposal and rendering.
                reference = alignment["sources"].get("buster-"+case_id)
                if reference:
                    item["reference_coverage"] = coverage(actual_bounds, reference)
                row["variants"][variant] = item
            row["status"] = "ready_for_review"
        except Exception as exc:
            # Avoid serializing downloader commands (which can contain signed URLs).
            row.update(status="unavailable", error_type=type(exc).__name__)
            print(f"[{case_id}] unavailable: {type(exc).__name__}", flush=True)
        row["elapsed_seconds"] = round(time.monotonic()-started, 2)
        write_json(folder/"result.json", row)
        manifest["cases"].append(row)
        write_json(output/"results.json", manifest)

    host = Path(args.host_output_root) if args.host_output_root else output
    review = ["# Сравнение границ: A/B", "",
              "Посмотри полные версии. Для каждого момента: A / B / одинаково / оба плохие.",
              "Важно: понятна ли подводка, сохранена ли развязка, сколько лишнего времени?",
              "При необходимости открой контекст. Буква не обозначает старый или новый вариант.", ""]
    summary = ["# Эксперимент времени и границ", "",
               "Рабочий сервис, модели и оценки не изменены. Правило новых границ не включено в выдачу.",
               "Измеренное покрытие публичного клипа — только диагностика времени, не оценка качества.", "",
               "| Момент | Статус | Старое → новое покрытие источника | Время обработки |",
               "|---|---|---|---|"]
    for row in manifest["cases"]:
        if row["status"] != "ready_for_review":
            summary.append(f"| {row['title']} | Данных недостаточно ({row['error_type']}) | — | {row['elapsed_seconds']} с |")
            continue
        variants = row["variants"]
        metrics = [variants[name].get("reference_coverage", {}).get("fraction") for name in ("baseline", "proposal")]
        metric_text = " → ".join(f"{value:.0%}" for value in metrics) if all(v is not None for v in metrics) else "контроль без эталона"
        summary.append(f"| {row['title']} | Нужна проверка A/B | {metric_text} | {row['elapsed_seconds']} с |")
        order = ["baseline", "proposal"]
        if hashlib.sha256(row["case_id"].encode()).digest()[0] % 2:
            order.reverse()
        review += [f"## {row['case_id']}: {row['title']}", ""]
        for letter, variant in zip("AB", order):
            path = host/variants[variant]["file"]
            review.append(f"- [{letter}: полный клип]({path.as_posix()})")
        review += [f"- [Контекст]({(host/row['case_id']/'context.mp4').as_posix()})", ""]
        row["review_mapping"] = dict(zip("AB", order))
    write_json(output/"results.json", manifest)
    (output/"REVIEW_RU.md").write_text("\n".join(review), encoding="utf-8")
    (output/"REPORT_RU.md").write_text("\n".join(summary), encoding="utf-8")
    print(str(output/"REPORT_RU.md"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seven-root", required=True)
    parser.add_argument("--frozen-root", required=True)
    parser.add_argument("--output-dir", required=True, help="New isolated directory; never overwritten")
    parser.add_argument("--host-output-root", help="Host path for desktop Markdown links when running in Docker")
    parser.add_argument("--cases", nargs="*")
    run(parser.parse_args())
