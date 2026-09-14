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
from concurrent.futures import ThreadPoolExecutor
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
import cutter
import encoder
import framing
import progress
import speech
import subtitles as subs
import vertical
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
    vertical: Literal["off", "blur", "crop", "static", "smart", "speakers", "asd", "layout", "auto"] = "off"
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


class TitleStyle(BaseModel):
    """Оформление заголовка: то, что правится ручками на карточке клипа.

    Границы стоят здесь, а не в интерфейсе: браузер можно обойти, а кривое
    значение доедет до ASS, и libass молча отрисует мусор. Значения — в
    единицах холста 1080x1920, тех же, что в subtitles.TITLE_LOOKS.
    """
    model_config = {"extra": "forbid"}
    colour: str = Field("#FFFF00", pattern=r"^#[0-9A-Fa-f]{6}$")
    size: float = Field(1.0, ge=0.6, le=1.8, description="множитель к кеглю профиля")
    outline: float = Field(8, ge=0, le=16, description="толщина обводки текста")
    shadow: float = Field(3, ge=0, le=16)
    plate: bool = False
    plate_colour: str = Field("#000000", pattern=r"^#[0-9A-Fa-f]{6}$")
    plate_alpha: float = Field(0.55, ge=0, le=1)
    plate_radius: float = Field(16, ge=0, le=48, description="скругление углов подложки")
    position: Literal["top", "center", "bottom"] = "center"
    duration: float = Field(2.5, ge=0.5, le=8)


class RerenderTitleRequest(BaseModel):
    clip_url: str
    vertical_url: str | None = None
    subtitle_url: str | None = None
    new_title: str
    subtitle_style: Literal["tiktok_classic", "minimal_pop", "neon_drop"] = "tiktok_classic"
    # Пусто — значит «как в профиле»: старый клиент и старые ссылки продолжают
    # работать ровно как раньше.
    title_style: TitleStyle | None = None


class RerenderTitleBatchRequest(BaseModel):
    items: list[RerenderTitleRequest]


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


@app.get("/api/title-style")
def title_style_defaults():
    """Стартовые значения ручек оформления и их границы.

    Интерфейс берёт их отсюда, а не держит свою копию: иначе ползунок обещал бы
    диапазон, которого сервер не примет, а превью стартовало бы не с того
    оформления, которое уйдёт в кадр.
    """
    return {
        "profiles": {key: subs.title_defaults(key) for key in subs.STYLE_IDS},
        "bounds": {name: {"min": low, "max": high}
                   for name, (low, high) in subs.TITLE_STYLE_BOUNDS.items()},
        "positions": list(subs.TITLE_POSITIONS),
        # Кегль в единицах холста: интерфейсу он нужен, чтобы пересчитать превью
        # в доли кадра — так же, как это делает libass при прожиге.
        "base_size": {key: round(subs.STYLES[key]["Fontsize"] * subs.TITLE_SIZE_RATIO)
                      for key in subs.STYLE_IDS},
        "canvas": {"width": subs.CANVAS_W, "height": subs.CANVAS_H},
        "margin_v": subs.TITLE_MARGIN_V,
        "margin_h": subs.TITLE_MARGIN_H,
        # Кегль в ASS — высота win-бокса шрифта, а не размер em. Без этого
        # коэффициента превью рисует заголовок в полтора раза крупнее кадра.
        "em_scale": round(subs.font_em_scale(
            subs.resolve_font(subs.STYLES[subs.DEFAULT_STYLE_ID])[0]), 4),
        "plate_pad": {"x": subs.PLATE_PAD_X, "y": subs.PLATE_PAD_Y},
    }


@app.get("/fonts/subtitle.ttf", include_in_schema=False)
def subtitle_font():
    """Тот самый файл шрифта, которым заголовок вжигается в видео.

    Интерфейс рисует живое превью заголовка, и показывать его другим
    начертанием — значит обещать не то, что получится. Файл отдаётся отсюда, а
    не копируется в frontend/public: копия рано или поздно разойдётся с
    оригиналом, а так их физически один.
    """
    path, _family = subs.resolve_font(subs.STYLES[subs.DEFAULT_STYLE_ID])
    if not path or not os.path.isfile(path):
        raise HTTPException(404, "Шрифт субтитров не найден")
    return FileResponse(path, media_type="font/ttf", headers=_IMMUTABLE)


_TITLE_BOX_CACHE = {}
_CACHE_LOCK = threading.Lock()


