"""Offline recall audit, separate from training, validation gates and serving.

Prepared runs are immutable snapshots. Evaluation is a new artifact each time;
unreviewed temporal matches and incomplete chat are never confirmed misses.
"""
from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import importlib.metadata
import json
import math
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse

from chat_recall_sources import (clock_time, number, read_jsonl, safe_text, utc_now,
                                 write_json, write_jsonl)

VERSION = "chat-recall-audit-v1"
POOL_SIZES = (20, 40, 80, 120)
PARAMETERS = {"window_seconds": 15, "ignore_start": 300, "ignore_end": 0,
              "reaction_weight": 4, "delay_compensation": 15, "baseline_seconds": 180,
              "method": "spike", "clip_gap_seconds": 30, "refinement_count": 15,
              "fine_stride": 5, "max_duration": 40}
REASONS = {"no_chat_signal", "suppression", "reaction_delay", "settings",
           "outside_pool", "different_event", "insufficient_data"}


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def validate_references(rows):
    """Unknown time is allowed in discovery, but never silently changed to zero."""
    seen = set()
    for row in rows:
        rid = row.get("reference_id")
        if not isinstance(rid, str) or not rid or rid in seen:
            raise ValueError("Missing or duplicate reference_id")
        seen.add(rid)
        if row.get("broadcaster") != "buster" or row.get("cohort") not in {"independent", "regression"}:
            raise ValueError(f"{rid}: explicit buster / independent-or-regression cohort required")
        vod = row.get("vod_id")
        if vod is not None and (not isinstance(vod, str) or not vod.isdigit()):
            raise ValueError(f"{rid}: invalid VOD ID")
        parsed = urlparse(row.get("source_url", ""))
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"{rid}: public source URL required")
        grade = row.get("relevance")
        if grade is not None and (isinstance(grade, bool) or grade not in (0, 1, 2, 3, "invalid")):
            raise ValueError(f"{rid}: use 0/1/2/3/invalid, not a binary score")
        for field in ("confirmed_by_user", "mapping_confirmed"):
            if type(row.get(field)) is not bool:
                raise ValueError(f"{rid}: {field} must be an explicit boolean")
        for field in ("event_seconds", "required_start", "required_end", "source_start", "source_end"):
            value = row.get(field)
            if value is not None and number(value) is None:
                raise ValueError(f"{rid}: invalid {field}")
        start, end, event = (row.get(k) for k in ("required_start", "required_end", "event_seconds"))
        if start is not None and end is not None and float(start) >= float(end):
            raise ValueError(f"{rid}: required_start must precede required_end")
        if all(v is not None for v in (start, end, event)) and not float(start) <= float(event) <= float(end):
            raise ValueError(f"{rid}: event must be inside required context")
        if row.get("mapping_confirmed") and (not vod or event is None):
            raise ValueError(f"{rid}: confirmed mapping needs VOD and event time")
        review = row.get("match_review")
        if review is not None:
            if (not isinstance(review, dict) or review.get("reviewed") is not True
                    or not isinstance(review.get("candidate_ids"), list)
                    or not all(isinstance(cid, str) for cid in review["candidate_ids"])
                    or len(set(review["candidate_ids"])) != len(review["candidate_ids"])
                    or not review.get("note") or review.get("reviewed_by") not in {"user", "assistant"}):
                raise ValueError(f"{rid}: match_review needs reviewed, candidate_ids, reviewed_by and note")
            if not review["candidate_ids"] and review.get("reason") not in REASONS:
                raise ValueError(f"{rid}: reviewed miss needs a diagnostic reason")
    return rows


