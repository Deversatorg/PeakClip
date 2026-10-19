"""Grouped, leakage-safe experiments for Peakclip candidate ranking."""
from __future__ import annotations

import csv
import hashlib
import importlib.metadata
import io
import json
import math
import os
import platform
import uuid
from collections import Counter, defaultdict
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
    platform_of,
)
from storage import PeakclipStore

try:
    import joblib
    import lightgbm as lgb
except ImportError:  # Dataset inspection remains available in lightweight installs.
    joblib = None
    lgb = None

EXPERIMENT_VERSION = "booster-context-ranker-graded-v3"
PRODUCTION_MIN_LABELS = 500
PRODUCTION_MIN_VODS = 20
EXPERIMENTAL_MIN_LABELS = 50
EXPERIMENTAL_MIN_VODS = 5
FEATURE_NAMES = CHAT_FEATURES  # Backward-compatible public alias.
DEFAULT_EVALUATION_VOD_IDS = ["2812816602", "2837096294", "2852399773"]
# Оценки закрытой беты (python -m jobs.beta_export) — слабый источник: в
# обучение идут только по явному --beta-labels, в оценку — никогда.
BETA_SOURCE = "beta"
# Без этих колонок строку беты не прочитать как строку снимка обучения.
BETA_COLUMNS = (
    "run_id", "vod_id", "run_params_json", "candidate_id", "label_source",
    "relevance", "review_status", "sample_weight", "features_json",
)

