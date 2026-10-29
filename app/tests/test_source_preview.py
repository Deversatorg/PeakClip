"""Shared Redis slots bound metadata probes across API processes."""
import os
import sys
import uuid
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

from fastapi import HTTPException  # noqa: E402
from api import source_preview  # noqa: E402
from jobs import bus  # noqa: E402


def check(condition, message):
    if not condition:
        raise AssertionError(message)


with patch.object(source_preview.settings, "redis_url", "redis://unused"):
    with patch.object(bus, "raw_client", return_value=None):
        try:
            with source_preview.slot():
                raise AssertionError("нет Redis, но слот был выдан")
        except HTTPException as exc:
            check(exc.status_code == 503, "падение Redis должно закрывать проверку")

redis_url = os.environ.get("PEAKCLIP_REDIS_URL", "").strip()
if not redis_url:
    print("Redis-слоты пропущены: PEAKCLIP_REDIS_URL не задан")
    sys.exit(0)

connection = bus.raw_client()
if connection is None:
    print("Redis-слоты пропущены: Redis недоступен")
    sys.exit(0)

prefix = f"test-source-preview:{uuid.uuid4().hex}"
with patch.object(source_preview, "KEY_PREFIX", prefix):
    keys = [f"{prefix}:{number}" for number in range(source_preview.SLOTS)]
    try:
        with source_preview.slot(), source_preview.slot(), source_preview.slot():
            check(all(connection.ttl(key) > 0 for key in keys),
                  "каждый слот должен иметь срок жизни")
            try:
                with source_preview.slot():
                    raise AssertionError("четвёртый слот был выдан")
            except HTTPException as exc:
                check(exc.status_code == 503 and exc.headers.get("Retry-After") == "10",
                      "четвёртый запрос должен получить временный отказ")
        check(not any(connection.exists(key) for key in keys),
              "освобождённые слоты должны исчезнуть сразу")
        with source_preview.slot():
            check(any(connection.exists(key) for key in keys),
                  "после освобождения слот должен снова выдаваться")
        # Если срок старой аренды истёк и слот выдан заново, старый процесс
        # не должен удалить уже чужую аренду при своём завершении.
        with source_preview.slot():
            held = next(key for key in keys if connection.exists(key))
            connection.set(held, "replacement", ex=source_preview.LEASE_SECONDS)
        check(connection.get(held) == b"replacement",
              "старый процесс удалил новую аренду слота")
    finally:
        connection.delete(*keys)

print("предварительные проверки: три общих Redis-слота, отказ при занятости и освобождение")