def reference_groups(rows):
    """Explicit event identity, then exact confirmed timestamp; never +/-30 s."""
    canonical, duplicates, seen = [], {}, {}
    for row in rows:
        key = None
        if row.get("event_id") and row.get("vod_id"):
            key = (row["cohort"], row["vod_id"], "event", row["event_id"])
        elif row.get("mapping_confirmed") and row.get("event_seconds") is not None:
            key = (row["cohort"], row["vod_id"], "time", float(row["event_seconds"]))
        if key in seen:
            other = seen[key]
            if (row.get("relevance"), row["confirmed_by_user"]) != (other.get("relevance"), other["confirmed_by_user"]):
                raise ValueError(f"Conflicting duplicate labels: {other['reference_id']} / {row['reference_id']}")
            duplicates[row["reference_id"]] = other["reference_id"]
        else:
            canonical.append(row)
            if key is not None:
                seen[key] = row
    return canonical, duplicates


def snapshot_file(source, destination):
    source, destination = Path(source), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return {"source": str(source.resolve()), "sha256": sha256(destination)}


def freeze_models(cache_dir, output):
    registry_path = cache_dir / "ml" / "model_registry.json"
    if not registry_path.exists():
        return {"status": "unavailable", "reason": "No registry"}
    output.mkdir(parents=True, exist_ok=False)
    snapshot_file(registry_path, output / "registry.original.json")
    registry = load_json(output / "registry.original.json")
    active = (registry.get("models") or {}).get("early", registry if registry.get("model_path") else None)
    staged = registry.get("staged_v3")
    frozen, status = {"schema_version": 2, "models": {}}, {}
    for track, entry in (("active", active), ("staged_v3", staged)):
        if not entry:
            status[track] = {"status": "unavailable", "reason": "Not registered"}
            continue
        value = copy.deepcopy(entry)
        value.setdefault("active_experiment_id", value.get("experiment_id", ""))
        hashes, error = {}, ""
        for field in ("model_path", "preprocessor_path", "feature_schema_path"):
            if not value.get(field):
                continue
            source = cache_dir / "ml" / value[field]
            if not source.is_file():
                error = f"Missing {field}"
                break
            target = Path(track) / source.name
            hashes[field] = snapshot_file(source, output / target)
            value[field] = target.as_posix()
        if error:
            status[track] = {"status": "unavailable", "reason": error}
            continue
        if track == "active":
            frozen["models"]["early"] = value
        else:
            frozen["staged_v3"] = value
        status[track] = {"status": "frozen", "experiment_id": value["active_experiment_id"],
                         "files": hashes, "trained_vod_ids": value.get("trained_vod_ids", [])}
    write_json(output / "model_registry.json", frozen)
    return status


