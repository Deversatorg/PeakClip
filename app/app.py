"""Minimal browser front-end for Peakclip: paste a link, watch progress, get clips.

One job runs at a time (this is a Phase 0 local tool, not a multi-user
service) — a second submission is rejected with a clear message rather than
silently corrupting output, the same failure mode the CLI's run-lock guards
against.
"""
import contextlib
import csv
import io
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from typing import Literal

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(BASE_DIR, "src")
for _p in (BASE_DIR, SRC_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import asd
import framing
import progress
import speech
import subtitles as subs
from config import CACHE_DIR, OUTPUT_DIR, missing_tools, FFMPEG
from graded_evaluation import build_review_report, build_validation_summary
from lore import LoreService
from ml_inference import LocalCandidateRanker, read_registry, registry_path
from ml_training import finalize_graded_v3_test, finalize_graded_v3_validation
from model_comparison import prepare_model_comparison, resume_model_comparison_previews
from pipeline import run_pipeline
from reranker import OllamaClient
from storage import PeakclipStore
from training import prepare_training_vod
from utils import extract_vod_id, get_output_dir
from youtube_analyzer import fetch_youtube_metadata

app = FastAPI(title="Peakclip")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/files", StaticFiles(directory=OUTPUT_DIR), name="files")

# Интерфейс — React-приложение из ../frontend. В контейнере его собирает
# Dockerfile в /app/dist, локально — `npm run build` в frontend/. Раздаёт его
# маршрут frontend() в самом конце файла: он ловит все пути, поэтому обязан
# стоять после API.
_DIST_DIR = next((os.path.abspath(path) for path in (
    os.path.join(BASE_DIR, "dist"),
    os.path.join(BASE_DIR, "..", "frontend", "dist"),
) if os.path.isfile(os.path.join(path, "index.html"))), None)
if not _DIST_DIR:
    print("WARNING: frontend is not built — run `npm install && npm run build` in frontend/")

_MISSING = missing_tools()
if _MISSING:
    print("=" * 60)
    print(f"WARNING: missing external tool(s): {', '.join(_MISSING)}")
    print("The pipeline cannot download or inspect video without them.")
    print("=" * 60)

_lock = threading.Lock()
_job = {"id": None, "status": None, "log": "", "clips": [], "error": None,
        "plot_url": None, "result": None, "feedback_submitted": False}
_training_job = {"id": None, "status": None, "log": "", "error": None,
                 "current_index": 0, "total": 0, "vods": []}
_model_comparison_job = {
    "id": None, "status": None, "log": "", "error": None, "result": None,
    "run_id": None,
}
_store = PeakclipStore()


class JobRequest(BaseModel):
    """User-tunable run parameters, mirroring the CLI flags."""
    url: str
    top: int = Field(5, ge=1, le=20, description="How many clips to produce")
    candidate_count: int = Field(20, ge=5, le=200, description="Candidates to rerank")
    reranker: Literal["off", "heuristic", "ollama", "local_ml", "local_ml_only"] = "off"
    comparison_mode: bool = False
    max_duration: int = Field(45, ge=5, le=180, description="Max clip length, seconds")
    ignore_start: int = Field(300, ge=0, le=7200, description="Skip N seconds at the start")
    ignore_end: int = Field(0, ge=0, le=7200, description="Skip N seconds at the end")
    delay_compensation: int = Field(15, ge=0, le=60, description="Chat reaction delay")
    burn_subs: bool = False
    use_asr: bool = True
    refine: bool = True
    # static — ступень 1b (умная неподвижная рамка), smart — 2a (едущая),
    # speakers и asd — монтаж по говорящему (по движению губ и по модели).
    # Все доступны по API и в CLI; в веб-форме их карточек нет намеренно, там
    # дверь одна — auto. Список обязан совпадать с vertical.REQUEST_MODES
    # (тест test_vertical это проверяет).
    vertical: Literal["off", "blur", "crop", "static", "smart", "speakers", "asd", "auto"] = "off"
    resolution: Literal["1080p", "720p", "480p"] = "1080p"
    subtitle_style: Literal["tiktok_classic", "minimal_pop", "neon_drop"] = "tiktok_classic"
    audio_filter: Literal["raw", "clean", "clean+denoise"] = "clean"
    asr_model: Literal["large-v3-turbo", "medium", "small", "base"] = "large-v3-turbo"
    language: str | None = Field("ru", description="ASR language override")
    platform: Literal["twitch", "youtube"] = Field("twitch", description="Source platform")
    mode: Literal["highlights", "sequential"] = Field("highlights", description="Slicing mode")
    seq_start: int = Field(0, ge=0, description="Start time in seconds for sequential mode")
    dynamic_duration: bool = Field(
        False, description="Sequential mode only: let a clip run past max_duration "
                            "to finish the sentence instead of cutting it off mid-phrase")
    signal_mode: Literal["auto", "early", "mature"] = "auto"


class CandidateFeedback(BaseModel):
    candidate_id: str
    verdict: Literal["approve", "reject", "skip"] = "skip"
    start_delta: float = Field(0, ge=-30, le=30)
    end_delta: float = Field(0, ge=-30, le=30)
    note: str = Field("", max_length=2000)


class FeedbackRequest(BaseModel):
    overall_choice: Literal["A", "B", "tie"]
    ratings: list[CandidateFeedback]


class RerenderTitleRequest(BaseModel):
    clip_url: str
    vertical_url: str | None = None
    subtitle_url: str | None = None
    new_title: str
    subtitle_style: Literal["tiktok_classic", "minimal_pop", "neon_drop"] = "tiktok_classic"


# Те же формы ссылок, что понимает extract_vod_id (watch, youtu.be, shorts, live).
YOUTUBE_URL_RE = re.compile(r"(youtube\.com/(watch\?|embed/|shorts/|live/)|youtu\.be/)")


class TrainingJobRequest(BaseModel):
    urls: list[str]
    preview_count: int = Field(10, ge=8, le=15)
    candidate_count: int = Field(20, ge=10, le=60)
    max_duration: int = Field(40, ge=20, le=60)
    ignore_start: int = Field(300, ge=0, le=7200)
    ignore_end: int = Field(0, ge=0, le=7200)
    refine: bool = True
    signal_mode: Literal["auto", "early", "mature"] = "auto"
    selection_mode: Literal["active12", "informative", "baseline"] = "informative"
    platform: Literal["twitch", "youtube"] = "twitch"


class TrainingLabelsRequest(BaseModel):
    ratings: list[CandidateFeedback]


class ModelComparisonRequest(BaseModel):
    url: str
    output_count: int = Field(10, ge=1, le=10)
    candidate_count: int = Field(40, ge=10, le=60)
    max_duration: int = Field(40, ge=20, le=60)
    ignore_start: int = Field(300, ge=0, le=7200)
    ignore_end: int = Field(0, ge=0, le=7200)
    refine: bool = True
    signal_mode: Literal["auto", "early", "mature"] = "early"
    review_all: bool = True
    streamer_id: str = Field("buster", min_length=1, max_length=100)
    label_source: Literal["training", "validation", "test"] = "validation"


class GradedCandidateRating(BaseModel):
    candidate_id: str
    relevance: int | None = Field(None, ge=0, le=3)
    review_status: Literal["graded", "invalid"] = "graded"
    moment_types: list[str] = Field(default_factory=list)
    issue_tags: list[str] = Field(default_factory=list)
    known_viral: bool = False
    external_url: str = Field("", max_length=2000)
    start_delta: float = Field(0, ge=-30, le=30)
    end_delta: float = Field(0, ge=-30, le=30)
    note: str = Field("", max_length=2000)


class GradedTrainingRating(GradedCandidateRating):
    relevance: int | None = Field(None, ge=0, le=3, strict=True)
    model_config = {"extra": "forbid"}


class TrainingAnnotationsRequest(BaseModel):
    ratings: list[GradedTrainingRating]


class VersionRatingRequest(BaseModel):
    model_config = {"extra": "forbid"}
    relevance: int | None = Field(None, ge=0, le=3, strict=True)
    review_status: Literal["graded", "invalid", "cleared"] = "graded"
    issue_tags: list[str] = Field(default_factory=list, max_length=20)
    note: str = Field("", max_length=2000)


def _check_version_access(run_id, candidate_id):
    # Existing app is local/single-user. Do not expose blind-review recipes via
    # the new API; workspace/session authorization is a separate pilot stage.
    session = _store.review_session(run_id)
    if session:
        raise HTTPException(409, "Версии слепого сравнения доступны только через его review-процесс")
    if not any(item['candidate_id'] == candidate_id for item in _store.run_candidates(run_id)):
        raise HTTPException(404, "Кандидат не найден")


@app.get("/api/runs/{run_id}/candidates/{candidate_id}/versions")
def stored_clip_versions(run_id: str, candidate_id: str):
    _check_version_access(run_id, candidate_id)
    return {"versions": _store.clip_versions(run_id, candidate_id)}


@app.post("/api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings")
def rate_stored_clip_version(run_id: str, candidate_id: str, version_id: str, payload: VersionRatingRequest):
    _check_version_access(run_id, candidate_id)
    try:
        rating_id = _store.rate_clip_version(run_id, candidate_id, version_id,
            reviewer_id="local-user", **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"rating_id": rating_id, "version_id": version_id}


@app.get("/api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings")
def stored_clip_ratings(run_id: str, candidate_id: str, version_id: str):
    _check_version_access(run_id, candidate_id)
    return {"ratings": _store.clip_rating_history(run_id, candidate_id, version_id)}


class ReviewDraftRequest(BaseModel):
    ratings: list[GradedCandidateRating]


class ReviewSubmitRequest(BaseModel):
    overall_choice: Literal["A", "B", "tie"]
    ratings: list[GradedCandidateRating]


class V3ValidationFeedbackRequest(BaseModel):
    overall_choice: Literal["A", "B", "tie"]


class ManualMomentRequest(BaseModel):
    event_seconds: float = Field(ge=0)
    start_seconds: float | None = Field(None, ge=0)
    end_seconds: float | None = Field(None, ge=0)
    relevance: int = Field(2, ge=2, le=3)
    moment_types: list[str] = Field(default_factory=list)
    known_viral: bool = False
    external_url: str = Field("", max_length=2000)
    note: str = Field("", max_length=2000)


class _LogCapture(io.TextIOBase):
    """Mirrors writes to the real stdout (visible in the server console) while
    also collecting them for the job's on-screen log."""

    def __init__(self, real_stdout, target):
        self.real_stdout = real_stdout
        self.target = target
        self.buffer = []

    def write(self, s):
        self.real_stdout.write(s)
        self.buffer.append(s)
        self.target["log"] = "".join(self.buffer)
        return len(s)

    def flush(self):
        self.real_stdout.flush()


def _attach_urls(clip, output_dir):
    """Дополняет запись клипа адресами, по которым страница его покажет.

    Вынесено из общего разбора результата, потому что делается теперь дважды:
    по каждому клипу сразу, как он готов, и по всему списку в конце (там могли
    остаться записи, до которых обработчик не дошёл).
    """
    vod_folder = os.path.basename(output_dir)
    clip["url"] = f"/files/{vod_folder}/{clip['clip']}"
    # .ass is what the pipeline writes now; .srt is kept so clips from
    # older runs still offer their subtitle file instead of a dead link.
    for ext in (".ass", ".srt"):
        sub = os.path.splitext(clip["clip"])[0] + ext
        if os.path.exists(os.path.join(output_dir, sub)):
            clip["subtitle_url"] = f"/files/{vod_folder}/{sub}"
            break
    if clip.get("vertical_file"):
        clip["vertical_url"] = f"/files/{vod_folder}/{clip['vertical_file']}"
    return clip


def _run_job(req: JobRequest):
    capture = _LogCapture(sys.stdout, _job)
    try:
        with contextlib.redirect_stdout(capture):
            # Клип попадает на страницу сразу, как только готов, а не после
            # всей нарезки: прогон из пяти клипов идёт минуты, и всё это время
            # смотреть было не на что, хотя первый клип лежал на диске уже
            # через минуту.
            def publish(record):
                _job["clips"] = _job["clips"] + [
                    _attach_urls(dict(record), get_output_dir(req.url))]

            result = run_pipeline(
                req.url,
                top=req.top,
                candidate_count=req.candidate_count,
                reranker=req.reranker,
                comparison_mode=req.comparison_mode,
                job_id=_job["id"],
                max_duration=req.max_duration,
                ignore_start=req.ignore_start,
                ignore_end=req.ignore_end,
                delay_compensation=req.delay_compensation,
                burn_subs=req.burn_subs,
                use_asr=req.use_asr,
                refine=req.refine,
                vertical_mode=req.vertical,
                subtitle_style=req.subtitle_style,
                signal_mode=req.signal_mode,
                audio_filter=req.audio_filter,
                asr_model=req.asr_model,
                language=req.language or None,
                resolution=req.resolution,
                platform=req.platform,
                mode=req.mode,
                seq_start=req.seq_start,
                dynamic_duration=req.dynamic_duration,
                on_clip=publish,
            )
        # Итоговый список всё равно собирается заново: он — источник истины, а
        # опубликованные по ходу записи могли отстать (обработчик мог не
        # сработать, а порядок должен быть тем же, что в clips.csv).
        _job["clips"] = [_attach_urls(clip, result["output_dir"])
                         for clip in result["clips"]]
        _job["result"] = result

        vod_folder = os.path.basename(result["output_dir"])
        plot = os.path.join(result["output_dir"], "engagement_plot.png")
        _job["plot_url"] = f"/files/{vod_folder}/engagement_plot.png" if os.path.exists(plot) else None
        _job["status"] = "done"
    except InterruptedError:
        _job["error"] = "Задача отменена пользователем"
        _job["status"] = "cancelled"
    except Exception as e:
        progress.fail()
        _job["error"] = str(e)
        _job["status"] = "error"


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
    annotation_state = _store.training_annotation_state(result["run_id"])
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
    capture = _LogCapture(sys.stdout, _training_job)
    try:
        with contextlib.redirect_stdout(capture):
            for index, url in enumerate(req.urls, 1):
                _training_job["current_index"] = index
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
                        store=_store,
                        job_id=_training_job["id"],
                        signal_mode=req.signal_mode,
                        selection_mode=req.selection_mode,
                        platform=req.platform,
                    )
                    _training_job["vods"].append(_training_public_vod(result))
                except Exception as exc:
                    _training_job["vods"].append({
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
        _training_job["status"] = "done"
    except Exception as exc:
        progress.fail()
        _training_job["error"] = str(exc)
        _training_job["status"] = "error"


def _review_public_payload(run_id, reveal=False):
    session = _store.review_session(run_id, reveal=reveal)
    run = _store.run(run_id)
    if not session or not run:
        return None
    reveal = bool(reveal and session["submitted"])
    candidates = {item["candidate_id"]: item for item in _store.run_candidates(run_id)}
    previews = {item["candidate_id"]: item for item in _store.review_previews(run_id)}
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
        "manual_moments": _store.manual_moments(run_id),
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
        result["report"] = build_review_report(_store, run_id)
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
    comparisons = _store.v3_validation_comparisons(experiment_id)

    def public_comparison(comparison):
        run = _store.run(comparison["source_run_id"])
        candidates = {
            item["candidate_id"]: item
            for item in _store.run_candidates(comparison["source_run_id"])
        }
        previews = {
            item["candidate_id"]: item
            for item in _store.review_previews(comparison["source_run_id"])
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
    capture = _LogCapture(sys.stdout, _model_comparison_job)
    try:
        def on_preview(event):
            _model_comparison_job["run_id"] = event["run_id"]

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
                store=_store,
                review_all=req.review_all,
                streamer_id=req.streamer_id,
                label_source=req.label_source,
                preview_callback=on_preview,
                model=LocalCandidateRanker(
                    signal_mode=req.signal_mode, model_track=model_track,
                ),
            )
        _model_comparison_job["run_id"] = result["run_id"]
        _model_comparison_job["result"] = _comparison_public_result(result)
        _model_comparison_job["status"] = "done"
    except Exception as exc:
        progress.fail()
        _model_comparison_job["error"] = str(exc)
        _model_comparison_job["status"] = "error"


@app.get("/api/health")
def health():
    # `asr` is reported separately from `ok`: the pipeline still runs without
    # faster-whisper, it just silently produces no subtitles and no auto-titles
    # (the Docker image skips it unless built with WITH_ASR=true). The page
    # needs to know that up front instead of letting the user tick "burn
    # subtitles" and get a clip with nothing on it.
    # `faces` — по той же причине, что и `asr`: без opencv и модели YuNet режим
    # «Умный 9:16» не падает, а тихо сводится к размытым полям. Человек выбирает
    # умное кадрирование, получает блюр и не понимает почему — это должно быть
    # видно в форме, а не только в журнале прогона.
    # `asd` — третий по счёту и той же природы: без модели распознавания
    # говорящего кадрирование не падает, а работает хуже (замер на 15
    # размеченных клипах: 69% против 61% времени речи с говорящим в кадре).
    # Разница видна только на готовом клипе, поэтому о ней надо сказать заранее.
    missing = missing_tools()
    ollama = OllamaClient().health()
    model = LocalCandidateRanker().status()
    return {
        "ok": not missing, "missing_tools": missing, "asr": speech.is_available(),
        "faces": framing.faces_available(),
        "faces_status": framing.faces_status(),
        "asd": asd.available(),
        "asd_status": asd.status(),
        # Причина словами: «mfcc: False» при установленном пакете ничего не
        # объясняет, а «No module named 'scipy'» объясняет сразу.
        "asd_problems": asd.problems(),
        "reranker": ollama,
        "local_ml": model,
        "context": {
            "asr_available": speech.is_available(),
            "twitch_clips": "public_graphql",
            "model_modes": model.get("modes", {}),
        },
    }


def _url_matches_platform(url, platform):
    """Twitch VOD links and YouTube links have disjoint shapes; validate
    against whichever platform the request actually claims, instead of
    always checking for the Twitch `videos/<id>` pattern regardless of
    `platform` (which used to reject every valid YouTube link)."""
    if platform == "youtube":
        return bool(re.search(r"(youtube\.com|youtu\.be)", url, re.I))
    return bool(re.search(r"videos/\d+", url))


@app.get("/api/youtube/info")
def youtube_info(url: str):
    """Duration + Most-Replayed heatmap for a YouTube video, fetched (and
    cached, see fetch_youtube_metadata) ahead of a run so the 'Sequential'
    mode timeline can be drawn before the user commits to a job."""
    if not _url_matches_platform(url, "youtube"):
        raise HTTPException(400, "Ссылка не похожа на YouTube (нужен адрес вида "
                                  "youtube.com/watch?v=... или youtu.be/...)")
    try:
        data = fetch_youtube_metadata(url)
    except Exception as e:
        raise HTTPException(502, f"Не удалось получить данные видео: {e}")
    return {
        "id": data.get("id"),
        "title": data.get("title"),
        "duration": data.get("duration"),
        "heatmap": data.get("heatmap"),
    }


@app.post("/api/jobs/cancel")
def cancel_job():
    if _job.get("status") == "running":
        progress.request_cancel()
        _job["status"] = "cancelled"
        _job["error"] = "Задача отменена пользователем"
        return {"ok": True, "status": "cancelled"}
    return {"ok": False, "status": _job.get("status")}


@app.post("/api/jobs")
def create_job(req: JobRequest):
    if req.reranker in ('local_ml', 'local_ml_only'):
        if req.platform != 'twitch' or req.mode != 'highlights' or req.comparison_mode:
            raise HTTPException(400, 'Локальная ML: только Twitch highlights, не слепое A/B')
        from local_ml_output import ready_model
        try:
            ready_model()
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        min_pool, max_pool = 2 * req.top, 10 * req.top
        if not (min_pool <= req.candidate_count <= max_pool):
            raise HTTPException(
                400, f"Пул кандидатов для локальной ML должен быть от {min_pool} до "
                     f"{max_pool} (2–10× числа клипов)")
        req = req.model_copy(update={'signal_mode': 'early'})
    missing = missing_tools()
    if missing:
        raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}. "
                                 f"Пересоберите образ: docker compose up --build")

    if not _url_matches_platform(req.url, req.platform):
        msg = ("Ссылка не похожа на YouTube (нужен адрес вида youtube.com/watch?v=... "
               "или youtu.be/...)" if req.platform == "youtube" else
               "Ссылка не похожа на Twitch VOD (нужен адрес вида twitch.tv/videos/12345)")
        raise HTTPException(400, msg)
    if req.platform == "twitch" and req.candidate_count < req.top:
        raise HTTPException(400, "candidate_count must be at least top")

    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другой запуск. Дождись его завершения.")

    try:
        vod_id = extract_vod_id(req.url)
        job_id = f"{vod_id}-{uuid.uuid4().hex[:8]}"
        _job.update(id=job_id, status="running", log="", clips=[], error=None,
                    plot_url=None, result=None, feedback_submitted=False)
        progress.reset()

        def _worker():
            try:
                _run_job(req)
            finally:
                _lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id}
    except Exception:
        _lock.release()
        raise


