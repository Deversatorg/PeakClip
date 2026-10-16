"""Отмена прогона у локального инструмента (без базы).

Отмена мягкая, как в сервисе: пайплайн видит флаг и выходит сам, а статус
«отменено» ставит поток прогона, когда действительно остановился. Раньше
статус менялся сразу, пока поток ещё работал и держал единственное место:
страница включала «Нарезать», новый запуск получал 409 «уже выполняется»,
а найти этот запуск было нельзя — /api/jobs/active его уже не видел.

    py tests/test_local_cancel.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
import progress  # noqa: E402
from jobs import local  # noqa: E402

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


progress.reset()
# Прогон идёт: поток держит место единственного прогона.
assert local._lock.acquire(blocking=False)
local._job.update(id="vod-1", status="running", error=None, params={}, started_at=None)
try:
    answer = local.cancel("vod-1")
    check(answer == {"ok": True, "status": "cancelled"}, f"отмена не принята: {answer}")
    check(progress.is_cancelled(), "пайплайн обязан увидеть флаг отмены")
    check(local._job["status"] == "running",
          f"пока поток не вышел, прогон идёт: {local._job['status']}")
    check(local.active_for() is not None,
          "идущий до выхода потока прогон обязан находиться для страницы")
finally:
    # Поток вышел по отмене — как в worker(): статус ставит он.
    local._job.update(status="cancelled", error="Задача отменена пользователем")
    local._lock.release()

check(local.active_for() is None, "после выхода потока идущего прогона нет")
check(local.cancel("vod-1") == {"ok": False, "status": "cancelled"},
      "повторная отмена законченного прогона ничего не меняет")
check(local.cancel("other") is None, "чужой идентификатор — нет такого прогона")

if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)
print("локальная отмена: мягкая, место освобождается вместе с потоком")
