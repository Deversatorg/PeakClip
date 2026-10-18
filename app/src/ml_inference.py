"""Load a versioned early/mature LightGBM bundle and rerank candidates."""
from __future__ import annotations

import json
import math
import os

from config import BIN_DIR, CACHE_DIR
from ml_features import CHAT_FEATURES, ContextPreprocessor

try:
    import joblib
    import lightgbm as lgb
except ImportError:  # The normal non-ML installation must still start.
    joblib = None
    lgb = None


class ModelUnavailableError(RuntimeError):
    pass


def _has_staged(ml_root):
    """Лежит ли в реестре этой папки замороженная graded v3."""
    try:
        with open(os.path.join(ml_root, "model_registry.json"), encoding="utf-8") as handle:
            return bool(json.load(handle).get("staged_v3"))
    except (OSError, ValueError, AttributeError):
        return False


def default_ml_root(model_track="active"):
    """Resolve ML models root with seamless fallback to bundled repository models.

    1. User's cache directory (CACHE_DIR/ml), if model_registry.json exists.
    2. Bundled repository models in app/bin/models/ranker, if present.
    3. Fallback to CACHE_DIR/ml if neither exists (reports registry not found).

    staged_v3 ищется по реестрам отдельно: первый, где она есть. Реестр в
    cache появляется от своего обучения и staged_v3 может не знать вовсе —
    тогда замороженная модель из бандла иначе была бы не видна, хотя её файлы
    на месте. Действующая модель — как прежде: свой реестр, если он есть.
    """
    cache_root = os.path.join(CACHE_DIR, "ml")
    bundled_root = os.path.join(BIN_DIR, "models", "ranker")
    roots = [root for root in (cache_root, bundled_root)
             if os.path.exists(os.path.join(root, "model_registry.json"))]
    if model_track == "staged_v3":
        for root in roots:
            if _has_staged(root):
                return root
    return roots[0] if roots else cache_root


def registry_path(ml_root=None):
    return os.path.join(ml_root or default_ml_root(), "model_registry.json")


def read_registry(ml_root=None):
    path = registry_path(ml_root)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        registry = json.load(handle)
    registry["_registry_path"] = path
    return registry


