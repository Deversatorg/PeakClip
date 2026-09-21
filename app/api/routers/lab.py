"""Лабораторные маршруты: обучение, слепые сравнения, лор, состояние датасета.

Это инструменты разработки, а не продукт. Роутер подключается только при
PEAKCLIP_LAB=true (см. app.py и settings.py): в публичной сборке этих
маршрутов в приложении нет вообще.
"""
import contextlib
import os
import re
import sys
import threading
import uuid

from fastapi import APIRouter, Depends, HTTPException

import progress
# Общее состояние читается через модуль, а не по именам: тест подменяет его
# целиком (см. api/state.py), и обработчик обязан увидеть подмену при вызове.
from api import state as shared
from api.deps import require_admin
from api.helpers import _LogCapture
from api.schemas import (
    YOUTUBE_URL_RE, GradedTrainingRating, ManualMomentRequest,
    ModelComparisonRequest, ReviewDraftRequest, ReviewSubmitRequest,
    TrainingAnnotationsRequest, TrainingJobRequest, TrainingLabelsRequest,
    V3ValidationFeedbackRequest,
)
from api.state import store
from config import CACHE_DIR, OUTPUT_DIR, missing_tools
from graded_evaluation import build_review_report, build_validation_summary
from lore import LoreService
from ml_inference import LocalCandidateRanker, read_registry, registry_path
from ml_training import finalize_graded_v3_test, finalize_graded_v3_validation
from model_comparison import prepare_model_comparison, resume_model_comparison_previews
from training import prepare_training_vod
from utils import extract_vod_id

# Второй замок к флагу PEAKCLIP_LAB, а не вместо него: флаг решает, есть ли эти
# маршруты в сборке, роль — кому они доступны. Забытый в проде флаг не должен
# сразу означать открытую наружу лабораторию. Там, где аккаунтов нет вовсе
# (локальный инструмент без базы), проверка пропускает — проверять некого.
router = APIRouter(dependencies=[Depends(require_admin)])


def _training_public_vod(result):
    try:
        folder = os.path.relpath(result["output_dir"], OUTPUT_DIR).replace(os.sep, "/")
    except ValueError:
        folder = os.path.basename(result["output_dir"])
    candidates = {candidate["candidate_id"]: {
        key: candidate.get(key) for key in (
            "candidate_id", "time", "event_seconds", "clip_start", "clip_end",
            "raw_score", "z_score", "rank_score", "rank_percentile", "coverage",
            "local_baseline", "unique_chatters", "reaction_users", "reaction_share",
            "training_selection_rank", "training_baseline_rank", "selection_reason",
            "selection_disagreement", "heuristic_rank", "heuristic_score",
            "ml_rank", "ml_score", "model_signal_mode", "model_feature_set",
        )
    } for candidate in result.get("candidates", [])}
    clips = []
    for clip in result.get("clips", []):
        public = dict(clip)
        public["url"] = f"/files/{folder}/{clip['clip']}"
        clips.append(public)
    annotation_state = store().training_annotation_state(result["run_id"])
    labels = annotation_state["labels"]
    return {
        "run_id": result["run_id"],
        "vod_id": result["vod_id"],
        "title": result.get("title") or f"Twitch VOD {result['vod_id']}",
        "status": result["status"],
        "clips": clips,
        "candidates": candidates,
        **annotation_state,
        "labels_submitted": bool(clips) and len(labels) == len(clips),
        "context": result.get("context", {}),
        "selection": result.get("selection", {}),
    }


