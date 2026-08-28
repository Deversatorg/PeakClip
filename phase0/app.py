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

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import OUTPUT_DIR
from pipeline import run_pipeline
from utils import extract_vod_id

app = FastAPI(title="Peakclip")
app.mount("/files", StaticFiles(directory=OUTPUT_DIR), name="files")

_lock = threading.Lock()
_job = {"id": None, "status": None, "log": "", "clips": [], "error": None}


class JobRequest(BaseModel):
    url: str
    burn_subs: bool = False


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


def _run_job(url, burn_subs):
    capture = _LogCapture(sys.stdout)
    try:
        with contextlib.redirect_stdout(capture):
            result = run_pipeline(url, burn_subs=burn_subs)
        vod_folder = os.path.basename(result["output_dir"])
        for clip in result["clips"]:
            clip["url"] = f"/files/{vod_folder}/{clip['clip']}"
        _job["clips"] = result["clips"]
        _job["status"] = "done"
    except Exception as e:
        _job["error"] = str(e)
        _job["status"] = "error"


@app.get("/")
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "web", "index.html"))


@app.post("/api/jobs")
def create_job(req: JobRequest):
    if not re.search(r"videos/\d+", req.url):
        raise HTTPException(400, "Ссылка не похожа на Twitch VOD (нужен адрес вида "
                                  "twitch.tv/videos/12345)")

    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другой запуск. Дождись его завершения.")

    try:
        vod_id = extract_vod_id(req.url)
        _job.update(id=vod_id, status="running", log="", clips=[], error=None)

        def _worker():
            try:
                _run_job(req.url, req.burn_subs)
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
        "log": _job["log"],
        "clips": _job["clips"],
        "error": _job["error"],
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
