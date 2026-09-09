"""Full-pool graded ranking metrics for blind local reviews."""
from __future__ import annotations

import math
from collections import Counter, defaultdict

from reranker import HeuristicReranker

LABEL_GAIN = (0.0, 1.0, 3.0, 7.0)


def _dcg(values, k):
    return sum(
        LABEL_GAIN[int(value)] / math.log2(index + 2)
        for index, value in enumerate(values[:k])
    )


def ranking_metrics(annotation_by_id, ordered_ids):
    graded_ids = [
        candidate_id for candidate_id in ordered_ids
        if candidate_id in annotation_by_id
        and annotation_by_id[candidate_id]["review_status"] == "graded"
    ]
    grades = [int(annotation_by_id[candidate_id]["relevance"]) for candidate_id in graded_ids]
    ideal = sorted(grades, reverse=True)
    strong_ids = {
        candidate_id for candidate_id, annotation in annotation_by_id.items()
        if annotation["review_status"] == "graded"
        and int(annotation["relevance"]) >= 2
    }
    viral_ids = {
        candidate_id for candidate_id, annotation in annotation_by_id.items()
        if annotation.get("known_viral")
    }
    top10 = graded_ids[:10]
    strong_hits = len(strong_ids & set(top10))
    viral_hits = len(viral_ids & set(top10))
    first_strong = next(
        (index + 1 for index, candidate_id in enumerate(graded_ids)
         if candidate_id in strong_ids),
        None,
    )
    return {
        "graded_count": len(graded_ids),
        "ndcg_at_5": _dcg(grades, 5) / _dcg(ideal, 5) if _dcg(ideal, 5) else 0.0,
        "ndcg_at_10": _dcg(grades, 10) / _dcg(ideal, 10) if _dcg(ideal, 10) else 0.0,
        "precision_at_10_strong": strong_hits / max(1, min(10, len(graded_ids))),
        "recall_at_10_strong": strong_hits / len(strong_ids) if strong_ids else 0.0,
        "mrr_strong": 1.0 / first_strong if first_strong else 0.0,
        "recall_at_10_known_viral": viral_hits / len(viral_ids) if viral_ids else None,
        "top_10_ids": top10,
        "strong_top_10_ids": [candidate_id for candidate_id in top10 if candidate_id in strong_ids],
        "known_viral_top_10_ids": [candidate_id for candidate_id in top10 if candidate_id in viral_ids],
    }


