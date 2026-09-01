"""Grouped, leakage-safe experiments for Peakclip candidate ranking."""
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

from config import CACHE_DIR
from ml_features import (
    CHAT_FEATURES,
    ContextPreprocessor,
    feature_names,
    uses_text,
    value_from_payload,
    row_payload,
)
from storage import PeakclipStore

try:
    import joblib
    import lightgbm as lgb
except ImportError:  # Dataset inspection remains available in lightweight installs.
    joblib = None
    lgb = None

EXPERIMENT_VERSION = "booster-context-ranker-exp-v2"
PRODUCTION_MIN_LABELS = 500
PRODUCTION_MIN_VODS = 20
EXPERIMENTAL_MIN_LABELS = 50
EXPERIMENTAL_MIN_VODS = 5
FEATURE_NAMES = CHAT_FEATURES  # Backward-compatible public alias.
DEFAULT_EVALUATION_VOD_IDS = ["2812816602", "2837096294", "2852399773"]

RANKER_PARAMS = {
    "objective": "lambdarank", "metric": "ndcg", "n_estimators": 120,
    "learning_rate": 0.04, "num_leaves": 7, "max_depth": 3,
    "min_child_samples": 8, "reg_alpha": 0.5, "reg_lambda": 2.0,
    "subsample": 0.9, "colsample_bytree": 0.9, "importance_type": "gain",
    "verbosity": -1, "deterministic": True, "force_col_wise": True, "n_jobs": 1,
}


def _utc_now():
    return datetime.now(timezone.utc)


def _float(value, default=float("nan")):
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_weak(source):
    return source not in {"training", "comparison"}


def load_labeled_rows(path, include_comparison=False, include_weak=False,
                      evaluation_vod_ids=None):
    """Read labels while keeping manual truth separate from weak supervision."""
    evaluation_vod_ids = {str(value) for value in (evaluation_vod_ids or [])}
    audit = {
        "snapshot_rows": 0, "skipped": 0, "comparison_excluded": 0,
        "weak_excluded": 0, "evaluation_excluded": 0,
        "duplicate_labels_replaced": 0,
    }
    latest = {}
    priorities = {}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            audit["snapshot_rows"] += 1
            source = raw.get("label_source", "")
            if source == "comparison" and not include_comparison:
                audit["comparison_excluded"] += 1
                continue
            if _is_weak(source) and not include_weak:
                audit["weak_excluded"] += 1
                continue
            vod_id = str(raw.get("vod_id", ""))
            if vod_id in evaluation_vod_ids:
                audit["evaluation_excluded"] += 1
                continue
            key = (vod_id, raw.get("candidate_id", ""))
            priority = 2 if not _is_weak(source) else 1
            if key in latest:
                if priority < priorities[key]:
                    continue
                audit["duplicate_labels_replaced"] += 1
            latest[key] = raw
            priorities[key] = priority

    rows = []
    for raw in latest.values():
        verdict = raw.get("verdict")
        if verdict not in {"approve", "reject"}:
            audit["skipped"] += 1
            continue
        payload = json.loads(raw.get("features_json") or "{}")
        for name in CHAT_FEATURES:
            if name not in payload and raw.get(name) not in {None, ""}:
                payload[name] = _float(raw.get(name))
        rows.append({
            "run_id": raw.get("run_id", ""),
            "vod_id": str(raw.get("vod_id", "")),
            "candidate_id": raw.get("candidate_id", ""),
            "time": payload.get("time", ""),
            "verdict": verdict,
            "label": 1 if verdict == "approve" else 0,
            "label_source": raw.get("label_source", ""),
            "sample_weight": _float(raw.get("sample_weight"), 1.0),
            "signal_mode": raw.get("signal_mode") or payload.get("signal_mode", ""),
            "baseline_rank": int(_float(raw.get("baseline_rank"), 9999)),
            "note": raw.get("note", ""),
            "transcript_text": raw.get("transcript_text") or payload.get("transcript_text", ""),
            "feature_payload": payload,
            "features": {name: value_from_payload(payload, name) for name in CHAT_FEATURES},
        })
    return rows, audit


