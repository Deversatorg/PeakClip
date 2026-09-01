"""Reproducible grouped evaluation for the experimental Peakclip ranker.

This module deliberately does not integrate the trained model into the live
pipeline. It creates an immutable local dataset snapshot, produces out-of-fold
predictions where an entire VOD is held out, compares baseline/heuristic/ML,
and only then fits a final experimental model on all available labeled VODs.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import uuid
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from config import CACHE_DIR
from storage import PeakclipStore

try:
    import lightgbm as lgb
except ImportError:  # Metrics and dataset validation remain usable without ML extras.
    lgb = None


EXPERIMENT_VERSION = "booster-lgbm-ranker-exp-v1"
PRODUCTION_MIN_LABELS = 500
PRODUCTION_MIN_VODS = 20
EXPERIMENTAL_MIN_LABELS = 50
EXPERIMENTAL_MIN_VODS = 5

# Only information available for a brand-new candidate may be used here.
# Notes, verdicts, boundary corrections and manually assigned reason tags are
# targets/audit data and must never become model inputs.
FEATURE_NAMES = [
    "raw_score",
    "z_score",
    "rank_score",
    "rank_percentile",
    "coverage",
    "local_baseline",
    "unique_chatters",
    "reaction_users",
    "reaction_share",
    "duration",
]

RANKER_PARAMS = {
    "objective": "lambdarank",
    "metric": "ndcg",
    "n_estimators": 120,
    "learning_rate": 0.04,
    "num_leaves": 7,
    "max_depth": 3,
    "min_child_samples": 8,
    "reg_alpha": 0.5,
    "reg_lambda": 2.0,
    "subsample": 0.9,
    "colsample_bytree": 0.9,
    "importance_type": "gain",
    "verbosity": -1,
    "deterministic": True,
    "force_col_wise": True,
    "n_jobs": 1,
}


def _utc_now():
    return datetime.now(timezone.utc)


def _float(value):
    if value is None or value == "":
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_labeled_rows(path, include_comparison=False):
    """Read binary labels; skip remains in the snapshot but not in training."""
    rows = []
    audit = {
        "snapshot_rows": 0,
        "skipped": 0,
        "comparison_excluded": 0,
        "duplicate_labels_replaced": 0,
    }
    latest = {}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            audit["snapshot_rows"] += 1
            if raw.get("label_source") == "comparison" and not include_comparison:
                audit["comparison_excluded"] += 1
                continue
            key = (str(raw.get("vod_id", "")), raw.get("candidate_id", ""))
            if key in latest:
                audit["duplicate_labels_replaced"] += 1
            # export_training_csv is chronological within each label source, so
            # a later review of the same deterministic candidate replaces the
            # earlier answer instead of giving that VOD extra training weight.
            latest[key] = raw

    for raw in latest.values():
        if raw.get("verdict") not in {"approve", "reject"}:
            audit["skipped"] += 1
            continue
        features = {
            name: _float(raw.get(name)) for name in FEATURE_NAMES
        }
        feature_payload = json.loads(raw.get("features_json") or "{}")
        rows.append({
            "run_id": raw.get("run_id", ""),
            "vod_id": str(raw.get("vod_id", "")),
            "candidate_id": raw.get("candidate_id", ""),
            "time": feature_payload.get("time", ""),
            "verdict": raw["verdict"],
            "label": 1 if raw["verdict"] == "approve" else 0,
            "label_source": raw.get("label_source", ""),
            "baseline_rank": int(float(raw.get("baseline_rank") or 9999)),
            "note": raw.get("note", ""),
            "features": features,
        })
    return rows, audit


def write_model_registry(experiment_dir, report, registry_path=None):
    """Write the small pointer used by inference and the comparison UI."""
    ml_root = os.path.dirname(os.path.dirname(experiment_dir))
    registry_path = registry_path or os.path.join(ml_root, "model_registry.json")
    relative_model = os.path.relpath(
        os.path.join(experiment_dir, report["model_path"]),
        os.path.dirname(registry_path),
    )
    registry = {
        "schema_version": 1,
        "active_experiment_id": report["experiment_id"],
        "created_at": report["created_at"],
        "experiment_version": report["experiment_version"],
        "model_path": relative_model.replace(os.sep, "/"),
        "dataset_sha256": report["dataset"]["sha256"],
        "binary_labels": report["dataset"]["binary_labels"],
        "trained_vod_ids": report["dataset"]["vod_ids"],
        "feature_names": report["features"],
        "deployment_eligible": report["deployment_eligible"],
    }
    os.makedirs(os.path.dirname(registry_path), exist_ok=True)
    temporary = f"{registry_path}.{uuid.uuid4().hex}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(registry, handle, ensure_ascii=False, indent=2)
    os.replace(temporary, registry_path)
    return registry_path


def validate_dataset(rows, min_labels, min_vods):
    vods = sorted({row["vod_id"] for row in rows})
    errors = []
    if len(rows) < min_labels:
        errors.append(f"need at least {min_labels} binary labels, found {len(rows)}")
    if len(vods) < min_vods:
        errors.append(f"need at least {min_vods} VODs, found {len(vods)}")
    for vod_id in vods:
        labels = {row["label"] for row in rows if row["vod_id"] == vod_id}
        if labels != {0, 1}:
            errors.append(f"VOD {vod_id} must contain both approve and reject labels")
    for name in FEATURE_NAMES:
        present = sum(not math.isnan(row["features"][name]) for row in rows)
        if present == 0:
            errors.append(f"feature {name} is empty for every row")
    if errors:
        raise ValueError("; ".join(errors))
    return vods


def feature_matrix(rows):
    # Keep feature names attached during both fit and predict. Apart from making
    # model.txt self-describing, this prevents a future column-order refactor
    # from silently feeding the model the wrong values.
    return pd.DataFrame(
        ({name: row["features"][name] for name in FEATURE_NAMES} for row in rows),
        columns=FEATURE_NAMES,
        dtype=np.float64,
    )


def labels(rows):
    return np.asarray([row["label"] for row in rows], dtype=np.int32)


def heuristic_score(row):
    f = row["features"]
    return (
        0.65 * f["rank_percentile"]
        + 0.20 * f["reaction_share"]
        + 0.15 * f["coverage"]
    )


def ranking_metrics(rows, score_key, k=5):
    """Metrics for one VOD. Every supplied row must have a binary label."""
    ordered = sorted(
        rows,
        key=lambda row: (-float(row[score_key]), row["baseline_rank"]),
    )
    top = ordered[:k]
    relevant = sum(row["label"] for row in rows)
    hits = sum(row["label"] for row in top)
    precision = hits / k
    recall = hits / relevant if relevant else 0.0
    dcg = sum(row["label"] / math.log2(index + 2) for index, row in enumerate(top))
    ideal = sum(1 / math.log2(index + 2) for index in range(min(k, relevant)))
    ndcg = dcg / ideal if ideal else 0.0
    first = next((index + 1 for index, row in enumerate(ordered) if row["label"]), None)
    mrr = 1.0 / first if first else 0.0
    return {
        "precision_at_5": precision,
        "recall_at_5": recall,
        "ndcg_at_5": ndcg,
        "mrr": mrr,
        "top_candidate_ids": [row["candidate_id"] for row in top],
    }


def grouped_rows(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["vod_id"]].append(row)
    return dict(groups)


def _fit_ranker(rows, seed):
    if lgb is None:
        raise RuntimeError(
            "LightGBM is not installed. Run: "
            "python -m pip install -r requirements-ml.txt"
        )
    ordered = sorted(rows, key=lambda row: (row["vod_id"], row["baseline_rank"]))
    counts = []
    previous = None
    for row in ordered:
        if row["vod_id"] != previous:
            counts.append(0)
            previous = row["vod_id"]
        counts[-1] += 1
    model = lgb.LGBMRanker(random_state=seed, **RANKER_PARAMS)
    model.fit(
        feature_matrix(ordered),
        labels(ordered),
        group=counts,
        callbacks=[lgb.log_evaluation(period=0)],
    )
    return model


def leave_one_vod_out(rows, seed=42):
    """Predict each VOD with a model that has never seen rows from that VOD."""
    vods = sorted({row["vod_id"] for row in rows})
    predictions = {}
    folds = []
    for fold_index, held_out in enumerate(vods):
        train_rows = [row for row in rows if row["vod_id"] != held_out]
        test_rows = [row for row in rows if row["vod_id"] == held_out]
        model = _fit_ranker(train_rows, seed + fold_index)
        scores = model.predict(feature_matrix(test_rows))
        for row, score in zip(test_rows, scores, strict=True):
            predictions[(row["run_id"], row["candidate_id"])] = float(score)
        folds.append({
            "held_out_vod": held_out,
            "train_vods": sorted({row["vod_id"] for row in train_rows}),
            "train_rows": len(train_rows),
            "test_rows": len(test_rows),
        })
    return predictions, folds


def _method_metrics(rows):
    groups = grouped_rows(rows)
    methods = {
        "baseline": "baseline_score",
        "heuristic": "heuristic_score",
        "ml_oof": "ml_score",
    }
    per_vod = {}
    for vod_id, vod_rows in sorted(groups.items()):
        per_vod[vod_id] = {
            method: ranking_metrics(vod_rows, score_key)
            for method, score_key in methods.items()
        }

    metric_names = ("precision_at_5", "recall_at_5", "ndcg_at_5", "mrr")
    macro = {
        method: {
            metric: float(np.mean([
                per_vod[vod_id][method][metric] for vod_id in per_vod
            ]))
            for metric in metric_names
        }
        for method in methods
    }
    return macro, per_vod


def _bootstrap_delta(per_vod, left, right, metric="ndcg_at_5", seed=42, samples=10000):
    vod_ids = sorted(per_vod)
    deltas = np.asarray([
        per_vod[vod_id][left][metric] - per_vod[vod_id][right][metric]
        for vod_id in vod_ids
    ])
    rng = np.random.default_rng(seed)
    means = np.mean(
        rng.choice(deltas, size=(samples, len(deltas)), replace=True),
        axis=1,
    )
    return {
        "mean_delta": float(np.mean(deltas)),
        "ci95_low": float(np.quantile(means, 0.025)),
        "ci95_high": float(np.quantile(means, 0.975)),
        "vod_wins": int(np.sum(deltas > 1e-12)),
        "vod_ties": int(np.sum(np.abs(deltas) <= 1e-12)),
        "vod_losses": int(np.sum(deltas < -1e-12)),
    }


def _assign_method_ranks(rows, score_key, output_key):
    for vod_rows in grouped_rows(rows).values():
        ordered = sorted(
            vod_rows,
            key=lambda row: (-float(row[score_key]), row["baseline_rank"]),
        )
        for rank, row in enumerate(ordered, 1):
            row[output_key] = rank


def _write_predictions(path, rows):
    fields = [
        "run_id", "vod_id", "candidate_id", "time", "verdict", "label", "note",
        "baseline_rank", "heuristic_rank", "ml_oof_rank",
        "baseline_score", "heuristic_score", "ml_score", *FEATURE_NAMES,
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        ordered = sorted(
            rows,
            key=lambda item: (item["vod_id"], item["baseline_rank"]),
        )
        for row in ordered:
            output = {key: row.get(key) for key in fields if key not in FEATURE_NAMES}
            output.update(row["features"])
            writer.writerow(output)


def _package_versions():
    versions = {"python": platform.python_version()}
    for package in ("lightgbm", "scikit-learn", "numpy", "pandas"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    return versions


def _report_markdown(report):
    lines = [
        "# Peakclip experimental ranker report",
        "",
        f"Experiment: `{report['experiment_id']}`  ",
        f"Dataset SHA-256: `{report['dataset']['sha256']}`  ",
        f"Binary labels: {report['dataset']['binary_labels']} across "
        f"{report['dataset']['vods']} VODs.",
        "",
        "> Experimental only. The model is not connected to the live pipeline.",
        "",
        "## Grouped leave-one-VOD-out macro metrics",
        "",
        "| Method | Precision@5 | Recall@5 | NDCG@5 | MRR |",
        "|---|---:|---:|---:|---:|",
    ]
    for method in ("baseline", "heuristic", "ml_oof"):
        metrics = report["metrics"]["macro"][method]
        lines.append(
            f"| {method} | {metrics['precision_at_5']:.3f} | "
            f"{metrics['recall_at_5']:.3f} | {metrics['ndcg_at_5']:.3f} | "
            f"{metrics['mrr']:.3f} |"
        )
    lines.extend([
        "",
        "## NDCG@5 deltas by VOD bootstrap",
        "",
    ])
    for name, values in report["metrics"]["comparisons"].items():
        lines.append(
            f"- `{name}`: mean {values['mean_delta']:+.3f}, "
            f"95% bootstrap CI [{values['ci95_low']:+.3f}, "
            f"{values['ci95_high']:+.3f}], VOD W/T/L "
            f"{values['vod_wins']}/{values['vod_ties']}/{values['vod_losses']}."
        )
    lines.extend([
        "",
        "## Final-model feature importance (gain)",
        "",
    ])
    for item in report["feature_importance"]:
        lines.append(f"- `{item['feature']}`: {item['gain']:.4f}")
    lines.extend([
        "",
        "## Decision",
        "",
        report["decision"],
        "",
    ])
    return "\n".join(lines)


def run_experiment(store=None, output_root=None, seed=42, experimental=False,
                   include_comparison=False):
    """Create a snapshot, evaluate grouped folds, and fit a non-deployed model."""
    store = store or PeakclipStore()
    output_root = output_root or os.path.join(CACHE_DIR, "ml", "experiments")
    created = _utc_now()
    experiment_id = f"{created.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    experiment_dir = os.path.join(output_root, experiment_id)
    os.makedirs(experiment_dir, exist_ok=False)

    snapshot_path = os.path.join(experiment_dir, "dataset.csv")
    store.export_training_csv(snapshot_path)
    rows, audit = load_labeled_rows(
        snapshot_path, include_comparison=include_comparison,
    )
    min_labels = EXPERIMENTAL_MIN_LABELS if experimental else PRODUCTION_MIN_LABELS
    min_vods = EXPERIMENTAL_MIN_VODS if experimental else PRODUCTION_MIN_VODS
    vods = validate_dataset(rows, min_labels=min_labels, min_vods=min_vods)

    for row in rows:
        row["baseline_score"] = -float(row["baseline_rank"])
        row["heuristic_score"] = heuristic_score(row)

    oof_predictions, folds = leave_one_vod_out(rows, seed=seed)
    for row in rows:
        row["ml_score"] = oof_predictions[(row["run_id"], row["candidate_id"])]
    _assign_method_ranks(rows, "heuristic_score", "heuristic_rank")
    _assign_method_ranks(rows, "ml_score", "ml_oof_rank")

    macro, per_vod = _method_metrics(rows)
    final_model = _fit_ranker(rows, seed=seed)
    model_path = os.path.join(experiment_dir, "model.txt")
    final_model.booster_.save_model(model_path)

    gain = final_model.booster_.feature_importance(importance_type="gain")
    importance = sorted(
        ({"feature": name, "gain": float(value)}
         for name, value in zip(FEATURE_NAMES, gain, strict=True)),
        key=lambda item: item["gain"],
        reverse=True,
    )
    production_gate_open = (
        len(rows) >= PRODUCTION_MIN_LABELS
        and len(vods) >= PRODUCTION_MIN_VODS
    )
    ml_delta = macro["ml_oof"]["ndcg_at_5"] - macro["heuristic"]["ndcg_at_5"]
    decision = (
        "Production gate remains closed. Keep the model experimental and "
        "continue labeling."
        if not production_gate_open else
        "Volume gate is open, but deployment still requires held-out gains "
        "and blind A/B."
    )
    if ml_delta <= 0:
        decision += " ML did not beat heuristic on macro NDCG@5 in this experiment."

    report = {
        "schema_version": 1,
        "experiment_version": EXPERIMENT_VERSION,
        "experiment_id": experiment_id,
        "created_at": created.isoformat(),
        "seed": seed,
        "experimental": bool(experimental),
        "deployment_eligible": False,
        "dataset": {
            **audit,
            "binary_labels": len(rows),
            "approve": sum(row["label"] for row in rows),
            "reject": sum(1 - row["label"] for row in rows),
            "vods": len(vods),
            "vod_ids": vods,
            "sha256": _sha256(snapshot_path),
            "path": "dataset.csv",
        },
        "features": FEATURE_NAMES,
        "ranker_params": RANKER_PARAMS,
        "packages": _package_versions(),
        "folds": folds,
        "metrics": {
            "macro": macro,
            "per_vod": per_vod,
            "comparisons": {
                "heuristic_minus_baseline": _bootstrap_delta(
                    per_vod, "heuristic", "baseline", seed=seed,
                ),
                "ml_minus_baseline": _bootstrap_delta(
                    per_vod, "ml_oof", "baseline", seed=seed + 1,
                ),
                "ml_minus_heuristic": _bootstrap_delta(
                    per_vod, "ml_oof", "heuristic", seed=seed + 2,
                ),
            },
        },
        "feature_importance": importance,
        "model_path": "model.txt",
        "decision": decision,
    }

    predictions_path = os.path.join(experiment_dir, "oof_predictions.csv")
    _write_predictions(predictions_path, rows)
    report_path = os.path.join(experiment_dir, "report.json")
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    markdown_path = os.path.join(experiment_dir, "report.md")
    with open(markdown_path, "w", encoding="utf-8") as handle:
        handle.write(_report_markdown(report))
    write_model_registry(experiment_dir, report)
    return {"experiment_dir": experiment_dir, "report": report}