def build_review_report(store, run_id):
    session = store.review_session(run_id, reveal=True)
    if not session or not session["submitted"]:
        return None
    candidates = store.run_candidates(run_id)
    annotations = store.annotations(run_id)
    annotation_by_id = {item["candidate_id"]: item for item in annotations}
    baseline_ids = [
        item["candidate_id"] for item in sorted(
            candidates, key=lambda item: item.get("baseline_rank") or 10 ** 9,
        )
    ]
    model_ids = [
        item["candidate_id"] for item in sorted(
            candidates, key=lambda item: item.get("ml_rank") or 10 ** 9,
        )
    ]
    heuristic_ids = [
        item["candidate_id"] for item in sorted(
            candidates, key=HeuristicReranker.score, reverse=True,
        )
    ]
    metrics = {
        "baseline": ranking_metrics(annotation_by_id, baseline_ids),
        "heuristic": ranking_metrics(annotation_by_id, heuristic_ids),
        "ml": ranking_metrics(annotation_by_id, model_ids),
    }
    baseline_strong = set(metrics["baseline"]["strong_top_10_ids"])
    model_strong = set(metrics["ml"]["strong_top_10_ids"])
    baseline_top = set(metrics["baseline"]["top_10_ids"])
    model_top = set(metrics["ml"]["top_10_ids"])
    type_grades = defaultdict(list)
    issue_counts = Counter()
    grade_counts = Counter()
    invalid_count = 0
    for annotation in annotations:
        if annotation["review_status"] == "invalid":
            invalid_count += 1
        else:
            grade_counts[int(annotation["relevance"])] += 1
            for moment_type in annotation["moment_types"]:
                type_grades[moment_type].append(int(annotation["relevance"]))
        issue_counts.update(annotation["issue_tags"])
    manual = store.manual_moments(run_id)
    manual_strong = [item for item in manual if int(item["relevance"]) >= 2]
    matched = [item for item in manual_strong if item.get("matched_candidate_id")]
    candidate_by_id = {item["candidate_id"]: item for item in candidates}
    ranking_misses = []
    for item in matched:
        candidate = candidate_by_id.get(item["matched_candidate_id"], {})
        baseline_rank = candidate.get("baseline_rank")
        ml_rank = candidate.get("ml_rank")
        if (baseline_rank or 10 ** 9) > 10 or (ml_rank or 10 ** 9) > 10:
            ranking_misses.append({
                "manual_moment_id": item["id"],
                "candidate_id": item["matched_candidate_id"],
                "baseline_rank": baseline_rank, "ml_rank": ml_rank,
            })
    comparison = session.get("comparison") or {}
    mapping = comparison.get("mapping", {})
    preferred_algorithm = (
        "tie" if session["overall_choice"] == "tie"
        else mapping.get(session["overall_choice"], "unknown")
    )
    disagreements = []
    for candidate_id in baseline_top ^ model_top:
        annotation = annotation_by_id.get(candidate_id, {})
        candidate = candidate_by_id.get(candidate_id, {})
        disagreements.append({
            "candidate_id": candidate_id,
            "favored_by": "baseline" if candidate_id in baseline_top else "ml",
            "relevance": annotation.get("relevance"),
            "review_status": annotation.get("review_status"),
            "known_viral": bool(annotation.get("known_viral")),
            "baseline_rank": candidate.get("baseline_rank"),
            "ml_rank": candidate.get("ml_rank"),
        })
    disagreements.sort(key=lambda item: (
        -int(item["known_viral"]),
        -(item["relevance"] if item["relevance"] is not None else -1),
        -abs((item["baseline_rank"] or 41) - (item["ml_rank"] or 41)),
        item["candidate_id"],
    ))
    return {
        "schema_version": 1,
        "run_id": run_id,
        "grade_counts": {str(key): value for key, value in sorted(grade_counts.items())},
        "invalid_count": invalid_count,
        "known_viral_count": sum(item.get("known_viral", False) for item in annotations),
        "metrics": metrics,
        "preferred_set": session["overall_choice"],
        "preferred_algorithm": preferred_algorithm,
        "strong_only_baseline": sorted(baseline_strong - model_strong),
        "strong_only_ml": sorted(model_strong - baseline_strong),
        "key_disagreements": disagreements[:6],
        "moment_types": {
            key: {"count": len(values), "mean_relevance": sum(values) / len(values)}
            for key, values in sorted(type_grades.items())
        },
        "issue_tags": dict(sorted(issue_counts.items())),
        "generator_recall": (
            len(matched) / len(manual_strong) if manual_strong else None
        ),
        "candidate_misses": [
            item["id"] for item in manual_strong if not item.get("matched_candidate_id")
        ],
        "ranking_misses": ranking_misses,
    }


def build_validation_summary(store):
    """Aggregate the latest submitted blind review for every validation VOD."""
    with store.connect() as db:
        rows = db.execute(
            """SELECT s.run_id, r.vod_id, s.updated_at
               FROM review_sessions s
               JOIN candidate_runs r ON r.run_id=s.run_id
               WHERE s.submitted=1 AND s.label_source='validation'
               ORDER BY s.updated_at"""
        ).fetchall()
    latest = {str(row["vod_id"]): row["run_id"] for row in rows}
    reports = {
        vod_id: build_review_report(store, run_id)
        for vod_id, run_id in sorted(latest.items())
    }
    metric_names = (
        "ndcg_at_5", "ndcg_at_10", "precision_at_10_strong",
        "recall_at_10_strong", "mrr_strong", "recall_at_10_known_viral",
    )
    macro = {}
    for method in ("baseline", "heuristic", "ml"):
        macro[method] = {}
        for metric in metric_names:
            values = [
                report["metrics"][method][metric] for report in reports.values()
                if report and report["metrics"][method][metric] is not None
            ]
            macro[method][metric] = sum(values) / len(values) if values else None
    losses = {
        vod_id: report["metrics"]["ml"]["ndcg_at_10"]
        - report["metrics"]["baseline"]["ndcg_at_10"]
        for vod_id, report in reports.items() if report
    }
    outcomes = Counter(
        report["preferred_algorithm"] for report in reports.values() if report
    )
    return {
        "schema_version": 1, "validation_vod_count": len(reports),
        "complete_for_v3": len(reports) >= 3,
        "vod_run_ids": latest, "per_vod": reports, "macro": macro,
        "ab": dict(sorted(outcomes.items())),
        "worst_ml_ndcg_at_10_delta": min(losses.values()) if losses else None,
        "candidate_miss_count": sum(
            len(report["candidate_misses"]) for report in reports.values() if report
        ),
        "ranking_miss_count": sum(
            len(report["ranking_misses"]) for report in reports.values() if report
        ),
    }