class LocalCandidateRanker:
    """Inference wrapper with explicit model-mode selection and safe fallback."""

    def __init__(self, ml_root=None, booster=None, preprocessor=None, signal_mode="auto",
                 model_track="active"):
        if model_track not in {"active", "staged_v3"}:
            raise ValueError("model_track must be active or staged_v3")
        self.ml_root = ml_root or default_ml_root(model_track)
        self.registry = read_registry(self.ml_root)
        self._booster = booster
        self._preprocessor = preprocessor
        self._injected_booster = booster is not None
        self._injected_preprocessor = preprocessor is not None
        self.requested_mode = signal_mode
        self.model_track = model_track
        self.effective_mode = None
        self._loaded_entry_id = None

    def _models(self):
        if not self.registry:
            return {}
        if self.model_track == "staged_v3":
            staged = self.registry.get("staged_v3")
            if not staged:
                return {}
            entry = dict(staged)
            entry.setdefault("active_experiment_id", entry.get("experiment_id", ""))
            entry.setdefault("feature_set", "media")
            entry.setdefault("signal_mode", "early")
            entry.setdefault("deployment_eligible", bool(entry.get("eligible_for_test")))
            return {"early": entry}
        models = self.registry.get("models")
        if models:
            return models
        # Schema v1 had one chat-only model mirrored at the root.
        return {"early": self.registry}

    @staticmethod
    def _trained_vods(entry):
        return list(entry.get("trained_vod_ids", entry.get("training_vod_ids", [])))

    def select_mode(self, signal_mode=None, candidates=None):
        requested = signal_mode or self.requested_mode
        if requested not in {"auto", "early", "mature"}:
            raise ValueError("signal_mode must be auto, early, or mature")
        if requested == "auto":
            observed = {item.get("signal_mode") for item in (candidates or [])}
            requested = "mature" if observed == {"mature"} else "early"
        models = self._models()
        effective = requested if requested in models else ("early" if "early" in models else requested)
        self.effective_mode = effective
        return effective

    def _entry(self, signal_mode=None, candidates=None):
        mode = self.select_mode(signal_mode, candidates=candidates)
        return self._models().get(mode), mode

    def status(self, signal_mode=None):
        if lgb is None and self._booster is None:
            return {
                "available": False,
                "reason": "ML-зависимости не установлены: установите requirements-ml.txt",
                "trained_vod_ids": [], "modes": {},
            }
        if not self.registry:
            return {
                "available": False,
                "reason": "Нет зарегистрированной модели. Запустите train_ranker.py.",
                "trained_vod_ids": [], "modes": {},
            }
        entry, mode = self._entry(signal_mode)
        if not entry:
            return {
                "available": False, "reason": f"Нет модели для режима {mode}",
                "trained_vod_ids": [], "modes": self._mode_summaries(),
            }
        if entry.get("preprocessor_path") and joblib is None and self._preprocessor is None:
            return {
                "available": False,
                "reason": "joblib не установлен: установите requirements-ml.txt",
                "trained_vod_ids": self._trained_vods(entry),
                "modes": self._mode_summaries(),
            }
        model_path = self._path(entry.get("model_path", ""))
        preprocessor_path = self._path(entry.get("preprocessor_path", ""))
        if self._booster is None and not os.path.exists(model_path):
            return {
                "available": False, "reason": f"Файл модели не найден: {model_path}",
                "trained_vod_ids": self._trained_vods(entry),
                "modes": self._mode_summaries(),
            }
        if (
            entry.get("preprocessor_path") and self._preprocessor is None
            and not os.path.exists(preprocessor_path)
        ):
            return {
                "available": False,
                "reason": f"Препроцессор модели не найден: {preprocessor_path}",
                "trained_vod_ids": self._trained_vods(entry),
                "modes": self._mode_summaries(),
            }
        return {
            "available": True, "reason": "", "signal_mode": mode,
            "requested_signal_mode": signal_mode or self.requested_mode,
            "feature_set": entry.get("feature_set", "chat"),
            "experiment_id": entry.get("active_experiment_id", ""),
            "created_at": entry.get("created_at", ""),
            "dataset_sha256": entry.get("dataset_sha256", ""),
            "binary_labels": int(entry.get("binary_labels", 0)),
            "graded_labels": int(entry.get("graded_labels", entry.get("binary_labels", 0))),
            "weak_labels": int(entry.get("weak_labels", 0)),
            "vod_count": len(self._trained_vods(entry)),
            "trained_vod_ids": self._trained_vods(entry),
            "evaluation_vod_ids": list(
                self.registry.get("evaluation_vod_ids", entry.get("evaluation_vod_ids", []))
            ),
            "validation_vod_ids": list(
                self.registry.get("validation_vod_ids", entry.get("validation_vod_ids", []))
            ),
            "test_vod_ids": list(
                self.registry.get("test_vod_ids", entry.get("test_vod_ids", []))
            ),
            "deployment_eligible": bool(entry.get("deployment_eligible", False)),
            "eligible_for_test": bool(entry.get("eligible_for_test", False)),
            "status": entry.get("status", ""),
            "numeric_gate_passed": bool(entry.get("numeric_gate_passed", False)),
            "blind_validation": entry.get("blind_validation", {}),
            "model_track": self.model_track,
            "modes": self._mode_summaries(),
        }

    def _mode_summaries(self):
        return {
            mode: {
                "experiment_id": entry.get("active_experiment_id", ""),
                "feature_set": entry.get("feature_set", "chat"),
                "deployment_eligible": bool(entry.get("deployment_eligible", False)),
                "created_at": entry.get("created_at", ""),
            }
            for mode, entry in self._models().items()
        }

    def _path(self, relative):
        return os.path.normpath(os.path.join(self.ml_root, relative)) if relative else ""

    @property
    def model_path(self):
        entry, _mode = self._entry()
        return self._path(entry.get("model_path", "")) if entry else ""

    def has_seen(self, vod_id):
        known = {
            str(item)
            for entry in self._models().values()
            for item in self._trained_vods(entry)
        }
        return str(vod_id) in known

    def is_evaluation_vod(self, vod_id):
        known = set()
        if self.registry:
            known.update(self.registry.get("evaluation_vod_ids", []))
            known.update(self.registry.get("validation_vod_ids", []))
            known.update(self.registry.get("test_vod_ids", []))
        return str(vod_id) in known

    def _load(self, candidates):
        entry, mode = self._entry(candidates=candidates)
        status = self.status(mode)
        if not status["available"]:
            raise ModelUnavailableError(status["reason"])
        entry_id = entry.get("active_experiment_id", mode)
        if self._loaded_entry_id != entry_id:
            if not self._injected_booster:
                self._booster = lgb.Booster(model_file=self._path(entry["model_path"]))
            if not self._injected_preprocessor:
                if entry.get("preprocessor_path"):
                    self._preprocessor = joblib.load(self._path(entry["preprocessor_path"]))
                else:
                    self._preprocessor = ContextPreprocessor(CHAT_FEATURES)
            self._loaded_entry_id = entry_id
        model_features = list(self._booster.feature_name())
        if model_features != self._preprocessor.output_names():
            raise ModelUnavailableError("Схема признаков model bundle не совпадает с моделью")
        return self._booster, self._preprocessor, status

    def rerank(self, candidates):
        if not candidates:
            return []
        booster, preprocessor, status = self._load(candidates)
        predictions = booster.predict(preprocessor.transform(candidates))
        ranked = []
        for baseline_rank, (candidate, score) in enumerate(
            zip(candidates, predictions, strict=True), 1,
        ):
            if not math.isfinite(float(score)):
                raise ModelUnavailableError("Модель вернула некорректный score")
            item = dict(candidate)
            item["baseline_rank"] = baseline_rank
            item["ml_score"] = float(score)
            item["model_signal_mode"] = status["signal_mode"]
            item["model_feature_set"] = status["feature_set"]
            ranked.append(item)
        ranked.sort(key=lambda item: (-item["ml_score"], item["baseline_rank"]))
        for ml_rank, item in enumerate(ranked, 1):
            item["ml_rank"] = ml_rank
        return ranked