@app.post("/api/training/jobs")
def create_training_job(req: TrainingJobRequest):
    missing = missing_tools()
    if missing:
        raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}")
    urls = list(dict.fromkeys(url.strip() for url in req.urls if url.strip()))
    if not urls or len(urls) > 10:
        raise HTTPException(400, "Добавьте от 1 до 10 записей")
    if req.platform == "youtube":
        invalid = [url for url in urls if not YOUTUBE_URL_RE.search(url)]
        if invalid:
            raise HTTPException(400, "Все строки должны быть ссылками на видео YouTube")
    else:
        invalid = [url for url in urls if not re.search(r"videos/\d+", url)]
        if invalid:
            raise HTTPException(400, "Все строки должны быть Twitch VOD-ссылками вида "
                                      "twitch.tv/videos/12345")
    if req.selection_mode == "active12":
        req.preview_count = 12
    if req.candidate_count < req.preview_count:
        raise HTTPException(400, "Пул кандидатов не может быть меньше числа превью")
    req.urls = urls

    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другой запуск. Дождитесь его завершения.")
    try:
        job_id = f"training-{uuid.uuid4().hex[:10]}"
        _training_job.update(
            id=job_id, status="running", log="", error=None,
            current_index=0, total=len(urls), vods=[],
        )
        progress.reset()

        def _worker():
            try:
                _run_training_batch(req)
            finally:
                _lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id}
    except Exception:
        _lock.release()
        raise


