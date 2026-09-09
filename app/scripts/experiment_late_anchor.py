"""Offline late-anchor audit on all eight frozen boundary contexts; no downloads."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import wave
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"src"))
from boundary_shift import locate, VERSION, PARAMETERS
from media_timing import verified_timing, cut_exact_media, file_sha256


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run(args):
    source, output = Path(args.source_root), Path(args.output_dir)
    previous = json.loads((source/"results.json").read_text(encoding="utf-8"))
    output.mkdir(parents=True, exist_ok=False)
    manifest = {"version": VERSION, "parameters": PARAMETERS,
        "source_manifest_sha256": file_sha256(source/"results.json"),
        "code_sha256": file_sha256(ROOT/"src/boundary_shift.py"),
        "planned_cases": [r["case_id"] for r in previous["cases"]],
        "scope": "development case + seven saved controls; not a fresh generalization benchmark",
        "cases": []}
    dump(output/"results.json", manifest)
    for old in previous["cases"]:
        cid = old["case_id"]
        row = {"case_id": cid, "title": old["title"], "status": "unavailable"}
        folder = output/cid
        folder.mkdir()
        try:
            candidate = json.loads((source/cid/"candidate.input.json").read_text(encoding="utf-8"))
            context = json.loads((source/cid/"context.features.json").read_text(encoding="utf-8"))
            audio = Path(context["audio_cache"])
            if str(audio).startswith("/app/"):
                audio = ROOT/str(audio)[5:]
            if not audio.resolve().is_relative_to((ROOT/"output").resolve()):
                raise ValueError("Audio must belong to saved experiment output")
            window = context["analysis_window"]
            if not verified_timing(audio, window["start"], window["end"], "audio"):
                raise ValueError("Audio receipt does not match")
            with wave.open(str(audio)) as handle:
                samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16).astype(np.float64)/32768
                rate = handle.getframerate()
            decision = locate(candidate, context, old["proposal"]["baseline"], samples, rate)
            row.update(status="diagnosed", decision=decision, audio_sha256=file_sha256(audio),
                candidate_sha256=file_sha256(source/cid/"candidate.input.json"),
                context_sha256=file_sha256(source/cid/"context.features.json"))
            print(cid, decision["status"], decision["signals"], flush=True)
            if decision["shift"]:
                shift = decision["shift"]
                context_path = ROOT/"output"/"boundaries-20260908-a"/cid/"context.mp4"
                if not context_path.exists():
                    context_path = source/cid/"context.mp4"
                if not verified_timing(context_path, window["start"], window["end"], "video"):
                    raise ValueError("Video context receipt does not match")
                comparison = old["variants"]["comparison"]
                comparison_path = source/comparison["file"]
                if not verified_timing(comparison_path, *comparison["requested_bounds"], "video"):
                    raise ValueError("Comparison receipt does not match")
                shutil.copyfile(comparison_path, folder/"comparison.mp4")
                shutil.copyfile(str(comparison_path)+".timing.json", folder/"comparison.mp4.timing.json")
                timing = cut_exact_media(context_path, shift["start"], shift["end"], folder/"proposal.mp4",
                                         kind="video", source_start=window["start"])
                row["variants"] = {
                    "comparison": dict(comparison, file=f"{cid}/comparison.mp4"),
                    "proposal": {"file": f"{cid}/proposal.mp4", "requested_bounds": [shift["start"], shift["end"]], "timing": timing}}
                row.update(status="ready_for_review", review_mapping={"A": "comparison", "B": "proposal"})
        except Exception as exc:
            row.update(status="unavailable", error_type=type(exc).__name__)
            print(cid, type(exc).__name__, flush=True)
        manifest["cases"].append(row)
        dump(folder/"result.json", row)
        dump(output/"results.json", manifest)
    report = ["# Поиск позднего события внутри кандидата", "",
              "Гипотеза: возврат речи после ≥10 с без распознанной речи + усиление звука ≥3 дБ.",
              "Отсутствие распознанной речи не равно тишине; музыка и ошибки ASR могут давать ложные сигналы.",
              "Правило не определяет смысл события и не включено в сервис.", "",
              "| Случай | Статус | Диагностика |", "|---|---|---|"]
    review = ["# Проверка сдвига", "", "A — прежний вариант сравнения, B — новое окно. Оцени наличие события, начало и конец.", ""]
    for row in manifest["cases"]:
        decision = row.get("decision", {})
        report.append(f"| {row['case_id']} | {decision.get('status', row['status'])} | {decision.get('signals', row.get('error_type', ''))} |")
        if row["status"] == "ready_for_review":
            review += [f"## {row['case_id']}: {row['title']}", ""]
            for letter, variant in row["review_mapping"].items():
                review.append(f"- [{letter}: полный клип]({(Path(args.host_output_root)/row['variants'][variant]['file']).as_posix()})")
    (output/"REPORT_RU.md").write_text("\n".join(report), encoding="utf-8")
    (output/"REVIEW_RU.md").write_text("\n".join(review), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source-root", "output-dir", "host-output-root"):
        parser.add_argument("--"+name, required=True)
    run(parser.parse_args())
