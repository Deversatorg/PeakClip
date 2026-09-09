"""Transparent low-weight targets derived from complete Twitch snapshots."""
from __future__ import annotations

from twitch_clips import TWITCH_FEATURE_VERSION

WEAK_LABEL_SOURCE = "twitch_clips"
WEAK_LABEL_WEIGHT = 0.2


def derive_twitch_weak_labels(candidates, signal_mode):
    """Return unambiguous labels; never create early or incomplete negatives."""
    if signal_mode not in {"early", "mature"}:
        raise ValueError("signal_mode must be early or mature")
    labels = []
    for candidate in candidates:
        twitch = candidate.get("twitch") or {}
        if not twitch.get("collection_complete"):
            continue
        clip_count = int(twitch.get("clip_count") or 0)
        curators = int(twitch.get("distinct_curators") or 0)
        if clip_count > 0:
            labels.append({
                "candidate_id": candidate["candidate_id"], "label": 1,
                "weight": WEAK_LABEL_WEIGHT, "signal_mode": signal_mode,
                "evidence": {
                    "strength": "strong" if curators >= 2 else "weak",
                    "clip_count": clip_count, "distinct_curators": curators,
                    "views_sum_percentile": twitch.get("views_sum_percentile", 0.0),
                    "snapshot_fetched_at": twitch.get("snapshot_fetched_at"),
                },
            })
        elif signal_mode == "mature" and twitch.get("views_used"):
            labels.append({
                "candidate_id": candidate["candidate_id"], "label": 0,
                "weight": WEAK_LABEL_WEIGHT, "signal_mode": signal_mode,
                "evidence": {
                    "strength": "weak_negative", "clip_count": 0,
                    "collection_complete": True,
                    "snapshot_fetched_at": twitch.get("snapshot_fetched_at"),
                },
            })
    return labels


def persist_twitch_weak_labels(store, vod_id, candidates, signal_mode):
    labels = derive_twitch_weak_labels(candidates, signal_mode)
    if labels:
        store.save_weak_labels(
            vod_id, labels, source=WEAK_LABEL_SOURCE,
            feature_version=TWITCH_FEATURE_VERSION,
        )
    return labels
