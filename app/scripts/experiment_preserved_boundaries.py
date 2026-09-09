"""Replay six reviewed cases locally, then two fixed new control moments.

Human preference chooses the comparison clip AFTER generating the proposal;
neither grades nor preference nor reference timestamps are proposal inputs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from boundary_preserve import VERSION, PARAMETERS, propose
from boundary_experiment import context_bounds
from candidate_media import CandidateMediaCache
from media_timing import cut_exact_media, download_exact_media, file_sha256, verified_timing
from training import preview_bounds

CONTROLS = [
    ("control-3", "2862465156", "f667afcd0a8a1a8c1465"),
    ("control-4", "2847839882", "7bb45fb256779782dd1a"),
]


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def copy_verified(source, target, bounds):
    if not verified_timing(source, *bounds, "video"):
        raise ValueError("Comparison video failed timing/hash validation")
    shutil.copyfile(source, target)
    shutil.copyfile(str(source)+".timing.json", str(target)+".timing.json")
    return verified_timing(target, *bounds, "video")


def write_reports(output, manifest, host):
    review = ["# Границы: второй эксперимент", "",
              "Сравни полные A/B: что лучше сохраняет подводку, событие и развязку?",
              "В известных случаях сравнение — с ранее выбранным тобой вариантом, а не всегда со старым алгоритмом.",
              "Контроль 1 не просим оценивать повторно: он уже отмечен как слабый кандидат.", ""]
    report = ["# Сохранение начала и отдельное продление конца", "",
              "Это эксперимент, не изменение сервиса. Речевые паузы не подтверждают смысловую связь событий.",
              "Выбор пользователя используется только для сравнения, не при вычислении новых границ.", "",
              "| Случай | Исходное окно → предложение | Статус/риски |", "|---|---|---|"]
    for row in manifest["cases"]:
        if row["status"] != "ready_for_review":
            report.append(f"| {row['case_id']} | — | {row['status']}: {row.get('error_type', '')} |")
            continue
        p = row["proposal"]
        report.append(f"| {row['case_id']} | {p['baseline']} → {p['start']}–{p['end']} | {', '.join(p['risks']) or 'нет технических флагов; качество не подтверждено'} |")
        if row["case_id"] == "control-1":
            continue
        if row["same_as_comparison"]:
            review += [f"## {row['case_id']}: {row['title']}", "", "Границы совпали с прошлым выбором — повторное сравнение не нужно.", ""]
            continue
        order = ["comparison", "proposal"]
        if hashlib.sha256((VERSION+row["case_id"]).encode()).digest()[0] % 2:
            order.reverse()
        row["review_mapping"] = dict(zip("AB", order))
        review += [f"## {row['case_id']}: {row['title']}", ""]
        for letter, variant in zip("AB", order):
            path = (host/row["variants"][variant]["file"]).as_posix()
            review.append(f"- [{letter}: полный клип]({path})")
        review += [f"- [Контекст]({row['host_context']})", ""]
    dump(output/"results.json", manifest)
    (output/"REVIEW_RU.md").write_text("\n".join(review), encoding="utf-8")
    (output/"REPORT_RU.md").write_text("\n".join(report), encoding="utf-8")


def run(args):
    previous, frozen, output = map(Path, (args.previous_root, args.frozen_root, args.output_dir))
    old = json.loads((previous/"results.json").read_text(encoding="utf-8"))
    reviews = json.loads((previous/"human-review.json").read_text(encoding="utf-8"))
    preferences = {r["case_id"]: r["preferred_variant"] for r in reviews["cases"]}
    cases = [dict(row, cohort="reviewed_regression") for row in old["cases"]]
    for cid, vod, candidate_id in CONTROLS:
        cases.append({"case_id": cid, "vod_id": vod, "candidate_id": candidate_id,
                      "title": "Новый контроль "+cid[-1], "cohort": "new_control"})
    output.mkdir(parents=True, exist_ok=False)
    source_files = [Path(__file__), Path(__file__).resolve().parents[1]/"src/boundary_preserve.py"]
    manifest = {"version": VERSION, "parameters": PARAMETERS,
                "source_sha256": {p.name: file_sha256(p) for p in source_files},
                "previous_sha256": file_sha256(previous/"results.json"),
                "human_review_sha256": file_sha256(previous/"human-review.json"),
                "selection": "six reviewed cases plus fixed eighth saved candidates from two different VODs",
                "planned_cases": [{k: c[k] for k in ("case_id", "vod_id", "candidate_id", "cohort")} for c in cases],
                "models_or_service_changed": False, "cases": []}
    dump(output/"results.json", manifest)  # Freeze selection before new media inspection.
    host = Path(args.host_output_root)
    for spec in cases:
        cid = spec["case_id"]
        folder = output/cid
        folder.mkdir()
        row = {k: spec[k] for k in ("case_id", "vod_id", "candidate_id", "title", "cohort")}
        started = time.monotonic()
        stage = "load_inputs"
        print(f"[{cid}] {stage}", flush=True)
        try:
            if spec["cohort"] == "reviewed_regression":
                candidate = json.loads((previous/cid/"candidate.input.json").read_text(encoding="utf-8"))
                context = json.loads((previous/cid/"context.features.json").read_text(encoding="utf-8"))
                context_path = previous/cid/"context.mp4"
                row["host_context"] = (Path(args.host_previous_root)/cid/"context.mp4").as_posix()
            else:
                source = frozen/"vods"/spec["vod_id"]/"enriched_40.json"
                candidate = next(c for c in json.loads(source.read_text(encoding="utf-8")) if c["candidate_id"] == spec["candidate_id"])
                row["candidate_source_sha256"] = file_sha256(source)
                dump(folder/"candidate.input.json", candidate)
                bounds = context_bounds(candidate)
                stage = "download_context"
                print(f"[{cid}] downloading new context", flush=True)
                context_path = folder/"context.mp4"
                url = "https://www.twitch.tv/videos/"+spec["vod_id"]
                download_exact_media(url, *bounds, context_path, kind="video")
                stage = "asr"
                cache = CandidateMediaCache(url, spec["vod_id"], model_size="base", cache_root=str(folder/"media"))
                context = cache.enrich(candidate, media_path=str(context_path), bounds=bounds)
                row["host_context"] = (host/cid/"context.mp4").as_posix()
            dump(folder/"candidate.input.json", candidate)
            dump(folder/"context.features.json", context)
            window = context["analysis_window"]
            if not verified_timing(context_path, window["start"], window["end"], "video"):
                raise ValueError("Context file failed timing/hash validation")
            row["context_sha256"] = file_sha256(context_path)
            stage = "propose"
            baseline = preview_bounds(candidate, max_duration=40)
            proposal = propose(candidate, context, baseline)
            row["proposal"] = proposal
            print(f"[{cid}] {baseline} -> {(proposal['start'], proposal['end'])}; {proposal['risks']}", flush=True)
            # User preference enters here, after the proposal is fixed.
            preferred = preferences.get(cid) or "baseline"
            comparison = spec["variants"][preferred]["requested_bounds"] if spec["cohort"] == "reviewed_regression" else baseline
            row["comparison_basis"] = preferred if spec["cohort"] == "reviewed_regression" else "production_bounds"
            proposed = [proposal["start"], proposal["end"]]
            row["same_as_comparison"] = all(abs(a-b)<.001 for a, b in zip(comparison, proposed))
            row["variants"] = {}
            stage = "render"
            for variant, bounds in (("comparison", comparison), ("proposal", proposed)):
                path = folder/(variant+".mp4")
                if variant == "comparison" and spec["cohort"] == "reviewed_regression":
                    timing = copy_verified(previous/spec["variants"][preferred]["file"], path, bounds)
                elif variant == "proposal" and row["same_as_comparison"]:
                    timing = copy_verified(folder/"comparison.mp4", path, bounds)
                else:
                    timing = cut_exact_media(context_path, *bounds, path, kind="video", source_start=window["start"])
                row["variants"][variant] = {"file": path.relative_to(output).as_posix(),
                    "requested_bounds": bounds, "timing": timing}
            row["status"] = "ready_for_review"
        except Exception as exc:
            row.update(status="unavailable", error_type=type(exc).__name__, error_stage=stage)
            print(f"[{cid}] failed at {stage}: {type(exc).__name__}", flush=True)
        row["elapsed_seconds"] = round(time.monotonic()-started, 2)
        manifest["cases"].append(row)
        dump(folder/"result.json", row)
        write_reports(output, manifest, host)
    print(str(output/"REVIEW_RU.md"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previous-root", "frozen-root", "output-dir", "host-output-root", "host-previous-root"):
        parser.add_argument("--"+name, required=True)
    run(parser.parse_args())
