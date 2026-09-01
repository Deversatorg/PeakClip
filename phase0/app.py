"""Minimal browser front-end for Peakclip: paste a link, watch progress, get clips.

One job runs at a time (this is a Phase 0 local tool, not a multi-user
service) — a second submission is rejected with a clear message rather than
silently corrupting output, the same failure mode the CLI's run-lock guards
against.
"""
import contextlib
import io
import os
import re
import sys
import threading
import uuid
from typing import Literal

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import progress
import speech
from config import OUTPUT_DIR, missing_tools
from lore import LoreService
from ml_inference import LocalCandidateRanker
from model_comparison import prepare_model_comparison
from pipeline import run_pipeline
from reranker import OllamaClient
from storage import PeakclipStore
from training import prepare_training_vod
from utils import extract_vod_id

app = FastAPI(title="Peakclip")
app.mount("/files", StaticFiles(directory=OUTPUT_DIR), name="files")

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
}
_store = PeakclipStore()


class JobRequest(BaseModel):
    """User-tunable run parameters, mirroring the CLI flags."""
    url: str
    top: int = Field(5, ge=1, le=20, description="How many clips to produce")
    candidate_count: int = Field(20, ge=5, le=60, description="Candidates to rerank")
    reranker: Literal["off", "heuristic", "ollama"] = "off"
    comparison_mode: bool = False
    max_duration: int = Field(45, ge=5, le=180, description="Max clip length, seconds")
    ignore_start: int = Field(300, ge=0, le=7200, description="Skip N seconds at the start")
    ignore_end: int = Field(0, ge=0, le=7200, description="Skip N seconds at the end")
    delay_compensation: int = Field(15, ge=0, le=60, description="Chat reaction delay")
    burn_subs: bool = False
    use_asr: bool = True
    refine: bool = True
    vertical: Literal["off", "blur", "crop", "auto"] = "off"
    subtitle_style: Literal["tiktok_classic", "minimal_pop", "neon_drop"] = "tiktok_classic"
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


class TrainingJobRequest(BaseModel):
    urls: list[str]
    preview_count: int = Field(10, ge=8, le=15)
    candidate_count: int = Field(20, ge=10, le=60)
    max_duration: int = Field(40, ge=20, le=60)
    ignore_start: int = Field(300, ge=0, le=7200)
    ignore_end: int = Field(0, ge=0, le=7200)
    refine: bool = True
    signal_mode: Literal["auto", "early", "mature"] = "auto"
    selection_mode: Literal["informative", "baseline"] = "informative"


class TrainingLabelsRequest(BaseModel):
    ratings: list[CandidateFeedback]


class ModelComparisonRequest(BaseModel):
    url: str
    output_count: int = Field(10, ge=1, le=10)
    candidate_count: int = Field(20, ge=10, le=60)
    max_duration: int = Field(40, ge=20, le=60)
    ignore_start: int = Field(300, ge=0, le=7200)
    ignore_end: int = Field(0, ge=0, le=7200)
    refine: bool = True
    signal_mode: Literal["auto", "early", "mature"] = "auto"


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


def _run_job(req: JobRequest):
    capture = _LogCapture(sys.stdout, _job)
    try:
        with contextlib.redirect_stdout(capture):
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
            )
        vod_folder = os.path.basename(result["output_dir"])
        for clip in result["clips"]:
            clip["url"] = f"/files/{vod_folder}/{clip['clip']}"
            # .ass is what the pipeline writes now; .srt is kept so clips from
            # older runs still offer their subtitle file instead of a dead link.
            for ext in (".ass", ".srt"):
                sub = os.path.splitext(clip["clip"])[0] + ext
                if os.path.exists(os.path.join(result["output_dir"], sub)):
                    clip["subtitle_url"] = f"/files/{vod_folder}/{sub}"
                    break
            if clip.get("vertical_file"):
                clip["vertical_url"] = f"/files/{vod_folder}/{clip['vertical_file']}"
        _job["clips"] = result["clips"]
        _job["result"] = result

        plot = os.path.join(result["output_dir"], "engagement_plot.png")
        _job["plot_url"] = f"/files/{vod_folder}/engagement_plot.png" if os.path.exists(plot) else None
        _job["status"] = "done"
    except Exception as e:
        progress.fail()
        _job["error"] = str(e)
        _job["status"] = "error"


