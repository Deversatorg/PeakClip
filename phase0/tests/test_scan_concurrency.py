"""Проверка адаптивной конкурентности сканирования чата (см. analyzer.py,
ADAPTIVE_SCAN_CONCURRENCY).

Идея: на чистой сети (никаких ошибок) параллельность должна расти от
стартового значения к потолку, ускоряя скан без риска для охвата — этого
не может дать увеличение stride (оно теряет короткие спайки чата), поэтому
конкурентность — единственный безопасный рычаг для сети "~100% network-bound".
На нестабильной сети (ошибки появляются, когда параллельность становится
слишком высокой) алгоритм обязан САМ найти безопасный потолок и держаться
около него, не требуя от пользователя заранее знать правильное число.

Никакой реальной сети — `_fetch_page` подменяется чистой функцией без
задержек, тест выполняется за доли секунды.

    py tests/test_scan_concurrency.py
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import analyzer

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


class ConcurrencyTracker:
    """Считает, сколько запросов реально выполняется ОДНОВРЕМЕННО, и пиковое
    значение за весь прогон — по нему проверяем, докуда разогналась/упала
    адаптивная конкурентность, не заглядывая в приватные переменные analyzer."""

    def __init__(self, fails_above=None, latency=0.01):
        self.lock = threading.Lock()
        self.current = 0
        self.peak = 0
        self.calls = 0
        self.fails_above = fails_above  # порог одновременности, выше которого "сеть" отказывает
        # Без искусственной задержки каждый вызов завершается настолько быстро,
        # что потоки почти никогда не оказываются внутри функции ОДНОВРЕМЕННО —
        # весь смысл теста (измерить реальную одновременность) пропадает.
        self.latency = latency

    def fetch(self, video_id, offset):
        with self.lock:
            self.current += 1
            self.peak = max(self.peak, self.current)
            self.calls += 1
            overloaded = self.fails_above is not None and self.current > self.fails_above
        try:
            time.sleep(self.latency)
            if overloaded:
                return None  # то же, что реальный _fetch_page отдаёт после исчерпания retries
            return [{"t": float(offset), "uid": "u1", "text": "kekw"}]
        finally:
            with self.lock:
                self.current -= 1


print("на чистой сети конкурентность разгоняется выше стартовой")
tracker = ConcurrencyTracker(fails_above=None)
real_fetch_page = analyzer._fetch_page
analyzer._fetch_page = tracker.fetch
try:
    grid = list(range(0, 2000, 10))  # достаточно офсетов, чтобы пройти много батчей
    messages, intervals, attempted = analyzer._scan_offsets(
        "vod123", grid, workers=3, abort_after=999)
finally:
    analyzer._fetch_page = real_fetch_page

check("все офсеты сети попытаны", len(attempted), len(grid))
check_true("конкурентность выросла заметно выше стартовых 3 воркеров",
           tracker.peak > 3 * 2, f"(пик {tracker.peak})")
check_true("но не выше потолка workers*SCAN_MAX_WORKERS_MULTIPLE",
           tracker.peak <= 3 * analyzer.SCAN_MAX_WORKERS_MULTIPLE,
           f"(пик {tracker.peak}, потолок {3 * analyzer.SCAN_MAX_WORKERS_MULTIPLE})")
check_true("сообщения из каждого офсета собраны",
           len(messages) == len(grid), f"(получено {len(messages)})")


print()
print("на сети с потолком конкурентность садится около него, не выше")
CEILING = 6
tracker2 = ConcurrencyTracker(fails_above=CEILING)
analyzer._fetch_page = tracker2.fetch
try:
    grid = list(range(0, 4000, 10))  # длинный скан, чтобы алгоритм успел стабилизироваться
    messages2, intervals2, attempted2 = analyzer._scan_offsets(
        "vod123", grid, workers=2, abort_after=999)
finally:
    analyzer._fetch_page = real_fetch_page

check("все офсеты всё равно попытаны (сбои не теряют прогресс)",
      len(attempted2), len(grid))
check_true("пик конкурентности не улетает далеко за потолок сети",
           tracker2.peak <= CEILING + 3, f"(пик {tracker2.peak}, потолок сети {CEILING})")
check_true("и хотя бы приближается к потолку, а не застревает на старте",
           tracker2.peak >= CEILING - 2, f"(пик {tracker2.peak}, потолок сети {CEILING})")


print()
print("abort_after всё ещё останавливает скан при устойчивом отказе сети")
tracker3 = ConcurrencyTracker(fails_above=0)  # первый же запрос "отказывает"
analyzer._fetch_page = tracker3.fetch
try:
    grid = list(range(0, 5000, 10))
    messages3, intervals3, attempted3 = analyzer._scan_offsets(
        "vod123", grid, workers=3, abort_after=5)
finally:
    analyzer._fetch_page = real_fetch_page

check_true("скан остановился задолго до конца grid (не завис, не съел всё)",
           len(attempted3) < len(grid), f"(попытано {len(attempted3)} из {len(grid)})")


print()
print("выключатель ADAPTIVE_SCAN_CONCURRENCY=False — старое поведение, без адаптации")
tracker4 = ConcurrencyTracker(fails_above=None)
analyzer._fetch_page = tracker4.fetch
real_flag = analyzer.ADAPTIVE_SCAN_CONCURRENCY
analyzer.ADAPTIVE_SCAN_CONCURRENCY = False
try:
    grid = list(range(0, 500, 10))
    analyzer._scan_offsets("vod123", grid, workers=4, abort_after=999)
finally:
    analyzer._fetch_page = real_fetch_page
    analyzer.ADAPTIVE_SCAN_CONCURRENCY = real_flag

check("выключенная адаптация держит фиксированный пул: пик == workers",
      tracker4.peak, 4)


print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
