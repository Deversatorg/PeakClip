"""Resolve completed blind timing reviews and calculate the fixed gate."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from timing_experiment import resolve_review_choices, review_metrics


def run(args):
    results_path, reviews_path = map(Path, (args.results, args.reviews))
    results = json.loads(results_path.read_text(encoding="utf-8"))
    review_payload = json.loads(reviews_path.read_text(encoding="utf-8"))
    resolved = resolve_review_choices(results["cases"], review_payload["cases"])
    metrics = review_metrics(results["cases"], resolved)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    (output/"resolved-reviews.json").write_text(
        json.dumps({"cases": resolved}, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    (output/"metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    decision = "Порог принят" if metrics["accepted"] else "Порог не принят"
    better = "—" if metrics["better_rate"] is None else f"{metrics['better_rate']:.1%}"
    worse = "—" if metrics["worse_rate"] is None else f"{metrics['worse_rate']:.1%}"
    report = (
        "# Итог A/B таймкодов\n\n"
        f"{decision}. Проверено изменённых случаев: {metrics['reviewed']}/{metrics['changed']}.\n\n"
        f"Новый лучше: {better}; хуже: {worse}; "
        f"потеряно важных контрольных событий: {metrics['known_important_events_lost']}.\n"
    )
    (output/"REPORT_RU.md").write_text(report, encoding="utf-8")
    print(output/"REPORT_RU.md", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", required=True)
    parser.add_argument("--reviews", required=True)
    parser.add_argument("--output", required=True)
    run(parser.parse_args())