def validate_dataset(rows, min_labels, min_vods, numeric_names=None):
    numeric_names = list(numeric_names or FEATURE_NAMES)
    manual = [row for row in rows if not _is_weak(row.get("label_source", ""))]
    vods = sorted({row["vod_id"] for row in manual})
    errors = []
    if len(manual) < min_labels:
        errors.append(f"need at least {min_labels} manual binary labels, found {len(manual)}")
    if len(vods) < min_vods:
        errors.append(f"need at least {min_vods} manual VODs, found {len(vods)}")
    for vod_id in vods:
        labels_in_vod = {row["label"] for row in manual if row["vod_id"] == vod_id}
        if labels_in_vod != {0, 1}:
            errors.append(f"VOD {vod_id} must contain both approve and reject labels")
    for name in numeric_names:
        present = sum(
            math.isfinite(value_from_payload(row_payload(row), name))
            for row in rows
        )
        if present == 0:
            errors.append(f"feature {name} is empty for every row")
    if errors:
        raise ValueError("; ".join(errors))
    return vods


def feature_matrix(rows):
    """Compatibility helper for the original chat-only tests and models."""
    return ContextPreprocessor(FEATURE_NAMES).fit_transform(rows)


def labels(rows):
    return np.asarray([row["label"] for row in rows], dtype=np.int32)


def sample_weights(rows):
    return np.asarray([float(row.get("sample_weight", 1.0)) for row in rows], dtype=np.float64)


def heuristic_score(row):
    payload = row["feature_payload"] if "feature_payload" in row else row["features"]
    return (
        0.65 * value_from_payload(payload, "rank_percentile")
        + 0.20 * value_from_payload(payload, "reaction_share")
        + 0.15 * value_from_payload(payload, "coverage")
    )


def ranking_metrics(rows, score_key, k=5):
    ordered = sorted(rows, key=lambda row: (-float(row[score_key]), row["baseline_rank"]))
    top = ordered[:k]
    relevant = sum(row["label"] for row in rows)
    hits = sum(row["label"] for row in top)
    precision = hits / max(1, min(k, len(rows)))
    recall = hits / relevant if relevant else 0.0
    top10 = ordered[:10]
    recall10 = sum(row["label"] for row in top10) / relevant if relevant else 0.0
    dcg = sum(row["label"] / math.log2(index + 2) for index, row in enumerate(top))
    ideal = sum(1 / math.log2(index + 2) for index in range(min(k, relevant)))
    first = next((index + 1 for index, row in enumerate(ordered) if row["label"]), None)
    return {
        "precision_at_5": precision, "recall_at_5": recall,
        "recall_at_10": recall10, "ndcg_at_5": dcg / ideal if ideal else 0.0,
        "mrr": 1.0 / first if first else 0.0,
        "top_candidate_ids": [row["candidate_id"] for row in top],
    }


def grouped_rows(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["vod_id"]].append(row)
    return dict(groups)


def _fit_ranker(rows, seed, numeric_names=None, include_text=False):
    if lgb is None or joblib is None:
        raise RuntimeError("ML extras are missing. Run: pip install -r requirements-ml.txt")
    numeric_names = list(numeric_names or FEATURE_NAMES)
    ordered = sorted(rows, key=lambda row: (row["vod_id"], row["baseline_rank"]))
    counts = []
    previous = None
    for row in ordered:
        if row["vod_id"] != previous:
            counts.append(0)
            previous = row["vod_id"]
        counts[-1] += 1
    preprocessor = ContextPreprocessor(numeric_names, include_text=include_text, seed=seed)
    matrix = preprocessor.fit_transform(ordered)
    model = lgb.LGBMRanker(random_state=seed, **RANKER_PARAMS)
    model.fit(
        matrix, labels(ordered), group=counts, sample_weight=sample_weights(ordered),
        callbacks=[lgb.log_evaluation(period=0)],
    )
    return model, preprocessor