def _run_training_batch(req: TrainingJobRequest):
    capture = _LogCapture(sys.stdout, shared._training_job)
    try:
        with contextlib.redirect_stdout(capture):
            for index, url in enumerate(req.urls, 1):
                shared._training_job["current_index"] = index
                progress.reset()
                print(f"\nTraining stream {index}/{len(req.urls)}: {url}")
                try:
                    result = prepare_training_vod(
                        url,
                        preview_count=req.preview_count,
                        candidate_count=req.candidate_count,
                        max_duration=req.max_duration,
                        ignore_start=req.ignore_start,
                        ignore_end=req.ignore_end,
                        refine=req.refine,
                        store=store(),
                        job_id=shared._training_job["id"],
                        signal_mode=req.signal_mode,
                        selection_mode=req.selection_mode,
                        platform=req.platform,
                    )
                    shared._training_job["vods"].append(_training_public_vod(result))
                except Exception as exc:
                    shared._training_job["vods"].append({
                              "run_id": None,
                              "vod_id": extract_vod_id(url),
                              "title": f"{'YouTube' if req.platform == 'youtube' else 'Twitch'} "
                                       f"{extract_vod_id(url)}",
                              "status": "error",
                              "error": str(exc),
                              "clips": [],
                              "candidates": {},
                              "labels_submitted": False,
                          })
                    print(f"Training stream failed: {exc}")
        shared._training_job["status"] = "done"
    except Exception as exc:
        progress.fail()
        shared._training_job["error"] = str(exc)
        shared._training_job["status"] = "error"


def _review_public_payload(run_id, reveal=False):
    session = store().review_session(run_id, reveal=reveal)
    run = store().run(run_id)
    if not session or not run:
        return None
    reveal = bool(reveal and session["submitted"])
    candidates = {item["candidate_id"]: item for item in store().run_candidates(run_id)}
    previews = {item["candidate_id"]: item for item in store().review_previews(run_id)}
    folder = f"model-comparison/{run['vod_id']}"

    def public_candidate(candidate_id):
        source = candidates.get(candidate_id, {})
        preview = previews.get(candidate_id, {})
        clip = dict(preview.get("clip") or {})
        if clip.get("clip"):
            clip["url"] = f"/files/{folder}/{clip['clip']}"
        public = {
            "candidate_id": candidate_id,
            "time": source.get("time") or clip.get("event_time"),
            "event_seconds": source.get("event_seconds"),
            "clip": clip,
            "preview_status": preview.get("status", "pending"),
            "preview_error": preview.get("error", ""),
            "media_status": source.get("media_status", ""),
        }
        if reveal:
            public.update({key: source.get(key) for key in (
                "clip_start", "clip_end", "raw_score", "z_score", "rank_score",
                "rank_percentile", "coverage", "unique_chatters", "reaction_users",
                "reaction_share", "baseline_rank", "ml_rank", "ml_score",
                "signal_mode", "twitch", "model_signal_mode", "model_feature_set",
                "suggested_bounds", "timing_trace", "timing_baseline",
                "timing_proposal", "timing_confidence",
            )})
        return public

    display_order = list(session["display_order"])
    ready_ids = [cid for cid in display_order
                 if previews.get(cid, {}).get("status") == "ready"]
    comparison = session.get("comparison") or {}
    set_a = [public_candidate(cid) for cid in comparison.get("set_a", [])
             if previews.get(cid, {}).get("status") == "ready"]
    set_b = [public_candidate(cid) for cid in comparison.get("set_b", [])
             if previews.get(cid, {}).get("status") == "ready"]
    result = {
        "run_id": run_id,
        "comparison_id": session["comparison_id"],
        "vod_id": run["vod_id"],
        "title": run["params"].get("title") or f"Twitch VOD {run['vod_id']}",
        "status": run["status"],
        "streamer_id": session["streamer_id"],
        "label_source": session["label_source"],
        "submitted": session["submitted"],
        "ready_count": len(ready_ids),
        "review_count": len(session["review_ids"]),
        "display_order": display_order,
        "candidates": [public_candidate(cid) for cid in display_order],
        "set_a": set_a,
        "set_b": set_b,
        "preview_failures": session["preview_failures"],
        "draft": session["draft"],
        "draft_updated_at": session["draft_updated_at"],
        "overall_choice": session["overall_choice"],
        "manual_moments": store().manual_moments(run_id),
    }
    if reveal:
        mapping = comparison.get("mapping", {})
        result.update({
            "mapping": mapping,
            "model": LocalCandidateRanker(
                model_track=run["params"].get("model_track", "active"),
            ).status(),
            "baseline": [public_candidate(cid) for cid in (
                comparison.get("set_a", []) if mapping.get("A") == "baseline"
                else comparison.get("set_b", [])
            )],
            "model_top": [public_candidate(cid) for cid in (
                comparison.get("set_a", []) if mapping.get("A") == "reranked"
                else comparison.get("set_b", [])
            )],
        })
        result["overlap_ids"] = sorted(
            {item["candidate_id"] for item in result["baseline"]}
            & {item["candidate_id"] for item in result["model_top"]}
        )
        result["report"] = build_review_report(store(), run_id)
    return result


