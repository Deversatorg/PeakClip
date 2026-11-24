"""Structured progress reporting for the pipeline.

The pipeline already prints a running commentary, but a log blob is a poor
thing for a UI to render. This module holds a small machine-readable snapshot
of "what is happening right now" that the web layer can turn into real
interface elements. The CLI simply ignores it.

One job runs at a time, so a single module-level state guarded by a lock is
enough — no need for per-job plumbing through every function signature.
"""
import os
import signal
import subprocess
import threading
import time

_ORIGINAL_SUBPROCESS_RUN = subprocess.run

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
# Внешние процессы, которые отмена обязана погасить. Набор, а не один слот:
# буферы клипов качаются по нескольку сразу (cutter.PREFETCH_DEPTH), и при
# одном слоте каждая новая загрузка затирала предыдущую — «Отмена» гасила
# только последнюю, остальные докачивались впустую.
_active_procs = set()

# Наблюдатели за прогоном. Появились вместе с очередью (этап 3): прогон идёт в
# отдельном процессе, и веб-процесс узнаёт о нём только через то, что этот
# прогон о себе рассказал.
#
#   _publisher      — куда отдавать снимок состояния после каждого изменения;
#   _cancel_checker — у кого спрашивать, не отменили ли прогон снаружи.
#
# Оба пусты по умолчанию, и тогда модуль ведёт себя ровно как раньше: CLI и
# локальный запуск без очереди ничего не заметили.
_publisher = None
_cancel_checker = None
# Шлагбаум по длине записи (этап 5): зовётся, как только длительность стала
# известна, — это первый момент, когда можно честно посчитать цену прогона, и
# последний, когда отказ ещё ничего не стоит (скан чата не начался).
_vod_gate = None


def bind(publisher=None, cancel_checker=None, vod_gate=None):
    """Подключить наблюдателей. Зовётся воркером в начале прогона."""
    global _publisher, _cancel_checker, _vod_gate
    _publisher = publisher
    _cancel_checker = cancel_checker
    _vod_gate = vod_gate


def _notify():
    """Отдать снимок наружу. Вызывается уже ПОСЛЕ освобождения замка."""
    if _publisher is None:
        return
    try:
        _publisher(snapshot())
    except Exception:
        # Прогон важнее отчёта о прогоне: упавший наблюдатель не должен
        # ронять нарезку.
        pass


def request_cancel():
    """Signals all pipeline workers and active subprocesses to terminate."""
    _cancel_event.set()
    with _lock:
        procs = list(_active_procs)
    for proc in procs:
        _terminate(proc)


def _terminate(proc):
    """Stop a process and, on POSIX, every child in its private process group."""
    try:
        if os.name == "posix" and getattr(proc, "pid", None):
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            # The direct child may exit while one of its descendants keeps
            # running. Give the whole group a short grace period, then reap it.
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                return
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=2)
        else:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except (subprocess.TimeoutExpired, AttributeError):
                kill = getattr(proc, "kill", None)
                if kill is not None:
                    kill()
                    proc.wait(timeout=2)
    except Exception:
        pass


def _process_is_running(proc):
    poll = getattr(proc, "poll", None)
    if poll is not None:
        return poll() is None
    return getattr(proc, "returncode", None) is None


def cleanup_cancellable(proc):
    """Stop a still-running process tree after an interrupted wait."""
    if _process_is_running(proc):
        _terminate(proc)


def is_cancelled():
    """Отменён ли прогон — своим процессом или снаружи.

    Внешнюю проверку зовём даже после того, как флаг уже взведён? Нет: локальный
    флаг проверяется первым и коротит. Сама внешняя проверка обязана быть
    дешёвой — её зовут из горячих циклов, — поэтому кеширование ответа лежит
    на той стороне (см. jobs/runner.py).
    """
    if _cancel_event.is_set():
        return True
    if _cancel_checker is None:
        return False
    try:
        if _cancel_checker():
            _cancel_event.set()
            # Отмена снаружи должна остановить и то, что уже запущено:
            # скачивание или кодирование само не прервётся.
            request_cancel()
            return True
    except Exception:
        pass
    return False