def _training_public_vod(result):
    folder = os.path.relpath(result["output_dir"], OUTPUT_DIR).replace(os.sep, "/")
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
    labels = _store.training_labels(result["run_id"])
    return {
        "run_id": result["run_id"],
        "vod_id": result["vod_id"],
        "title": result.get("title") or f"Twitch VOD {result['vod_id']}",
        "status": result["status"],
        "clips": clips,
        "candidates": candidates,
        "labels": labels,
        "labels_submitted": bool(labels),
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
                    )
                    _training_job["vods"].append(_training_public_vod(result))
                except Exception as exc:
                    _training_job["vods"].append({
                        "run_id": None,
                        "vod_id": extract_vod_id(url),
                        "title": f"Twitch VOD {extract_vod_id(url)}",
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


def _comparison_public_result(result):
    folder = os.path.relpath(result["output_dir"], OUTPUT_DIR).replace(os.sep, "/")
    clips = {}
    for clip in result.get("clips", []):
        public = dict(clip)
        public["url"] = f"/files/{folder}/{clip['clip']}"
        clips[clip["candidate_id"]] = public

    fields = (
        "candidate_id", "time", "event_seconds", "clip_start", "clip_end",
        "raw_score", "z_score", "rank_score", "rank_percentile", "coverage",
        "unique_chatters", "reaction_users", "reaction_share", "baseline_rank",
        "ml_rank", "ml_score",
        "signal_mode", "media_status", "twitch", "model_signal_mode",
        "model_feature_set", "suggested_bounds",
    )

    def public_group(items):
        output = []
        for item in items:
            if item["candidate_id"] not in clips:
                continue
            candidate = {key: item.get(key) for key in fields}
            candidate["clip"] = clips[item["candidate_id"]]
            output.append(candidate)
        return output

    return {
        "run_id": result["run_id"],
        "vod_id": result["vod_id"],
        "title": result["title"],
        "status": result["status"],
        "model": result["model"],
        "seen_in_training": result["seen_in_training"],
        "evaluation_vod": result.get("evaluation_vod", False),
        "context": result.get("context", {}),
        "output_count": result["output_count"],
        "candidate_count": result["candidate_count"],
        "overlap_ids": result["overlap_ids"],
        "key_disagreement_ids": result.get("key_disagreement_ids", []),
        "unique_preview_count": result["unique_preview_count"],
        "baseline": public_group(result["baseline"]),
        "model_top": public_group(result["model_top"]),
    }


def _run_model_comparison(req: ModelComparisonRequest):
    capture = _LogCapture(sys.stdout, _model_comparison_job)
    try:
        with contextlib.redirect_stdout(capture):
            result = prepare_model_comparison(
                req.url,
                output_count=req.output_count,
                candidate_count=req.candidate_count,
                max_duration=req.max_duration,
                ignore_start=req.ignore_start,
                ignore_end=req.ignore_end,
                refine=req.refine,
                signal_mode=req.signal_mode,
            )
        _model_comparison_job["result"] = _comparison_public_result(result)
        _model_comparison_job["status"] = "done"
    except Exception as exc:
        progress.fail()
        _model_comparison_job["error"] = str(exc)
        _model_comparison_job["status"] = "error"


@app.get("/")
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "web", "index.html"))


@app.get("/training")
def training_page():
    return FileResponse(os.path.join(os.path.dirname(__file__), "web", "training.html"))


@app.get("/compare")
def model_comparison_page():
    page = os.path.join(os.path.dirname(__file__), "web", "comparison.html")
    return FileResponse(page)


@app.get("/api/health")
def health():
    # `asr` is reported separately from `ok`: the pipeline still runs without
    # faster-whisper, it just silently produces no subtitles and no auto-titles
    # (the Docker image skips it unless built with WITH_ASR=true). The page
    # needs to know that up front instead of letting the user tick "burn
    # subtitles" and get a clip with nothing on it.
    missing = missing_tools()
    ollama = OllamaClient().health()
    model = LocalCandidateRanker().status()
    return {
        "ok": not missing, "missing_tools": missing, "asr": speech.is_available(),
        "reranker": ollama,
        "context": {
            "asr_available": speech.is_available(),
            "twitch_clips": "public_graphql",
            "model_modes": model.get("modes", {}),
        },
    }


@app.post("/api/jobs")
def create_job(req: JobRequest):
    missing = missing_tools()
    if missing:
        raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}. "
                                 f"Пересоберите образ: docker compose up --build")

    if not re.search(r"videos/\d+", req.url):
        raise HTTPException(400, "Ссылка не похожа на Twitch VOD (нужен адрес вида "
                                  "twitch.tv/videos/12345)")
    if req.candidate_count < req.top:
        raise HTTPException(400, "candidate_count не может быть меньше top")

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
        raise HTTPException(400, "Добавьте от 1 до 10 Twitch VOD")
    invalid = [url for url in urls if not re.search(r"videos/\d+", url)]
    if invalid:
        raise HTTPException(400, "Все строки должны быть Twitch VOD-ссылками вида "
                                  "twitch.tv/videos/12345")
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
        "dataset": _store.training_stats(),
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
    return _store.training_stats()


@app.get("/api/model/status")
def model_status():
    return LocalCandidateRanker().status()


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
    model = LocalCandidateRanker()
    status = model.status()
    if not status["available"]:
        raise HTTPException(409, status["reason"])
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
    return {
        "status": _model_comparison_job["status"],
        "error": _model_comparison_job["error"],
        "log": _model_comparison_job["log"],
        "progress": progress.snapshot(),
        "result": _model_comparison_job["result"],
    }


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
        "progress": progress.snapshot(),
        "log": _job["log"],
        "clips": _job["clips"],
        "plot_url": _job["plot_url"],
        "error": _job["error"],
        "run_status": result.get("status"),
        "degradation_reason": result.get("degradation_reason", ""),
        "comparison": comparison,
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


# Override with the PEAKCLIP_PORT environment variable if 8420 is taken too.
PORT = int(os.environ.get("PEAKCLIP_PORT", "8420"))

if __name__ == "__main__":
    import uvicorn
    print(f"Peakclip UI: http://localhost:{PORT}")
    uvicorn.run(app, host="0.0.0.0", port=PORT)
