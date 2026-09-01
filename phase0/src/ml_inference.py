"""Load the latest local LightGBM experiment and rerank chat candidates."""
from __future__ import annotations

import json
import math
import os

import numpy as np

from config import CACHE_DIR
from ml_training import FEATURE_NAMES

try:
    import lightgbm as lgb
except ImportError:  # The normal non-ML installation must still start.
    lgb = None


class ModelUnavailableError(RuntimeError):
    """Raised when no usable local experiment is registered."""


def registry_path(ml_root=None):
    root = ml_root or os.path.join(CACHE_DIR, "ml")
    return os.path.join(root, "model_registry.json")


def read_registry(ml_root=None):
    path = registry_path(ml_root)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        registry = json.load(handle)
    registry["_registry_path"] = path
    return registry


def _number(candidate, name):
    if name == "duration":
        start = candidate.get("clip_start")
        end = candidate.get("clip_end")
        if start is not None and end is not None:
            return max(0.0, float(end) - float(start))
    value = candidate.get(name)
    if value is None or value == "":
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


class LocalCandidateRanker:
    """Thin inference wrapper around an experimental LightGBM Booster."""

    def __init__(self, ml_root=None, booster=None):
        self.ml_root = ml_root or os.path.join(CACHE_DIR, "ml")
        self.registry = read_registry(self.ml_root)
        self._booster = booster

    def status(self):
        if lgb is None and self._booster is None:
            return {
                "available": False,
                "reason": "LightGBM не установлен: установите requirements-ml.txt",
                "trained_vod_ids": [],
            }
        if not self.registry:
            return {
                "available": False,
                "reason": "Нет зарегистрированной модели. Запустите train_ranker.py.",
                "trained_vod_ids": [],
            }
        model_path = self.model_path
        if self._booster is None and not os.path.exists(model_path):
            return {
                "available": False,
                "reason": f"Файл модели не найден: {model_path}",
                "trained_vod_ids": self.registry.get("trained_vod_ids", []),
            }
        return {
            "available": True,
            "reason": "",
            "experiment_id": self.registry.get("active_experiment_id", ""),
            "created_at": self.registry.get("created_at", ""),
            "dataset_sha256": self.registry.get("dataset_sha256", ""),
            "binary_labels": int(self.registry.get("binary_labels", 0)),
            "vod_count": len(self.registry.get("trained_vod_ids", [])),
            "trained_vod_ids": list(self.registry.get("trained_vod_ids", [])),
            "deployment_eligible": bool(
                self.registry.get("deployment_eligible", False)
            ),
        }

    @property
    def model_path(self):
        if not self.registry:
            return ""
        relative = self.registry.get("model_path", "")
        return os.path.normpath(os.path.join(self.ml_root, relative))

    def has_seen(self, vod_id):
        known = (
            set(self.registry.get("trained_vod_ids", []))
            if self.registry else set()
        )
        return str(vod_id) in known

    def _load(self):
        status = self.status()
        if not status["available"]:
            raise ModelUnavailableError(status["reason"])
        if self._booster is None:
            self._booster = lgb.Booster(model_file=self.model_path)
        model_features = list(self._booster.feature_name())
        if model_features != FEATURE_NAMES:
            raise ModelUnavailableError(
                "Схема признаков модели не совпадает с текущим приложением"
            )
        return self._booster

    def rerank(self, candidates):
        if not candidates:
            return []
        booster = self._load()
        matrix = np.asarray(
            [[_number(candidate, name) for name in FEATURE_NAMES]
             for candidate in candidates],
            dtype=np.float64,
        )
        predictions = booster.predict(matrix)
        ranked = []
        for baseline_rank, (candidate, score) in enumerate(
            zip(candidates, predictions, strict=True),
            1,
        ):
            if not math.isfinite(float(score)):
                raise ModelUnavailableError("Модель вернула некорректный score")
            item = dict(candidate)
            item["baseline_rank"] = baseline_rank
            item["ml_score"] = float(score)
            ranked.append(item)
        ranked.sort(key=lambda item: (-item["ml_score"], item["baseline_rank"]))
        for ml_rank, item in enumerate(ranked, 1):
            item["ml_rank"] = ml_rank
        return ranked
