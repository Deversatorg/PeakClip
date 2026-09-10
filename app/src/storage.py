"""SQLite persistence for reranker runs, lore, blind comparisons and labels."""
from __future__ import annotations

import csv
import json
import os
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from config import CACHE_DIR
from clip_store import ClipVersionStore

SCHEMA_VERSION = 6

LABEL_SOURCES = {"training", "validation", "test"}
REVIEW_STATUSES = {"graded", "invalid"}
MOMENT_TYPES = {
    "humor", "reaction", "fail", "gameplay_skill", "story",
    "music_performance", "relationship_drama", "other",
}
ISSUE_TAGS = {
    "bad_start", "bad_end", "no_audio", "weak_visual", "needs_context",
    "duplicate", "technical_error",
}
LABEL_SCHEMA_VERSION = "relevance-v2"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class PeakclipStore(ClipVersionStore):
    def __init__(self, path=None):
        os.makedirs(CACHE_DIR, exist_ok=True)
        self.path = path or os.path.join(CACHE_DIR, "peakclip.sqlite3")
        self.migrate()

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def migrate(self):
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS lore_sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL UNIQUE,
                    channel TEXT NOT NULL DEFAULT '',
                    source_type TEXT NOT NULL DEFAULT 'fan',
                    trust_weight REAL NOT NULL DEFAULT 1.0,
                    last_attempt_at TEXT,
                    last_success_at TEXT,
                    last_error TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS lore_posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id INTEGER NOT NULL REFERENCES lore_sources(id) ON DELETE CASCADE,
                    message_id TEXT NOT NULL,
                    published_at TEXT,
                    text TEXT NOT NULL,
                    permalink TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(source_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS lore_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_post_id INTEGER REFERENCES lore_posts(id) ON DELETE SET NULL,
                    fact_type TEXT NOT NULL,
                    description TEXT NOT NULL,
                    event_date TEXT,
                    expires_at TEXT,
                    is_ad INTEGER NOT NULL DEFAULT 0,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    embedding_json TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS lore_fact_entities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fact_id INTEGER NOT NULL REFERENCES lore_facts(id) ON DELETE CASCADE,
                    entity TEXT NOT NULL,
                    alias TEXT NOT NULL,
                    UNIQUE(fact_id, alias)
                );
                CREATE TABLE IF NOT EXISTS candidate_runs (
                    run_id TEXT PRIMARY KEY,
                    job_id TEXT,
                    vod_id TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    completed_at TEXT,
                    algorithm_version TEXT NOT NULL,
                    model TEXT,
                    embedding_model TEXT,
                    prompt_version TEXT,
                    status TEXT NOT NULL,
                    params_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidates (
                    run_id TEXT NOT NULL REFERENCES candidate_runs(run_id) ON DELETE CASCADE,
                    candidate_id TEXT NOT NULL,
                    baseline_rank INTEGER,
                    rerank_rank INTEGER,
                    features_json TEXT NOT NULL,
                    scores_json TEXT NOT NULL,
                    PRIMARY KEY(run_id, candidate_id)
                );
                CREATE TABLE IF NOT EXISTS candidate_lore_hits (
                    run_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    fact_id INTEGER NOT NULL REFERENCES lore_facts(id) ON DELETE CASCADE,
                    rank_order INTEGER NOT NULL,
                    score REAL NOT NULL,
                    PRIMARY KEY(run_id, candidate_id, fact_id)
                );
                CREATE TABLE IF NOT EXISTS comparisons (
                    comparison_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL UNIQUE REFERENCES candidate_runs(run_id) ON DELETE CASCADE,
                    set_a_json TEXT NOT NULL,
                    set_b_json TEXT NOT NULL,
                    mapping_json TEXT NOT NULL,
                    revealed INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    comparison_id TEXT NOT NULL REFERENCES comparisons(comparison_id) ON DELETE CASCADE,
                    overall_choice TEXT,
                    candidate_id TEXT,
                    verdict TEXT,
                    start_delta REAL,
                    end_delta REAL,
                    note TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS training_labels (
                    run_id TEXT NOT NULL REFERENCES candidate_runs(run_id) ON DELETE CASCADE,
                    candidate_id TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    start_delta REAL NOT NULL DEFAULT 0,
                    end_delta REAL NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, candidate_id),
                    FOREIGN KEY(run_id, candidate_id)
                        REFERENCES candidates(run_id, candidate_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS dataset_vods (
                    vod_id TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS weak_labels (
                    vod_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    signal_mode TEXT NOT NULL,
                    label INTEGER NOT NULL,
                    weight REAL NOT NULL,
                    evidence_json TEXT NOT NULL,
                    feature_version TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(vod_id, candidate_id, source, feature_version)
                );
                CREATE TABLE IF NOT EXISTS candidate_annotations (
                    run_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    streamer_id TEXT NOT NULL DEFAULT '',
                    label_source TEXT NOT NULL,
                    relevance INTEGER,
                    review_status TEXT NOT NULL,
                    moment_types_json TEXT NOT NULL DEFAULT '[]',
                    issue_tags_json TEXT NOT NULL DEFAULT '[]',
                    known_viral INTEGER NOT NULL DEFAULT 0,
                    external_url TEXT NOT NULL DEFAULT '',
                    start_delta REAL NOT NULL DEFAULT 0,
                    end_delta REAL NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    sample_weight REAL NOT NULL DEFAULT 1.0,
                    label_schema_version TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, candidate_id),
                    FOREIGN KEY(run_id, candidate_id)
                        REFERENCES candidates(run_id, candidate_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS comparison_feedback (
                    comparison_id TEXT PRIMARY KEY
                        REFERENCES comparisons(comparison_id) ON DELETE CASCADE,
                    overall_choice TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS review_sessions (
                    run_id TEXT PRIMARY KEY
                        REFERENCES candidate_runs(run_id) ON DELETE CASCADE,
                    comparison_id TEXT NOT NULL UNIQUE
                        REFERENCES comparisons(comparison_id) ON DELETE CASCADE,
                    streamer_id TEXT NOT NULL DEFAULT '',
                    label_source TEXT NOT NULL,
                    review_ids_json TEXT NOT NULL,
                    display_order_json TEXT NOT NULL,
                    preview_failures_json TEXT NOT NULL DEFAULT '[]',
                    submitted INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS review_drafts (
                    run_id TEXT PRIMARY KEY
                        REFERENCES review_sessions(run_id) ON DELETE CASCADE,
                    ratings_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS review_previews (
                    run_id TEXT NOT NULL REFERENCES review_sessions(run_id) ON DELETE CASCADE,
                    candidate_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    clip_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, candidate_id)
                );
                CREATE TABLE IF NOT EXISTS manual_moments (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES review_sessions(run_id) ON DELETE CASCADE,
                    vod_id TEXT NOT NULL,
                    event_seconds REAL NOT NULL,
                    start_seconds REAL,
                    end_seconds REAL,
                    relevance INTEGER NOT NULL,
                    moment_types_json TEXT NOT NULL DEFAULT '[]',
                    known_viral INTEGER NOT NULL DEFAULT 0,
                    external_url TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    matched_candidate_id TEXT,
                    match_distance REAL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS v3_validation_comparisons (
                    comparison_id TEXT PRIMARY KEY,
                    experiment_id TEXT NOT NULL,
                    source_run_id TEXT NOT NULL
                        REFERENCES candidate_runs(run_id) ON DELETE CASCADE,
                    vod_id TEXT NOT NULL,
                    set_a_json TEXT NOT NULL,
                    set_b_json TEXT NOT NULL,
                    mapping_json TEXT NOT NULL,
                    rankings_json TEXT NOT NULL,
                    revealed INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(experiment_id, vod_id)
                );
                CREATE TABLE IF NOT EXISTS v3_validation_feedback (
                    comparison_id TEXT PRIMARY KEY
                        REFERENCES v3_validation_comparisons(comparison_id)
                        ON DELETE CASCADE,
                    overall_choice TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_lore_posts_source ON lore_posts(source_id, message_id);
                CREATE INDEX IF NOT EXISTS idx_lore_facts_expiry ON lore_facts(expires_at, pinned);
                CREATE INDEX IF NOT EXISTS idx_feedback_comparison ON feedback(comparison_id);
                CREATE INDEX IF NOT EXISTS idx_training_labels_verdict
                    ON training_labels(verdict, run_id);
                CREATE INDEX IF NOT EXISTS idx_dataset_vods_role
                    ON dataset_vods(role, vod_id);
                CREATE INDEX IF NOT EXISTS idx_weak_labels_source
                    ON weak_labels(source, signal_mode, vod_id);
                CREATE INDEX IF NOT EXISTS idx_candidate_annotations_source
                    ON candidate_annotations(label_source, relevance, run_id);
                CREATE INDEX IF NOT EXISTS idx_manual_moments_vod
                    ON manual_moments(vod_id, relevance);
                CREATE INDEX IF NOT EXISTS idx_v3_validation_experiment
                    ON v3_validation_comparisons(experiment_id, vod_id);
                """
            )
            self.migrate_clip_versions(db)
            # Preserve old binary truth without pretending it had graded detail.
            # Skips remain in the legacy table for audit, but are not trainable.
            db.execute(
                """INSERT OR IGNORE INTO candidate_annotations
                   (run_id, candidate_id, streamer_id, label_source, relevance,
                    review_status, moment_types_json, issue_tags_json, known_viral,
                    external_url, start_delta, end_delta, note, sample_weight,
                    label_schema_version, created_at, updated_at)
                   SELECT t.run_id, t.candidate_id, 'buster',
                          CASE WHEN d.role IN ('validation', 'test') THEN d.role
                               ELSE 'training' END,
                          CASE t.verdict WHEN 'approve' THEN 2 ELSE 0 END,
                          'graded', '[]', '[]', 0, '', t.start_delta, t.end_delta,
                          t.note, 0.5, 'legacy-binary-v1', t.created_at, t.updated_at
                   FROM training_labels t
                   JOIN candidate_runs r ON r.run_id=t.run_id
                   LEFT JOIN dataset_vods d ON d.vod_id=r.vod_id
                   WHERE t.verdict IN ('approve', 'reject')"""
            )
            db.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (SCHEMA_VERSION, utc_now()),
            )

    def start_run(self, run_id, job_id, vod_id, params, algorithm_version,
                  model=None, embedding_model=None, prompt_version=None):
        with self.connect() as db:
            existing = db.execute('SELECT vod_id FROM candidate_runs WHERE run_id=?', (run_id,)).fetchone()
            if existing and existing['vod_id'] != str(vod_id):
                raise ValueError('Cannot reuse a run ID for another source')
            db.execute(
                """INSERT INTO candidate_runs
                   (run_id, job_id, vod_id, started_at, completed_at, algorithm_version,
                    model, embedding_model, prompt_version, status, params_json)
                   VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, 'running', ?)
                   ON CONFLICT(run_id) DO UPDATE SET
                     job_id=excluded.job_id, completed_at=NULL, status='running',
                     algorithm_version=excluded.algorithm_version, model=excluded.model,
                     embedding_model=excluded.embedding_model, prompt_version=excluded.prompt_version,
                     params_json=excluded.params_json""",
                (run_id, job_id, vod_id, utc_now(), algorithm_version, model,
                 embedding_model, prompt_version, json.dumps(params, ensure_ascii=False)),
            )

    def finish_run(self, run_id, status):
        with self.connect() as db:
            db.execute(
                "UPDATE candidate_runs SET completed_at=?, status=? WHERE run_id=?",
                (utc_now(), status, run_id),
            )

    def run(self, run_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM candidate_runs WHERE run_id=?", (run_id,),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["params"] = json.loads(result.pop("params_json") or "{}")
        return result

    def run_candidates(self, run_id):
        with self.connect() as db:
            rows = db.execute(
                """SELECT candidate_id, baseline_rank, rerank_rank,
                          features_json, scores_json FROM candidates
                   WHERE run_id=? ORDER BY COALESCE(baseline_rank, 999999), candidate_id""",
                (run_id,),
            ).fetchall()
        output = []
        for row in rows:
            item = json.loads(row["features_json"] or "{}")
            item["candidate_id"] = row["candidate_id"]
            item["baseline_rank"] = row["baseline_rank"]
            item["ml_rank"] = row["rerank_rank"]
            scores = json.loads(row["scores_json"] or "{}")
            if scores:
                item["rerank"] = scores
            output.append(item)
        return output

    def save_candidates(self, run_id, candidates, baseline_ids, reranked_ids):
        baseline_rank = {cid: i + 1 for i, cid in enumerate(baseline_ids)}
        rerank_rank = {cid: i + 1 for i, cid in enumerate(reranked_ids)}
        with self.connect() as db:
            for candidate in candidates:
                cid = candidate["candidate_id"]
                scores = candidate.get("rerank", {})
                db.execute(
                    """INSERT INTO candidates
                       (run_id, candidate_id, baseline_rank, rerank_rank,
                        features_json, scores_json) VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(run_id,candidate_id) DO UPDATE SET
                         baseline_rank=excluded.baseline_rank, rerank_rank=excluded.rerank_rank,
                         features_json=excluded.features_json, scores_json=excluded.scores_json""",
                    (run_id, cid, baseline_rank.get(cid), rerank_rank.get(cid),
                     json.dumps(candidate, ensure_ascii=False),
                     json.dumps(scores, ensure_ascii=False)),
                )

    def update_candidate_features(self, run_id, candidate_id, patch):
        """Merge a reproducible enrichment patch into one stored candidate."""
        with self.connect() as db:
            row = db.execute(
                "SELECT features_json FROM candidates WHERE run_id=? AND candidate_id=?",
                (run_id, candidate_id),
            ).fetchone()
            if not row:
                raise KeyError((run_id, candidate_id))
            features = json.loads(row["features_json"] or "{}")
            features.update(patch)
            db.execute(
                "UPDATE candidates SET features_json=? WHERE run_id=? AND candidate_id=?",
                (json.dumps(features, ensure_ascii=False), run_id, candidate_id),
            )
        return features

    def mark_vod_role(self, vod_id, role, note=""):
        if role not in {"training", "validation", "test", "evaluation", "excluded"}:
            raise ValueError("role must be training, validation, test, evaluation, or excluded")
        now = utc_now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO dataset_vods(vod_id, role, note, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(vod_id) DO UPDATE SET
                     role=excluded.role, note=excluded.note, updated_at=excluded.updated_at""",
                (str(vod_id), role, str(note)[:2000], now, now),
            )
            if role in LABEL_SOURCES:
                db.execute(
                    """UPDATE candidate_annotations SET label_source=?, updated_at=?
                       WHERE run_id IN (
                         SELECT run_id FROM candidate_runs WHERE vod_id=?
                       )""",
                    (role, now, str(vod_id)),
                )

    def vod_roles(self):
        with self.connect() as db:
            rows = db.execute(
                "SELECT vod_id, role, note, updated_at FROM dataset_vods ORDER BY vod_id"
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _validate_tags(values, allowed, field):
        values = list(dict.fromkeys(str(value) for value in (values or [])))
        invalid = sorted(set(values) - allowed)
        if invalid:
            raise ValueError(f"unknown {field}: {', '.join(invalid)}")
        return values

    @classmethod
    def _normalize_annotation(cls, rating, *, default_source="training",
                              default_streamer="buster", default_weight=1.0):
        status = str(rating.get("review_status") or "graded")
        if status not in REVIEW_STATUSES:
            raise ValueError("review_status must be graded or invalid")
        relevance = rating.get("relevance")
        if status == "graded":
            try:
                relevance = int(relevance)
            except (TypeError, ValueError) as exc:
                raise ValueError("graded candidate requires relevance 0..3") from exc
            if relevance not in {0, 1, 2, 3}:
                raise ValueError("relevance must be within 0..3")
        else:
            relevance = None
        source = str(rating.get("label_source") or default_source)
        if source not in LABEL_SOURCES:
            raise ValueError("label_source must be training, validation, or test")
        start_delta = float(rating.get("start_delta", 0))
        end_delta = float(rating.get("end_delta", 0))
        if not (-30 <= start_delta <= 30 and -30 <= end_delta <= 30):
            raise ValueError("boundary deltas must be within -30..30 seconds")
        moment_types = cls._validate_tags(
            rating.get("moment_types"), MOMENT_TYPES, "moment type",
        )
        issue_tags = cls._validate_tags(
            rating.get("issue_tags"), ISSUE_TAGS, "issue tag",
        )
        if status == "invalid" and not issue_tags:
            issue_tags = ["technical_error"]
        return {
            "candidate_id": str(rating.get("candidate_id", "")),
            "streamer_id": str(rating.get("streamer_id") or default_streamer)[:100],
            "label_source": source,
            "relevance": relevance,
            "review_status": status,
            "moment_types": moment_types,
            "issue_tags": issue_tags,
            "known_viral": bool(rating.get("known_viral", False)),
            "external_url": str(rating.get("external_url") or "")[:2000],
            "start_delta": start_delta,
            "end_delta": end_delta,
            "note": str(rating.get("note") or "")[:2000],
            "sample_weight": float(rating.get("sample_weight", default_weight)),
            "label_schema_version": str(
                rating.get("label_schema_version") or LABEL_SCHEMA_VERSION
            ),
        }

    def create_review_session(self, run_id, comparison_id, review_ids,
                              display_order, streamer_id="buster",
                              label_source="validation", preview_failures=None):
        if label_source not in LABEL_SOURCES:
            raise ValueError("invalid review label_source")
        review_ids = list(dict.fromkeys(map(str, review_ids)))
        display_order = list(dict.fromkeys(map(str, display_order)))
        if set(review_ids) != set(display_order):
            raise ValueError("display order must contain every review candidate exactly once")
        now = utc_now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO review_sessions
                   (run_id, comparison_id, streamer_id, label_source,
                    review_ids_json, display_order_json, preview_failures_json,
                    submitted, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                   ON CONFLICT(run_id) DO UPDATE SET
                     comparison_id=excluded.comparison_id,
                     streamer_id=excluded.streamer_id,
                     label_source=excluded.label_source,
                     review_ids_json=excluded.review_ids_json,
                     display_order_json=excluded.display_order_json,
                     preview_failures_json=excluded.preview_failures_json,
                     updated_at=excluded.updated_at""",
                (run_id, comparison_id, streamer_id, label_source,
                 json.dumps(review_ids), json.dumps(display_order),
                 json.dumps(preview_failures or [], ensure_ascii=False), now, now),
            )
        return self.review_session(run_id)

    def update_review_previews(self, run_id, review_ids, display_order=None,
                               preview_failures=None):
        review_ids = list(dict.fromkeys(map(str, review_ids)))
        display_order = list(display_order or review_ids)
        display_order = [cid for cid in display_order if cid in set(review_ids)]
        if set(display_order) != set(review_ids):
            display_order.extend(cid for cid in review_ids if cid not in display_order)
        with self.connect() as db:
            db.execute(
                """UPDATE review_sessions SET review_ids_json=?, display_order_json=?,
                          preview_failures_json=?, updated_at=? WHERE run_id=?""",
                (json.dumps(review_ids), json.dumps(display_order),
                 json.dumps(preview_failures or [], ensure_ascii=False), utc_now(), run_id),
            )

    def save_review_preview(self, run_id, candidate_id, record=None, error=""):
        if record:
            self.save_clip_version(run_id, record)
        status = "ready" if record else "error"
        with self.connect() as db:
            db.execute(
                """INSERT INTO review_previews
                   (run_id, candidate_id, status, clip_json, error, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(run_id, candidate_id) DO UPDATE SET
                     status=excluded.status, clip_json=excluded.clip_json,
                     error=excluded.error, updated_at=excluded.updated_at""",
                (run_id, str(candidate_id), status,
                 json.dumps(record or {}, ensure_ascii=False), str(error or "")[:2000],
                 utc_now()),
            )

    def review_previews(self, run_id):
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM review_previews WHERE run_id=? ORDER BY updated_at", (run_id,),
            ).fetchall()
        return [{
            "candidate_id": row["candidate_id"], "status": row["status"],
            "clip": json.loads(row["clip_json"] or "{}"), "error": row["error"],
            "updated_at": row["updated_at"],
        } for row in rows]

    def review_session(self, run_id, reveal=False):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM review_sessions WHERE run_id=?", (run_id,),
            ).fetchone()
            if not row:
                return None
            draft = db.execute(
                "SELECT ratings_json, updated_at FROM review_drafts WHERE run_id=?", (run_id,),
            ).fetchone()
            overall = db.execute(
                "SELECT * FROM comparison_feedback WHERE comparison_id=?",
                (row["comparison_id"],),
            ).fetchone()
        comparison = self.comparison(row["comparison_id"], reveal=reveal)
        result = dict(row)
        for key in ("review_ids_json", "display_order_json", "preview_failures_json"):
            result[key.removesuffix("_json")] = json.loads(result.pop(key) or "[]")
        result["submitted"] = bool(result["submitted"])
        result["comparison"] = comparison
        result["draft"] = json.loads(draft["ratings_json"]) if draft else []
        result["draft_updated_at"] = draft["updated_at"] if draft else None
        result["overall_choice"] = overall["overall_choice"] if overall else None
        return result

    def save_review_draft(self, run_id, ratings):
        session = self.review_session(run_id)
        if not session:
            raise KeyError(run_id)
        if session["submitted"]:
            raise ValueError("review is already submitted")
        valid_ids = set(session["review_ids"])
        normalized = []
        seen = set()
        for rating in ratings:
            candidate_id = str(rating.get("candidate_id", ""))
            if not candidate_id or candidate_id not in valid_ids or candidate_id in seen:
                raise ValueError("draft contains an unknown or duplicate candidate")
            seen.add(candidate_id)
            normalized.append(dict(rating, candidate_id=candidate_id))
        with self.connect() as db:
            db.execute(
                """INSERT INTO review_drafts(run_id, ratings_json, updated_at)
                   VALUES (?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET
                     ratings_json=excluded.ratings_json, updated_at=excluded.updated_at""",
                (run_id, json.dumps(normalized, ensure_ascii=False), utc_now()),
            )
        return {"run_id": run_id, "saved": len(normalized)}

    def submit_review(self, run_id, overall_choice, ratings):
        if overall_choice not in {"A", "B", "tie"}:
            raise ValueError("overall_choice must be A, B, or tie")
        session = self.review_session(run_id)
        if not session:
            raise KeyError(run_id)
        valid_ids = set(session["review_ids"])
        normalized = [self._normalize_annotation(
            rating,
            default_source=session["label_source"],
            default_streamer=session["streamer_id"],
        ) for rating in ratings]
        submitted_ids = [rating["candidate_id"] for rating in normalized]
        if len(set(submitted_ids)) != len(submitted_ids):
            raise ValueError("each candidate must be rated exactly once")
        if set(submitted_ids) != valid_ids:
            raise ValueError("every available preview must be rated")
        preview_status = {
            item["candidate_id"]: item["status"]
            for item in self.review_previews(run_id)
        }
        for rating in normalized:
            if (
                preview_status.get(rating["candidate_id"]) == "error"
                and rating["review_status"] != "invalid"
            ):
                raise ValueError("failed preview must be marked invalid")
        now = utc_now()
        with self.connect() as db:
            for rating in normalized:
                db.execute(
                    """INSERT INTO candidate_annotations
                       (run_id, candidate_id, streamer_id, label_source, relevance,
                        review_status, moment_types_json, issue_tags_json, known_viral,
                        external_url, start_delta, end_delta, note, sample_weight,
                        label_schema_version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(run_id, candidate_id) DO UPDATE SET
                         streamer_id=excluded.streamer_id,
                         label_source=excluded.label_source,
                         relevance=excluded.relevance,
                         review_status=excluded.review_status,
                         moment_types_json=excluded.moment_types_json,
                         issue_tags_json=excluded.issue_tags_json,
                         known_viral=excluded.known_viral,
                         external_url=excluded.external_url,
                         start_delta=excluded.start_delta,
                         end_delta=excluded.end_delta,
                         note=excluded.note,
                         sample_weight=excluded.sample_weight,
                         label_schema_version=excluded.label_schema_version,
                         updated_at=excluded.updated_at""",
                    (run_id, rating["candidate_id"], rating["streamer_id"],
                     rating["label_source"], rating["relevance"], rating["review_status"],
                     json.dumps(rating["moment_types"]), json.dumps(rating["issue_tags"]),
                     int(rating["known_viral"]), rating["external_url"],
                     rating["start_delta"], rating["end_delta"], rating["note"],
                     rating["sample_weight"], rating["label_schema_version"], now, now),
                )
            db.execute(
                """INSERT INTO comparison_feedback
                   (comparison_id, overall_choice, created_at, updated_at)
                   VALUES (?, ?, ?, ?) ON CONFLICT(comparison_id) DO UPDATE SET
                     overall_choice=excluded.overall_choice, updated_at=excluded.updated_at""",
                (session["comparison_id"], overall_choice, now, now),
            )
            db.execute(
                "UPDATE comparisons SET revealed=1 WHERE comparison_id=?",
                (session["comparison_id"],),
            )
            db.execute(
                "UPDATE review_sessions SET submitted=1, updated_at=? WHERE run_id=?",
                (now, run_id),
            )
            db.execute("DELETE FROM review_drafts WHERE run_id=?", (run_id,))
        return self.review_session(run_id, reveal=True)

    def annotations(self, run_id=None, sources=None):
        query = "SELECT * FROM candidate_annotations"
        clauses, params = [], []
        if run_id:
            clauses.append("run_id=?")
            params.append(run_id)
        if sources:
            placeholders = ",".join("?" for _ in sources)
            clauses.append(f"label_source IN ({placeholders})")
            params.extend(sources)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY run_id, candidate_id"
        with self.connect() as db:
            rows = db.execute(query, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["moment_types"] = json.loads(item.pop("moment_types_json") or "[]")
            item["issue_tags"] = json.loads(item.pop("issue_tags_json") or "[]")
            item["known_viral"] = bool(item["known_viral"])
            result.append(item)
        return result

    def save_manual_moment(self, run_id, moment):
        session = self.review_session(run_id)
        if not session:
            raise KeyError(run_id)
        event_seconds = float(moment["event_seconds"])
        relevance = int(moment.get("relevance", 2))
        if relevance not in {2, 3}:
            raise ValueError("manual moment relevance must be 2 or 3")
        moment_types = self._validate_tags(
            moment.get("moment_types"), MOMENT_TYPES, "moment type",
        )
        with self.connect() as db:
            run = db.execute(
                "SELECT vod_id FROM candidate_runs WHERE run_id=?", (run_id,),
            ).fetchone()
            candidates = db.execute(
                "SELECT candidate_id, features_json FROM candidates WHERE run_id=?", (run_id,),
            ).fetchall()
            if not run:
                raise KeyError(run_id)
            matched_id, matched_distance = None, None
            for candidate in candidates:
                features = json.loads(candidate["features_json"] or "{}")
                start = features.get("clip_start")
                end = features.get("clip_end")
                event = float(features.get("event_seconds", 0))
                distance = abs(event - event_seconds)
                overlaps = start is not None and end is not None and float(start) <= event_seconds <= float(end)
                if overlaps:
                    distance = 0.0
                if distance <= 30 and (matched_distance is None or distance < matched_distance):
                    matched_id, matched_distance = candidate["candidate_id"], distance
            now = utc_now()
            moment_id = str(moment.get("id") or f"manual-{uuid.uuid4().hex}")
            db.execute(
                """INSERT INTO manual_moments
                   (id, run_id, vod_id, event_seconds, start_seconds, end_seconds,
                    relevance, moment_types_json, known_viral, external_url, note,
                    matched_candidate_id, match_distance, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (moment_id, run_id, run["vod_id"], event_seconds,
                 moment.get("start_seconds"), moment.get("end_seconds"), relevance,
                 json.dumps(moment_types), int(bool(moment.get("known_viral", False))),
                 str(moment.get("external_url") or "")[:2000],
                 str(moment.get("note") or "")[:2000], matched_id, matched_distance,
                 now, now),
            )
        return {"id": moment_id, "matched_candidate_id": matched_id,
                "match_distance": matched_distance,
                "kind": "ranking_miss" if matched_id else "candidate_miss"}

    def manual_moments(self, run_id=None):
        query, params = "SELECT * FROM manual_moments", ()
        if run_id:
            query += " WHERE run_id=?"
            params = (run_id,)
        query += " ORDER BY created_at"
        with self.connect() as db:
            rows = db.execute(query, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["moment_types"] = json.loads(item.pop("moment_types_json") or "[]")
            item["known_viral"] = bool(item["known_viral"])
            result.append(item)
        return result

    def save_weak_labels(self, vod_id, labels, source="twitch_clips",
                         feature_version="twitch-clips-v1"):
        """Upsert low-weight automatic labels without touching manual truth."""
        now = utc_now()
        with self.connect() as db:
            for item in labels:
                label = int(item["label"])
                weight = float(item.get("weight", 0.2))
                signal_mode = str(item.get("signal_mode", "mature"))
                if label not in {0, 1}:
                    raise ValueError("weak label must be 0 or 1")
                if not (0 < weight <= 1):
                    raise ValueError("weak label weight must be within (0, 1]")
                if signal_mode not in {"early", "mature"}:
                    raise ValueError("weak label signal_mode must be early or mature")
                db.execute(
                    """INSERT INTO weak_labels
                       (vod_id, candidate_id, source, signal_mode, label, weight,
                        evidence_json, feature_version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(vod_id, candidate_id, source, feature_version)
                       DO UPDATE SET signal_mode=excluded.signal_mode,
                         label=excluded.label, weight=excluded.weight,
                         evidence_json=excluded.evidence_json,
                         updated_at=excluded.updated_at""",
                    (str(vod_id), str(item["candidate_id"]), source, signal_mode,
                     label, weight,
                     json.dumps(item.get("evidence", {}), ensure_ascii=False),
                     feature_version, now, now),
                )
        return len(labels)

    def weak_labels(self, signal_mode=None):
        query = "SELECT * FROM weak_labels"
        params = ()
        if signal_mode:
            query += " WHERE signal_mode=?"
            params = (signal_mode,)
        query += " ORDER BY vod_id, candidate_id"
        with self.connect() as db:
            rows = db.execute(query, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["evidence"] = json.loads(item.pop("evidence_json") or "{}")
            result.append(item)
        return result

    def save_lore_hits(self, run_id, candidate_id, hits):
        with self.connect() as db:
            db.execute(
                "DELETE FROM candidate_lore_hits WHERE run_id=? AND candidate_id=?",
                (run_id, candidate_id),
            )
            for rank_order, hit in enumerate(hits, 1):
                if hit.get("id") is None:
                    continue
                db.execute(
                    """INSERT INTO candidate_lore_hits
                       (run_id, candidate_id, fact_id, rank_order, score)
                       VALUES (?, ?, ?, ?, ?)""",
                    (run_id, candidate_id, hit["id"], rank_order, hit.get("score", 0.0)),
                )

    def create_comparison(self, run_id, baseline_ids, reranked_ids):
        comparison_id = f"cmp-{run_id}"
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM comparisons WHERE run_id=?", (run_id,)
            ).fetchone()
            if row:
                return self._comparison_row(row)

            baseline_is_a = bool(secrets.randbits(1))
            set_a = baseline_ids if baseline_is_a else reranked_ids
            set_b = reranked_ids if baseline_is_a else baseline_ids
            mapping = {
                "A": "baseline" if baseline_is_a else "reranked",
                "B": "reranked" if baseline_is_a else "baseline",
            }
            db.execute(
                """INSERT INTO comparisons
                   (comparison_id, run_id, set_a_json, set_b_json, mapping_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (comparison_id, run_id, json.dumps(set_a), json.dumps(set_b),
                 json.dumps(mapping), utc_now()),
            )
            row = db.execute(
                "SELECT * FROM comparisons WHERE comparison_id=?", (comparison_id,)
            ).fetchone()
            return self._comparison_row(row)

    @staticmethod
    def _comparison_row(row):
        return {
            "comparison_id": row["comparison_id"],
            "run_id": row["run_id"],
            "set_a": json.loads(row["set_a_json"]),
            "set_b": json.loads(row["set_b_json"]),
            "mapping": json.loads(row["mapping_json"]),
            "revealed": bool(row["revealed"]),
        }

    def comparison(self, comparison_id, reveal=False):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM comparisons WHERE comparison_id=?", (comparison_id,)
            ).fetchone()
        if not row:
            return None
        result = self._comparison_row(row)
        if not (reveal or result["revealed"]):
            result.pop("mapping", None)
        return result

    @staticmethod
    def _v3_validation_comparison_row(row, reveal=False):
        result = {
            "comparison_id": row["comparison_id"],
            "experiment_id": row["experiment_id"],
            "source_run_id": row["source_run_id"],
            "vod_id": row["vod_id"],
            "set_a": json.loads(row["set_a_json"]),
            "set_b": json.loads(row["set_b_json"]),
            "revealed": bool(row["revealed"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if reveal or result["revealed"]:
            result["mapping"] = json.loads(row["mapping_json"])
            result["rankings"] = json.loads(row["rankings_json"])
        return result

    def create_v3_validation_comparison(
        self, experiment_id, source_run_id, vod_id, baseline_ids, v3_ids,
        rankings,
    ):
        """Persist one stable blind baseline-v3 comparison without recutting media."""
        baseline_ids = list(dict.fromkeys(map(str, baseline_ids)))
        v3_ids = list(dict.fromkeys(map(str, v3_ids)))
        if not baseline_ids or not v3_ids:
            raise ValueError("validation comparison requires two non-empty sets")
        candidate_ids = set(baseline_ids) | set(v3_ids)
        with self.connect() as db:
            existing = db.execute(
                """SELECT * FROM v3_validation_comparisons
                   WHERE experiment_id=? AND vod_id=?""",
                (str(experiment_id), str(vod_id)),
            ).fetchone()
            if existing:
                return self._v3_validation_comparison_row(existing)
            known = {
                row["candidate_id"] for row in db.execute(
                    "SELECT candidate_id FROM candidates WHERE run_id=?",
                    (str(source_run_id),),
                ).fetchall()
            }
            if not candidate_ids <= known:
                raise ValueError("validation comparison contains unknown candidates")
            baseline_is_a = bool(secrets.randbits(1))
            set_a = baseline_ids if baseline_is_a else v3_ids
            set_b = v3_ids if baseline_is_a else baseline_ids
            mapping = {
                "A": "baseline" if baseline_is_a else "v3",
                "B": "v3" if baseline_is_a else "baseline",
            }
            normalized_rankings = {
                str(candidate_id): {
                    "baseline_rank": int(values["baseline_rank"]),
                    "v3_rank": int(values["v3_rank"]),
                    "v3_score": float(values["v3_score"]),
                }
                for candidate_id, values in rankings.items()
                if str(candidate_id) in candidate_ids
            }
            if set(normalized_rankings) != candidate_ids:
                raise ValueError("validation comparison rankings are incomplete")
            now = utc_now()
            comparison_id = f"v3cmp-{experiment_id}-{vod_id}"
            db.execute(
                """INSERT INTO v3_validation_comparisons
                   (comparison_id, experiment_id, source_run_id, vod_id,
                    set_a_json, set_b_json, mapping_json, rankings_json,
                    revealed, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    comparison_id, str(experiment_id), str(source_run_id),
                    str(vod_id), json.dumps(set_a), json.dumps(set_b),
                    json.dumps(mapping), json.dumps(normalized_rankings), now, now,
                ),
            )
            row = db.execute(
                "SELECT * FROM v3_validation_comparisons WHERE comparison_id=?",
                (comparison_id,),
            ).fetchone()
        return self._v3_validation_comparison_row(row)

    def v3_validation_comparisons(self, experiment_id, reveal=False):
        with self.connect() as db:
            rows = db.execute(
                """SELECT c.*, f.overall_choice
                   FROM v3_validation_comparisons c
                   LEFT JOIN v3_validation_feedback f
                     ON f.comparison_id=c.comparison_id
                   WHERE c.experiment_id=? ORDER BY c.vod_id""",
                (str(experiment_id),),
            ).fetchall()
        output = []
        for row in rows:
            item = self._v3_validation_comparison_row(row, reveal=reveal)
            item["submitted"] = row["overall_choice"] is not None
            item["overall_choice"] = row["overall_choice"]
            output.append(item)
        return output

    def save_v3_validation_feedback(self, comparison_id, overall_choice):
        if overall_choice not in {"A", "B", "tie"}:
            raise ValueError("overall_choice must be A, B, or tie")
        now = utc_now()
        with self.connect() as db:
            comparison = db.execute(
                "SELECT * FROM v3_validation_comparisons WHERE comparison_id=?",
                (str(comparison_id),),
            ).fetchone()
            if not comparison:
                raise KeyError(comparison_id)
            previous = db.execute(
                "SELECT overall_choice FROM v3_validation_feedback WHERE comparison_id=?",
                (str(comparison_id),),
            ).fetchone()
            if previous:
                raise ValueError("blind validation choice is already submitted")
            db.execute(
                """INSERT INTO v3_validation_feedback
                   (comparison_id, overall_choice, created_at) VALUES (?, ?, ?)""",
                (str(comparison_id), overall_choice, now),
            )
            db.execute(
                """UPDATE v3_validation_comparisons
                   SET revealed=1, updated_at=? WHERE comparison_id=?""",
                (now, str(comparison_id)),
            )
            experiment_id = comparison["experiment_id"]
        return next(
            item for item in self.v3_validation_comparisons(experiment_id)
            if item["comparison_id"] == comparison_id
        )

    def save_feedback(self, comparison_id, overall_choice, ratings):
        if overall_choice not in {"A", "B", "tie"}:
            raise ValueError("overall_choice must be A, B, or tie")
        with self.connect() as db:
            exists = db.execute(
                "SELECT 1 FROM comparisons WHERE comparison_id=?", (comparison_id,)
            ).fetchone()
            if not exists:
                raise KeyError(comparison_id)
            db.execute("DELETE FROM feedback WHERE comparison_id=?", (comparison_id,))
            db.execute(
                """INSERT INTO feedback(comparison_id, overall_choice, created_at)
                   VALUES (?, ?, ?)""",
                (comparison_id, overall_choice, utc_now()),
            )
            for rating in ratings:
                verdict = rating.get("verdict", "skip")
                if verdict not in {"approve", "reject", "skip"}:
                    raise ValueError("verdict must be approve, reject, or skip")
                start_delta = float(rating.get("start_delta", 0))
                end_delta = float(rating.get("end_delta", 0))
                if not (-30 <= start_delta <= 30 and -30 <= end_delta <= 30):
                    raise ValueError("boundary deltas must be within -30..30 seconds")
                db.execute(
                    """INSERT INTO feedback
                       (comparison_id, overall_choice, candidate_id, verdict,
                        start_delta, end_delta, note, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (comparison_id, overall_choice, rating["candidate_id"], verdict, start_delta,
                     end_delta, str(rating.get("note", ""))[:2000], utc_now()),
                )
            db.execute(
                "UPDATE comparisons SET revealed=1 WHERE comparison_id=?", (comparison_id,)
            )
        return self.comparison(comparison_id, reveal=True)

    def save_training_labels(self, run_id, ratings):
        """Upsert one explicit label for every preview in a training run."""
        with self.connect() as db:
            run = db.execute("SELECT params_json FROM candidate_runs WHERE run_id=?", (run_id,)).fetchone()
            params = json.loads(run["params_json"] or "{}") if run else {}
            has_graded = db.execute(
                "SELECT 1 FROM candidate_annotations WHERE run_id=? AND label_schema_version=? LIMIT 1",
                (run_id, LABEL_SCHEMA_VERSION),
            ).fetchone()
            if params.get("label_schema_version") == LABEL_SCHEMA_VERSION or has_graded:
                raise ValueError("Этот запуск использует оценки 0–3 / Invalid, а не бинарные метки")
            valid_ids = {
                row["candidate_id"] for row in db.execute(
                    "SELECT candidate_id FROM candidates WHERE run_id=?", (run_id,)
                ).fetchall()
            }
            if not valid_ids:
                raise KeyError(run_id)
            submitted_ids = {str(rating.get("candidate_id", "")) for rating in ratings}
            if len(submitted_ids) != len(ratings):
                raise ValueError("each candidate must be labeled exactly once")
            if submitted_ids != valid_ids:
                raise ValueError("every training preview must have a verdict")

            now = utc_now()
            for rating in ratings:
                verdict = rating.get("verdict", "skip")
                if verdict not in {"approve", "reject", "skip"}:
                    raise ValueError("verdict must be approve, reject, or skip")
                start_delta = float(rating.get("start_delta", 0))
                end_delta = float(rating.get("end_delta", 0))
                if not (-30 <= start_delta <= 30 and -30 <= end_delta <= 30):
                    raise ValueError("boundary deltas must be within -30..30 seconds")
                db.execute(
                    """INSERT INTO training_labels
                       (run_id, candidate_id, verdict, start_delta, end_delta, note,
                        created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(run_id, candidate_id) DO UPDATE SET
                         verdict=excluded.verdict,
                         start_delta=excluded.start_delta,
                         end_delta=excluded.end_delta,
                         note=excluded.note,
                         updated_at=excluded.updated_at""",
                    (run_id, rating["candidate_id"], verdict, start_delta, end_delta,
                     str(rating.get("note", ""))[:2000], now, now),
                )
                if verdict in {"approve", "reject"}:
                    relevance = 2 if verdict == "approve" else 0
                    db.execute(
                        """INSERT INTO candidate_annotations
                           (run_id, candidate_id, streamer_id, label_source, relevance,
                            review_status, moment_types_json, issue_tags_json, known_viral,
                            external_url, start_delta, end_delta, note, sample_weight,
                            label_schema_version, created_at, updated_at)
                           VALUES (?, ?, 'buster', 'training', ?, 'graded', '[]', '[]',
                                   0, '', ?, ?, ?, 0.5, 'legacy-binary-v1', ?, ?)
                           ON CONFLICT(run_id, candidate_id) DO UPDATE SET
                             relevance=excluded.relevance,
                             start_delta=excluded.start_delta,
                             end_delta=excluded.end_delta,
                             note=excluded.note,
                             updated_at=excluded.updated_at""",
                        (run_id, rating["candidate_id"], relevance, start_delta,
                         end_delta, str(rating.get("note", ""))[:2000], now, now),
                    )
        return {"run_id": run_id, "saved": len(ratings)}

    def training_labels(self, run_id):
        with self.connect() as db:
            rows = db.execute(
                """SELECT candidate_id, verdict, start_delta, end_delta, note, updated_at
                   FROM training_labels WHERE run_id=? ORDER BY candidate_id""",
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_training_annotations(self, run_id, ratings):
        """Save graded training-page answers atomically, never via binary labels."""
        now = utc_now()
        with self.connect() as db:
            run = db.execute(
                """SELECT r.*, d.role FROM candidate_runs r
                   LEFT JOIN dataset_vods d ON d.vod_id=r.vod_id WHERE r.run_id=?""",
                (run_id,),
            ).fetchone()
            if not run:
                raise KeyError(run_id)
            params = json.loads(run["params_json"] or "{}")
            if params.get("mode") != "training" and not run["algorithm_version"].startswith("training-"):
                raise ValueError("Оценивать здесь можно только обучающий запуск")
            if run["role"] == "excluded":
                raise ValueError("Этот VOD исключён из датасета")
            source = "validation" if run["role"] == "evaluation" else run["role"]
            source = source if source in LABEL_SOURCES else "training"
            valid_ids = {row["candidate_id"] for row in db.execute(
                "SELECT candidate_id FROM candidates WHERE run_id=?", (run_id,),
            ).fetchall()}
            submitted_ids = [str(rating.get("candidate_id", "")) for rating in ratings]
            if not valid_ids or len(set(submitted_ids)) != len(submitted_ids) or set(submitted_ids) != valid_ids:
                raise ValueError("Оцени каждый доступный момент ровно один раз: 0–3 или Invalid")
            normalized = []
            for rating in ratings:
                if "verdict" in rating:
                    raise ValueError("Бинарные оценки здесь не принимаются")
                status = rating.get("review_status", "graded")
                relevance = rating.get("relevance")
                if status == "graded" and (type(relevance) is not int or relevance not in {0, 1, 2, 3}):
                    raise ValueError("Нужна целая оценка 0, 1, 2 или 3")
                if status == "invalid" and relevance is not None:
                    raise ValueError("Invalid — отдельный статус, без числовой оценки")
                normalized.append(self._normalize_annotation(dict(
                    rating, label_source=source, sample_weight=1.0,
                    label_schema_version=LABEL_SCHEMA_VERSION,
                ), default_streamer=params.get("streamer_id") or "buster"))
            for rating in normalized:
                db.execute(
                    """INSERT INTO candidate_annotations
                       (run_id, candidate_id, streamer_id, label_source, relevance,
                        review_status, moment_types_json, issue_tags_json, known_viral,
                        external_url, start_delta, end_delta, note, sample_weight,
                        label_schema_version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1.0, ?, ?, ?)
                       ON CONFLICT(run_id, candidate_id) DO UPDATE SET
                         streamer_id=excluded.streamer_id, label_source=excluded.label_source,
                         relevance=excluded.relevance, review_status=excluded.review_status,
                         moment_types_json=excluded.moment_types_json,
                         issue_tags_json=excluded.issue_tags_json, known_viral=excluded.known_viral,
                         external_url=excluded.external_url, start_delta=excluded.start_delta,
                         end_delta=excluded.end_delta, note=excluded.note,
                         sample_weight=excluded.sample_weight,
                         label_schema_version=excluded.label_schema_version, updated_at=excluded.updated_at""",
                    (run_id, rating["candidate_id"], rating["streamer_id"], source,
                     rating["relevance"], rating["review_status"],
                     json.dumps(rating["moment_types"]), json.dumps(rating["issue_tags"]),
                     int(rating["known_viral"]), rating["external_url"], rating["start_delta"],
                     rating["end_delta"], rating["note"], LABEL_SCHEMA_VERSION, now, now),
                )
        return {"run_id": run_id, "saved": len(ratings), "label_source": source}

    def training_annotation_state(self, run_id):
        # Migrated binary labels are not prefilled as newly reviewed graded answers.
        labels = [item for item in self.annotations(run_id)
                  if item["label_schema_version"] == LABEL_SCHEMA_VERSION]
        return {
            "labels": labels,
            "legacy_labels_present": bool(self.training_labels(run_id)),
            "label_schema_version": LABEL_SCHEMA_VERSION,
        }

    def graded_training_stats(self):
        """Training-only annotation counts, including old 0/2 labels, excluding held-out VODs."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT a.relevance, a.review_status, r.vod_id FROM candidate_annotations a
                   JOIN candidate_runs r ON r.run_id=a.run_id
                   LEFT JOIN dataset_vods d ON d.vod_id=r.vod_id
                   WHERE a.label_source='training' AND COALESCE(d.role, 'training')='training'""",
            ).fetchall()
        graded = [row for row in rows if row["review_status"] == "graded"]
        return {
            "labels": len(graded), "vods": len({row["vod_id"] for row in graded}),
            "negatives": sum(row["relevance"] == 0 for row in graded),
            "invalid": sum(row["review_status"] == "invalid" for row in rows),
            "grades": {str(value): sum(row["relevance"] == value for row in graded) for value in range(4)},
        }

    def export_training_csv(self, path):
        """Export reproducible labeled rows; training itself remains gated."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT r.run_id, r.vod_id, r.algorithm_version, r.model,
                          r.prompt_version, r.params_json,
                          c.candidate_id, c.baseline_rank, c.rerank_rank,
                          c.features_json, c.scores_json,
                          f.verdict, f.start_delta, f.end_delta, f.overall_choice, f.note,
                          'comparison' AS label_source, f.id AS sort_id
                   FROM feedback f
                   JOIN comparisons x ON x.comparison_id=f.comparison_id
                   JOIN candidate_runs r ON r.run_id=x.run_id
                   LEFT JOIN candidates c ON c.run_id=r.run_id AND c.candidate_id=f.candidate_id
                   WHERE f.candidate_id IS NOT NULL
                   UNION ALL
                   SELECT r.run_id, r.vod_id, r.algorithm_version, r.model,
                          r.prompt_version, r.params_json,
                          c.candidate_id, c.baseline_rank, c.rerank_rank,
                          c.features_json, c.scores_json,
                          t.verdict, t.start_delta, t.end_delta, '' AS overall_choice, t.note,
                          'training' AS label_source, t.rowid AS sort_id
                   FROM training_labels t
                   JOIN candidate_runs r ON r.run_id=t.run_id
                   JOIN candidates c ON c.run_id=t.run_id AND c.candidate_id=t.candidate_id
                   ORDER BY label_source, sort_id"""
            ).fetchall()
        acoustic_fields = ["mean_rms_db", "peak_rms_db", "event_loudness_delta",
                           "energy_variance", "silence_count", "silence_ratio",
                           "speech_ratio", "speech_rate", "segment_count", "word_count",
                           "unique_word_ratio", "question_count", "exclamation_count",
                           "laughter_token_ratio", "pause_count", "mean_pause_seconds",
                           "max_pause_seconds"]
        editorial_fields = ["hook", "payoff", "standalone_clarity", "emotional_intensity",
                            "novelty", "lore_relevance", "context_dependency"]
        fields = [
            "run_id", "vod_id", "algorithm_version", "model", "prompt_version",
            "run_params_json", "candidate_id", "baseline_rank", "rerank_rank",
            "verdict", "label", "label_source", "sample_weight", "signal_mode",
            "evidence_json", "start_delta", "end_delta", "overall_choice", "note",
            "raw_score", "z_score", "rank_score", "rank_percentile", "coverage",
            "local_baseline", "unique_chatters", "reaction_users", "reaction_share",
            *acoustic_fields, "lore_hit_count", "lore_top_score", *editorial_fields,
            "final_score", "editorial_score", "acoustic_score", "clip_start", "clip_end",
            "duration", "moment_type", "transcript_text", "media_status",
            "twitch_clip_count", "twitch_distinct_curators",
            "twitch_views_sum_log", "twitch_views_max_log", "twitch_overlap_score",
            "twitch_best_distance", "twitch_clip_count_percentile",
            "twitch_distinct_curators_percentile", "twitch_views_sum_percentile",
            "twitch_views_max_percentile", "twitch_overlap_percentile",
            "twitch_collection_complete", "twitch_views_used",
            "features_json", "scores_json",
        ]
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                features = json.loads(row["features_json"] or "{}")
                scores = json.loads(row["scores_json"] or "{}")
                editorial = scores.get("editorial", {})
                lore = features.get("lore", [])
                output = {key: row[key] for key in (
                    "run_id", "vod_id", "algorithm_version", "model", "prompt_version",
                    "candidate_id", "baseline_rank", "rerank_rank", "verdict",
                    "label_source", "start_delta", "end_delta", "overall_choice", "note",
                    "features_json", "scores_json",
                )}
                output["run_params_json"] = row["params_json"]
                output["label"] = 1 if row["verdict"] == "approve" else (
                    0 if row["verdict"] == "reject" else ""
                )
                output["sample_weight"] = 1.0
                output["signal_mode"] = features.get("signal_mode", "")
                output["evidence_json"] = ""
                for key in ("raw_score", "z_score", "rank_score", "rank_percentile",
                            "coverage", "local_baseline", "unique_chatters",
                            "reaction_users", "reaction_share", "clip_start", "clip_end"):
                    output[key] = features.get(key)
                output["duration"] = (
                    float(features.get("clip_end", 0)) - float(features.get("clip_start", 0))
                    if features.get("clip_end") is not None and features.get("clip_start") is not None
                    else None
                )
                for key in acoustic_fields:
                    output[key] = features.get("acoustic", {}).get(key)
                output["lore_hit_count"] = len(lore)
                output["lore_top_score"] = max(
                    (float(hit.get("score", 0)) for hit in lore), default=0.0
                )
                for key in editorial_fields:
                    output[key] = editorial.get(key)
                output["moment_type"] = editorial.get("moment_type", "")
                for key in ("final_score", "editorial_score", "acoustic_score"):
                    output[key] = scores.get(key)
                output["transcript_text"] = features.get("transcript_text", "")
                output["media_status"] = features.get("media_status", "")
                twitch = features.get("twitch", {})
                for output_key, source_key in (
                    ("twitch_clip_count", "clip_count"),
                    ("twitch_distinct_curators", "distinct_curators"),
                    ("twitch_views_sum_log", "views_sum_log"),
                    ("twitch_views_max_log", "views_max_log"),
                    ("twitch_overlap_score", "overlap_score"),
                    ("twitch_best_distance", "best_distance"),
                    ("twitch_clip_count_percentile", "clip_count_percentile"),
                    ("twitch_distinct_curators_percentile", "distinct_curators_percentile"),
                    ("twitch_views_sum_percentile", "views_sum_percentile"),
                    ("twitch_views_max_percentile", "views_max_percentile"),
                    ("twitch_overlap_percentile", "overlap_percentile"),
                    ("twitch_collection_complete", "collection_complete"),
                    ("twitch_views_used", "views_used"),
                ):
                    output[output_key] = twitch.get(source_key)
                writer.writerow(output)

            # Weak labels are deliberately exported after manual rows and keep
            # their lower sample weight.  The latest stored occurrence of the
            # deterministic candidate supplies the feature snapshot.
            with self.connect() as db:
                weak_rows = db.execute(
                    """SELECT w.*, r.run_id, r.algorithm_version, r.model,
                              r.prompt_version, r.params_json,
                              c.baseline_rank, c.rerank_rank,
                              c.features_json, c.scores_json
                       FROM weak_labels w
                       JOIN candidate_runs r ON r.rowid=(
                         SELECT r2.rowid FROM candidate_runs r2
                         JOIN candidates c2 ON c2.run_id=r2.run_id
                         WHERE r2.vod_id=w.vod_id AND c2.candidate_id=w.candidate_id
                         ORDER BY r2.started_at DESC, r2.rowid DESC LIMIT 1
                       )
                       JOIN candidates c ON c.run_id=r.run_id
                         AND c.candidate_id=w.candidate_id
                       ORDER BY w.vod_id, w.candidate_id"""
                ).fetchall()
            for row in weak_rows:
                features = json.loads(row["features_json"] or "{}")
                scores = json.loads(row["scores_json"] or "{}")
                acoustic = features.get("acoustic", {})
                twitch = features.get("twitch", {})
                output = {key: "" for key in fields}
                output.update({
                    "run_id": row["run_id"], "vod_id": row["vod_id"],
                    "algorithm_version": row["algorithm_version"], "model": row["model"],
                    "prompt_version": row["prompt_version"],
                    "run_params_json": row["params_json"],
                    "candidate_id": row["candidate_id"],
                    "baseline_rank": row["baseline_rank"],
                    "rerank_rank": row["rerank_rank"],
                    "verdict": "approve" if row["label"] else "reject",
                    "label": row["label"], "label_source": row["source"],
                    "sample_weight": row["weight"], "signal_mode": row["signal_mode"],
                    "evidence_json": row["evidence_json"],
                    "features_json": row["features_json"], "scores_json": row["scores_json"],
                    "transcript_text": features.get("transcript_text", ""),
                    "media_status": features.get("media_status", ""),
                })
                for key in ("raw_score", "z_score", "rank_score", "rank_percentile",
                            "coverage", "local_baseline", "unique_chatters",
                            "reaction_users", "reaction_share", "clip_start", "clip_end"):
                    output[key] = features.get(key)
                output["duration"] = (
                    float(features.get("clip_end", 0)) - float(features.get("clip_start", 0))
                    if features.get("clip_end") is not None and features.get("clip_start") is not None
                    else None
                )
                for key in acoustic_fields:
                    output[key] = acoustic.get(key)
                for output_key, source_key in (
                    ("twitch_clip_count", "clip_count"),
                    ("twitch_distinct_curators", "distinct_curators"),
                    ("twitch_views_sum_log", "views_sum_log"),
                    ("twitch_views_max_log", "views_max_log"),
                    ("twitch_overlap_score", "overlap_score"),
                    ("twitch_best_distance", "best_distance"),
                    ("twitch_clip_count_percentile", "clip_count_percentile"),
                    ("twitch_distinct_curators_percentile", "distinct_curators_percentile"),
                    ("twitch_views_sum_percentile", "views_sum_percentile"),
                    ("twitch_views_max_percentile", "views_max_percentile"),
                    ("twitch_overlap_percentile", "overlap_percentile"),
                    ("twitch_collection_complete", "collection_complete"),
                    ("twitch_views_used", "views_used"),
                ):
                    output[output_key] = twitch.get(source_key)
                writer.writerow(output)
        return len(rows) + len(weak_rows)

    def export_graded_csv(self, path):
        """Export the v3 truth table, retaining protected and invalid rows for audit."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT r.run_id, r.vod_id, r.algorithm_version, r.model,
                          r.prompt_version, r.params_json,
                          c.candidate_id, c.baseline_rank, c.rerank_rank,
                          c.features_json, c.scores_json,
                          a.streamer_id, a.label_source, a.relevance,
                          a.review_status, a.moment_types_json, a.issue_tags_json,
                          a.known_viral, a.external_url, a.start_delta, a.end_delta,
                          a.note, a.sample_weight, a.label_schema_version,
                          a.created_at, a.updated_at
                   FROM candidate_annotations a
                   JOIN candidate_runs r ON r.run_id=a.run_id
                   JOIN candidates c ON c.run_id=a.run_id
                     AND c.candidate_id=a.candidate_id
                   ORDER BY r.vod_id, a.run_id, c.candidate_id"""
            ).fetchall()
        fields = [
            "run_id", "vod_id", "algorithm_version", "model", "prompt_version",
            "run_params_json", "candidate_id", "baseline_rank", "rerank_rank",
            "streamer_id", "label_source", "relevance", "label", "verdict",
            "review_status", "moment_types_json", "issue_tags_json", "known_viral",
            "external_url", "start_delta", "end_delta", "note", "sample_weight",
            "label_schema_version", "created_at", "updated_at", "signal_mode",
            "transcript_text", "media_status", "features_json", "scores_json",
        ]
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                features = json.loads(row["features_json"] or "{}")
                relevance = row["relevance"]
                output = {key: row[key] for key in fields if key in row.keys()}
                output.update({
                    "run_params_json": row["params_json"],
                    "label": relevance if relevance is not None else "",
                    "verdict": (
                        "approve" if relevance is not None and relevance >= 2
                        else "reject" if relevance is not None else "skip"
                    ),
                    "signal_mode": features.get("signal_mode", ""),
                    "transcript_text": features.get("transcript_text", ""),
                    "media_status": features.get("media_status", ""),
                })
                writer.writerow(output)
        return len(rows)

    def training_stats(self):
        with self.connect() as db:
            row = db.execute(
                """SELECT COUNT(*) AS labels,
                          COUNT(DISTINCT vod_id) AS vods,
                          SUM(CASE WHEN verdict='reject' THEN 1 ELSE 0 END) AS negatives
                   FROM (
                     SELECT r.vod_id, f.verdict
                     FROM feedback f
                     JOIN comparisons x ON x.comparison_id=f.comparison_id
                     JOIN candidate_runs r ON r.run_id=x.run_id
                     WHERE f.candidate_id IS NOT NULL
                       AND f.verdict IN ('approve', 'reject')
                     UNION ALL
                     SELECT r.vod_id, t.verdict
                     FROM training_labels t
                     JOIN candidate_runs r ON r.run_id=t.run_id
                     WHERE t.verdict IN ('approve', 'reject')
                   )"""
            ).fetchone()
        return {"labels": int(row["labels"] or 0), "vods": int(row["vods"] or 0),
                "negatives": int(row["negatives"] or 0)}

    def annotation_stats(self):
        with self.connect() as db:
            summary = db.execute(
                """SELECT COUNT(*) AS annotations,
                          COUNT(DISTINCT r.vod_id) AS vods,
                          SUM(CASE WHEN a.review_status='invalid' THEN 1 ELSE 0 END) AS invalid,
                          SUM(CASE WHEN a.known_viral=1 THEN 1 ELSE 0 END) AS known_viral
                   FROM candidate_annotations a
                   JOIN candidate_runs r ON r.run_id=a.run_id"""
            ).fetchone()
            grades = db.execute(
                """SELECT relevance, COUNT(*) AS count FROM candidate_annotations
                   WHERE review_status='graded' GROUP BY relevance ORDER BY relevance"""
            ).fetchall()
            sources = db.execute(
                """SELECT label_source, COUNT(*) AS count FROM candidate_annotations
                   GROUP BY label_source ORDER BY label_source"""
            ).fetchall()
            legacy = db.execute(
                """SELECT verdict, COUNT(*) AS count FROM training_labels
                   GROUP BY verdict ORDER BY verdict"""
            ).fetchall()
            runs = db.execute("SELECT COUNT(*) FROM candidate_runs").fetchone()[0]
            candidates = db.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
            manual = db.execute("SELECT COUNT(*) FROM manual_moments").fetchone()[0]
        return {
            "annotations": int(summary["annotations"] or 0),
            "vods": int(summary["vods"] or 0),
            "invalid": int(summary["invalid"] or 0),
            "known_viral": int(summary["known_viral"] or 0),
            "grades": {str(row["relevance"]): int(row["count"]) for row in grades},
            "sources": {row["label_source"]: int(row["count"]) for row in sources},
            "legacy": {row["verdict"]: int(row["count"]) for row in legacy},
            "runs": int(runs), "candidates": int(candidates),
            "manual_moments": int(manual),
        }
