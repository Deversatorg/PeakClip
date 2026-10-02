"""Сколько времени заняла каждая стадия прогона.

Лог пайплайна говорит, ЧТО происходит, но не говорит, сколько это стоило. Из-за
этого нельзя ответить на главный вопрос любой оптимизации — что здесь дорогое.
Прежние замеры приходилось делать точечными скриптами по отдельным функциям, а
прогон целиком оставался неразмеченным; ровно так и появилась регрессия «было
десять минут, стало пятнадцать, почему — неизвестно» (постмортем в
docs/archive/OPTIMIZATION_PLAN.md).

Считается время НА КРИТИЧЕСКОМ ПУТИ, а не сумма выполненной работы. Скачивание
следующего буфера идёт фоном (см. cutter.PREFETCH_NEXT_BUFFER), и его время сюда
не попадает: в «загрузку» засчитывается только то, чего прогон реально ждал —
иначе отчёт хвалил бы стадию, которая ничего не стоит, и прятал ту, что стоит.

Отсюда два следствия, и оба видны в отчёте, а не спрятаны:
сумма стадий МЕНЬШЕ общего времени — разница уходит в «прочее»;
сумма БОЛЬШЕ общего времени — значит, стадии шли параллельно, и об этом
печатается отдельная строка, а не подгоняются числа.

Одновременный прогон один, как и у progress.py, поэтому состояние модульное.
"""
import threading
import time
from contextlib import contextmanager

_lock = threading.Lock()
_totals = {}
_counts = {}
_started = None

# Порядок строк в отчёте — это порядок стадий в прогоне, а не по убыванию
# времени: так видно, где именно в конвейере сидит дорогое место.
ORDER = ("scan", "captions", "llm_warmup", "download", "asr", "silences", "title",
         "framing", "render", "encode", "burn_h", "vertical", "burn_v", "tag", "upload")

LABELS = {
    "scan": "скан чата",
    "captions": "субтитры источника",
    "download": "загрузка буферов",
    "asr": "распознавание речи",
    "silences": "поиск пауз",
    "title": "заголовки",
    "framing": "анализ кадра",
    "encode": "кодирование",
    "vertical": "вертикаль",
    # Размечены 2026-09-23: до этого всё это уходило в «прочее» — 14% прогона
    # «подряд», которые нельзя было ни объяснить, ни оптимизировать.
    "llm_warmup": "прогрев LLM",
    "burn_h": "прожиг горизонтали",
    "burn_v": "прожиг вертикали",
    "tag": "запись описания",
    "upload": "заливка",
    # С 2026-09-27 все версии клипа кодируются одним проходом (см.
    # vertical.build_multi_output_cmd), и это его время. Прожиги и запись
    # описания в него вошли; «кодирование» и «вертикаль» остались для
    # проходов, которые идут отдельно (запасные и без вертикали).
    "render": "рендер клипа и вертикали",
}


def reset():
    """Начало прогона: обнуляет накопленное и запускает общий секундомер."""
    global _started
    with _lock:
        _totals.clear()
        _counts.clear()
        _started = time.monotonic()


def add(key, seconds):
    """Записывает `seconds` в стадию `key`. Вызовы накапливаются."""
    with _lock:
        _totals[key] = _totals.get(key, 0.0) + seconds
        _counts[key] = _counts.get(key, 0) + 1


@contextmanager
def track(key):
    """Замеряет блок и записывает его в стадию `key`.

    Время засчитывается и при исключении: упавшая стадия тоже стоила времени,
    и потерять её означало бы искать пропажу в «прочем».
    """
    started = time.monotonic()
    try:
        yield
    finally:
        add(key, time.monotonic() - started)


def snapshot():
    """{ключ: (секунды, число вызовов)} плюс общее время под ключом None."""
    with _lock:
        total = time.monotonic() - _started if _started is not None else 0.0
        return {"stages": {k: (v, _counts.get(k, 0)) for k, v in _totals.items()},
                "elapsed": total}


def _clock(seconds):
    """Секунды в м:сс — читать «7:12» проще, чем «432.4 с»."""
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def format_report(stages, elapsed):
    """Отчёт как список строк. Отдельно от печати, чтобы его можно было
    проверить тестом, не перехватывая stdout."""
    if not stages:
        return []

    keys = [k for k in ORDER if k in stages]
    keys += [k for k in stages if k not in ORDER]
    measured = sum(seconds for seconds, _ in stages.values())

    width = max(len(LABELS.get(k, k)) for k in keys)
    lines = ["=" * 60, f"Время по стадиям (всего {_clock(elapsed)}):"]
    for key in keys:
        seconds, count = stages[key]
        share = f"{seconds / elapsed * 100:5.1f}%" if elapsed > 0 else "    —"
        times = f"x{count}" if count > 1 else ""
        lines.append(f"  {LABELS.get(key, key):<{width}}  {seconds:7.1f} с  "
                     f"{share}  {times}".rstrip())

    rest = elapsed - measured
    if rest > 0.5:
        # Не «неучтённое», а именно всё остальное: разбор чата, запись файлов,
        # ожидание блокировки. Отдельная стадия из этого заводится тогда, когда
        # эта строка начнёт быть заметной.
        share = f"{rest / elapsed * 100:5.1f}%" if elapsed > 0 else "    —"
        lines.append(f"  {'прочее':<{width}}  {rest:7.1f} с  {share}")
    elif measured > elapsed:
        lines.append(f"  (сумма стадий больше общего времени на "
                     f"{measured - elapsed:.1f} с — часть шла параллельно)")
    lines.append("=" * 60)
    return lines


def report():
    """Печатает отчёт в общий лог прогона. Молчит, если мерять нечего."""
    state = snapshot()
    for line in format_report(state["stages"], state["elapsed"]):
        print(line)