@app.get("/api/training/jobs/{job_id}")
def training_job_status(job_id: str):
    if _training_job["id"] != job_id:
        raise HTTPException(404, "Обучающая задача не найдена")
    return {
        "status": _training_job["status"],
        "error": _training_job["error"],
        "log": _training_job["log"],
        "current_index": _training_job["current_index"],
        "total": _training_job["total"],
        "progress": progress.snapshot(),
        "vods": _training_job["vods"],
        "dataset": _store.graded_training_stats(),
    }


@app.post("/api/training/runs/{run_id}/labels")
def save_training_labels(run_id: str, payload: TrainingLabelsRequest):
    try:
        result = _store.save_training_labels(
            run_id,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except KeyError as exc:
        raise HTTPException(404, "Обучающий запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    for vod in _training_job.get("vods", []):
        if vod.get("run_id") == run_id:
            vod["labels"] = _store.training_labels(run_id)
            vod["labels_submitted"] = True
            break
    return {"ok": True, **result, "dataset": _store.training_stats()}


@app.get("/api/training/stats")
def training_stats():
    return _store.graded_training_stats()


@app.post("/api/training/runs/{run_id}/annotations")
def save_training_annotations(run_id: str, payload: TrainingAnnotationsRequest):
    try:
        result = _store.save_training_annotations(
            run_id, [rating.model_dump() for rating in payload.ratings],
        )
    except KeyError as exc:
        raise HTTPException(404, "Обучающий запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    state = _store.training_annotation_state(run_id)
    for vod in _training_job.get("vods", []):
        if vod.get("run_id") == run_id:
            vod.update(state, labels_submitted=True)
            break
    return {"ok": True, **result, **state, "dataset": _store.graded_training_stats()}


@app.get("/api/model/status")
def model_status(track: Literal["active", "staged_v3"] = "active"):
    return LocalCandidateRanker(model_track=track).status()


@app.get("/api/graded-v3/validation")
def graded_v3_validation():
    return _v3_validation_public_payload()


@app.post("/api/graded-v3/validation/{comparison_id}/feedback")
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
        _store.save_v3_validation_feedback(comparison_id, payload.overall_choice)
        gate = finalize_graded_v3_validation(_store)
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


@app.post("/api/model-comparison/jobs")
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
        with _store.connect() as db:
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
    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другой запуск")
    try:
        vod_id = extract_vod_id(req.url)
        job_id = f"model-compare-{vod_id}-{uuid.uuid4().hex[:8]}"
        _model_comparison_job.update(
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
                _lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id}
    except Exception:
        _lock.release()
        raise


@app.get("/api/model-comparison/jobs/{job_id}")
def model_comparison_job_status(job_id: str):
    if _model_comparison_job["id"] != job_id:
        raise HTTPException(404, "Сравнение не найдено")
    live_result = _model_comparison_job["result"]
    run_id = _model_comparison_job.get("run_id")
    if run_id:
        live_result = _review_public_payload(run_id, reveal=False)
    return {
        "status": _model_comparison_job["status"],
        "error": _model_comparison_job["error"],
        "log": _model_comparison_job["log"],
        "progress": progress.snapshot(),
        "result": live_result,
    }


@app.get("/api/model-comparison/runs/{run_id}")
def model_comparison_run(run_id: str):
    session = _store.review_session(run_id)
    if not session:
        raise HTTPException(404, "Review-запуск не найден")
    return _review_public_payload(run_id, reveal=session["submitted"])


@app.post("/api/model-comparison/runs/{run_id}/resume")
def resume_model_comparison_run(run_id: str):
    session = _store.review_session(run_id)
    if not session:
        raise HTTPException(404, "Review-запуск не найден")
    if session["submitted"]:
        raise HTTPException(409, "Review уже отправлен")
    if (
        _model_comparison_job.get("run_id") == run_id
        and _model_comparison_job.get("status") == "running"
    ):
        return {"job_id": _model_comparison_job["id"], "already_running": True}
    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другая тяжёлая задача")
    job_id = f"resume-{run_id}-{uuid.uuid4().hex[:8]}"
    _model_comparison_job.update(
        id=job_id, status="running", log="", error=None, result=None, run_id=run_id,
    )

    def worker():
        capture = _LogCapture(sys.stdout, _model_comparison_job)
        try:
            with contextlib.redirect_stdout(capture):
                resume_model_comparison_previews(run_id, store=_store)
            _model_comparison_job["result"] = _review_public_payload(run_id)
            _model_comparison_job["status"] = "done"
        except Exception as exc:
            _model_comparison_job["error"] = str(exc)
            _model_comparison_job["status"] = "error"
        finally:
            _lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return {"job_id": job_id, "already_running": False}


@app.put("/api/model-comparison/runs/{run_id}/draft")
def save_model_comparison_draft(run_id: str, payload: ReviewDraftRequest):
    try:
        result = _store.save_review_draft(
            run_id,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except KeyError as exc:
        raise HTTPException(404, "Review-запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, **result}


@app.post("/api/model-comparison/runs/{run_id}/submit")
def submit_model_comparison(run_id: str, payload: ReviewSubmitRequest):
    run = _store.run(run_id)
    if not run:
        raise HTTPException(404, "Review-запуск не найден")
    if run["status"] == "running":
        raise HTTPException(409, "Дождитесь подготовки всех превью")
    try:
        _store.submit_review(
            run_id, payload.overall_choice,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except KeyError as exc:
        raise HTTPException(404, "Review-запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    result = _review_public_payload(run_id, reveal=True)
    session = _store.review_session(run_id)
    if session and session["label_source"] == "test":
        try:
            result["frozen_test"] = finalize_graded_v3_test(_store, run_id)
        except ValueError as exc:
            # The annotations were already committed atomically. Preserve that
            # user work even if the registry changed during a long review.
            result["frozen_test"] = {"status": "error", "error": str(exc)}
    return {"ok": True, "result": result}


@app.post("/api/model-comparison/runs/{run_id}/missed-moments")
def save_missed_moment(run_id: str, payload: ManualMomentRequest):
    data = payload.model_dump() if hasattr(payload, "model_dump") else payload.dict()
    if data.get("start_seconds") is not None and data.get("end_seconds") is not None:
        if data["end_seconds"] <= data["start_seconds"]:
            raise HTTPException(400, "Конец момента должен быть позже начала")
    try:
        return {"ok": True, "moment": _store.save_manual_moment(run_id, data)}
    except KeyError as exc:
        raise HTTPException(404, "Review-запуск не найден") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/data/status")
def data_status():
    model = LocalCandidateRanker().status()
    alternate = os.path.abspath(os.path.join(
        os.path.dirname(__file__), "cache", "peakclip.sqlite3",
    ))
    alternate_nonempty = (
        os.path.normcase(alternate) != os.path.normcase(_store.path)
        and os.path.exists(alternate) and os.path.getsize(alternate) > 0
    )
    return {
        "cache_dir": CACHE_DIR,
        "database_path": _store.path,
        "model_registry_path": registry_path(),
        "active_experiment_id": model.get("experiment_id"),
        "stats": _store.annotation_stats(),
        "alternate_cache": alternate if alternate_nonempty else None,
        "warning": "Найдена вторая непустая база" if alternate_nonempty else "",
    }


@app.get("/api/model-comparison/validation-report")
def validation_report():
    return build_validation_summary(_store)


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    if _job["id"] != job_id:
        raise HTTPException(404, "Задача не найдена")
    result = _job.get("result") or {}
    reveal = bool(_job.get("feedback_submitted"))
    comparison = result.get("comparison")
    if comparison:
        comparison = {key: value for key, value in comparison.items() if key != "mapping"}
        if reveal:
            comparison = _store.comparison(comparison["comparison_id"], reveal=True)

    registry = {}
    for candidate in result.get("candidates", []):
        registry[candidate["candidate_id"]] = candidate
    for candidate in result.get("reranked_all", result.get("reranked", [])):
        registry[candidate["candidate_id"]] = candidate

    public_candidates = {}
    for cid, candidate in registry.items():
        public = {key: candidate.get(key) for key in (
            "candidate_id", "time", "event_seconds", "clip_start", "clip_end",
            "rank_score", "rank_percentile", "coverage", "reaction_share",
        )}
        if reveal:
            public["rerank"] = candidate.get("rerank", {})
            public["lore"] = candidate.get("lore", [])
            public["acoustic"] = candidate.get("acoustic", {})
        public_candidates[cid] = public

    return {
        "status": _job["status"],
        "run_id": result.get("run_id"),
        "progress": progress.snapshot(),
        "log": _job["log"],
        "clips": _job["clips"],
        "plot_url": _job["plot_url"],
        "error": _job["error"],
        "run_status": result.get("status"),
        "degradation_reason": result.get("degradation_reason", ""),
        "comparison": comparison,
        "ranking_groups": result.get("ranking_groups"),
        "candidates": public_candidates,
        "feedback_submitted": reveal,
    }


@app.post("/api/jobs/{job_id}/feedback")
def save_feedback(job_id: str, payload: FeedbackRequest):
    if _job["id"] != job_id or not _job.get("result"):
        raise HTTPException(404, "Задача не найдена")
    comparison = _job["result"].get("comparison")
    if not comparison:
        raise HTTPException(409, "Для этого запуска A/B-сравнение не создавалось")
    valid_ids = set(comparison["set_a"]) | set(comparison["set_b"])
    submitted_ids = {rating.candidate_id for rating in payload.ratings}
    if not submitted_ids.issubset(valid_ids):
        raise HTTPException(400, "Оценка содержит неизвестного кандидата")
    if len(submitted_ids) != len(payload.ratings):
        raise HTTPException(400, "Каждый кандидат должен встречаться в оценке один раз")
    if submitted_ids != valid_ids:
        raise HTTPException(
            400,
            "Нужно оценить каждый показанный клип; если не уверены, выберите skip",
        )
    try:
        revealed = _store.save_feedback(
            comparison["comparison_id"], payload.overall_choice,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc
    _job["feedback_submitted"] = True
    return {"ok": True, "comparison": revealed}


@app.get("/api/lore/status")
def lore_status():
    return LoreService(store=_store).status()


@app.post("/api/lore/refresh")
def lore_refresh():
    return LoreService(store=_store).refresh(force=True)


@app.post("/api/clips/rerender-title")
def rerender_clip_title(payload: RerenderTitleRequest):
    """Re-burn clip title into MP4 using FFmpeg and update subtitle ASS file."""
    new_title = payload.new_title.strip()
    if not new_title:
        raise HTTPException(400, "Название не может быть пустым")

    from urllib.parse import unquote
    raw_path = unquote(payload.clip_url.split("?")[0])
    if raw_path.startswith("/files/"):
        rel_sub = raw_path[len("/files/"):]
    elif "files/" in raw_path:
        rel_sub = raw_path.split("files/", 1)[1]
    else:
        rel_sub = raw_path.lstrip("/")

    target_file = os.path.normpath(os.path.join(OUTPUT_DIR, *rel_sub.split("/")))
    output_dir_abs = os.path.abspath(OUTPUT_DIR)
    if not os.path.abspath(target_file).startswith(output_dir_abs) or not os.path.isfile(target_file):
        raise HTTPException(404, f"Файл клипа не найден: {os.path.basename(target_file)}")

    folder = os.path.dirname(target_file)
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    clean_base = base_name[:-9] if base_name.endswith("_vertical") else base_name

    # Find matching .ass file
    ass_path = os.path.join(folder, f"{clean_base}.ass")
    if not os.path.exists(ass_path) and payload.subtitle_url:
        sub_raw = unquote(payload.subtitle_url.split("?")[0])
        sub_rel = sub_raw[len("/files/"):] if sub_raw.startswith("/files/") else sub_raw.lstrip("/")
        cand_ass = os.path.normpath(os.path.join(OUTPUT_DIR, *sub_rel.split("/")))
        if os.path.exists(cand_ass):
            ass_path = cand_ass

    # Update or create .ass file with formatted title
    formatted_title = subs.format_title_for_overlay(new_title)
    if os.path.exists(ass_path):
        try:
            with open(ass_path, "r", encoding="utf-8-sig") as f:
                content = f.read()

            # Ensure TitleOverlay style is present
            if "TitleOverlay" not in content and "[V4+ Styles]" in content:
                style_key = payload.subtitle_style or "tiktok_classic"
                style = subs.STYLES.get(style_key, subs.STYLES[subs.DEFAULT_STYLE_ID])
                _font_path, family = subs.resolve_font(style)
                title_font_size = round(style["Fontsize"] * 1.08)
                if style_key == "neon_drop":
                    t_primary, t_outline, t_shadow, t_back = subs.ACID, 4, 4, "&H403EFFD8"
                elif style_key == "minimal_pop":
                    t_primary, t_outline, t_shadow, t_back = subs.WHITE, (style["Outline"] + 2), 0, "&H80000000"
                else:
                    t_primary, t_outline, t_shadow, t_back = subs.YELLOW, 8, 3, "&H90000000"

                title_style_line = (f"Style: TitleOverlay,{family},{title_font_size},"
                                    f"{t_primary},&H000000FF,{subs.BLACK},"
                                    f"{t_back},1,0,0,0,100,100,0,0,1,"
                                    f"{t_outline},{t_shadow},5,60,60,0,1")
                content = content.replace("[V4+ Styles]\nFormat:", f"[V4+ Styles]\nFormat:\n{title_style_line}")

            # Replace or insert TitleOverlay event
            title_event_line = f"Dialogue: 2,0:00:00.00,0:00:02.50,TitleOverlay,,0,0,0,,{{\\fad(150,300)}}{formatted_title}"
            if re.search(r'Dialogue:\s*\d+,[^,]+,[^,]+,TitleOverlay,.*', content):
                content = re.sub(r'Dialogue:\s*\d+,[^,]+,[^,]+,TitleOverlay,.*', lambda _: title_event_line, content)
            else:
                if "[Events]" in content:
                    content = re.sub(r'(Format:\s*Layer,.*?\n)', lambda m: m.group(1) + title_event_line + '\n', content, count=1)
                else:
                    content += f"\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n{title_event_line}\n"

            with open(ass_path, "w", encoding="utf-8-sig") as f:
                f.write(content)
        except Exception as e:
            print(f"Error updating ASS subtitles: {e}")
    else:
        try:
            subs.write_ass(segments=[], clip_start=0, clip_end=5.0, ass_path=ass_path,
                           style_id=payload.subtitle_style, title_text=new_title)
        except Exception as e:
            print(f"Error writing new ASS: {e}")

    # Files to re-burn
    targets = [target_file]
    if payload.vertical_url:
        v_raw = unquote(payload.vertical_url.split("?")[0])
        v_rel = v_raw[len("/files/"):] if v_raw.startswith("/files/") else v_raw.lstrip("/")
        v_file = os.path.normpath(os.path.join(OUTPUT_DIR, *v_rel.split("/")))
        if os.path.abspath(v_file).startswith(output_dir_abs) and os.path.isfile(v_file):
            targets.append(v_file)

    # Prepare title-only ASS file for fallback when clean master is not available
    # (prevents duplicate speech subtitles on legacy clips)
    title_only_ass = os.path.join(folder, f"_title_only_{clean_base}.ass")
    try:
        subs.write_ass(segments=[], clip_start=0, clip_end=2.5, ass_path=title_only_ass,
                       style_id=payload.subtitle_style, title_text=new_title)
    except Exception as e:
        print(f"Error writing title-only ASS: {e}")
        title_only_ass = None

    for tf in targets:
        clean_master = os.path.splitext(tf)[0] + ".clean.mp4"
        if not os.path.isfile(clean_master):
            alt_clean = tf.replace(".mp4", ".clean.mp4")
            if os.path.isfile(alt_clean):
                clean_master = alt_clean

        is_clean = os.path.isfile(clean_master)
        if is_clean:
            # Clean master without burned subtitles/titles is available:
            # Burn full subtitles + title in 1 clean pass directly from pristine source
            src_video = clean_master
            burn_ass_file = ass_path
        else:
            # Legacy clip without clean master:
            # Create a backup of the pre-title state if not already present
            orig_backup = tf + ".orig.mp4"
            if not os.path.exists(orig_backup):
                try:
                    shutil.copy2(tf, orig_backup)
                except Exception as e:
                    print(f"Could not create backup of {tf}: {e}")
                    orig_backup = tf
            src_video = orig_backup if os.path.exists(orig_backup) else tf
            # Burn ONLY the title overlay so speech subtitles are NOT duplicated
            burn_ass_file = title_only_ass if (title_only_ass and os.path.exists(title_only_ass)) else ass_path

        escaped_burn_ass = burn_ass_file.replace("\\", "/").replace(":", "\\:")
        temp_out = os.path.join(folder, f"_tmp_burn_{os.path.basename(tf)}")
        cmd = [
            FFMPEG, "-y",
            "-i", src_video,
            "-vf", f"subtitles='{escaped_burn_ass}'",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-c:a", "copy",
            "-movflags", "+faststart",
            temp_out
        ]
        try:
            subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
            os.replace(temp_out, tf)
            print(f"Re-burned title into {os.path.basename(tf)} (from {'clean master' if is_clean else 'orig backup'})")
        except Exception as e:
            if os.path.exists(temp_out):
                try:
                    os.remove(temp_out)
                except OSError:
                    pass
            print(f"FFmpeg burn failed for {tf}: {e}")
            raise HTTPException(500, f"Ошибка перерендера видео: {e}")

    if title_only_ass and os.path.exists(title_only_ass):
        try:
            os.remove(title_only_ass)
        except OSError:
            pass

    # Update clips.csv if exists
    csv_path = os.path.join(folder, "clips.csv")
    if os.path.isfile(csv_path):
        try:
            with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
                fields = reader.fieldnames
            if fields and "title" in fields:
                target_base = os.path.basename(target_file)
                for r in rows:
                    if r.get("clip") == target_base or (r.get("vertical_file") and r.get("vertical_file") == target_base):
                        r["title"] = new_title
                with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.DictWriter(f, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(rows)
        except Exception as e:
            print(f"Warning: could not update clips.csv: {e}")

    # Update in-memory job clips if present
    target_base = os.path.basename(target_file)
    for c in _job.get("clips", []):
        if c.get("clip") == target_base or c.get("vertical_file") == target_base:
            c["title"] = new_title

    ts = int(time.time())
    updated_url = f"{payload.clip_url.split('?')[0]}?t={ts}"
    updated_vurl = f"{payload.vertical_url.split('?')[0]}?t={ts}" if payload.vertical_url else None
    return {
        "ok": True,
        "title": new_title,
        "url": updated_url,
        "vertical_url": updated_vurl
    }


# Браузеру нельзя разрешать самому решать, свежа ли копия страницы: без
# Cache-Control он применяет эвристику — обычно десятую долю возраста файла —
# и держит устаревший i18n.js, ничего не перепроверяя. На этом уже дважды
# попадались: правка текста доезжала до сервера, но не до вкладки.
#
# no-cache — это не «не кешируй», а «перед показом переспроси». ETag и
# Last-Modified FileResponse уже отдаёт, так что переспрашивание стоит один
# ответ 304 без тела. Файлы в assets/ Vite называет по хешу содержимого:
# новая сборка — новое имя, их можно держать сколько угодно.
_REVALIDATE = {"Cache-Control": "no-cache"}
_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
_NO_FRONTEND = """<!doctype html><meta charset="utf-8"><title>Peakclip</title>
<p>Интерфейс не собран. Выполните в папке <code>frontend/</code>:
<pre>npm install
npm run build</pre>
<p>или запускайте через Docker — образ собирает интерфейс сам.
Для разработки интерфейса: <code>npm run dev</code> (http://localhost:3000).</p>"""


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str):
    """Файлы собранного интерфейса; любой другой путь — маршрут React (/training, /compare...)."""
    if path == "api" or path.startswith("api/"):
        raise HTTPException(404, "Not Found")
    if not _DIST_DIR:
        return HTMLResponse(_NO_FRONTEND, status_code=503)
    file = os.path.normpath(os.path.join(_DIST_DIR, path))
    if path and file.startswith(_DIST_DIR + os.sep) and os.path.isfile(file):
        return FileResponse(file, headers=_IMMUTABLE if path.startswith("assets/") else _REVALIDATE)
    return FileResponse(os.path.join(_DIST_DIR, "index.html"), headers=_REVALIDATE)


# Override with the PEAKCLIP_PORT environment variable if 8420 is taken too.
PORT = int(os.environ.get("PEAKCLIP_PORT", "8420"))

if __name__ == "__main__":
    import uvicorn
    print(f"Peakclip UI: http://localhost:{PORT}")
    reload_enabled = os.environ.get("PEAKCLIP_RELOAD", "true").lower() in ("1", "true", "yes")
    if reload_enabled:
        uvicorn.run(
            "app:app",
            host="0.0.0.0",
            port=PORT,
            reload=True,
            reload_dirs=[BASE_DIR, SRC_DIR],
            reload_excludes=["cache/*", "output/*", "*.pyc", "__pycache__/*", "*.log"],
        )
    else:
        uvicorn.run(app, host="0.0.0.0", port=PORT)
