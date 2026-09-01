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
from typing import Literal

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(BASE_DIR, "src")
for _p in (BASE_DIR, SRC_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import progress
import speech
from config import OUTPUT_DIR, missing_tools
from pipeline import run_pipeline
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
_job = {"id": None, "status": None, "log": "", "clips": [], "error": None, "plot_url": None}


class JobRequest(BaseModel):
    """User-tunable run parameters, mirroring the CLI flags."""
    url: str
    top: int = Field(5, ge=1, le=20, description="How many clips to produce")
    max_duration: int = Field(45, ge=5, le=180, description="Max clip length, seconds")
    ignore_start: int = Field(300, ge=0, le=7200, description="Skip N seconds at the start")
    ignore_end: int = Field(0, ge=0, le=7200, description="Skip N seconds at the end")
    delay_compensation: int = Field(15, ge=0, le=60, description="Chat reaction delay")
    burn_subs: bool = False
    use_asr: bool = True
    refine: bool = True
    vertical: Literal["off", "blur", "crop", "auto"] = "off"
    resolution: Literal["1080p", "720p", "480p"] = "1080p"
    subtitle_style: Literal["tiktok_classic", "minimal_pop", "neon_drop"] = "tiktok_classic"
    audio_filter: Literal["raw", "clean", "clean+denoise"] = "clean+denoise"
    language: str | None = Field("ru", description="ASR language override")


class _LogCapture(io.TextIOBase):
    """Mirrors writes to the real stdout (visible in the server console) while
    also collecting them for the job's on-screen log."""

    def __init__(self, real_stdout):
        self.real_stdout = real_stdout
        self.buffer = []

    def write(self, s):
        self.real_stdout.write(s)
        self.buffer.append(s)
        _job["log"] = "".join(self.buffer)
        return len(s)

    def flush(self):
        self.real_stdout.flush()


def _run_job(req: JobRequest):
    capture = _LogCapture(sys.stdout)
    try:
        with contextlib.redirect_stdout(capture):
            result = run_pipeline(
                req.url,
                top=req.top,
                max_duration=req.max_duration,
                ignore_start=req.ignore_start,
                ignore_end=req.ignore_end,
                delay_compensation=req.delay_compensation,
                burn_subs=req.burn_subs,
                use_asr=req.use_asr,
                refine=req.refine,
                vertical_mode=req.vertical,
                subtitle_style=req.subtitle_style,
                audio_filter=req.audio_filter,
                language=req.language or None,
                resolution=req.resolution,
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


@app.get("/")
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "web", "index.html"))


@app.get("/i18n.js")
def get_i18n():
    return FileResponse(os.path.join(os.path.dirname(__file__), "web", "i18n.js"))


@app.get("/api/health")
def health():
    # `asr` is reported separately from `ok`: the pipeline still runs without
    # faster-whisper, it just silently produces no subtitles and no auto-titles
    # (the Docker image skips it unless built with WITH_ASR=true). The page
    # needs to know that up front instead of letting the user tick "burn
    # subtitles" and get a clip with nothing on it.
    missing = missing_tools()
    return {"ok": not missing, "missing_tools": missing, "asr": speech.is_available()}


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
    missing = missing_tools()
    if missing:
        raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}. "
                                 f"Пересоберите образ: docker compose up --build")

    if not re.search(r"videos/\d+", req.url):
        raise HTTPException(400, "Ссылка не похожа на Twitch VOD (нужен адрес вида "
                                  "twitch.tv/videos/12345)")

    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другой запуск. Дождись его завершения.")

    try:
        vod_id = extract_vod_id(req.url)
        _job.update(id=vod_id, status="running", log="", clips=[], error=None, plot_url=None)
        progress.reset()

        def _worker():
            try:
                _run_job(req)
            finally:
                _lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": vod_id}
    except Exception:
        _lock.release()
        raise


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    if _job["id"] != job_id:
        raise HTTPException(404, "Задача не найдена")
    return {
        "status": _job["status"],
        "progress": progress.snapshot(),
        "log": _job["log"],
        "clips": _job["clips"],
        "plot_url": _job["plot_url"],
        "error": _job["error"],
    }


# Override with the PEAKCLIP_PORT environment variable if 8420 is taken too.
PORT = int(os.environ.get("PEAKCLIP_PORT", "8420"))

if __name__ == "__main__":
    import uvicorn
    print(f"Peakclip UI: http://localhost:{PORT}")
    reload_enabled = os.environ.get("PEAKCLIP_RELOAD", "true").lower() in ("1", "true", "yes")
    if reload_enabled:
        uvicorn.run("app:app", host="0.0.0.0", port=PORT, reload=True, reload_dirs=[BASE_DIR, SRC_DIR])
    else:
        uvicorn.run(app, host="0.0.0.0", port=PORT)