def leave_one_vod_out(rows, seed=42, numeric_names=None, include_text=False):
    """Evaluate only manual rows; weak rows may participate in training folds."""
    numeric_names = list(numeric_names or FEATURE_NAMES)
    manual = [row for row in rows if not _is_weak(row.get("label_source", ""))]
    vods = sorted({row["vod_id"] for row in manual})
    predictions, folds = {}, []
    for fold_index, held_out in enumerate(vods):
        train_rows = [row for row in rows if row["vod_id"] != held_out]
        test_rows = [row for row in manual if row["vod_id"] == held_out]
        fitted = _fit_ranker(
            train_rows, seed + fold_index, numeric_names=numeric_names,
            include_text=include_text,
        )
        if isinstance(fitted, tuple):
            model, preprocessor = fitted
            matrix = preprocessor.transform(test_rows)
            fitted_text_vods = preprocessor.fitted_vod_ids
        else:
            model, matrix, fitted_text_vods = fitted, feature_matrix(test_rows), []
        scores = model.predict(matrix)
        for row, score in zip(test_rows, scores, strict=True):
            predictions[(row["run_id"], row["candidate_id"])] = float(score)
        folds.append({
            "held_out_vod": held_out,
            "train_vods": sorted({row["vod_id"] for row in train_rows}),
            "text_preprocessor_vods": fitted_text_vods,
            "train_rows": len(train_rows), "test_rows": len(test_rows),
        })
    return predictions, folds


def _method_metrics(rows):
    methods = {"baseline": "baseline_score", "heuristic": "heuristic_score", "ml_oof": "ml_score"}
    per_vod = {
        vod_id: {method: ranking_metrics(vod_rows, key) for method, key in methods.items()}
        for vod_id, vod_rows in sorted(grouped_rows(rows).items())
    }
    metric_names = ("precision_at_5", "recall_at_5", "recall_at_10", "ndcg_at_5", "mrr")
    macro = {
        method: {metric: float(np.mean([
            per_vod[vod_id][method][metric] for vod_id in per_vod
        ])) for metric in metric_names}
        for method in methods
    }
    return macro, per_vod


def _bootstrap_delta(per_vod, left, right, metric="ndcg_at_5", seed=42, samples=10000):
    deltas = np.asarray([
        per_vod[vod_id][left][metric] - per_vod[vod_id][right][metric]
        for vod_id in sorted(per_vod)
    ])
    rng = np.random.default_rng(seed)
    means = np.mean(rng.choice(deltas, size=(samples, len(deltas)), replace=True), axis=1)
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
        ordered = sorted(vod_rows, key=lambda row: (-float(row[score_key]), row["baseline_rank"]))
        for rank, row in enumerate(ordered, 1):
            row[output_key] = rank


