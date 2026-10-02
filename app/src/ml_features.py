"""Versioned numeric/text feature extraction for local candidate models."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

try:
    from sklearn.decomposition import TruncatedSVD
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import FeatureUnion
except ImportError:  # Lightweight clipping still works without requirements-ml.
    TruncatedSVD = None
    TfidfVectorizer = None
    FeatureUnion = None

FEATURE_SCHEMA_VERSION = "context-features-v1"

CHAT_FEATURES = [
    "raw_score", "z_score", "rank_score", "rank_percentile", "coverage",
    "local_baseline", "unique_chatters", "reaction_users", "reaction_share",
    "duration",
]

MEDIA_FEATURES = [
    "mean_rms_db", "peak_rms_db", "event_loudness_delta", "energy_variance",
    "silence_count", "silence_ratio", "speech_ratio", "speech_rate",
    "segment_count", "word_count", "unique_word_ratio", "question_count",
    "exclamation_count", "laughter_token_ratio", "pause_count",
    "mean_pause_seconds", "max_pause_seconds",
]

# YouTube отдаёт не чат, а карту перемоток: интенсивность просмотров по
# бакетам всей записи. Это единственный сигнал «народного интереса» там, и по
# смыслу он занимает место чатовых признаков, но не сходится с ними ни шкалой,
# ни природой (перемотки — накопленный итог за всё время жизни видео, чат —
# живая реакция в секунду события). Поэтому это своя группа, а не подстановка
# значений в chat-признаки: модели на них учатся раздельно.
REPLAY_FEATURES = [
    "replay_value", "replay_value_percentile", "replay_z", "replay_prominence",
    "replay_local_baseline", "replay_score", "replay_rank_percentile",
    "replay_peak_width", "replay_is_local_max", "replay_position_ratio",
    "replay_has_chapter", "replay_bucket_seconds", "duration",
]

TWITCH_EARLY_FEATURES = [
    "twitch_clip_count", "twitch_distinct_curators", "twitch_overlap_score",
    "twitch_best_distance", "twitch_clip_count_percentile",
    "twitch_distinct_curators_percentile", "twitch_overlap_percentile",
    "twitch_collection_complete",
]

TWITCH_MATURE_FEATURES = [
    *TWITCH_EARLY_FEATURES,
    "twitch_views_sum_log", "twitch_views_max_log",
    "twitch_views_sum_percentile", "twitch_views_max_percentile",
    "twitch_views_used",
]

FEATURE_SETS = {"chat", "clips", "media", "combined", "replay", "replay_text"}
TWITCH_SOURCE_KEYS = {
    "twitch_clip_count": "clip_count",
    "twitch_distinct_curators": "distinct_curators",
    "twitch_views_sum_log": "views_sum_log",
    "twitch_views_max_log": "views_max_log",
    "twitch_overlap_score": "overlap_score",
    "twitch_best_distance": "best_distance",
    "twitch_clip_count_percentile": "clip_count_percentile",
    "twitch_distinct_curators_percentile": "distinct_curators_percentile",
    "twitch_views_sum_percentile": "views_sum_percentile",
    "twitch_views_max_percentile": "views_max_percentile",
    "twitch_overlap_percentile": "overlap_percentile",
    "twitch_collection_complete": "collection_complete",
    "twitch_views_used": "views_used",
}


# Наборы собираются из групп, а не наращиваются поверх чата: у YouTube
# чатовых признаков не существует вовсе, и «chat + что-то» там не набирается.
REPLAY_SETS = {"replay", "replay_text"}
TEXT_SETS = {"media", "combined", "replay_text"}


def feature_names(feature_set="chat", signal_mode="early"):
    if feature_set not in FEATURE_SETS:
        raise ValueError(f"unknown feature set: {feature_set}")
    if signal_mode not in {"early", "mature"}:
        raise ValueError("signal_mode must be early or mature")
    if feature_set in REPLAY_SETS:
        # duration уже входит в REPLAY_FEATURES, из медийных её не добираем.
        return [*REPLAY_FEATURES, *MEDIA_FEATURES]
    names = list(CHAT_FEATURES)
    if feature_set in {"media", "combined"}:
        names.extend(MEDIA_FEATURES)
    if feature_set in {"clips", "combined"}:
        names.extend(
            TWITCH_MATURE_FEATURES if signal_mode == "mature" else TWITCH_EARLY_FEATURES
        )
    return names


def uses_text(feature_set):
    return feature_set in TEXT_SETS


def platform_of(feature_set):
    """Какой источник кандидатов нужен набору: youtube (перемотки) или twitch (чат)."""
    return "youtube" if feature_set in REPLAY_SETS else "twitch"


def _number(value):
    if value is None or value == "":
        return float("nan")
    if isinstance(value, bool):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def value_from_payload(payload, name):
    if name == "duration":
        start, end = payload.get("clip_start"), payload.get("clip_end")
        if start is not None and end is not None:
            return max(0.0, _number(end) - _number(start))
    if name in payload:
        return _number(payload.get(name))
    if name in MEDIA_FEATURES:
        acoustic = payload.get("acoustic") or {}
        transcript = payload.get("transcript_features") or {}
        return _number(acoustic.get(name, transcript.get(name)))
    if name in REPLAY_FEATURES:
        # Признаки перемоток кладёт youtube_analyzer — плоско в кандидата, но
        # вложенный словарь тоже читаем: так же устроены медийные признаки.
        replay = payload.get("replay") or {}
        return _number(replay.get(name, replay.get(name.removeprefix("replay_"))))
    source = TWITCH_SOURCE_KEYS.get(name)
    if source:
        twitch = payload.get("twitch") or {}
        if twitch.get("collection_status") in {"error", "disabled"}:
            return float("nan")
        return _number(twitch.get(source))
    return float("nan")


def row_payload(row):
    return (
        row.get("feature_payload")
        or row.get("features_payload")
        or row.get("features")
        or row
    )


def row_text(row):
    payload = row_payload(row)
    return str(row.get("transcript_text") or payload.get("transcript_text") or "").strip()


class ContextPreprocessor:
    """Fold-local numeric + TF-IDF/SVD transformer saved with the model."""

    def __init__(self, numeric_names, include_text=False, seed=42, max_text_components=16):
        self.numeric_names = list(numeric_names)
        self.include_text = bool(include_text)
        self.seed = int(seed)
        self.max_text_components = int(max_text_components)
        self.vectorizer = None
        self.svd = None
        self.text_feature_names = []
        self.fitted_vod_ids = []

    def _numeric(self, rows):
        return np.asarray([
            [value_from_payload(row_payload(row), name) for name in self.numeric_names]
            for row in rows
        ], dtype=np.float64)

    def fit(self, rows):
        self.fitted_vod_ids = sorted({str(row.get("vod_id", "")) for row in rows})
        if not self.include_text:
            return self
        if TfidfVectorizer is None:
            raise RuntimeError(
                "scikit-learn is not installed. Run: pip install -r requirements-ml.txt"
            )
        texts = [row_text(row) for row in rows]
        if not any(texts):
            return self
        self.vectorizer = FeatureUnion([
            ("word", TfidfVectorizer(
                ngram_range=(1, 2), max_features=1200, sublinear_tf=True,
                strip_accents="unicode",
            )),
            ("char", TfidfVectorizer(
                analyzer="char_wb", ngram_range=(3, 5), max_features=1200,
                sublinear_tf=True,
            )),
        ])
        matrix = self.vectorizer.fit_transform(texts)
        components = min(
            self.max_text_components,
            max(0, matrix.shape[0] - 1),
            max(0, matrix.shape[1] - 1),
        )
        if components > 0:
            self.svd = TruncatedSVD(n_components=components, random_state=self.seed)
            self.svd.fit(matrix)
            self.text_feature_names = [f"text_svd_{index:02d}" for index in range(components)]
        return self

    def transform(self, rows):
        numeric = self._numeric(rows)
        if self.vectorizer is None or self.svd is None:
            matrix = numeric
        else:
            text_matrix = self.svd.transform(
                self.vectorizer.transform([row_text(row) for row in rows])
            )
            matrix = np.hstack((numeric, text_matrix))
        return pd.DataFrame(matrix, columns=self.output_names(), dtype=np.float64)

    def fit_transform(self, rows):
        return self.fit(rows).transform(rows)

    def output_names(self):
        return [*self.numeric_names, *self.text_feature_names]

    def schema(self):
        return {
            "schema_version": FEATURE_SCHEMA_VERSION,
            "numeric_features": self.numeric_names,
            "text_features": self.text_feature_names,
            "include_text": self.include_text,
            "fitted_vod_ids": self.fitted_vod_ids,
        }


def finite_or_nan(value):
    number = _number(value)
    return number if math.isfinite(number) else float("nan")
