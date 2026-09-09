"""Safe, repeatable consolidation of Peakclip's split local caches."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from storage import PeakclipStore

PROTECTED_VALIDATION_VODS = ("2812816602", "2837096294", "2852399773")


def _utc_stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _tables(path):
    if not os.path.exists(path):
        return set()
    with closing(sqlite3.connect(path)) as db:
        return {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}


def _counts(path):
    tables = _tables(path)
    output = {}
    if not tables:
        return output
    with closing(sqlite3.connect(path)) as db:
        for table in (
            "candidate_runs", "candidates", "training_labels", "candidate_annotations",
            "comparisons", "feedback", "comparison_feedback", "review_sessions",
            "review_previews", "manual_moments", "dataset_vods", "weak_labels",
            "v3_validation_comparisons", "v3_validation_feedback",
        ):
            output[table] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if table in tables else 0
    return output


def _file_inventory(cache_dir):
    output = []
    if not os.path.isdir(cache_dir):
        return output
    for root, _dirs, files in os.walk(cache_dir):
        for name in files:
            if name.startswith("peakclip") and name.endswith((".sqlite3", ".sqlite3-wal", ".sqlite3-shm")):
                continue
            relative = os.path.relpath(os.path.join(root, name), cache_dir)
            if relative.startswith("backups" + os.sep):
                continue
            output.append(relative)
    return sorted(output)


def consolidation_plan(canonical_cache, secondary_cache):
    canonical_db = os.path.join(canonical_cache, "peakclip.sqlite3")
    secondary_db = os.path.join(secondary_cache, "peakclip.sqlite3")
    canonical_files = set(_file_inventory(canonical_cache))
    secondary_files = set(_file_inventory(secondary_cache))
    return {
        "mode": "dry-run", "canonical_cache": os.path.abspath(canonical_cache),
        "secondary_cache": os.path.abspath(secondary_cache),
        "canonical_db": canonical_db, "secondary_db": secondary_db,
        "canonical_counts": _counts(canonical_db),
        "secondary_counts": _counts(secondary_db),
        "files_missing_from_canonical": sorted(secondary_files - canonical_files),
        "missing_file_count": len(secondary_files - canonical_files),
    }


def _backup_database(source, destination):
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    with closing(sqlite3.connect(source)) as source_db:
        with closing(sqlite3.connect(destination)) as target_db:
            source_db.backup(target_db)


def _copy_row(db, table, row, conflict_columns, update_columns=(), newer_column=None):
    columns = list(row.keys())
    placeholders = ",".join("?" for _ in columns)
    conflict = ",".join(conflict_columns)
    if update_columns:
        updates = ",".join(f"{name}=excluded.{name}" for name in update_columns)
        clause = f"ON CONFLICT({conflict}) DO UPDATE SET {updates}"
        if newer_column:
            clause += f" WHERE excluded.{newer_column} >= {table}.{newer_column}"
    else:
        clause = f"ON CONFLICT({conflict}) DO NOTHING"
    before = db.total_changes
    db.execute(
        f"INSERT INTO {table}({','.join(columns)}) VALUES ({placeholders}) {clause}",
        tuple(row[column] for column in columns),
    )
    return db.total_changes - before


def _merge_database(canonical_db, secondary_db):
    PeakclipStore(canonical_db)
    PeakclipStore(secondary_db)
    inserted = {}
    with closing(sqlite3.connect(canonical_db)) as target:
        with closing(sqlite3.connect(secondary_db)) as source:
            target.row_factory = sqlite3.Row
            source.row_factory = sqlite3.Row
            target.execute("PRAGMA foreign_keys=ON")

            def merge(table, conflicts, updates=(), newer_column=None):
                changed = 0
                for row in source.execute(f"SELECT * FROM {table}"):
                    changed += _copy_row(
                        target, table, row, conflicts, updates, newer_column,
                    )
                inserted[table] = changed

            merge("candidate_runs", ("run_id",))
            merge("candidates", ("run_id", "candidate_id"), (
                "baseline_rank", "rerank_rank", "features_json", "scores_json",
            ))
            merge("comparisons", ("comparison_id",))
            for row in source.execute("SELECT * FROM feedback"):
                values = tuple(row[key] for key in (
                    "comparison_id", "overall_choice", "candidate_id", "verdict",
                    "start_delta", "end_delta", "note", "created_at",
                ))
                exists = target.execute(
                    """SELECT 1 FROM feedback WHERE comparison_id=? AND overall_choice IS ?
                       AND candidate_id IS ? AND verdict IS ? AND start_delta IS ?
                       AND end_delta IS ? AND note IS ? AND created_at=?""", values,
                ).fetchone()
                if not exists:
                    target.execute(
                        """INSERT INTO feedback(comparison_id,overall_choice,candidate_id,
                           verdict,start_delta,end_delta,note,created_at)
                           VALUES (?,?,?,?,?,?,?,?)""", values,
                    )
                    inserted["feedback"] = inserted.get("feedback", 0) + 1
            merge("training_labels", ("run_id", "candidate_id"), (
                "verdict", "start_delta", "end_delta", "note", "updated_at",
            ), "updated_at")
            merge("dataset_vods", ("vod_id",), ("role", "note", "updated_at"), "updated_at")
            merge("weak_labels", ("vod_id", "candidate_id", "source", "feature_version"), (
                "signal_mode", "label", "weight", "evidence_json", "updated_at",
            ), "updated_at")
            merge("candidate_annotations", ("run_id", "candidate_id"), (
                "streamer_id", "label_source", "relevance", "review_status",
                "moment_types_json", "issue_tags_json", "known_viral", "external_url",
                "start_delta", "end_delta", "note", "sample_weight",
                "label_schema_version", "updated_at",
            ), "updated_at")
            merge("comparison_feedback", ("comparison_id",), ("overall_choice", "updated_at"), "updated_at")
            merge("review_sessions", ("run_id",), (
                "comparison_id", "streamer_id", "label_source", "review_ids_json",
                "display_order_json", "preview_failures_json", "submitted", "updated_at",
            ), "updated_at")
            merge("review_drafts", ("run_id",), ("ratings_json", "updated_at"), "updated_at")
            merge("review_previews", ("run_id", "candidate_id"), (
                "status", "clip_json", "error", "updated_at",
            ), "updated_at")
            merge("manual_moments", ("id",), (
                "event_seconds", "start_seconds", "end_seconds", "relevance",
                "moment_types_json", "known_viral", "external_url", "note",
                "matched_candidate_id", "match_distance", "updated_at",
            ), "updated_at")
            merge("v3_validation_comparisons", ("comparison_id",), (
                "set_a_json", "set_b_json", "mapping_json", "rankings_json",
                "revealed", "updated_at",
            ), "updated_at")
            merge("v3_validation_feedback", ("comparison_id",))
            target.commit()
    canonical = PeakclipStore(canonical_db)
    for vod_id in PROTECTED_VALIDATION_VODS:
        canonical.mark_vod_role(vod_id, "validation", "protected graded validation VOD")
    return inserted


def _copy_missing(source_root, target_root):
    copied = []
    for relative in _file_inventory(source_root):
        source = os.path.join(source_root, relative)
        target = os.path.join(target_root, relative)
        if os.path.exists(target):
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(source, target)
        copied.append(relative)
    return copied


def _merge_registry(canonical_cache, secondary_cache):
    relative = os.path.join("ml", "model_registry.json")
    canonical_path = os.path.join(canonical_cache, relative)
    secondary_path = os.path.join(secondary_cache, relative)
    if not os.path.exists(secondary_path):
        return False
    primary = {}
    if os.path.exists(canonical_path):
        with open(canonical_path, encoding="utf-8") as handle:
            primary = json.load(handle)
    with open(secondary_path, encoding="utf-8") as handle:
        secondary = json.load(handle)
    models = dict(primary.get("models") or {})
    for mode, entry in (secondary.get("models") or {}).items():
        current = models.get(mode, {})
        if entry.get("created_at", "") > current.get("created_at", ""):
            models[mode] = entry
    if models:
        primary["models"] = models
    for key in ("staged_v3", "validation_vod_ids", "test_vod_ids"):
        if key not in primary and key in secondary:
            primary[key] = secondary[key]
    os.makedirs(os.path.dirname(canonical_path), exist_ok=True)
    temporary = canonical_path + ".merge.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(primary or secondary, handle, ensure_ascii=False, indent=2)
    os.replace(temporary, canonical_path)
    return True


def _sync_registry_roles(canonical_cache):
    path = os.path.join(canonical_cache, "ml", "model_registry.json")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as handle:
        registry = json.load(handle)
    store = PeakclipStore(os.path.join(canonical_cache, "peakclip.sqlite3"))
    protected = set(PROTECTED_VALIDATION_VODS)
    for entry in (registry.get("models") or {}).values():
        for vod_id in entry.get("trained_vod_ids", []):
            if str(vod_id) not in protected:
                store.mark_vod_role(vod_id, "training", "registered model training VOD")
    for vod_id in protected:
        store.mark_vod_role(vod_id, "validation", "protected graded validation VOD")
    for vod_id in registry.get("test_vod_ids", []):
        store.mark_vod_role(vod_id, "test", "frozen one-shot test VOD")


def apply_consolidation(canonical_cache, secondary_cache, *, canonical_output=None,
                        secondary_output=None, backup_root=None):
    plan = consolidation_plan(canonical_cache, secondary_cache)
    canonical_db, secondary_db = plan["canonical_db"], plan["secondary_db"]
    if not os.path.exists(canonical_db) or not os.path.exists(secondary_db):
        raise FileNotFoundError("both cache databases must exist before consolidation")
    stamp = _utc_stamp()
    backup_root = backup_root or os.path.join(canonical_cache, "backups", f"consolidation-{stamp}")
    _backup_database(canonical_db, os.path.join(backup_root, "canonical.sqlite3"))
    _backup_database(secondary_db, os.path.join(backup_root, "secondary.sqlite3"))
    database_changes = _merge_database(canonical_db, secondary_db)
    copied_cache_files = _copy_missing(secondary_cache, canonical_cache)
    registry_merged = _merge_registry(canonical_cache, secondary_cache)
    _sync_registry_roles(canonical_cache)
    copied_output_files = []
    if canonical_output and secondary_output and os.path.isdir(secondary_output):
        copied_output_files = _copy_missing(secondary_output, canonical_output)
    return {
        **plan, "mode": "applied", "backup_root": backup_root,
        "database_changes": database_changes,
        "copied_cache_files": copied_cache_files,
        "copied_output_files": copied_output_files,
        "registry_merged": registry_merged,
        "final_counts": _counts(canonical_db),
    }
