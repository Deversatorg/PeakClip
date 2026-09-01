"""Focused tests for automatic context signals and model bundles."""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from storage import PeakclipStore
from twitch_clips import TwitchClipCollector, annotate_candidates, resolve_signal_mode


def candidate(index, **overrides):
    value = {
        "candidate_id": f"candidate-{index}", "vod_id": "123",
        "event_seconds": 60 + index, "clip_start": 50 + index,
        "clip_end": 90 + index, "raw_score": 10 + index,
        "z_score": 2.0, "rank_score": 5.0, "rank_percentile": 0.8,
        "coverage": 0.7, "local_baseline": 2.0, "unique_chatters": 8,
        "reaction_users": 4, "reaction_share": 0.5,
    }
    value.update(overrides)
    return value


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        return None

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.calls = []

    def post(self, _url, **kwargs):
        self.calls.append(kwargs["json"])
        value = self.bodies.pop(0)
        if isinstance(value, Exception):
            raise value
        return FakeResponse(value)


def gql_page(edges, has_next, created="2026-08-31T00:00:00Z"):
    return {"data": {"video": {
        "id": "123", "createdAt": created,
        "clips": {"edges": edges, "pageInfo": {"hasNextPage": has_next}},
    }}}


def clip_edge(clip_id, offset, cursor, views=10, curator="viewer"):
    return {"cursor": cursor, "node": {
        "id": clip_id, "slug": clip_id, "title": clip_id,
        "viewCount": views, "createdAt": "2026-08-31T01:00:00Z",
        "durationSeconds": 20, "videoOffsetSeconds": offset,
        "curator": {"login": curator},
    }}


class TwitchClipTests(unittest.TestCase):
    def test_paginated_collection_is_deduplicated_and_cached(self):
        session = FakeSession([
            gql_page([clip_edge("a", 50, "one")], True),
            gql_page([clip_edge("a", 50, "dup"), clip_edge("b", 200, "two")], False),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            collector = TwitchClipCollector(cache_root=tmp, session=session)
            snapshot = collector.get("123", force=True)
            cached = collector.get("123")
        self.assertTrue(snapshot["complete"])
        self.assertEqual([item["id"] for item in snapshot["clips"]], ["a", "b"])
        self.assertEqual(cached["status"], "cached")
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(session.calls[1]["variables"]["after"], "one")

    def test_matching_and_auto_modes_keep_missing_distinct_from_zero(self):
        now = datetime(2026, 9, 1, 12, tzinfo=timezone.utc)
        snapshot = {
            "status": "ok", "complete": True,
            "vod_created_at": (now - timedelta(hours=8)).isoformat(),
            "fetched_at": now.isoformat(),
            "clips": [
                {"id": "a", "video_offset_seconds": 55, "duration_seconds": 20,
                 "view_count": 100, "curator": "one"},
                {"id": "b", "video_offset_seconds": 65, "duration_seconds": 20,
                 "view_count": 50, "curator": "two"},
            ],
        }
        items, status = annotate_candidates(
            [candidate(1), candidate(2, clip_start=200, clip_end=230)],
            snapshot, signal_mode="auto", now=now,
        )
        self.assertEqual(status["effective_mode"], "mature")
        self.assertEqual(items[0]["twitch"]["clip_count"], 2)
        self.assertEqual(items[0]["twitch"]["distinct_curators"], 2)
        self.assertTrue(items[0]["twitch"]["views_used"])
        self.assertEqual(items[1]["twitch"]["clip_count"], 0)

        incomplete = dict(snapshot, complete=False, status="partial")
        self.assertEqual(resolve_signal_mode("auto", incomplete, now=now), "early")
        incomplete_items, _status = annotate_candidates(
            [candidate(2, clip_start=200, clip_end=230)], incomplete, now=now,
        )
        self.assertFalse(incomplete_items[0]["twitch"]["collection_complete"])


class WeakLabelStorageTests(unittest.TestCase):
    def test_weak_labels_are_separate_and_exported_with_lower_weight(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "db.sqlite3"))
            store.start_run("r1", "j1", "123", {}, "v1")
            item = candidate(1)
            item["twitch"] = {"clip_count": 2, "distinct_curators": 2,
                              "collection_complete": True, "views_used": True}
            store.save_candidates("r1", [item], [item["candidate_id"]], [])
            store.save_weak_labels("123", [{
                "candidate_id": item["candidate_id"], "label": 1,
                "weight": 0.2, "signal_mode": "mature",
                "evidence": {"distinct_curators": 2},
            }])
            export = os.path.join(tmp, "dataset.csv")
            self.assertEqual(store.export_training_csv(export), 1)
            with open(export, encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle))
        self.assertEqual(row["label_source"], "twitch_clips")
        self.assertEqual(float(row["sample_weight"]), 0.2)
        self.assertEqual(json.loads(row["evidence_json"])["distinct_curators"], 2)

    def test_evaluation_role_is_persistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PeakclipStore(os.path.join(tmp, "db.sqlite3"))
            store.mark_vod_role("123", "evaluation", "locked test")
            self.assertEqual(store.vod_roles()[0]["role"], "evaluation")


if __name__ == "__main__":
    unittest.main()
