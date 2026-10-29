"""Прогон без очереди: режим локального инструмента.

Когда база не настроена, аккаунтов нет, очереди нет и пользователь на машине
один — ровно та картина, ради которой приложение и писалось изначально. Здесь
живёт прежнее устройство: один прогон, состояние в памяти процесса, поток
вместо воркера.

Модуль существует, чтобы обещание из этапа 2 осталось правдой: «нет базы —
инструмент работает как раньше». Без него запуск `py app.py` на машине без
Postgres потребовал бы поднять ещё и Redis с воркером ради нарезки одного
клипа.

Всё, что сложнее одного прогона, — в service.py: очередь, отмена между
процессами, история.
"""
import contextlib
import io
import sys
import threading
import uuid
from datetime import datetime, timezone

import progress
from utils import extract_vod_id

_lock = threading.Lock()
_job = {
    "id": None, "status": None, "clips": [], "error": None, "result": None,
    "feedback_submitted": False, "lines": [], "params": {}, "started_at": None,
}


class _LogCapture(io.TextIOBase):
    """Вывод прогона: в консоль сервера и построчно в состояние задачи."""

    def __init__(self, real_stdout, target):
        self.real_stdout = real_stdout
        self.target = target
        self.buffer = ""

    def write(self, chunk):
        self.real_stdout.write(chunk)
        self.buffer += chunk
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            if line.strip():
                self.target["lines"].append(line)
        return len(chunk)

    def flush(self):
        self.real_stdout.flush()


def create(req, _user=None, unmetered=False, *, idempotency=None, admit=None):
    """Запустить прогон в потоке. Второй запуск отбивается 409 — как раньше.

    Лимитов у локального инструмента нет вовсе, поэтому `unmetered` здесь
    ничего не меняет.
    """
    from api.helpers import _attach_urls
    from pipeline import run_pipeline
    from utils import get_output_dir

    if admit is not None:
        admit()
    if not _lock.acquire(blocking=False):
        return None

    try:
        job_id = f"{extract_vod_id(req.url)}-{uuid.uuid4().hex[:8]}"
        # Параметры и время старта — для страницы, открытой заново посреди
        # прогона (план 2026-10-07): формы у неё уже нет, а часы прогона
        # должны идти от настоящего начала.
        _job.update(id=job_id, status="running", clips=[], error=None,
                    result=None, feedback_submitted=False, lines=[],
                    params=req.model_dump(mode="json"),
                    started_at=datetime.now(timezone.utc).isoformat())
        progress.reset()
    except Exception:
        _lock.release()
        raise

    def worker():
        capture = _LogCapture(sys.stdout, _job)
        output_dir = get_output_dir(req.url)
        try:
            with contextlib.redirect_stdout(capture):
                def publish(record):
                    _job["clips"] = _job["clips"] + [
                        _attach_urls(dict(record), output_dir)]

                result = run_pipeline(
                    req.url, top=req.top, candidate_count=req.candidate_count,
                    reranker=req.reranker, model_track=req.model_track,
                    comparison_mode=req.comparison_mode,
                    job_id=job_id, max_duration=req.max_duration,
                    ignore_start=req.ignore_start, ignore_end=req.ignore_end,
                    delay_compensation=req.delay_compensation,
                    burn_subs=req.burn_subs, use_asr=req.use_asr,
                    refine=req.refine, vertical_mode=req.vertical,
                    subtitle_style=req.subtitle_style, signal_mode=req.signal_mode,
                    audio_filter=req.audio_filter, asr_model=req.asr_model,
                    language=req.language or None, resolution=req.resolution,
                    platform=req.platform, mode=req.mode, seq_start=req.seq_start,
                    dynamic_duration=req.dynamic_duration, on_clip=publish,
                    source_credit=req.source_credit,
                    audio_language=req.audio_language,
                )
            _job["clips"] = [_attach_urls(clip, result["output_dir"])
                             for clip in result["clips"]]
            _job["result"] = result
            _job["status"] = "done"
        except InterruptedError:
            _job["error"] = "Задача отменена пользователем"
            _job["status"] = "cancelled"
        except Exception as exc:  # noqa: BLE001 — граница задачи
            progress.fail()
            _job["error"] = str(exc)
            _job["status"] = "error"
        finally:
            _lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return job_id


def view(job_id, _user=None, log_from=0):
    if _job["id"] != job_id:
        return None
    result = _job.get("result") or {}
    lines = _job["lines"]
    start = max(0, int(log_from or 0))
    plot_url = None
    if result.get("output_dir"):
        import os
        plot = os.path.join(result["output_dir"], "engagement_plot.png")
        if os.path.exists(plot):
            plot_url = f"/files/{os.path.basename(result['output_dir'])}/engagement_plot.png"
    return {
        "status": _job["status"],
        "error": _job["error"],
        "clips": _job["clips"],
        "result": result,
        "plot_url": plot_url,
        "feedback_submitted": bool(_job["feedback_submitted"]),
        "progress": progress.snapshot(),
        "log_lines": lines[start:],
        "log_total": len(lines),
        "job": _describe(),
    }


def _describe():
    from jobs.store import public_params
    return {
        "job_id": _job["id"],
        "kind": "run",
        "parent_id": None,
        "status": _job["status"],
        "title": "",
        "queued_at": _job.get("started_at"),
        "started_at": _job.get("started_at"),
        "finished_at": None,
        "params": public_params(_job.get("params")),
    }


def active_for(_user=None):
    """Идущий прогон — или None. Прогон на машине один, человек тоже."""
    if _job["id"] is None or _job.get("status") != "running":
        return None
    return _describe()


def cancel(job_id, _user=None):
    if _job["id"] != job_id:
        return None
    if _job.get("status") == "running":
        # Мягкая отмена, как в сервисе: флаг видит пайплайн, а статус меняет
        # сам поток, когда выйдет (worker → InterruptedError → cancelled).
        # Раньше статус становился «отменено» сразу, пока поток ещё работал и
        # держал _lock: страница включала «Нарезать», новый запуск получал
        # 409 «уже выполняется другой запуск», а найти этот запуск было
        # нельзя — active_for его уже не видел.
        progress.request_cancel()
        return {"ok": True, "status": "cancelled"}
    return {"ok": False, "status": _job.get("status")}


def mark_feedback(job_id, _user=None):
    if _job["id"] == job_id:
        _job["feedback_submitted"] = True


def delete_clip(_job_id, _user=None, _key=None):
    """Удаления клипа у локального инструмента нет (план управления клипами:
    вне первой версии) — кнопок на странице здесь тоже нет."""
    from jobs.clip_manage import ClipManageError
    raise ClipManageError(501, "local_mode", "Удаление клипов есть только в режиме сервиса")


def moments_for(_job_id, _user=None):
    """Пула моментов для дорезки у локального инструмента нет (вне первой версии)."""
    from jobs.clip_manage import ClipManageError
    raise ClipManageError(501, "local_mode", "Дорезка клипов есть только в режиме сервиса")


def rename_clip(_folder, filename, new_title, _user=None, files=None):
    """Новое название клипа в списке текущего прогона.

    Папку здесь не сверяем: прогон один, и другого списка всё равно нет.
    Версий файлов у локального инструмента нет, поэтому `files` не нужен.
    """
    for clip in _job.get("clips", []):
        if clip.get("clip") == filename or clip.get("vertical_file") == filename:
            clip["title"] = new_title