def _comparison_public_result(result):
    return _review_public_payload(
        result["run_id"], reveal=bool(result.get("submitted", False)),
    )


def _v3_validation_public_payload():
    registry = read_registry() or {}
    staged = registry.get("staged_v3")
    if not staged:
        return {
            "available": False, "status": "not_trained",
            "reason": "Graded v3 ещё не обучена", "comparisons": [],
        }
    experiment_id = staged.get("experiment_id", "")
    comparisons = store().v3_validation_comparisons(experiment_id)

    def public_comparison(comparison):
        run = store().run(comparison["source_run_id"])
        candidates = {
            item["candidate_id"]: item
            for item in store().run_candidates(comparison["source_run_id"])
        }
        previews = {
            item["candidate_id"]: item
            for item in store().review_previews(comparison["source_run_id"])
        }
        folder = f"model-comparison/{comparison['vod_id']}"

        def public_candidate(candidate_id):
            source = candidates.get(candidate_id, {})
            preview = previews.get(candidate_id, {})
            clip = dict(preview.get("clip") or {})
            if clip.get("clip"):
                clip["url"] = f"/files/{folder}/{clip['clip']}"
            result = {
                "candidate_id": candidate_id,
                "time": source.get("time") or clip.get("event_time"),
                "clip": clip,
                "preview_status": preview.get("status", "missing"),
            }
            if comparison["revealed"]:
                result.update(comparison.get("rankings", {}).get(candidate_id, {}))
            return result

        result = {
            "comparison_id": comparison["comparison_id"],
            "vod_id": comparison["vod_id"],
            "title": (run or {}).get("params", {}).get("title")
                     or f"Twitch VOD {comparison['vod_id']}",
            "set_a": [public_candidate(cid) for cid in comparison["set_a"]],
            "set_b": [public_candidate(cid) for cid in comparison["set_b"]],
            "submitted": comparison["submitted"],
            "revealed": comparison["revealed"],
            "overall_choice": comparison["overall_choice"],
        }
        if comparison["revealed"]:
            result["mapping"] = comparison.get("mapping", {})
        return result

    return {
        "available": True,
        "experiment_id": experiment_id,
        "status": staged.get("status", ""),
        "numeric_gate_passed": bool(staged.get("numeric_gate_passed")),
        "eligible_for_test": bool(staged.get("eligible_for_test")),
        "blind_validation": staged.get("blind_validation", {
            "required": 3,
            "submitted": sum(item["submitted"] for item in comparisons),
        }),
        "comparisons": [public_comparison(item) for item in comparisons],
    }


def _run_model_comparison(req: ModelComparisonRequest):
    capture = _LogCapture(sys.stdout, shared._model_comparison_job)
    try:
        def on_preview(event):
            shared._model_comparison_job["run_id"] = event["run_id"]

        with contextlib.redirect_stdout(capture):
            model_track = "staged_v3" if req.label_source == "test" else "active"
            result = prepare_model_comparison(
                req.url,
                output_count=req.output_count,
                candidate_count=req.candidate_count,
                max_duration=req.max_duration,
                ignore_start=req.ignore_start,
                ignore_end=req.ignore_end,
                refine=req.refine,
                signal_mode=req.signal_mode,
                collect_twitch=False,
                store=store(),
                review_all=req.review_all,
                streamer_id=req.streamer_id,
                label_source=req.label_source,
                preview_callback=on_preview,
                model=LocalCandidateRanker(
                    signal_mode=req.signal_mode, model_track=model_track,
                ),
            )
        shared._model_comparison_job["run_id"] = result["run_id"]
        shared._model_comparison_job["result"] = _comparison_public_result(result)
        shared._model_comparison_job["status"] = "done"
    except Exception as exc:
        progress.fail()
        shared._model_comparison_job["error"] = str(exc)
        shared._model_comparison_job["status"] = "error"


