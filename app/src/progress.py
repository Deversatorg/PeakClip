"""Structured progress reporting for the pipeline.

The pipeline already prints a running commentary, but a log blob is a poor
thing for a UI to render. This module holds a small machine-readable snapshot
of "what is happening right now" that the web layer can turn into real
interface elements. The CLI simply ignores it.

One job runs at a time, so a single module-level state guarded by a lock is
enough — no need for per-job plumbing through every function signature.
"""
import threading

_lock = threading.Lock()

# Overall progress is split across stages so the bar moves sensibly:
# scanning the chat is the long part, cutting is the second long part.
_STAGE_RANGES = {
    "idle": (0, 0),
    "resolving": (0, 3),
    "scanning": (3, 40),
    "scoring": (40, 45),
    "refining": (45, 55),
    "moments": (55, 58),
    "cutting": (58, 100),
    "done": (100, 100),
    "error": (0, 0),
    "cancelled": (0, 0),
}

_STAGE_LABELS = {
    "idle": "Ожидание",
    "resolving": "Читаю информацию о стриме",
    "scanning": "Сканирую чат",
    "scoring": "Считаю активность",
    "refining": "Уточняю лучшие моменты",
    "moments": "Моменты найдены",
    "cutting": "Нарезаю клипы",
    "done": "Готово",
    "error": "Ошибка",
    "cancelled": "Отменено",
}

_cancel_event = threading.Event()
_active_proc = None


def request_cancel():
    """Signals all pipeline workers and active subprocesses to terminate."""
    global _active_proc
    _cancel_event.set()
    with _lock:
        if _active_proc is not None:
            try:
                _active_proc.terminate()
            except Exception:
                pass


def is_cancelled():
    return _cancel_event.is_set()


def check_cancelled():
    if _cancel_event.is_set():
        raise InterruptedError("Job was cancelled by user")


def set_active_process(proc):
    global _active_proc
    with _lock:
        _active_proc = proc


def _blank():
    return {
        "stage": "idle",
        "label": _STAGE_LABELS["idle"],
        "percent": 0,
        "scan": None,      # {done, total, messages, phase}
        "coverage": None,  # percent of the stream actually sampled
        "moments": [],     # [{index, time, z, span}]
        "cutting": None,   # {current, total, label, step}
        "vod": None,       # {title, duration}
    }


_state = _blank()


def reset():
    global _state
    _cancel_event.clear()
    with _lock:
        _state = _blank()


def snapshot():
    with _lock:
        return dict(_state)


def _set_percent(stage, fraction=0.0):
    lo, hi = _STAGE_RANGES.get(stage, (0, 0))
    _state["percent"] = round(lo + (hi - lo) * max(0.0, min(1.0, fraction)))


def set_stage(stage, fraction=0.0):
    with _lock:
        _state["stage"] = stage
        _state["label"] = _STAGE_LABELS.get(stage, stage)
        _set_percent(stage, fraction)


def set_vod(title, duration):
    with _lock:
        _state["vod"] = {"title": title or "", "duration": duration}


def set_scan(done, total, messages, phase="scan"):
    with _lock:
        _state["stage"] = "refining" if phase == "refine" else "scanning"
        _state["label"] = _STAGE_LABELS[_state["stage"]]
        _state["scan"] = {"done": done, "total": total,
                          "messages": messages, "phase": phase}
        _set_percent(_state["stage"], done / total if total else 0)


def set_coverage(percent):
    with _lock:
        _state["coverage"] = round(percent, 1)


def set_moments(moments):
    """moments: list of dicts with time / z / clip_start / clip_end."""
    with _lock:
        _state["moments"] = [{
            "index": i + 1,
            "time": m["time"],
            "z": round(m.get("z", 0), 1),
            "span": round(m.get("clip_end", 0) - m.get("clip_start", 0)),
            "chapter_title": m.get("chapter_title"),
            "mode": m.get("mode"),
        } for i, m in enumerate(moments)]
        _state["stage"] = "moments"
        _state["label"] = _STAGE_LABELS["moments"]
        _set_percent("moments", 1.0)


def set_cutting(current, total, label, step=""):
    with _lock:
        _state["stage"] = "cutting"
        _state["label"] = _STAGE_LABELS["cutting"]
        _state["cutting"] = {"current": current, "total": total,
                             "label": label, "step": step}
        # Count the clip as finished only when its final step completes.
        _set_percent("cutting", (current - 1) / total if total else 0)


def set_cut_step(step):
    with _lock:
        if _state.get("cutting"):
            _state["cutting"]["step"] = step


def finish():
    set_stage("done", 1.0)


def fail():
    with _lock:
        _state["stage"] = "error"
        _state["label"] = _STAGE_LABELS["error"]