def replay_chat(vod_id, chat, metadata, destination, params=None):
    """Invoke the REAL production selector with network/cache writes replaced.

    Refinement is deliberately not re-fetched: all pool sizes use one already
    sampled/refined snapshot. This is not a claim about an older cache version.
    """
    import matplotlib
    matplotlib.use("Agg")  # CLI artifact rendering must never open a native window.
    import analyzer
    params = params or PARAMETERS
    raw, intervals = chat.get("messages", []), chat.get("intervals", [])
    duration = float(metadata["duration"])
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    if not raw:
        return {"status": "unknown", "reason": "No cached messages", "candidates": [], "windows": []}
    selection_args = {k: v for k, v in params.items() if k != "max_duration"}
    scores = analyzer.score_windows(raw, intervals, duration, params["ignore_start"],
                                   params["ignore_end"], params["window_seconds"],
                                   params["reaction_weight"], params["baseline_seconds"], params["method"])
    if scores is None:
        return {"status": "unknown", "reason": "No messages after filtering", "candidates": [], "windows": []}
    cache = SimpleNamespace(messages={i: message for i, message in enumerate(raw)}, intervals=intervals)
    pools = {}
    for limit in (120, 40):
        target = destination / f"pool_{limit}"
        target.mkdir()
        with (patch.object(analyzer, "get_vod_info", return_value=(metadata.get("title", vod_id), duration)),
              patch.object(analyzer, "load_or_fetch_chat", return_value=cache),
              patch.object(analyzer, "refine_candidates", side_effect=AssertionError("No fetch in frozen audit")),
              (target / "replay.log").open("w", encoding="utf-8") as log,
              contextlib.redirect_stdout(log)):
            pools[limit] = analyzer.analyze_twitch_vod(
                f"https://www.twitch.tv/videos/{vod_id}", top_k=limit,
                output_dir=str(target), refine=False, **selection_args) or []
        analyzer.plt.close("all")
    parity = pools[40] == pools[120][:40]
    if not parity:
        raise ValueError(f"{vod_id}: production top-40 is not the prefix of top-120")
    windows = []
    ordered = scores["ranking"].sort_values(ascending=False)
    selected = {c["peak_seconds"]: (i, c) for i, c in enumerate(pools[120], 1)}
    values, baselines = scores["scored"].values, scores["neutral_baseline"].values
    grid = scores["scored"].index.total_seconds().values
    earlier_selected = []
    for idx, rank_score in ordered.items():
        peak = float(idx.total_seconds())
        pos = scores["scored"].index.get_loc(idx)
        start, end = analyzer._spike_extent(values, baselines, grid, pos, params["window_seconds"])
        blockers = [c["candidate_id"] for c in earlier_selected
                    if start < c["clip_end"] + params["delay_compensation"] + params["clip_gap_seconds"]
                    and end + params["clip_gap_seconds"] > c["clip_start"] + params["delay_compensation"]]
        row = {"start": peak, "end": min(duration, peak + params["window_seconds"]),
               "spike_start": float(start), "spike_end": float(end),
               "candidate_rank": selected.get(peak, (None,))[0],
               "suppressed_by": [] if peak in selected or rank_score <= 0 else blockers}
        for key in ("coverage", "z_scores", "ranking", "scored", "neutral_baseline", "reaction_share"):
            value = float(scores[key].loc[idx])
            row[key] = value if math.isfinite(value) else None
        windows.append(row)
        if peak in selected:
            earlier_selected.append(selected[peak][1])
    windows.sort(key=lambda row: row["start"])
    return {"status": "ok", "candidates": pools[120], "windows": windows,
            "prefix_40_verified": parity, "duration": duration, "parameters": params}


def enrich_and_rank(candidates, vod_id, cache_dir, destination, models_dir,
                    media="cached", asr_model="base", language=None):
    from candidate_media import CandidateMediaCache
    from ml_inference import LocalCandidateRanker
    from training import preview_bounds

    destination = Path(destination)
    enriched, missing = [], []
    media_cache = CandidateMediaCache(f"https://www.twitch.tv/videos/{vod_id}", vod_id,
                                     cache_root=str(destination / "media"), model_size=asr_model,
                                     language=language)
    for original in candidates[:40]:
        item = dict(original)
        start, end = preview_bounds(item, max_duration=40)
        item["analysis_window"] = {"start": start, "end": end, "version": "training-preview-v1"}
        _, audio, transcript = media_cache._paths(item["candidate_id"], start, end)
        # Copy only the exact version/bounds/model/language cache key. Never
        # mutate canonical audio or accept features for different clip bounds.
        for target in (Path(audio), Path(transcript)):
            source = cache_dir / "candidates" / vod_id / item["candidate_id"] / target.name
            if source.exists():
                snapshot_file(source, target)
        cached = Path(audio).exists() and Path(transcript).exists()
        if cached:
            try:
                payload = load_json(transcript)
                segments = payload.get("segments") if isinstance(payload, dict) else payload
                cached = isinstance(segments, list)
            except (OSError, ValueError):
                cached = False
        if cached or media == "fetch":
            # A cached, successfully transcribed silent window is valid even
            # on a replay host without Whisper. Do not transcribe in cached mode.
            media_cache.uses_default_transcriber = not cached
            item = media_cache.enrich(item, bounds=(start, end))
        else:
            item["media_status"] = "not_cached"
        if item.get("media_status") not in {"ok", "no_speech"} or not item.get("acoustic"):
            missing.append(item["candidate_id"])
        preview_start, preview_end = preview_bounds(item, max_duration=40)
        item["audit_preview"] = {"start": preview_start, "end": preview_end,
                                 "status": "verified_features" if item.get("media_status") in {"ok", "no_speech"} and item.get("acoustic")
                                 else "rough_only"}
        enriched.append(item)
    write_json(destination / "enriched_40.json", enriched)
    rankings = {"chat": {"status": "ok", "candidate_ids": [c["candidate_id"] for c in enriched]}}
    for track in ("active", "staged_v3"):
        ranker = LocalCandidateRanker(ml_root=str(models_dir), signal_mode="early", model_track=track)
        status = ranker.status("early")
        info = {"model": status, "trained_on_vod": ranker.has_seen(vod_id)}
        if not status.get("available"):
            info.update(status="unavailable", reason=status.get("reason", "No model"))
        elif missing and status.get("feature_set") != "chat":
            info.update(status="unavailable", reason="Incomplete media; no silent chat fallback", missing=missing)
        else:
            try:
                ranked = ranker.rerank(enriched)
                info.update(status="ok", candidate_ids=[c["candidate_id"] for c in ranked])
            except Exception as exc:
                info.update(status="unavailable", reason=str(exc))
        rankings[track] = info
    write_json(destination / "rankings.json", rankings)
    return enriched, rankings