def _title_box_cache_key(title, canvas, style_key, override):
    values = subs.normalize_title_style(override, style_key)
    return (
        title.strip(),
        int(canvas[0]),
        int(canvas[1]),
        str(style_key),
        round(float(values.get("size", 1.0)), 3),
        round(float(values.get("outline", 0.0)), 2),
        str(values.get("position", "middle")),
    )


def _measure_title_box(folder, style_key, override, title, canvas):
    """Коробка реально нарисованного заголовка, в пикселях кадра `canvas`.

    Меряется пробным кадром, а не считается по метрикам шрифта. Проверено:
    Pillow для той же строки тем же файлом шрифта даёт 315px, а libass рисует
    190px — он иначе трактует кегль и сам решает, где доломать строку. По таким
    числам подложка встала бы мимо текста.

    Результат кэшируется в памяти по (текст, геометрия, кегль, обводка, позиция),
    так как цвета и прозрачность не меняют габаритов надписи.
    Подложка на пробе выключена: меряется именно текст с его обводкой.
    """
    import numpy as np

    cache_key = _title_box_cache_key(title, canvas, style_key, override)
    with _CACHE_LOCK:
        if cache_key in _TITLE_BOX_CACHE:
            return _TITLE_BOX_CACHE[cache_key]

    width, height = canvas
    probe_style = dict(override or {})
    probe_style["plate"] = False
    unique_tag = f"prb_{width}x{height}_{uuid.uuid4().hex[:6]}"
    probe = os.path.join(folder, f"_{unique_tag}.ass")
    staged = []
    try:
        subs.write_ass(segments=[], clip_start=0, clip_end=1.0, ass_path=probe,
                       style_id=style_key, canvas=canvas, title_text=title,
                       title_style=probe_style)
        try:
            with open(probe, "r", encoding="utf-8-sig") as f:
                content = f.read()
            clean_content = re.sub(r"\\fad\([^)]+\)", "", content)
            if clean_content != content:
                with open(probe, "w", encoding="utf-8-sig") as f:
                    f.write(clean_content)
        except Exception:
            pass

        filter_expr, staged = cutter.prepare_subtitle_burn(
            probe, folder, style_key, tag=unique_tag)
        raw = subprocess.run(
            [FFMPEG, "-v", "error", "-f", "lavfi",
             "-i", f"color=c=black:s={width}x{height}:d=0.04",
             "-vf", filter_expr, "-frames:v", "1",
             "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout
        frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width)
        ink = frame > 40
        cols = np.where(ink.any(axis=0))[0]
        rows = np.where(ink.any(axis=1))[0]
        if not len(cols) or not len(rows):
            return None
        box = (int(cols[0]), int(rows[0]), int(cols[-1]), int(rows[-1]))
        with _CACHE_LOCK:
            _TITLE_BOX_CACHE[cache_key] = box
        return box
    except Exception as exc:
        print(f"Could not measure the title ({exc}); the plate falls back to per-line boxes")
        return None
    finally:
        for path in staged + [probe]:
            try:
                os.remove(path)
            except OSError:
                pass


def _put_style(content, name, line):
    """Заменить строку стиля или вставить её после Format в [V4+ Styles]."""
    pattern = rf"^Style:\s*{name},.*$"
    if re.search(pattern, content, flags=re.M):
        return re.sub(pattern, lambda _: line, content, count=1, flags=re.M)
    if "[V4+ Styles]" in content:
        return re.sub(r"^(Format:.*\n)", lambda m: m.group(1) + line + "\n",
                      content, count=1, flags=re.M)
    return content


def _put_event(content, style_name, line):
    """Заменить событие этого стиля или вставить его после Format в [Events]."""
    pattern = rf"^Dialogue:\s*\d+,[^,]+,[^,]+,{style_name},.*$"
    if re.search(pattern, content, flags=re.M):
        return re.sub(pattern, lambda _: line, content, count=1, flags=re.M)
    if "[Events]" in content:
        return re.sub(r"^(Format:\s*Layer,.*\n)", lambda m: m.group(1) + line + "\n",
                      content, count=1, flags=re.M)
    return content + ("\n[Events]\nFormat: Layer, Start, End, Style, Name, "
                      "MarginL, MarginR, MarginV, Effect, Text\n" + line + "\n")


def _drop_lines(content, name):
    """Убрать стиль и событие: подложку выключили, следов оставаться не должно."""
    content = re.sub(rf"^Style:\s*{name},.*\n?", "", content, flags=re.M)
    return re.sub(rf"^Dialogue:\s*\d+,[^,]+,[^,]+,{name},.*\n?", "", content, flags=re.M)


_PLAYRES = re.compile(r"^PlayRes([XY]):\s*(\d+)", re.M)


def _ass_canvas(content):
    """Сетка, под которую свёрстан .ass, — из его собственного заголовка.

    Размеры в ASS заданы в единицах PlayRes, и без них нельзя пересчитать ни
    кегль, ни поля: то же число означает разный размер на разной сетке.
    """
    found = {axis: int(value) for axis, value in _PLAYRES.findall(content)}
    return found.get("X", subs.CANVAS_W), found.get("Y", subs.CANVAS_H)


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

    # --- заголовок в .ass ------------------------------------------------
    # Стиль и событие собирает subtitles.py и только он. Раньше эндпоинт имел
    # свою копию этого кода, и копии разошлись: здесь не было множителя холста,
    # а поля стояли числом, поэтому на не-1080x1920 кадре размер отличался.
    style_key = payload.subtitle_style or subs.DEFAULT_STYLE_ID
    # Пусто — значит «как в профиле». Дальше по коду это единственный источник
    # оформления: и для строки стиля, и для длительности события, и для
    # заголовка, который верстается под геометрию кадра.
    override = payload.title_style.model_dump() if payload.title_style else None
    _font_path, family = subs.resolve_font(
        subs.STYLES.get(style_key, subs.STYLES[subs.DEFAULT_STYLE_ID]))

    ass_canvas = (subs.CANVAS_W, subs.CANVAS_H)
    if os.path.exists(ass_path):
        try:
            with open(ass_path, "r", encoding="utf-8-sig") as f:
                content = f.read()

            # Масштаб берётся из самого файла: сетка, под которую его сверстали,
            # записана в PlayRes. Догадываться о ней нельзя — на клипе с другой
            # геометрией заголовок вышел бы не того размера.
            ass_canvas = _ass_canvas(content)
            k = ass_canvas[0] / subs.CANVAS_W

            # Подложка рисуется фигурой под измеренным текстом, поэтому сначала
            # меряем заголовок на сетке этого же файла.
            values = subs.normalize_title_style(override, style_key)
            plate_box = (_measure_title_box(folder, style_key, override, new_title, ass_canvas)
                         if values["plate"] else None)

            # Стиль переписывается целиком, а не дописывается при отсутствии:
            # иначе клип, нарезанный прошлой версией, навсегда остался бы со
            # старым оформлением, и правка стиля в коде до него не доехала бы.
            content = _put_style(content, "TitleOverlay",
                                 subs.title_style_line(style_key, family, k, override=override,
                                                       plate_drawn=plate_box is not None))
            content = _put_event(content, "TitleOverlay",
                                 subs.title_event_line(new_title, override=override))
            if plate_box:
                content = _put_style(content, "TitlePlate",
                                     subs.plate_style_line(values, family))
                content = _put_event(content, "TitlePlate",
                                     subs.plate_event_line(plate_box, override, k,
                                                           style_key=style_key))
            else:
                content = _drop_lines(content, "TitlePlate")

            with open(ass_path, "w", encoding="utf-8-sig") as f:
                f.write(content)
        except Exception as e:
            print(f"Error updating ASS subtitles: {e}")
    else:
        try:
            subs.write_ass(segments=[], clip_start=0, clip_end=5.0, ass_path=ass_path,
                           style_id=style_key, title_text=new_title, title_style=override)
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

    def _burn_single_target(idx_tf):
        idx, tf = idx_tf
        clean_master = os.path.splitext(tf)[0] + ".clean.mp4"
        if not os.path.isfile(clean_master):
            alt_clean = tf.replace(".mp4", ".clean.mp4")
            if os.path.isfile(alt_clean):
                clean_master = alt_clean
        is_clean = os.path.isfile(clean_master)

        # Совпадает ли кадр с сеткой, под которую сверстан .ass.
        try:
            geom = vertical.probe_geometry(tf)
            frame = (geom.src_w, geom.src_h)
        except Exception as e:
            print(f"Could not probe {os.path.basename(tf)} ({e}); assuming the .ass canvas")
            frame = ass_canvas
        same_grid = abs(frame[0] / frame[1] - ass_canvas[0] / ass_canvas[1]) < 0.01

        target_scratch = []
        if is_clean and same_grid:
            # Чистый мастер без прожига: субтитры и заголовок ложатся одним
            # проходом из нетронутого исходника.
            src_video = clean_master
            burn_ass = ass_path
        else:
            # Либо мастера нет, либо кадр другой формы. В обоих случаях речь уже
            # вожжена в сам файл на этапе нарезки, поэтому добавляется ТОЛЬКО
            # заголовок — иначе субтитры задвоятся. Копия до заголовка держится
            # рядом, чтобы повторная правка не накладывала текст поверх текста.
            orig_backup = tf + ".orig.mp4"
            if not os.path.exists(orig_backup):
                try:
                    shutil.copy2(tf, orig_backup)
                except Exception as e:
                    print(f"Could not create backup of {tf}: {e}")
                    orig_backup = tf
            src_video = orig_backup if os.path.exists(orig_backup) else tf

            burn_ass = os.path.join(folder, f"_title_{idx}_{uuid.uuid4().hex[:4]}_{os.path.basename(tf)}.ass")
            try:
                # Подложка меряется по этому же кадру: на другой геометрии
                # заголовок ломается по-другому, и коробка была бы не та.
                values = subs.normalize_title_style(override, style_key)
                box = (_measure_title_box(folder, style_key, override, new_title, frame)
                       if values["plate"] else None)
                subs.write_ass(segments=[], clip_start=0, clip_end=values["duration"],
                               ass_path=burn_ass, style_id=style_key,
                               canvas=frame, title_text=new_title, title_style=override,
                               plate_box=box)
                target_scratch.append(burn_ass)
            except Exception as e:
                print(f"Error writing title-only ASS: {e}")
                burn_ass = ass_path

        # Шрифт кладётся рядом с .ass и подключается через fontsdir — без этого
        # libass берёт что найдёт (на Windows не находит ничего), и заголовок
        # выходит не тем начертанием, которым нарезан клип.
        tag_name = f"title_{idx}_{uuid.uuid4().hex[:4]}"
        try:
            filter_expr, staged = cutter.prepare_subtitle_burn(
                burn_ass, folder, style_key, tag=tag_name)
        except OSError as e:
            print(f"Could not stage subtitles for burning ({e}); using the raw path")
            escaped = burn_ass.replace("\\", "/").replace(":", "\\:")
            filter_expr = f"subtitles='{escaped}'"
            staged = []

        temp_out = os.path.join(folder, f"_tmp_burn_{uuid.uuid4().hex[:6]}_{os.path.basename(tf)}")
        cmd = [
            FFMPEG, "-y",
            "-i", src_video,
            "-vf", filter_expr,
            *encoder.title_burn_args(),
            "-c:a", "copy",
            "-movflags", "+faststart",
            temp_out
        ]
        try:
            # cwd=folder: filter_expr ссылается на файлы короткими именами рядом
            # с ними, иначе двоеточие диска в пути ломает разбор фильтра.
            subprocess.run(cmd, cwd=folder, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, check=True)
            os.replace(temp_out, tf)
            print(f"Re-burned title into {os.path.basename(tf)} "
                  f"(from {'clean master' if src_video == clean_master else 'orig backup'}, "
                  f"frame {frame[0]}x{frame[1]})")
        except Exception as e:
            if os.path.exists(temp_out):
                try:
                    os.remove(temp_out)
                except OSError:
                    pass
            print(f"FFmpeg burn failed for {tf}: {e}")
            raise HTTPException(500, f"Ошибка перерендера видео: {e}")
        finally:
            for path in staged + target_scratch:
                try:
                    os.remove(path)
                except OSError:
                    pass

    indexed_targets = list(enumerate(targets))
    if len(indexed_targets) > 1:
        with ThreadPoolExecutor(max_workers=len(indexed_targets)) as pool:
            list(pool.map(_burn_single_target, indexed_targets))
    elif indexed_targets:
        _burn_single_target(indexed_targets[0])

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


@app.post("/api/clips/rerender-title-batch")
def rerender_clip_title_batch(payload: RerenderTitleBatchRequest):
    """Пакетное вшивание заголовков в список клипов."""
    results = []
    for item in payload.items:
        try:
            res = rerender_clip_title(item)
            results.append(res)
        except HTTPException as exc:
            results.append({
                "ok": False,
                "error": str(exc.detail),
                "clip_url": item.clip_url,
                "title": item.new_title
            })
        except Exception as exc:
            results.append({
                "ok": False,
                "error": str(exc),
                "clip_url": item.clip_url,
                "title": item.new_title
            })
    return {"ok": True, "results": results}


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
