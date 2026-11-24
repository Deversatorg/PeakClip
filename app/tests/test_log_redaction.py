"""Токены из писем не попадают в журнал доступа (этап 6.9).

Проверяется на настоящей записи журнала uvicorn: тот же формат, та же
цепочка фильтров, что и в работающем сервере.

    py tests/test_log_redaction.py
"""
import logging
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
from api import logs  # noqa: E402

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


cases = {
    "/reset-password?token=Ab12-SECRET": "/reset-password?token=***",
    "/verify-email?token=SECRET&next=/profile": "/verify-email?token=***&next=/profile",
    "/api/twitch/info?url=https%3A%2F%2Ftwitch.tv%2Fvideos%2F1": "/api/twitch/info?url=***",
    "/api/jobs/42?log_from=10": "/api/jobs/42?log_from=10",
    "/api/runs": "/api/runs",
    "/x?TOKEN=abc": "/x?TOKEN=***",
    "/api/clips/source?clip=https%3A%2F%2Fs3%2Fc.mp4%3FX-Amz-Signature%3Dabc":
        "/api/clips/source?clip=***",
    "/api/clips/subtitles/frame?t=3&clip=https%3A%2F%2Fs3%2Fc.mp4":
        "/api/clips/subtitles/frame?t=3&clip=***",
    "/api/clips/42/versions?clips=5": "/api/clips/42/versions?clips=5",
}
for raw, expected in cases.items():
    got = logs.redact(raw)
    check(got == expected, f"{raw!r} → {got!r}, ожидалось {expected!r}")

# Настоящая запись в формате uvicorn.access и настоящий обработчик.
captured = []


class Collect(logging.Handler):
    def emit(self, record):
        captured.append(record.getMessage())


access = logging.getLogger("uvicorn.access")
access.addHandler(Collect())
access.setLevel(logging.INFO)
logs.install()
logs.install()  # повторная установка не должна вешать фильтр дважды
check(sum(isinstance(item, logs.RedactQuery) for item in access.filters) == 1,
      "фильтр установлен больше одного раза")
access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET",
            "/reset-password?token=VERY-SECRET", "1.1", 200)
check(captured and "VERY-SECRET" not in captured[-1] and "token=***" in captured[-1],
      f"токен дошёл до журнала: {captured[-1:]}")

if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)

print("журнал доступа: токены из писем и ссылки на записи вымарываются")
