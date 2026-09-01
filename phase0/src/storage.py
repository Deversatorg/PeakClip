"""SQLite persistence for reranker runs, lore, blind comparisons and labels."""
from __future__ import annotations

import csv
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from config import CACHE_DIR

SCHEMA_VERSION = 3


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class PeakclipStore:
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
                CREATE INDEX IF NOT EXISTS idx_lore_posts_source ON lore_posts(source_id, message_id);
                CREATE INDEX IF NOT EXISTS idx_lore_facts_expiry ON lore_facts(expires_at, pinned);
                CREATE INDEX IF NOT EXISTS idx_feedback_comparison ON feedback(comparison_id);
                CREATE INDEX IF NOT EXISTS idx_training_labels_verdict
                    ON training_labels(verdict, run_id);
                CREATE INDEX IF NOT EXISTS idx_dataset_vods_role
                    ON dataset_vods(role, vod_id);
                CREATE INDEX IF NOT EXISTS idx_weak_labels_source
                    ON weak_labels(source, signal_mode, vod_id);
                """
            )
            db.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (SCHEMA_VERSION, utc_now()),
            )

    def start_run(self, run_id, job_id, vod_id, params, algorithm_version,
                  model=None, embedding_model=None, prompt_version=None):
        with self.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO candidate_runs
                   (run_id, job_id, vod_id, started_at, completed_at, algorithm_version,
                    model, embedding_model, prompt_version, status, params_json)
                   VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, 'running', ?)""",
                (run_id, job_id, vod_id, utc_now(), algorithm_version, model,
                 embedding_model, prompt_version, json.dumps(params, ensure_ascii=False)),
            )

    def finish_run(self, run_id, status):
        with self.connect() as db:
            db.execute(
                "UPDATE candidate_runs SET completed_at=?, status=? WHERE run_id=?",
                (utc_now(), status, run_id),
            )

    def save_candidates(self, run_id, candidates, baseline_ids, reranked_ids):
        baseline_rank = {cid: i + 1 for i, cid in enumerate(baseline_ids)}
        rerank_rank = {cid: i + 1 for i, cid in enumerate(reranked_ids)}
        with self.connect() as db:
            for candidate in candidates:
                cid = candidate["candidate_id"]
                scores = candidate.get("rerank", {})
                db.execute(
                    """INSERT OR REPLACE INTO candidates
                       (run_id, candidate_id, baseline_rank, rerank_rank,
                        features_json, scores_json) VALUES (?, ?, ?, ?, ?, ?)""",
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
        if role not in {"training", "evaluation", "excluded"}:
            raise ValueError("role must be training, evaluation, or excluded")
        now = utc_now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO dataset_vods(vod_id, role, note, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(vod_id) DO UPDATE SET
                     role=excluded.role, note=excluded.note, updated_at=excluded.updated_at""",
                (str(vod_id), role, str(note)[:2000], now, now),
            )

    def vod_roles(self):
        with self.connect() as db:
            rows = db.execute(
                "SELECT vod_id, role, note, updated_at FROM dataset_vods ORDER BY vod_id"
            ).fetchall()
        return [dict(row) for row in rows]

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
        return {"run_id": run_id, "saved": len(ratings)}

    def training_labels(self, run_id):
        with self.connect() as db:
            rows = db.execute(
                """SELECT candidate_id, verdict, start_delta, end_delta, note, updated_at
                   FROM training_labels WHERE run_id=? ORDER BY candidate_id""",
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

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