@router.post("/api/training/jobs")
def create_training_job(req: TrainingJobRequest):
    missing = missing_tools()
    if missing:
        raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}")
    urls = list(dict.fromkeys(url.strip() for url in req.urls if url.strip()))
    if not urls or len(urls) > 10:
        raise HTTPException(400, "Добавьте от 1 до 10 записей")
    # Та же проверка адресов, что и у продукта (8.1 плана). Маршрут
    # админский, но yt-dlp отсюда ходит из той же сети и тем же процессом:
    # «сюда посторонний не попадёт» — довод про доступ, а не про то, куда
    # пойдёт запрос.
    import sources
    try:
        urls = [sources.normalize(url, req.platform) for url in urls]
    except sources.SourceError:
        raise HTTPException(400, "Все строки должны быть ссылками на видео YouTube"
                            if req.platform == "youtube" else
                            "Все строки должны быть Twitch VOD-ссылками вида "
                            "twitch.tv/videos/12345") from None
    if req.selection_mode == "active12":
        req.preview_count = 12
    if req.candidate_count < req.preview_count:
        raise HTTPException(400, "Пул кандидатов не может быть меньше числа превью")
    req.urls = urls

    if not shared._lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другой запуск. Дождитесь его завершения.")
    try:
        job_id = f"training-{uuid.uuid4().hex[:10]}"
        shared._training_job.update(
                  id=job_id, status="running", log="", error=None,
                  current_index=0, total=len(urls), vods=[],
              )
        progress.reset()

        def _worker():
            try:
                _run_training_batch(req)
            finally:
                shared._lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id}
    except Exception:
        shared._lock.release()
        raise


@router.get("/api/training/jobs/{job_id}")
def training_job_status(job_id: str):
    if shared._training_job["id"] != job_id:
        raise HTTPException(404, "Обучающая задача не найдена")
    return {
        "status": shared._training_job["status"],
        "error": shared._training_job["error"],
        "log": shared._training_job["log"],
        "current_index": shared._training_job["current_index"],
        "total": shared._training_job["total"],
        "progress": progress.snapshot(),
        "vods": shared._training_job["vods"],
        "dataset": store().graded_training_stats(),
    }