def check_cancelled():
    # Через is_cancelled, а не по локальному флагу: отмена может прийти
    # снаружи, из другого процесса, и пайплайн обязан её увидеть здесь же.
    if is_cancelled():
        raise InterruptedError("Job was cancelled by user")


def add_active_process(proc):
    """Процесс, который отмена должна погасить, пока он жив."""
    with _lock:
        _active_procs.add(proc)
    # Отмена могла прийти между запуском процесса и этой строкой — тогда
    # request_cancel его уже не видел.
    if _cancel_event.is_set():
        _terminate(proc)


def remove_active_process(proc):
    with _lock:
        _active_procs.discard(proc)


def start_cancellable(cmd, **kwargs):
    """Start and register a command; POSIX descendants share a private group."""
    check_cancelled()
    if os.name == "posix":
        # _terminate uses proc.pid as a process-group id; never allow a caller
        # to place this child in the worker's own group.
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    add_active_process(proc)
    return proc


def run_cancellable(cmd, **kwargs):
    """Run a captured subprocess that request_cancel can stop promptly."""
    # Keep module-level subprocess.run doubles used by existing tests usable.
    if subprocess.run is not _ORIGINAL_SUBPROCESS_RUN:
        return subprocess.run(cmd, **kwargs)
    check = kwargs.pop("check", False)
    timeout = kwargs.pop("timeout", None)
    capture_output = kwargs.pop("capture_output", False)
    if capture_output:
        if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
            raise ValueError("stdout and stderr arguments may not be used with capture_output")
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
    proc = start_cancellable(cmd, **kwargs)
    try:
        if timeout is None and _cancel_checker is None:
            stdout, stderr = proc.communicate()
        else:
            deadline = None if timeout is None else time.monotonic() + timeout
            while True:
                check_cancelled()
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                try:
                    stdout, stderr = proc.communicate(
                        timeout=0.25 if remaining is None else min(0.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    if deadline is not None and time.monotonic() >= deadline:
                        check_cancelled()
                        raise subprocess.TimeoutExpired(cmd, timeout) from None
        result = subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
    finally:
        # An exception from communicate (including RQ's timeout exception)
        # must not leave the subprocess tree behind.
        cleanup_cancellable(proc)
        remove_active_process(proc)
        for stream in (getattr(proc, "stdin", None), getattr(proc, "stdout", None),
                       getattr(proc, "stderr", None)):
            if stream is not None:
                stream.close()
    if is_cancelled():
        raise InterruptedError("Job was cancelled by user")
    if check and result.returncode:
        raise subprocess.CalledProcessError(result.returncode, cmd,
                                            output=result.stdout, stderr=result.stderr)
    return result


def _blank():
    return {
        "stage": "idle",
        "label": _STAGE_LABELS["idle"],
        "percent": 0,
        "scan": None,      # {done, total, messages, phase}
        "source_scan": None,  # confirmed Twitch samples out of the requested grid
        "coverage": None,  # percent of the stream actually sampled
        "moments": [],     # [{index, time, z, span}]
        "signal": None,    # {duration, values} — кривая активности под пиками
        "cutting": None,   # {current, total, label, step}
        "vod": None,       # {title, duration}
    }


_state = _blank()


def reset():
    global _state
    _cancel_event.clear()
    with _lock:
        _state = _blank()
    _notify()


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
    _notify()


def set_vod(title, duration):
    with _lock:
        _state["vod"] = {"title": title or "", "duration": duration}
    _notify()
    # Шлагбаум не бросает исключение сам: отказ по тарифу должен остановить
    # прогон тем же путём, что и отмена (request_cancel), — этот путь проверен
    # на всех стадиях пайплайна, а новое исключение из глубины анализатора
    # могло бы быть проглочено чьим-нибудь широким except.
    if _vod_gate is not None:
        _vod_gate(title, duration)


def set_scan(done, total, messages, phase="scan", *, source_scan=None):
    with _lock:
        _state["stage"] = "refining" if phase == "refine" else "scanning"
        _state["label"] = _STAGE_LABELS[_state["stage"]]
        _state["scan"] = {"done": done, "total": total,
                          "messages": messages, "phase": phase}
        if source_scan is not None:
            confirmed, expected = source_scan
            _state["source_scan"] = {"confirmed": confirmed, "total": expected}
        _set_percent(_state["stage"], done / total if total else 0)
    _notify()


def set_coverage(percent):
    with _lock:
        _state["coverage"] = round(percent, 1)
    _notify()


def signal_preview(pairs, duration, points=220):
    """Кривая активности для графика пиков.

    Это тот же ряд, что уходит в engagement_plot.png, только прорежённый до
    размера, который не жалко гонять в каждом ответе прогресса. Прореживаем
    МАКСИМУМОМ по корзине, а не средним: среднее сглаживает ровно те всплески,
    ради которых график и рисуется, и пик на кривой переставал бы совпадать с
    отметкой пика над ней.

    Корзины нарезаются по индексу, а не по времени: оба источника (resample у
    Twitch, бакеты карты перемоток у YouTube) равномерны по построению, зато
    деление по времени оставляло бы пустые корзины на коротких записях.

    Значения нормируются на собственный максимум: абсолютная величина здесь
    ни о чём не говорит человеку, а форма кривой говорит обо всём.
    """
    rows = []
    for moment, value in pairs:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number != number:      # NaN
            continue
        rows.append(number)
    if not rows:
        return None

    size = min(int(points), len(rows))
    if size < 2:
        return None
    buckets = []
    for i in range(size):
        start = (i * len(rows)) // size
        end = max(start + 1, ((i + 1) * len(rows)) // size)
        buckets.append(max(rows[start:end]))

    top = max(buckets)
    if not (top > 0):
        return None
    span = float(duration or 0)
    return {
        "duration": round(span, 1) if span > 0 else None,
        "values": [round(v / top, 4) for v in buckets],
    }


def set_signal(signal):
    with _lock:
        _state["signal"] = signal
    _notify()


def _number(value):
    """Число или None. Источников моментов несколько (чат, главы YouTube,
    равномерная нарезка), и полный набор полей есть не у всех."""
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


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
            # Позиция на шкале записи и то, чем моменты различаются на самом
            # деле. Анализатор считает это и так (analyzer.py: rank_percentile,
            # reaction_users), наружу не отдавалось — и интерфейсу оставался
            # только z, а он у верхушки распределения почти одинаковый:
            # всплеск попадает внутрь собственного окна и поднимает свой же
            # rolling_std, поэтому сильные пики упираются в потолок.
            "at": _number(m.get("event_seconds")),
            "percentile": _number(m.get("rank_percentile")),
            "reactors": _number(m.get("reaction_users")),
            # Измеренное окно реакции — тот самый отрезок, который станет
            # клипом. На графике это подсветка под кривой; в engagement_plot.png
            # ровно его рисует axvspan, а в интерфейс он не отдавался, и пик
            # выглядел точкой без длительности.
            "from": _number(m.get("clip_start")),
            "to": _number(m.get("clip_end")),
        } for i, m in enumerate(moments)]
        _state["stage"] = "moments"
        _state["label"] = _STAGE_LABELS["moments"]
        _set_percent("moments", 1.0)
    _notify()


def set_cutting(current, total, label, step=""):
    with _lock:
        _state["stage"] = "cutting"
        _state["label"] = _STAGE_LABELS["cutting"]
        _state["cutting"] = {"current": current, "total": total,
                             "label": label, "step": step}
        # Count the clip as finished only when its final step completes.
        _set_percent("cutting", (current - 1) / total if total else 0)
    _notify()


def set_cut_step(step):
    with _lock:
        if _state.get("cutting"):
            _state["cutting"]["step"] = step
    _notify()


def finish():
    set_stage("done", 1.0)


def fail():
    with _lock:
        _state["stage"] = "error"
        _state["label"] = _STAGE_LABELS["error"]
    _notify()