def _write_predictions(path, rows, numeric_names):
    fields = [
        "run_id", "vod_id", "candidate_id", "time", "verdict", "label",
        "label_source", "sample_weight", "baseline_rank", "heuristic_rank",
        "ml_oof_rank", "baseline_score", "heuristic_score", "ml_score", *numeric_names,
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in sorted(rows, key=lambda item: (item["vod_id"], item["baseline_rank"])):
            output = {key: row.get(key) for key in fields if key not in numeric_names}
            output.update({name: value_from_payload(row_payload(row), name)
                           for name in numeric_names})
            writer.writerow(output)


def _package_versions():
    versions = {"python": platform.python_version()}
    for package in ("lightgbm", "scikit-learn", "joblib", "numpy", "pandas"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    return versions


def _report_markdown(report):
    lines = [
        "# Peakclip contextual ranker report", "",
        f"Experiment: `{report['experiment_id']}`  ",
        f"Feature set: `{report['feature_set']}` / `{report['signal_mode']}`  ",
        f"Manual labels: {report['dataset']['manual_binary_labels']} across "
        f"{report['dataset']['vods']} VODs. Weak rows: {report['dataset']['weak_labels']}.",
        "", "## Grouped leave-one-VOD-out macro metrics", "",
        "| Method | Precision@5 | Recall@10 | NDCG@5 | MRR |",
        "|---|---:|---:|---:|---:|",
    ]
    for method in ("baseline", "heuristic", "ml_oof"):
        metric = report["metrics"]["macro"][method]
        lines.append(
            f"| {method} | {metric['precision_at_5']:.3f} | "
            f"{metric['recall_at_10']:.3f} | {metric['ndcg_at_5']:.3f} | {metric['mrr']:.3f} |"
        )
    lines.extend(["", "## Decision", "", report["decision"], ""])
    return "\n".join(lines)


def _registry_entry(experiment_dir, report, registry_dir):
    def relative(name):
        return os.path.relpath(os.path.join(experiment_dir, name), registry_dir).replace(os.sep, "/")
    return {
        "active_experiment_id": report["experiment_id"],
        "created_at": report["created_at"],
        "experiment_version": report["experiment_version"],
        "feature_set": report["feature_set"], "signal_mode": report["signal_mode"],
        "model_path": relative(report["model_path"]),
        "preprocessor_path": relative(report["preprocessor_path"]),
        "feature_schema_path": relative(report["feature_schema_path"]),
        "dataset_sha256": report["dataset"]["sha256"],
        "binary_labels": report["dataset"]["manual_binary_labels"],
        "weak_labels": report["dataset"]["weak_labels"],
        "trained_vod_ids": report["dataset"]["vod_ids"],
        "evaluation_vod_ids": report["dataset"]["evaluation_vod_ids"],
        "feature_names": report["model_features"],
        "deployment_eligible": report["deployment_eligible"],
    }


def write_model_registry(experiment_dir, report, registry_path=None):
    ml_root = os.path.dirname(os.path.dirname(experiment_dir))
    registry_path = registry_path or os.path.join(ml_root, "model_registry.json")
    registry_dir = os.path.dirname(registry_path)
    existing = {}
    if os.path.exists(registry_path):
        try:
            with open(registry_path, encoding="utf-8") as handle:
                existing = json.load(handle)
        except (OSError, ValueError):
            existing = {}
    models = dict(existing.get("models") or {})
    entry = _registry_entry(experiment_dir, report, registry_dir)
    models[report["signal_mode"]] = entry
    registry = {
        "schema_version": 2, "models": models,
        "evaluation_vod_ids": report["dataset"]["evaluation_vod_ids"],
        **entry,
    }
    os.makedirs(registry_dir, exist_ok=True)
    temporary = f"{registry_path}.{uuid.uuid4().hex}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(registry, handle, ensure_ascii=False, indent=2)
    os.replace(temporary, registry_path)
    return registry_path


def run_experiment(store=None, output_root=None, seed=42, experimental=False,
                   include_comparison=False, include_weak=False,
                   feature_set="chat", signal_mode="early", register=True):
    store = store or PeakclipStore()
    for vod_id in DEFAULT_EVALUATION_VOD_IDS:
        store.mark_vod_role(vod_id, "evaluation", "locked qualitative comparison VOD")
    evaluation_ids = sorted(
        row["vod_id"] for row in store.vod_roles() if row["role"] == "evaluation"
    )
    numeric_names = feature_names(feature_set, signal_mode)
    output_root = output_root or os.path.join(CACHE_DIR, "ml", "experiments")
    created = _utc_now()
    experiment_id = (
        f"{created.strftime('%Y%m%dT%H%M%SZ')}-{feature_set}-{signal_mode}-"
        f"{uuid.uuid4().hex[:8]}"
    )
    experiment_dir = os.path.join(output_root, experiment_id)
    os.makedirs(experiment_dir, exist_ok=False)
    snapshot_path = os.path.join(experiment_dir, "dataset.csv")
    store.export_training_csv(snapshot_path)
    rows, audit = load_labeled_rows(
        snapshot_path, include_comparison=include_comparison,
        include_weak=include_weak, evaluation_vod_ids=evaluation_ids,
    )
    min_labels = EXPERIMENTAL_MIN_LABELS if experimental else PRODUCTION_MIN_LABELS
    min_vods = EXPERIMENTAL_MIN_VODS if experimental else PRODUCTION_MIN_VODS
    vods = validate_dataset(rows, min_labels, min_vods, numeric_names=numeric_names)
    manual_rows = [row for row in rows if not _is_weak(row["label_source"])]
    for row in manual_rows:
        row["baseline_score"] = -float(row["baseline_rank"])
        row["heuristic_score"] = heuristic_score(row)

    oof, folds = leave_one_vod_out(
        rows, seed=seed, numeric_names=numeric_names, include_text=uses_text(feature_set),
    )
    for row in manual_rows:
        row["ml_score"] = oof[(row["run_id"], row["candidate_id"])]
    _assign_method_ranks(manual_rows, "heuristic_score", "heuristic_rank")
    _assign_method_ranks(manual_rows, "ml_score", "ml_oof_rank")
    macro, per_vod = _method_metrics(manual_rows)

    final_model, preprocessor = _fit_ranker(
        rows, seed=seed, numeric_names=numeric_names, include_text=uses_text(feature_set),
    )
    model_path = os.path.join(experiment_dir, "model.txt")
    preprocessor_path = os.path.join(experiment_dir, "preprocessor.joblib")
    schema_path = os.path.join(experiment_dir, "feature_schema.json")
    final_model.booster_.save_model(model_path)
    joblib.dump(preprocessor, preprocessor_path)
    with open(schema_path, "w", encoding="utf-8") as handle:
        json.dump({
            **preprocessor.schema(), "feature_set": feature_set,
            "signal_mode": signal_mode, "model_features": preprocessor.output_names(),
        }, handle, ensure_ascii=False, indent=2)

    gain = final_model.booster_.feature_importance(importance_type="gain")
    importance = sorted(
        ({"feature": name, "gain": float(value)}
         for name, value in zip(preprocessor.output_names(), gain, strict=True)),
        key=lambda item: item["gain"], reverse=True,
    )
    preliminary_gate = (
        macro["ml_oof"]["ndcg_at_5"] > macro["baseline"]["ndcg_at_5"]
        and macro["ml_oof"]["precision_at_5"] > macro["baseline"]["precision_at_5"]
    )
    decision = (
        "Preliminary held-out gate passed; the ablation suite must still compare this "
        "model with chat-only ML before activation."
        if preliminary_gate else
        "Held-out metrics did not pass the preliminary baseline gate; keep baseline default."
    )
    report = {
        "schema_version": 2, "experiment_version": EXPERIMENT_VERSION,
        "experiment_id": experiment_id, "created_at": created.isoformat(),
        "seed": seed, "experimental": bool(experimental),
        "feature_set": feature_set, "signal_mode": signal_mode,
        "deployment_eligible": False, "preliminary_gate": preliminary_gate,
        "dataset": {
            **audit, "binary_labels": len(manual_rows),
            "manual_binary_labels": len(manual_rows),
            "weak_labels": len(rows) - len(manual_rows),
            "approve": sum(row["label"] for row in manual_rows),
            "reject": sum(1 - row["label"] for row in manual_rows),
            "vods": len(vods), "vod_ids": vods,
            "evaluation_vod_ids": evaluation_ids,
            "sha256": _sha256(snapshot_path), "path": "dataset.csv",
        },
        "features": numeric_names, "model_features": preprocessor.output_names(),
        "ranker_params": RANKER_PARAMS, "packages": _package_versions(), "folds": folds,
        "metrics": {
            "macro": macro, "per_vod": per_vod,
            "comparisons": {
                "heuristic_minus_baseline": _bootstrap_delta(per_vod, "heuristic", "baseline", seed=seed),
                "ml_minus_baseline": _bootstrap_delta(per_vod, "ml_oof", "baseline", seed=seed + 1),
                "ml_minus_heuristic": _bootstrap_delta(per_vod, "ml_oof", "heuristic", seed=seed + 2),
            },
        },
        "feature_importance": importance,
        "model_path": "model.txt", "preprocessor_path": "preprocessor.joblib",
        "feature_schema_path": "feature_schema.json", "decision": decision,
    }
    _write_predictions(os.path.join(experiment_dir, "oof_predictions.csv"), manual_rows, numeric_names)
    with open(os.path.join(experiment_dir, "report.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    with open(os.path.join(experiment_dir, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(_report_markdown(report))
    if register:
        write_model_registry(experiment_dir, report)
    return {"experiment_dir": experiment_dir, "report": report}


def run_ablation_suite(store=None, output_root=None, seed=42, experimental=True,
                       include_comparison=False, include_weak=False,
                       modes=("early", "mature")):
    """Train the planned configurations and apply the exact activation gate."""
    store = store or PeakclipStore()
    output_root = output_root or os.path.join(CACHE_DIR, "ml", "experiments")
    jobs = [("chat", "early"), ("clips", "early"), ("media", "early"),
            ("combined", "early")]
    if "mature" in modes:
        jobs.extend([("clips", "mature"), ("combined", "mature")])
    results = {}
    skipped = {}
    for features, mode in jobs:
        key = f"{features}:{mode}"
        try:
            results[key] = run_experiment(
                store=store, output_root=output_root, seed=seed,
                experimental=experimental, include_comparison=include_comparison,
                include_weak=include_weak, feature_set=features,
                signal_mode=mode, register=False,
            )
        except ValueError as exc:
            if features in {"clips", "combined"} and " is empty for every row" in str(exc):
                skipped[key] = str(exc)
                continue
            raise

    chat = results["chat:early"]["report"]
    selected, gates = {}, {}
    for mode in modes:
        candidate_keys = [f"combined:{mode}"]
        if mode == "early":
            candidate_keys.append("media:early")
        key = next((candidate for candidate in candidate_keys if candidate in results), None)
        if key is None:
            gates[mode] = {
                "eligible": False,
                "reason": "No context feature set has enough observed data",
            }
            continue
        result = results[key]
        report = result["report"]
        combined = report["metrics"]
        macro = combined["macro"]["ml_oof"]
        baseline = combined["macro"]["baseline"]
        chat_macro = chat["metrics"]["macro"]["ml_oof"]
        vod_ids = sorted(combined["per_vod"])
        wins_or_ties = sum(
            combined["per_vod"][vod]["ml_oof"]["ndcg_at_5"]
            >= chat["metrics"]["per_vod"][vod]["ml_oof"]["ndcg_at_5"] - 1e-12
            for vod in vod_ids
        )
        worst_drop = min(
            combined["per_vod"][vod]["ml_oof"]["ndcg_at_5"]
            - combined["per_vod"][vod]["baseline"]["ndcg_at_5"]
            for vod in vod_ids
        )
        eligible = (
            macro["ndcg_at_5"] > baseline["ndcg_at_5"]
            and macro["precision_at_5"] > baseline["precision_at_5"]
            and macro["ndcg_at_5"] > chat_macro["ndcg_at_5"]
            and macro["precision_at_5"] > chat_macro["precision_at_5"]
            and wins_or_ties >= min(6, len(vod_ids))
            and worst_drop >= -0.20
        )
        report["deployment_eligible"] = eligible
        report["activation_gate"] = {
            "selected_feature_set": report["feature_set"],
            "beats_baseline_ndcg_and_precision": (
                macro["ndcg_at_5"] > baseline["ndcg_at_5"]
                and macro["precision_at_5"] > baseline["precision_at_5"]
            ),
            "beats_chat_ml_ndcg_and_precision": (
                macro["ndcg_at_5"] > chat_macro["ndcg_at_5"]
                and macro["precision_at_5"] > chat_macro["precision_at_5"]
            ),
            "vod_wins_or_ties": wins_or_ties,
            "required_vod_wins_or_ties": min(6, len(vod_ids)),
            "worst_ndcg_drop_vs_baseline": worst_drop,
        }
        report["decision"] = (
            f"{mode} {report['feature_set']} model passed the automatic activation gate."
            if eligible else (
                f"{mode} {report['feature_set']} model stays experimental; "
                "baseline remains default."
            )
        )
        with open(os.path.join(result["experiment_dir"], "report.json"), "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        with open(os.path.join(result["experiment_dir"], "report.md"), "w", encoding="utf-8") as handle:
            handle.write(_report_markdown(report))
        write_model_registry(result["experiment_dir"], report)
        selected[mode] = report["experiment_id"]
        gates[mode] = {**report["activation_gate"], "eligible": eligible}

    suite = {
        "schema_version": 1, "created_at": _utc_now().isoformat(),
        "selected_models": selected, "gates": gates,
        "experiments": {key: value["report"]["experiment_id"] for key, value in results.items()},
        "skipped": skipped,
    }
    suite_path = os.path.join(os.path.dirname(output_root), "ablation_suite.json")
    os.makedirs(os.path.dirname(suite_path), exist_ok=True)
    with open(suite_path, "w", encoding="utf-8") as handle:
        json.dump(suite, handle, ensure_ascii=False, indent=2)
    return {"suite_path": suite_path, "suite": suite, "results": results}