def source_fingerprint():
    root = Path(__file__).resolve().parents[1]
    files = sorted((root / "src").glob("*.py")) + [root / "scripts" / "audit_chat_recall.py"]
    versions = {}
    for name in ("numpy", "pandas", "lightgbm", "scikit-learn", "joblib", "faster-whisper"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                                  capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        revision = "unknown"
    return {"git_revision": revision, "python": sys.version, "packages": versions,
            "source_sha256": {str(p.relative_to(root)): sha256(p) for p in files}}


def prepare_audit(references, cache_dir, output, media="cached", asr_model="base", language=None):
    rows = validate_references(read_jsonl(references))
    reference_groups(rows)
    cache_dir, output = Path(cache_dir).resolve(), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    manifest = {"version": VERSION, "created_at": utc_now(), "parameters": PARAMETERS,
                "media_mode": media, "asr_model": asr_model, "language": language,
                "chat_mode": "offline replay of frozen final cache; no new refinement",
                "source": source_fingerprint(), "vods": {}}
    manifest["references"] = snapshot_file(references, output / "references.discovery.jsonl")
    manifest["models"] = freeze_models(cache_dir, output / "models")
    for vod_id in sorted({r["vod_id"] for r in rows if r.get("vod_id")}):
        print(f"Freezing/replaying {vod_id}...", flush=True)
        target = output / "vods" / vod_id
        target.mkdir(parents=True)
        chat_path, metadata_path = cache_dir / f"chat_{vod_id}.json", cache_dir / f"meta_{vod_id}.json"
        info = {"status": "unknown"}
        manifest["vods"][vod_id] = info
        if not chat_path.exists() or not metadata_path.exists():
            info["reason"] = "Missing cached chat or VOD metadata; not a confirmed miss"
            write_json(target / "analysis.json", info)
            continue
        info["chat"] = snapshot_file(chat_path, target / "chat.json")
        info["metadata"] = snapshot_file(metadata_path, target / "metadata.json")
        metadata = load_json(target / "metadata.json")
        if not number(metadata.get("duration")):
            info["reason"] = "Unknown VOD duration"
            write_json(target / "analysis.json", info)
            continue
        analysis = replay_chat(vod_id, load_json(target / "chat.json"), metadata, target)
        if analysis["status"] == "ok":
            enriched, rankings = enrich_and_rank(analysis["candidates"], vod_id, cache_dir, target,
                                                 output / "models", media, asr_model, language)
            analysis["enriched_40"], analysis["rankings"] = enriched, rankings
        write_json(target / "analysis.json", analysis)
        info.update(status=analysis["status"], prefix_40_verified=analysis.get("prefix_40_verified", False),
                    candidate_count=len(analysis.get("candidates", [])))
        write_json(output / "manifest.json", manifest)
    manifest["files"] = {p.relative_to(output).as_posix(): sha256(p)
                         for p in sorted(output.rglob("*")) if p.is_file() and p.name != "manifest.json"}
    write_json(output / "manifest.json", manifest)
    print(f"Prepared frozen audit: {output}", flush=True)
    return manifest


def local_diagnostics(row, analysis):
    event, params = float(row["event_seconds"]), analysis.get("parameters", PARAMETERS)
    left, right = max(0, event - 30), min(analysis["duration"], event + 90)
    windows = [w for w in analysis["windows"] if w["start"] < right and w["end"] > left]
    coverage = min((w["coverage"] or 0 for w in windows), default=0)
    # More stringent than the selector's >5% 'known': absence of a signal
    # requires >=80% observation in EVERY window around the event.
    sufficient = bool(windows) and windows[0]["start"] <= left and windows[-1]["end"] >= right and coverage >= 0.8
    filtered = event < params["ignore_start"] or event >= analysis["duration"] - params["ignore_end"]
    return {"range": [left, right], "min_coverage": coverage, "sufficient_chat": sufficient,
            "filtered": filtered, "positive_windows": sum((w["ranking"] or 0) > 0 for w in windows),
            "suppressed_windows": sum(bool(w["suppressed_by"]) for w in windows), "windows": windows}


def evaluate_reference(row, analysis):
    result = {"reference_id": row["reference_id"], "vod_id": row.get("vod_id"),
              "source_url": row["source_url"], "event_seconds": row.get("event_seconds"),
              "status": "unknown", "causes": [], "hits": {str(k): None for k in POOL_SIZES},
              "retained_top10": {k: None for k in ("chat", "active", "staged_v3")},
              "bounds_ok": None, "matched_candidate_ids": []}
    if not row.get("mapping_confirmed") or row.get("vod_available") is not True:
        result["causes"] = ["mapping_or_source_unverified"]
        return result
    if analysis.get("status") != "ok":
        result["causes"] = ["insufficient_data"]
        return result
    if float(row["event_seconds"]) > analysis["duration"]:
        raise ValueError(f"{row['reference_id']}: event beyond VOD duration")
    candidates = analysis["candidates"]
    by_id = {c["candidate_id"]: c for c in candidates}
    result["proposed_candidate_ids"] = [c["candidate_id"] for c in candidates
                                        if c["clip_start"] <= float(row["event_seconds"]) < c["clip_end"]]
    diagnostic = local_diagnostics(row, analysis)
    result["diagnostic"] = diagnostic
    review = row.get("match_review")
    if not review:
        result["status"] = "needs_match_review"
        result["causes"] = ["temporal_match_is_provisional"]
        return result
    matches = review["candidate_ids"]
    if not set(matches) <= set(by_id):
        raise ValueError(f"{row['reference_id']}: reviewed IDs not in this frozen 120-pool")
    result["matched_candidate_ids"] = matches
    if not matches and review.get("reason") == "insufficient_data":
        result["causes"] = ["insufficient_data"]
        return result
    if not matches and not diagnostic["sufficient_chat"] and not diagnostic["filtered"]:
        result["causes"] = ["insufficient_data"]
        return result
    result["status"] = "verified"
    for k in POOL_SIZES:
        result["hits"][str(k)] = bool(set(matches) & {c["candidate_id"] for c in candidates[:k]})
    result["chat_rank"] = min((i for i, c in enumerate(candidates, 1) if c["candidate_id"] in matches), default=None)
    if matches and not result["hits"]["40"]:
        result["causes"].append("below_40_limit")
    elif not matches:
        reason = review["reason"]
        if reason == "no_chat_signal" and (diagnostic["filtered"] or not diagnostic["sufficient_chat"]):
            reason = "settings" if diagnostic["filtered"] else "insufficient_data"
        result["causes"].append(reason)
    for method, ranking in analysis.get("rankings", {}).items():
        if method in result["retained_top10"] and ranking.get("status") == "ok":
            result["retained_top10"][method] = bool(set(matches) & set(ranking["candidate_ids"][:10]))
            if result["hits"]["40"] and not result["retained_top10"][method]:
                result["causes"].append(f"dropped_by_{method}")
    start, end = row.get("required_start"), row.get("required_end")
    matched_40 = [c for c in analysis.get("enriched_40", []) if c["candidate_id"] in matches]
    if matched_40 and start is not None and end is not None:
        certain = [c for c in matched_40 if c["audit_preview"]["status"] == "verified_features"]
        checks = [c["audit_preview"]["start"] <= float(start) and c["audit_preview"]["end"] >= float(end)
                  for c in certain]
        if any(checks):
            result["bounds_ok"] = True
        elif len(certain) == len(matched_40):
            result["bounds_ok"] = False
            result["causes"].append("context_cut")
    return result


def count_metric(values):
    values = list(values)
    return {"found": sum(v is True for v in values), "missed": sum(v is False for v in values),
            "unknown": sum(v is None for v in values), "total": len(values)}


def summarize(results):
    return {"references": len(results),
            "pools": {str(k): count_metric(r["hits"][str(k)] for r in results) for k in POOL_SIZES},
            "top10": {m: count_metric(r["retained_top10"][m] for r in results)
                      for m in ("chat", "active", "staged_v3")},
            "bounds": count_metric(r["bounds_ok"] for r in results)}


def recommendation(rows, results):
    vod_counts = Counter(r.get("vod_id") for r in rows)
    if len(rows) < 30 or len(vod_counts) < 5 or max(vod_counts.values(), default=0) > 8:
        return "incomplete_reference_set"
    if any(r["status"] != "verified" for r in results):
        return "resolve_unknown_cases"
    no_chat = [r for r in results if "no_chat_signal" in r["causes"]]
    if len(no_chat) >= 3 and len({r["vod_id"] for r in no_chat}) >= 2:
        return "small_independent_search_experiment"
    fixes = {"settings", "suppression", "reaction_delay"}
    if any(set(r["causes"]) & fixes for r in results):
        return "fix_chat_filters_or_alignment_then_repeat"
    recall40 = sum(r["hits"]["40"] is True for r in results) / len(rows)
    recall120 = sum(r["hits"]["120"] is True for r in results) / len(rows)
    if recall40 >= 0.9:
        return "prioritize_ranking_and_bounds"
    if recall120 >= 0.9:
        return "tune_candidate_pool_size"
    return "investigate_remaining_misses"


RECOMMENDATIONS = {
    "incomplete_reference_set": "Промежуточный отчёт: ещё нет 30 подтверждённых уникальных троек с ≥5 VOD (≤8 с одного).",
    "resolve_unknown_cases": "Сначала проверить неоднозначные совпадения и неизвестные случаи. Архитектурного вывода нет.",
    "small_independent_search_experiment": "Есть основания для небольшого дополнительного поиска по аудио/видео: ≥3 проверенных пропуска без пригодного чата на ≥2 VOD.",
    "fix_chat_filters_or_alignment_then_repeat": "Сначала исправить подтверждённые фильтры/объединение/задержку и повторить аудит.",
    "prioritize_ranking_and_bounds": "40 кандидатов покрывают ≥90% эталона: приоритет — сортировка и границы.",
    "tune_candidate_pool_size": "Расширенный список покрывает ≥90% эталона: следующий шаг — размер и отбор кандидатов.",
    "investigate_remaining_misses": "Разобрать оставшиеся пропуски; достаточного основания менять архитектуру пока нет.",
}


def report_markdown(report):
    lines = ["# Аудит полноты чатового поиска — Бустер", "", RECOMMENDATIONS[report["recommendation"]], "",
             f"Записей: {report['input_count']}; дубликатов: {len(report['duplicates'])}; "
             f"подтверждённых независимых троек: {report['summary']['references']}; "
             f"двоек: {len(report['secondary'])}; контрольных примеров: {len(report['regressions'])}.", "",
             "Ниже только подтверждённые пользователем тройки. Неизвестные случаи остаются в знаменателе. "
             "Автоматическое совпадение по времени — предложение, не доказательство.", ""]
    if report.get("preparation"):
        lines += ["## Готовность данных (не качество поиска)", "",
                  "| VOD | Чат | Кандидатов | Первые 40 совпали | Active / staged_v3 |",
                  "|---|---|---:|---|---|"]
        for vod, info in report["preparation"].items():
            ranks = info.get("rankings", {})
            status = " / ".join(ranks.get(m, {}).get("status", "unavailable")
                                for m in ("active", "staged_v3"))
            count = info.get("candidate_count", "—")
            parity = "да" if info.get("prefix_40_verified") else "не проверено"
            lines.append(f"| {vod} | {info['status']} | {count} | {parity} | {status} |")
        lines += ["", "Причины недоступности моделей и признаки знакомства модели с VOD сохранены "
                  "в `report.json → preparation → rankings`. Это не нулевые результаты модели.", ""]
    if report.get("discovery_incomplete"):
        lines += ["**Каталог источников неполный.** Часть предложений получена только из начала VOD, "
                  "часть — из публичной подборки популярных клипов. Это не полный список лучших событий стримов.", ""]
    def table(label, summary):
        lines.extend([f"## {label}", "", "| Проверка | Найдено | Не найдено | Неизвестно | Всего |",
                      "|---|---:|---:|---:|---:|"])
        for group, metrics in (("Кандидатов", summary["pools"]), ("Top-10", summary["top10"])):
            for key, value in metrics.items():
                lines.append(f"| {group}: {key} | {value['found']} | {value['missed']} | {value['unknown']} | {value['total']} |")
        b = summary["bounds"]
        lines.extend([f"| Полный контекст в клипе (40-пул) | {b['found']} | {b['missed']} | {b['unknown']} | {b['total']} |", ""])
    table("Итого", report["summary"])
    for vod, summary in report["per_vod"].items():
        table(f"VOD {vod}", summary)
    lines += ["## Статус каждой записи", "",
              "| ID | Событие в VOD | Статус | Причины |", "|---|---|---|---|"]
    for row in report["all_records"]:
        lines.append(f"| [{safe_text(row['reference_id'])}]({row['source_url']}) | {clock_time(row.get('event_seconds'))} | "
                     f"{safe_text(row['status'])} | {safe_text(', '.join(row.get('causes', [])))} |")
    lines += ["", "## Ограничения", "",
              "- Это покрытие известных опубликованных событий, не всех хороших моментов стрима и не вероятность вирусности.",
              "- Top-10 означает сохранность эталонных событий, а не точность всей выдачи. Неизвестные оценки остальных клипов не выдумываются.",
              "- Используется один замороженный чат; сетевое уточнение между размерами пула отключено. Историческая выдача могла использовать другой кэш.",
              "- Неизвестный/неполный чат не равен отсутствию реакции. Отсутствие признаётся только после просмотра и достаточного покрытия.",
              "- Модель на знакомом VOD помечена trained_on_vod; это диагностика, не независимая оценка обобщения.",
              "- Границы без точных медиа-признаков отмечены как неизвестные, а не ошибочные. 12-секундный просмотр здесь не используется.",
              "- База оценок, рабочие модели, validation gate и сервис не изменялись.", ""]
    return "\n".join(lines)


def evaluate_audit(references, prepared, output):
    rows = validate_references(read_jsonl(references))
    canonical, duplicates = reference_groups(rows)
    prepared, output = Path(prepared).resolve(), Path(output).resolve()
    manifest = load_json(prepared / "manifest.json")
    for relative, digest in manifest["files"].items():
        path = (prepared / relative).resolve()
        if not path.is_relative_to(prepared) or sha256(path) != digest:
            raise ValueError(f"Frozen input changed: {relative}")
    discovery_path = prepared / "references.discovery.jsonl"
    if discovery_path.exists():
        discovery = {r["reference_id"]: r for r in read_jsonl(discovery_path)}
        if {r["reference_id"] for r in rows} != set(discovery):
            raise ValueError("Reference IDs changed after freezing; prepare a new independent batch")
        for row in rows:
            if any(row.get(k) != discovery[row["reference_id"]].get(k)
                   for k in ("vod_id", "source_url", "cohort", "broadcaster")):
                raise ValueError(f"{row['reference_id']}: reference source/cohort changed after freezing")
    all_records, strong_rows, results, secondary, regressions = [], [], [], [], []
    for row in canonical:
        base = {"reference_id": row["reference_id"], "source_url": row["source_url"],
                "vod_id": row.get("vod_id"), "event_seconds": row.get("event_seconds")}
        if not row["confirmed_by_user"] or row.get("relevance") is None:
            all_records.append(dict(base, status="awaiting_user_confirmation"))
            continue
        if row["relevance"] not in (2, 3):
            all_records.append(dict(base, status=f"excluded_grade_{row['relevance']}"))
            continue
        path = prepared / "vods" / str(row.get("vod_id")) / "analysis.json"
        analysis = load_json(path) if path.exists() else {"status": "unknown"}
        result = evaluate_reference(row, analysis)
        all_records.append(result)
        if row["cohort"] == "regression":
            regressions.append(result)
        elif row["relevance"] == 2:
            secondary.append(result)
        else:
            strong_rows.append(row)
            results.append(result)
    for row in rows:
        if row["reference_id"] in duplicates:
            all_records.append({"reference_id": row["reference_id"], "source_url": row["source_url"],
                                "status": "duplicate", "causes": [duplicates[row["reference_id"]]]})
    preparation = {}
    for vod, info in manifest.get("vods", {}).items():
        preparation[vod] = dict(info)
        analysis_path = prepared / "vods" / vod / "analysis.json"
        if analysis_path.exists():
            analysis = load_json(analysis_path)
            preparation[vod]["rankings"] = {
                method: {key: value for key, value in ranking.items() if key != "candidate_ids"}
                for method, ranking in analysis.get("rankings", {}).items()}
    report = {"version": VERSION, "created_at": utc_now(), "prepared_manifest_sha256": sha256(prepared / "manifest.json"),
              "evaluation_source": source_fingerprint(),
              "models": manifest.get("models", {}),
              "preparation": preparation,
              "discovery_incomplete": any(r.get("discovery_complete") is False for r in rows),
              "input_count": len(rows), "duplicates": duplicates, "summary": summarize(results),
              "per_vod": {vod: summarize([r for r in results if (r.get("vod_id") or "unknown") == vod])
                          for vod in sorted({r.get("vod_id") or "unknown" for r in results})},
              "recommendation": recommendation(strong_rows, results), "results": results,
              "secondary": secondary, "regressions": regressions, "all_records": all_records}
    output.mkdir(parents=True, exist_ok=False)
    report["references"] = snapshot_file(references, output / "references.confirmed.jsonl")
    write_json(output / "report.json", report)
    (output / "REPORT_RU.md").write_text(report_markdown(report), encoding="utf-8")
    fields = ["reference_id", "vod_id", "event_seconds", "source_url", "status", "causes", "hits", "retained_top10", "bounds_ok"]
    with (output / "results.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for result in all_records:
            writer.writerow({key: json.dumps(result[key], ensure_ascii=False) if isinstance(result.get(key), (dict, list))
                             else result.get(key) for key in fields})
    print(RECOMMENDATIONS[report["recommendation"]], flush=True)
    print(output / "REPORT_RU.md", flush=True)
    return report