@router.post("/api/training/runs/{run_id}/labels")
def save_training_labels(run_id: str, payload: TrainingLabelsRequest):
    try:
        result = store().save_training_labels(
            run_id,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except KeyError as exc:
        raise HTTPException(404, "Обучающий запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    for vod in shared._training_job.get("vods", []):
        if vod.get("run_id") == run_id:
            vod["labels"] = store().training_labels(run_id)
            vod["labels_submitted"] = True
            break
    return {"ok": True, **result, "dataset": store().training_stats()}


@router.get("/api/training/stats")
def training_stats():
    return store().graded_training_stats()


@router.post("/api/training/runs/{run_id}/annotations")
def save_training_annotations(run_id: str, payload: TrainingAnnotationsRequest):
    try:
        result = store().save_training_annotations(
            run_id, [rating.model_dump() for rating in payload.ratings],
        )
    except KeyError as exc:
        raise HTTPException(404, "Обучающий запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    state = store().training_annotation_state(run_id)
    for vod in shared._training_job.get("vods", []):
        if vod.get("run_id") == run_id:
            vod.update(state, labels_submitted=True)
            break
    return {"ok": True, **result, **state, "dataset": store().graded_training_stats()}


@router.get("/api/graded-v3/validation")
def graded_v3_validation():
    return _v3_validation_public_payload()


@router.post("/api/graded-v3/validation/{comparison_id}/feedback")
def save_graded_v3_validation_feedback(
    comparison_id: str, payload: V3ValidationFeedbackRequest,
):
    current = _v3_validation_public_payload()
    current_ids = {
        item["comparison_id"] for item in current.get("comparisons", [])
    }
    if comparison_id not in current_ids:
        raise HTTPException(404, "Слепое v3-сравнение не найдено для текущей модели")
    try:
        store().save_v3_validation_feedback(comparison_id, payload.overall_choice)
        gate = finalize_graded_v3_validation(store())
    except KeyError as exc:
        raise HTTPException(404, "Слепое v3-сравнение не найдено") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {
        "ok": True,
        "submitted_comparison_id": comparison_id,
        "gate": gate,
        "result": _v3_validation_public_payload(),
    }


@router.post("/api/model-comparison/jobs")
def create_model_comparison_job(req: ModelComparisonRequest):
    missing = missing_tools()
    if missing:
        raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}")
    if not re.search(r"videos/\d+", req.url):
        raise HTTPException(
            400,
            "Ссылка должна иметь вид twitch.tv/videos/12345",
        )
    if req.candidate_count < req.output_count:
        raise HTTPException(400, "Пул кандидатов не может быть меньше top")
    model_track = "staged_v3" if req.label_source == "test" else "active"
    model = LocalCandidateRanker(signal_mode=req.signal_mode, model_track=model_track)
    status = model.status()
    if not status["available"]:
        raise HTTPException(409, status["reason"])
    if req.label_source == "test":
        if not status.get("eligible_for_test"):
            raise HTTPException(409, "Graded v3 ещё не прошла validation gate")
        vod_id = extract_vod_id(req.url)
        protected = {
            *map(str, status.get("trained_vod_ids", [])),
            *map(str, status.get("validation_vod_ids", [])),
        }
        if vod_id in protected:
            raise HTTPException(409, "Этот VOD уже участвовал в training или validation")
        with store().connect() as db:
            previous_test = db.execute(
                """SELECT s.run_id, s.submitted
                   FROM review_sessions s
                   WHERE s.label_source='test'
                   ORDER BY s.created_at LIMIT 1"""
            ).fetchone()
        if previous_test:
            detail = (
                "Одноразовый test уже использован"
                if previous_test["submitted"]
                else f"Test уже начат; продолжите run {previous_test['run_id']}"
            )
            raise HTTPException(409, detail)
    if not shared._lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другой запуск")
    try:
        vod_id = extract_vod_id(req.url)
        job_id = f"model-compare-{vod_id}-{uuid.uuid4().hex[:8]}"
        shared._model_comparison_job.update(
                  id=job_id,
                  status="running",
                  log="",
                  error=None,
                  result=None,
                  run_id=None,
              )
        progress.reset()

        def _worker():
            try:
                _run_model_comparison(req)
            finally:
                shared._lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id}
    except Exception:
        shared._lock.release()
        raise


@router.get("/api/model-comparison/jobs/{job_id}")
def model_comparison_job_status(job_id: str):
    if shared._model_comparison_job["id"] != job_id:
        raise HTTPException(404, "Сравнение не найдено")
    live_result = shared._model_comparison_job["result"]
    run_id = shared._model_comparison_job.get("run_id")
    if run_id:
        live_result = _review_public_payload(run_id, reveal=False)
    return {
        "status": shared._model_comparison_job["status"],
        "error": shared._model_comparison_job["error"],
        "log": shared._model_comparison_job["log"],
        "progress": progress.snapshot(),
        "result": live_result,
    }


@router.get("/api/model-comparison/runs/{run_id}")
def model_comparison_run(run_id: str):
    session = store().review_session(run_id)
    if not session:
        raise HTTPException(404, "Review-запуск не найден")
    return _review_public_payload(run_id, reveal=session["submitted"])


@router.post("/api/model-comparison/runs/{run_id}/resume")
def resume_model_comparison_run(run_id: str):
    session = store().review_session(run_id)
    if not session:
        raise HTTPException(404, "Review-запуск не найден")
    if session["submitted"]:
        raise HTTPException(409, "Review уже отправлен")
    if (
        shared._model_comparison_job.get("run_id") == run_id
        and shared._model_comparison_job.get("status") == "running"
    ):
        return {"job_id": shared._model_comparison_job["id"], "already_running": True}
    if not shared._lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другая тяжёлая задача")
    job_id = f"resume-{run_id}-{uuid.uuid4().hex[:8]}"
    shared._model_comparison_job.update(
              id=job_id, status="running", log="", error=None, result=None, run_id=run_id,
          )

    def worker():
        capture = _LogCapture(sys.stdout, shared._model_comparison_job)
        try:
            with contextlib.redirect_stdout(capture):
                resume_model_comparison_previews(run_id, store=store())
            shared._model_comparison_job["result"] = _review_public_payload(run_id)
            shared._model_comparison_job["status"] = "done"
        except Exception as exc:
            shared._model_comparison_job["error"] = str(exc)
            shared._model_comparison_job["status"] = "error"
        finally:
            shared._lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return {"job_id": job_id, "already_running": False}


@router.put("/api/model-comparison/runs/{run_id}/draft")
def save_model_comparison_draft(run_id: str, payload: ReviewDraftRequest):
    try:
        result = store().save_review_draft(
            run_id,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except KeyError as exc:
        raise HTTPException(404, "Review-запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, **result}


@router.post("/api/model-comparison/runs/{run_id}/submit")
def submit_model_comparison(run_id: str, payload: ReviewSubmitRequest):
    run = store().run(run_id)
    if not run:
        raise HTTPException(404, "Review-запуск не найден")
    if run["status"] == "running":
        raise HTTPException(409, "Дождитесь подготовки всех превью")
    try:
        store().submit_review(
            run_id, payload.overall_choice,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except KeyError as exc:
        raise HTTPException(404, "Review-запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    result = _review_public_payload(run_id, reveal=True)
    session = store().review_session(run_id)
    if session and session["label_source"] == "test":
        try:
            result["frozen_test"] = finalize_graded_v3_test(store(), run_id)
        except ValueError as exc:
            # The annotations were already committed atomically. Preserve that
            # user work even if the registry changed during a long review.
            result["frozen_test"] = {"status": "error", "error": str(exc)}
    return {"ok": True, "result": result}


@router.post("/api/model-comparison/runs/{run_id}/missed-moments")
def save_missed_moment(run_id: str, payload: ManualMomentRequest):
    data = payload.model_dump() if hasattr(payload, "model_dump") else payload.dict()
    if data.get("start_seconds") is not None and data.get("end_seconds") is not None:
        if data["end_seconds"] <= data["start_seconds"]:
            raise HTTPException(400, "Конец момента должен быть позже начала")
    try:
        return {"ok": True, "moment": store().save_manual_moment(run_id, data)}
    except KeyError as exc:
        raise HTTPException(404, "Review-запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/api/data/status")
def data_status():
    model = LocalCandidateRanker().status()
    alternate = os.path.abspath(os.path.join(
        os.path.dirname(__file__), "cache", "peakclip.sqlite3",
    ))
    alternate_nonempty = (
        os.path.normcase(alternate) != os.path.normcase(store().path)
        and os.path.exists(alternate) and os.path.getsize(alternate) > 0
    )
    return {
        "cache_dir": CACHE_DIR,
        "database_path": store().path,
        "model_registry_path": registry_path(),
        "active_experiment_id": model.get("experiment_id"),
        "stats": store().annotation_stats(),
        "alternate_cache": alternate if alternate_nonempty else None,
        "warning": "Найдена вторая непустая база" if alternate_nonempty else "",
    }


@router.get("/api/model-comparison/validation-report")
def validation_report():
    return build_validation_summary(store())


@router.get("/api/lore/status")
def lore_status():
    return LoreService(store=store()).status()


@router.post("/api/lore/refresh")
def lore_refresh():
    return LoreService(store=store()).refresh(force=True)