RANKER_PARAMS = {
    "objective": "lambdarank", "metric": "ndcg", "n_estimators": 120,
    "learning_rate": 0.04, "num_leaves": 7, "max_depth": 3,
    "min_child_samples": 8, "reg_alpha": 0.5, "reg_lambda": 2.0,
    "subsample": 0.9, "colsample_bytree": 0.9, "importance_type": "gain",
    "verbosity": -1, "deterministic": True, "force_col_wise": True, "n_jobs": 1,
    "label_gain": [0, 1, 3, 7],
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
    return source not in {"training", "validation", "test", "comparison"}


def _row_platform(raw, payload):
    """Платформа метки: из параметров прогона, иначе по составу признаков.

    Прогоны до появления YouTube-ветки платформу не записывали, но признаки
    сами себя выдают: карта перемоток бывает только у YouTube, чат — только у
    Twitch. Это важнее аккуратности: replay-модель не должна случайно
    обучиться на чатовых строках, а chat-модель — на ютубовских.
    """
    params = {}
    try:
        params = json.loads(raw.get("run_params_json") or "{}")
    except (TypeError, ValueError):
        params = {}
    platform = str(params.get("platform") or "").strip().lower()
    if platform in {"twitch", "youtube"}:
        return platform
    return "youtube" if payload.get("replay") else "twitch"


def rows_for_platform(rows, platform):
    return [row for row in rows if row.get("platform", "twitch") == platform]


def load_labeled_rows(path, include_comparison=False, include_weak=False,
                      evaluation_vod_ids=None, include_protected=False,
                      include_sources=()):
    """Read labels while keeping manual truth separate from weak supervision.

    include_sources — слабые источники поимённо, без include_weak:
    {"beta"} берёт оценки беты и не тянет за собой старые Twitch weak labels.
    По каждому такому источнику в audit["sources"] — сколько его строк было,
    сколько отрезано по отложенным записям, уступило лабораторной оценке того
    же момента, заменено более поздней строкой, invalid, с нечитаемой меткой
    и сколько взято.
    """
    evaluation_vod_ids = {str(value) for value in (evaluation_vod_ids or [])}
    include_sources = set(include_sources or ())
    if not all(_is_weak(source) for source in include_sources):
        raise ValueError("include_sources — только слабые источники")
    audit = {
        "snapshot_rows": 0, "skipped": 0, "comparison_excluded": 0,
        "weak_excluded": 0, "evaluation_excluded": 0,
        "protected_excluded": 0, "invalid_excluded": 0,
        "duplicate_labels_replaced": 0,
    }
    tally = {source: dict.fromkeys(
        ("rows", "evaluation_excluded", "lab_preferred", "duplicates_replaced"), 0,
    ) for source in include_sources}
    latest = {}
    priorities = {}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            audit["snapshot_rows"] += 1
            source = raw.get("label_source", "")
            if source == "comparison" and not include_comparison:
                audit["comparison_excluded"] += 1
                continue
            if _is_weak(source) and not (include_weak or source in include_sources):
                audit["weak_excluded"] += 1
                continue
            counts = tally.get(source)
            if counts is not None:
                counts["rows"] += 1
            if source in {"validation", "test"} and not include_protected:
                audit["protected_excluded"] += 1
                continue
            vod_id = str(raw.get("vod_id", ""))
            if vod_id in evaluation_vod_ids:
                audit["evaluation_excluded"] += 1
                if counts is not None:
                    counts["evaluation_excluded"] += 1
                continue
            key = (vod_id, raw.get("candidate_id", ""))
            priority = 2 if not _is_weak(source) else 1
            if key in latest:
                if priority < priorities[key]:
                    if counts is not None:
                        counts["lab_preferred"] += 1
                    continue
                audit["duplicate_labels_replaced"] += 1
                replaced = tally.get(latest[key].get("label_source", ""))
                if replaced is not None:
                    replaced["lab_preferred" if priority > priorities[key]
                             else "duplicates_replaced"] += 1
            latest[key] = raw
            priorities[key] = priority

    rows = []
    for raw in latest.values():
        if raw.get("review_status") == "invalid":
            audit["invalid_excluded"] += 1
            continue
        relevance = raw.get("relevance")
        if relevance not in {None, ""}:
            try:
                label = int(relevance)
            except (TypeError, ValueError):
                audit["skipped"] += 1
                continue
            if label not in {0, 1, 2, 3}:
                audit["skipped"] += 1
                continue
            verdict = raw.get("verdict") or ("approve" if label >= 2 else "reject")
        else:
            verdict = raw.get("verdict")
            if verdict not in {"approve", "reject"}:
                audit["skipped"] += 1
                continue
            label = 1 if verdict == "approve" else 0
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
            "platform": _row_platform(raw, payload),
            "candidate_id": raw.get("candidate_id", ""),
            "time": payload.get("time", ""),
            "verdict": verdict,
            "label": label,
            "relevance": label,
            "review_status": raw.get("review_status") or "graded",
            "streamer_id": raw.get("streamer_id", ""),
            "moment_types": json.loads(raw.get("moment_types_json") or "[]"),
            "issue_tags": json.loads(raw.get("issue_tags_json") or "[]"),
            "known_viral": str(raw.get("known_viral", "")).lower() in {"1", "true", "yes"},
            "label_source": raw.get("label_source", ""),
            "sample_weight": _float(raw.get("sample_weight"), 1.0),
            "signal_mode": raw.get("signal_mode") or payload.get("signal_mode", ""),
            "baseline_rank": int(_float(raw.get("baseline_rank"), 9999)),
            "note": raw.get("note", ""),
            "transcript_text": raw.get("transcript_text") or payload.get("transcript_text", ""),
            "feature_payload": payload,
            "features": {name: value_from_payload(payload, name) for name in CHAT_FEATURES},
        })
    if tally:
        # Дошедшая до меток строка либо взята, либо invalid, либо с нечитаемой меткой.
        reached = Counter(raw.get("label_source", "") for raw in latest.values())
        invalid = Counter(raw.get("label_source", "") for raw in latest.values()
                          if raw.get("review_status") == "invalid")
        used = Counter(row["label_source"] for row in rows)
        for source, counts in tally.items():
            counts.update(invalid_excluded=invalid[source], used=used[source],
                          skipped=reached[source] - invalid[source] - used[source])
        audit["sources"] = tally
    return rows, audit


def read_beta_labels(path):
    """Строки выгрузки беты (python -m jobs.beta_export) и что о файле сказать в отчёте.

    Берутся только строки label_source=beta. Выгрузка с --with-lab несёт рядом
    ручную разметку лаборатории — она не берётся: лабораторная правда приходит
    из базы обучения (store.export_graded_csv), а копия из другого файла
    задвоила бы её, а на отложенной записи — подменила бы.
    """
    with open(path, "rb") as handle:
        data = handle.read()
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    missing = [name for name in BETA_COLUMNS if name not in (reader.fieldnames or ())]
    if missing:
        raise ValueError(f"{path} — не выгрузка беты: нет колонок {', '.join(missing)}")
    rows, others = [], Counter()
    for raw in reader:
        if raw.get("label_source") == BETA_SOURCE:
            rows.append(raw)
        else:
            others[raw.get("label_source") or ""] += 1
    if not rows:
        raise ValueError(f"{path}: нет строк беты (label_source={BETA_SOURCE})")
    return rows, {
        "path": os.path.abspath(path), "sha256": hashlib.sha256(data).hexdigest(),
        "other_sources_skipped": dict(sorted(others.items())),
    }


def _append_snapshot_rows(path, rows):
    """Дописать строки в конец снимка его колонками.

    Свои колонки строк (у беты — job_id и evidence_json) остаются в их файле:
    снимок — это то, что читает обучение, и формат у него один.
    """
    with open(path, encoding="utf-8-sig", newline="") as handle:
        fields = next(csv.reader(handle))
    with open(path, "a", encoding="utf-8", newline="") as handle:
        csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore").writerows(rows)


def validate_dataset(rows, min_labels, min_vods, numeric_names=None):
    numeric_names = list(numeric_names or FEATURE_NAMES)
    manual = [row for row in rows if not _is_weak(row.get("label_source", ""))]
    vods = sorted({row["vod_id"] for row in manual})
    errors = []
    if len(manual) < min_labels:
        errors.append(f"need at least {min_labels} manual labels, found {len(manual)}")
    if len(vods) < min_vods:
        errors.append(f"need at least {min_vods} manual VODs, found {len(vods)}")
    for vod_id in vods:
        labels_in_vod = {row["label"] for row in manual if row["vod_id"] == vod_id}
        if len(labels_in_vod) < 2:
            errors.append(f"VOD {vod_id} must contain at least two relevance levels")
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
    strong_threshold = 2 if any(row["label"] > 1 for row in rows) else 1
    relevant = sum(row["label"] >= strong_threshold for row in rows)
    hits = sum(row["label"] >= strong_threshold for row in top)
    precision = hits / max(1, min(k, len(rows)))
    recall = hits / relevant if relevant else 0.0
    top10 = ordered[:10]
    hits10 = sum(row["label"] >= strong_threshold for row in top10)
    recall10 = hits10 / relevant if relevant else 0.0
    gain = lambda value: (0, 1, 3, 7)[int(value)]
    dcg = sum(gain(row["label"]) / math.log2(index + 2) for index, row in enumerate(top))
    ideal_labels = sorted((row["label"] for row in rows), reverse=True)
    ideal = sum(gain(value) / math.log2(index + 2) for index, value in enumerate(ideal_labels[:k]))
    dcg10 = sum(gain(row["label"]) / math.log2(index + 2) for index, row in enumerate(top10))
    ideal10 = sum(gain(value) / math.log2(index + 2) for index, value in enumerate(ideal_labels[:10]))
    first = next((index + 1 for index, row in enumerate(ordered)
                  if row["label"] >= strong_threshold), None)
    viral = {row["candidate_id"] for row in rows if row.get("known_viral")}
    return {
        "precision_at_5": precision, "recall_at_5": recall,
        "recall_at_10": recall10, "ndcg_at_5": dcg / ideal if ideal else 0.0,
        "precision_at_10_strong": hits10 / max(1, min(10, len(rows))),
        "ndcg_at_10": dcg10 / ideal10 if ideal10 else 0.0,
        "recall_at_10_known_viral": (
            len(viral & {row["candidate_id"] for row in top10}) / len(viral)
            if viral else None
        ),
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
    metric_names = (
        "precision_at_5", "recall_at_5", "recall_at_10", "ndcg_at_5",
        "ndcg_at_10", "precision_at_10_strong", "mrr",
    )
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
    ]
    beta = report["dataset"].get("beta")
    if beta:
        lines.extend(["", (
            f"Beta labels (training folds only, never evaluated): {beta['used']} of "
            f"{beta['rows']} used; held-out records {beta['evaluation_excluded']}, "
            f"lab grade kept {beta['lab_preferred']}, invalid {beta['invalid_excluded']}, "
            f"other platform {beta['other_platform_excluded']}."
        )])
    lines.extend([
        "", "## Grouped leave-one-VOD-out macro metrics", "",
        "| Method | Precision@5 | Recall@10 | NDCG@5 | MRR |",
        "|---|---:|---:|---:|---:|",
    ])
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
        "graded_labels": report["dataset"].get(
            "manual_graded_labels", report["dataset"]["manual_binary_labels"],
        ),
        "weak_labels": report["dataset"]["weak_labels"],
        "trained_vod_ids": report["dataset"]["vod_ids"],
        "evaluation_vod_ids": report["dataset"]["evaluation_vod_ids"],
        "validation_vod_ids": report["dataset"].get("validation_vod_ids", []),
        "test_vod_ids": report["dataset"].get("test_vod_ids", []),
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
        "schema_version": 3, "models": models,
        "evaluation_vod_ids": report["dataset"]["evaluation_vod_ids"],
        "validation_vod_ids": report["dataset"].get("validation_vod_ids", []),
        "test_vod_ids": report["dataset"].get("test_vod_ids", []),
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
                   feature_set="chat", signal_mode="early", register=None,
                   beta_labels=None):
    """Эксперимент на снимке лаборатории; beta_labels — выгрузка беты в него же.

    Бета дописывается в снимок после лабораторной разметки и остаётся слабым
    источником: учит фолды и итоговую модель, но не оценивается. register=None
    — регистрировать, только если беты нет: замена активной модели моделью с
    бетой — отдельное решение, а не побочный эффект эксперимента.
    """
    # Файл беты — до всего остального: чужой файл — отказ без полупустой папки.
    beta_rows, beta = read_beta_labels(beta_labels) if beta_labels else (None, None)
    if register is None:
        register = beta is None
    store = store or PeakclipStore()
    for vod_id in DEFAULT_EVALUATION_VOD_IDS:
        store.mark_vod_role(vod_id, "validation", "protected graded validation VOD")
    role_rows = store.vod_roles()
    validation_ids = sorted(
        row["vod_id"] for row in role_rows
        if row["role"] in {"validation", "evaluation"}
    )
    test_ids = sorted(row["vod_id"] for row in role_rows if row["role"] == "test")
    evaluation_ids = sorted(set(validation_ids + test_ids))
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
    store.export_graded_csv(snapshot_path)
    if beta is not None:
        _append_snapshot_rows(snapshot_path, beta_rows)
    rows, audit = load_labeled_rows(
        snapshot_path, include_comparison=include_comparison,
        include_weak=include_weak, evaluation_vod_ids=evaluation_ids,
        include_sources={BETA_SOURCE} if beta is not None else (),
    )
    # Набор признаков задаёт платформу: replay-наборы учатся только на
    # YouTube-строках, чатовые — только на Twitch. Смешанный датасет дал бы
    # модель, у которой половина признаков всегда пуста.
    platform = platform_of(feature_set)
    before = len(rows)
    rows = rows_for_platform(rows, platform)
    audit["platform"] = platform
    audit["other_platform_excluded"] = before - len(rows)
    if beta is not None:
        counts = audit.pop("sources")[BETA_SOURCE]
        used = sum(row["label_source"] == BETA_SOURCE for row in rows)
        beta.update(counts, used=used, other_platform_excluded=counts["used"] - used)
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
            "manual_graded_labels": len(manual_rows),
            "weak_labels": len(rows) - len(manual_rows),
            "approve": sum(row["label"] >= 2 for row in manual_rows),
            "reject": sum(row["label"] < 2 for row in manual_rows),
            "vods": len(vods), "vod_ids": vods,
            "evaluation_vod_ids": evaluation_ids,
            "validation_vod_ids": validation_ids,
            "test_vod_ids": test_ids,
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
    if beta is not None:
        report["dataset"]["beta"] = beta
    _write_predictions(os.path.join(experiment_dir, "oof_predictions.csv"), manual_rows, numeric_names)
    with open(os.path.join(experiment_dir, "report.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    with open(os.path.join(experiment_dir, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(_report_markdown(report))
    if register:
        write_model_registry(experiment_dir, report)
    return {"experiment_dir": experiment_dir, "report": report}


def _score_rows(model, preprocessor, rows):
    scored = [dict(row) for row in rows]
    predictions = model.predict(preprocessor.transform(scored))
    for row, score in zip(scored, predictions, strict=True):
        row["baseline_score"] = -float(row["baseline_rank"])
        row["heuristic_score"] = heuristic_score(row)
        row["ml_score"] = float(score)
    return scored


def _write_json_atomic(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.{uuid.uuid4().hex}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(temporary, path)


def _validation_comparison_specs(rows, output_count=10):
    """Build top lists for the exact source runs represented by graded truth."""
    output = []
    for vod_id, vod_rows in sorted(grouped_rows(rows).items()):
        by_run = defaultdict(list)
        for row in vod_rows:
            by_run[row["run_id"]].append(row)
        if len(by_run) != 1:
            counts = {run_id: len(items) for run_id, items in by_run.items()}
            raise ValueError(
                f"validation VOD {vod_id} must have one graded source run, found {counts}"
            )
        source_run_id, source_rows = next(iter(by_run.items()))
        baseline = sorted(
            source_rows, key=lambda row: (row["baseline_rank"], row["candidate_id"]),
        )[:output_count]
        model = sorted(
            source_rows, key=lambda row: (row["ml_oof_rank"], row["baseline_rank"]),
        )[:output_count]
        comparison_ids = {
            row["candidate_id"] for row in baseline
        } | {row["candidate_id"] for row in model}
        rankings = {
            row["candidate_id"]: {
                "baseline_rank": row["baseline_rank"],
                "v3_rank": row["ml_oof_rank"],
                "v3_score": row["ml_score"],
            }
            for row in source_rows if row["candidate_id"] in comparison_ids
        }
        output.append({
            "vod_id": vod_id,
            "source_run_id": source_run_id,
            "baseline_ids": [row["candidate_id"] for row in baseline],
            "v3_ids": [row["candidate_id"] for row in model],
            "rankings": rankings,
        })
    return output


def _known_viral_macro(per_vod, method):
    values = [
        metrics[method]["recall_at_10_known_viral"]
        for metrics in per_vod.values()
        if metrics[method]["recall_at_10_known_viral"] is not None
    ]
    return float(np.mean(values)) if values else None


def run_graded_v3(store=None, output_root=None, seed=42, experimental=True,
                  registry_file=None):
    """Train on training-role rows and evaluate once on protected validation rows.

    The resulting bundle is staged in the registry; it never replaces the
    active early/mature model used by the comparison pipeline or main page.
    """
    store = store or PeakclipStore()
    for vod_id in DEFAULT_EVALUATION_VOD_IDS:
        store.mark_vod_role(vod_id, "validation", "protected graded validation VOD")
    output_root = output_root or os.path.join(CACHE_DIR, "ml", "graded-v3")
    created = _utc_now()
    experiment_id = f"{created.strftime('%Y%m%dT%H%M%SZ')}-media-early-v3-{uuid.uuid4().hex[:8]}"
    experiment_dir = os.path.join(output_root, experiment_id)
    os.makedirs(experiment_dir, exist_ok=False)
    snapshot_path = os.path.join(experiment_dir, "dataset.csv")
    store.export_graded_csv(snapshot_path)
    all_rows, audit = load_labeled_rows(
        snapshot_path, include_comparison=False, include_weak=False,
        include_protected=True,
    )
    train_rows = [row for row in all_rows if row["label_source"] == "training"]
    validation_rows = [row for row in all_rows if row["label_source"] == "validation"]
    test_rows = [row for row in all_rows if row["label_source"] == "test"]
    numeric_names = feature_names("media", "early")
    min_labels = EXPERIMENTAL_MIN_LABELS if experimental else PRODUCTION_MIN_LABELS
    min_vods = EXPERIMENTAL_MIN_VODS if experimental else PRODUCTION_MIN_VODS
    train_vods = validate_dataset(train_rows, min_labels, min_vods, numeric_names=numeric_names)
    validation_vods = sorted({row["vod_id"] for row in validation_rows})
    if len(validation_vods) < 3:
        raise ValueError(
            f"need three fully graded validation VODs, found {len(validation_vods)}"
        )
    model, preprocessor = _fit_ranker(
        train_rows, seed=seed, numeric_names=numeric_names, include_text=True,
    )
    scored = _score_rows(model, preprocessor, validation_rows)
    _assign_method_ranks(scored, "heuristic_score", "heuristic_rank")
    _assign_method_ranks(scored, "ml_score", "ml_oof_rank")
    macro, per_vod = _method_metrics(scored)
    worst_drop = min(
        per_vod[vod]["ml_oof"]["ndcg_at_10"]
        - per_vod[vod]["baseline"]["ndcg_at_10"]
        for vod in validation_vods
    )
    baseline_viral = _known_viral_macro(per_vod, "baseline")
    model_viral = _known_viral_macro(per_vod, "ml_oof")
    viral_ok = baseline_viral is None or (
        model_viral is not None and model_viral >= baseline_viral - 1e-12
    )
    numeric_checks = {
        "mean_ndcg_at_10_margin": (
            macro["ml_oof"]["ndcg_at_10"] >= macro["baseline"]["ndcg_at_10"] + 0.05
        ),
        "beats_heuristic_ndcg_at_10": (
            macro["ml_oof"]["ndcg_at_10"] > macro["heuristic"]["ndcg_at_10"]
        ),
        "precision_at_10_not_lower": (
            macro["ml_oof"]["precision_at_10_strong"]
            >= macro["baseline"]["precision_at_10_strong"]
        ),
        "known_viral_recall_not_lower": viral_ok,
        "worst_vod_drop_within_limit": worst_drop >= -0.10,
        "three_validation_vods": len(validation_vods) == 3,
    }
    numeric_gate_passed = all(numeric_checks.values())
    eligible_for_test = False
    model_path = os.path.join(experiment_dir, "model.txt")
    preprocessor_path = os.path.join(experiment_dir, "preprocessor.joblib")
    schema_path = os.path.join(experiment_dir, "feature_schema.json")
    model.booster_.save_model(model_path)
    joblib.dump(preprocessor, preprocessor_path)
    with open(schema_path, "w", encoding="utf-8") as handle:
        json.dump({
            **preprocessor.schema(), "feature_set": "media", "signal_mode": "early",
            "label_gain": [0, 1, 3, 7], "model_features": preprocessor.output_names(),
            "streamer_id": "buster",
        }, handle, ensure_ascii=False, indent=2)
    comparison_count = 0
    if numeric_gate_passed:
        specs = _validation_comparison_specs(scored, output_count=10)
        for spec in specs:
            ready_ids = {
                item["candidate_id"] for item in store.review_previews(
                    spec["source_run_id"],
                ) if item["status"] == "ready"
            }
            required_ids = set(spec["baseline_ids"]) | set(spec["v3_ids"])
            if not required_ids <= ready_ids:
                missing = sorted(required_ids - ready_ids)
                raise ValueError(
                    f"validation previews are missing for {spec['vod_id']}: {missing}"
                )
            store.create_v3_validation_comparison(
                experiment_id, spec["source_run_id"], spec["vod_id"],
                spec["baseline_ids"], spec["v3_ids"], spec["rankings"],
            )
        comparison_count = len(specs)
    status = "awaiting_blind_validation" if numeric_gate_passed else "numeric_validation_failed"
    report = {
        "schema_version": 3, "experiment_version": EXPERIMENT_VERSION,
        "experiment_id": experiment_id, "created_at": created.isoformat(),
        "status": status,
        "eligible_for_test": eligible_for_test, "feature_set": "media",
        "signal_mode": "early", "streamer_id": "buster", "seed": seed,
        "dataset": {
            **audit, "sha256": _sha256(snapshot_path), "training_labels": len(train_rows),
            "validation_labels": len(validation_rows), "test_labels_excluded": len(test_rows),
            "training_vod_ids": train_vods, "validation_vod_ids": validation_vods,
            "test_vod_ids": sorted({row["vod_id"] for row in test_rows}),
        },
        "metrics": {"macro": macro, "per_vod": per_vod,
                    "known_viral": {"baseline": baseline_viral, "ml": model_viral}},
        "ab": {
            "status": "pending" if numeric_gate_passed else "not_applicable",
            "required": 3, "submitted": 0, "per_vod": {},
            "v3_wins": 0, "baseline_wins": 0, "ties": 0,
        },
        "gate": {
            "checks": numeric_checks,
            "numeric": {"checks": numeric_checks, "passed": numeric_gate_passed},
            "blind": {
                "status": "pending" if numeric_gate_passed else "not_applicable",
                "required": 3, "submitted": 0,
                "checks": {"three_blind_comparisons": False,
                           "wins_two_and_loses_none": False},
                "passed": False,
            },
            "worst_ndcg_at_10_drop": worst_drop,
        },
        "ranker_params": RANKER_PARAMS, "packages": _package_versions(),
        "model_path": "model.txt", "preprocessor_path": "preprocessor.joblib",
        "feature_schema_path": "feature_schema.json",
    }
    _write_predictions(os.path.join(experiment_dir, "validation_predictions.csv"), scored, numeric_names)
    _write_json_atomic(os.path.join(experiment_dir, "report.json"), report)
    registry_file = registry_file or os.path.join(CACHE_DIR, "ml", "model_registry.json")
    registry = {}
    if os.path.exists(registry_file):
        with open(registry_file, encoding="utf-8") as handle:
            registry = json.load(handle)
    registry["staged_v3"] = {
        "experiment_id": experiment_id, "status": report["status"],
        "eligible_for_test": eligible_for_test,
        "numeric_gate_passed": numeric_gate_passed,
        "validation_comparison_count": comparison_count,
        "created_at": created.isoformat(), "feature_set": "media",
        "signal_mode": "early", "graded_labels": len(train_rows),
        "model_path": os.path.relpath(model_path, os.path.dirname(registry_file)).replace(os.sep, "/"),
        "preprocessor_path": os.path.relpath(preprocessor_path, os.path.dirname(registry_file)).replace(os.sep, "/"),
        "feature_schema_path": os.path.relpath(schema_path, os.path.dirname(registry_file)).replace(os.sep, "/"),
        "training_vod_ids": train_vods, "trained_vod_ids": train_vods,
        "validation_vod_ids": validation_vods,
        "test_vod_ids": [], "dataset_sha256": report["dataset"]["sha256"],
    }
    _write_json_atomic(registry_file, registry)
    return {"experiment_dir": experiment_dir, "report": report}


def finalize_graded_v3_validation(store=None, registry_file=None):
    """Apply only the new baseline-v3 blind votes after the numeric pre-gate."""
    store = store or PeakclipStore()
    registry_file = registry_file or os.path.join(CACHE_DIR, "ml", "model_registry.json")
    if not os.path.exists(registry_file):
        raise ValueError("Model registry не найден")
    with open(registry_file, encoding="utf-8") as handle:
        registry = json.load(handle)
    staged = registry.get("staged_v3")
    if not staged:
        raise ValueError("Graded v3 ещё не обучена")
    if not staged.get("numeric_gate_passed"):
        raise ValueError("Graded v3 не прошла числовой validation gate")
    experiment_id = staged.get("experiment_id")
    comparisons = store.v3_validation_comparisons(experiment_id)
    per_vod = {}
    for item in comparisons:
        if not item["submitted"]:
            per_vod[item["vod_id"]] = None
            continue
        choice = item["overall_choice"]
        per_vod[item["vod_id"]] = (
            "tie" if choice == "tie" else item["mapping"].get(choice, "unknown")
        )
    submitted = sum(choice is not None for choice in per_vod.values())
    v3_wins = sum(choice == "v3" for choice in per_vod.values())
    baseline_wins = sum(choice == "baseline" for choice in per_vod.values())
    ties = sum(choice == "tie" for choice in per_vod.values())
    blind_checks = {
        "three_blind_comparisons": len(comparisons) == 3 and submitted == 3,
        "wins_two_and_loses_none": v3_wins >= 2 and baseline_wins == 0,
    }
    blind_passed = all(blind_checks.values())
    if submitted < 3:
        status = "awaiting_blind_validation"
    elif blind_passed:
        status = "ready_for_test"
    else:
        status = "blind_validation_failed"
    blind = {
        "status": "passed" if blind_passed else "pending" if submitted < 3 else "failed",
        "required": 3, "submitted": submitted, "per_vod": per_vod,
        "v3_wins": v3_wins, "baseline_wins": baseline_wins, "ties": ties,
        "checks": blind_checks, "passed": blind_passed,
    }
    staged.update({
        "status": status,
        "eligible_for_test": blind_passed,
        "blind_validation": blind,
    })
    registry["staged_v3"] = staged
    _write_json_atomic(registry_file, registry)

    model_path = os.path.normpath(os.path.join(
        os.path.dirname(registry_file), staged.get("model_path", ""),
    ))
    report_path = os.path.join(os.path.dirname(model_path), "report.json")
    if os.path.exists(report_path):
        with open(report_path, encoding="utf-8") as handle:
            report = json.load(handle)
        report["status"] = status
        report["eligible_for_test"] = blind_passed
        report["ab"] = blind
        report.setdefault("gate", {})["blind"] = blind
        _write_json_atomic(report_path, report)
    return {
        "experiment_id": experiment_id,
        "status": status,
        "eligible_for_test": blind_passed,
        "numeric_gate_passed": True,
        "blind_validation": blind,
    }


def finalize_graded_v3_test(store, run_id, registry_file=None):
    """Evaluate a submitted one-shot test without refitting the staged model."""
    from graded_evaluation import build_review_report

    session = store.review_session(run_id, reveal=True)
    run = store.run(run_id)
    if not session or not run:
        raise ValueError("Test review не найден")
    if not session["submitted"] or session["label_source"] != "test":
        raise ValueError("Нужен полностью отправленный review с ролью test")
    if run["params"].get("model_track") != "staged_v3":
        raise ValueError("Test должен быть рассчитан замороженной staged_v3 моделью")

    registry_file = registry_file or os.path.join(CACHE_DIR, "ml", "model_registry.json")
    if not os.path.exists(registry_file):
        raise ValueError("Model registry не найден")
    with open(registry_file, encoding="utf-8") as handle:
        registry = json.load(handle)
    staged = registry.get("staged_v3")
    if not staged or not staged.get("eligible_for_test"):
        raise ValueError("Graded v3 ещё не прошла validation gate")

    vod_id = str(run["vod_id"])
    protected = {
        str(item) for item in (
            list(staged.get("training_vod_ids", []))
            + list(staged.get("validation_vod_ids", []))
        )
    }
    if vod_id in protected:
        raise ValueError("Test VOD уже участвовал в training или validation")
    previous_tests = {str(item) for item in staged.get("test_vod_ids", [])}
    if previous_tests and vod_id not in previous_tests:
        raise ValueError("Одноразовый test уже использован на другом VOD")

    review = build_review_report(store, run_id)
    if not review:
        raise ValueError("Test report нельзя построить до отправки всех оценок")
    baseline = review["metrics"]["baseline"]
    model = review["metrics"]["ml"]
    baseline_viral = set(baseline["known_viral_top_10_ids"])
    model_viral = set(model["known_viral_top_10_ids"])
    checks = {
        "ab_not_lost": review["preferred_algorithm"] in {"reranked", "tie"},
        "ndcg_at_10_not_lower": model["ndcg_at_10"] >= baseline["ndcg_at_10"],
        "no_baseline_viral_lost": baseline_viral <= model_viral,
        "single_unseen_test_vod": not previous_tests or previous_tests == {vod_id},
    }
    passed = all(checks.values())
    test_report = {
        "schema_version": 1,
        "experiment_id": staged.get("experiment_id"),
        "run_id": run_id,
        "vod_id": vod_id,
        "evaluated_at": _utc_now().isoformat(),
        "status": "test_passed" if passed else "test_failed",
        "passed": passed,
        "checks": checks,
        "preferred_algorithm": review["preferred_algorithm"],
        "metrics": {"baseline": baseline, "ml": model},
    }
    staged["status"] = test_report["status"]
    staged["test_vod_ids"] = [vod_id]
    staged["test_report"] = test_report
    registry["staged_v3"] = staged
    registry["test_vod_ids"] = sorted(
        {str(item) for item in registry.get("test_vod_ids", [])} | {vod_id}
    )
    temporary = f"{registry_file}.{uuid.uuid4().hex}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(registry, handle, ensure_ascii=False, indent=2)
    os.replace(temporary, registry_file)

    model_path = os.path.normpath(os.path.join(
        os.path.dirname(registry_file), staged.get("model_path", ""),
    ))
    report_path = os.path.join(os.path.dirname(model_path), "test_report.json")
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(test_report, handle, ensure_ascii=False, indent=2)
    return test_report


def run_ablation_suite(store=None, output_root=None, seed=42, experimental=True,
                       include_comparison=False, include_weak=False,
                       modes=("early", "mature"), beta_labels=None, register=None):
    """Train the planned configurations and apply the exact activation gate.

    beta_labels — выгрузка беты в каждый эксперимент набора (см. run_experiment).
    С ней набор по умолчанию модели не регистрирует, а сводку пишет в свой
    ablation_suite.beta.json: сводка набора, из которого выбрана действующая
    модель, остаётся как была.
    """
    if register is None:
        register = beta_labels is None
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
                signal_mode=mode, register=False, beta_labels=beta_labels,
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
        if not register:
            report["decision"] += " Not registered: the active model is unchanged."
        with open(os.path.join(result["experiment_dir"], "report.json"), "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        with open(os.path.join(result["experiment_dir"], "report.md"), "w", encoding="utf-8") as handle:
            handle.write(_report_markdown(report))
        if register:
            write_model_registry(result["experiment_dir"], report)
        selected[mode] = report["experiment_id"]
        gates[mode] = {**report["activation_gate"], "eligible": eligible}

    suite = {
        "schema_version": 1, "created_at": _utc_now().isoformat(),
        "selected_models": selected, "gates": gates,
        "experiments": {key: value["report"]["experiment_id"] for key, value in results.items()},
        "skipped": skipped,
    }
    name = "ablation_suite.json"
    if beta_labels:
        suite.update(beta_labels=os.path.abspath(beta_labels), registered=register)
        name = "ablation_suite.beta.json"
    suite_path = os.path.join(os.path.dirname(output_root), name)
    os.makedirs(os.path.dirname(suite_path), exist_ok=True)
    with open(suite_path, "w", encoding="utf-8") as handle:
        json.dump(suite, handle, ensure_ascii=False, indent=2)
    return {"suite_path": suite_path, "suite": suite, "results": results}
