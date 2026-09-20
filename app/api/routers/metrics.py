"""Маршрут `/metrics`: то, что раз в минуту забирает Prometheus (7.4 плана).

Кто сюда может попасть:

    внутри стека   Prometheus с ключом из PEAKCLIP_METRICS_TOKEN;
    снаружи        никто: порт API не опубликован, а Caddy на этом пути
                   отвечает 404 (см. Caddyfile).

Ключ обязателен везде, где есть аккаунты. Без него метрики рассказывают
постороннему состав установки и обороты сервиса — это то же самое, от чего
раздел 8.4 плана закрывает подробности `/api/health`. На машине разработчика
(без базы) ключа нет и не требуется: там и сервиса-то нет, есть инструмент.
"""
import hmac

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

from settings import settings

router = APIRouter()

# Формат Prometheus версии 0.0.4 — то, что понимает scrape без настроек.
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _allowed(request: Request) -> bool:
    token = settings.metrics_token
    if token:
        header = request.headers.get("authorization", "")
        prefix = "bearer "
        given = header[len(prefix):] if header.lower().startswith(prefix) else ""
        # Сравнение постоянного времени: иначе ключ подбирается по секундомеру.
        return hmac.compare_digest(given, token)
    # Ключа нет: пускаем только там, где нет и аккаунтов, то есть на машине
    # разработчика. Сервису без ключа метрики не отдаём — забытая настройка
    # должна закрывать дверь, а не открывать её.
    return not settings.database_url


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    if not _allowed(request):
        raise HTTPException(404, "Not found")
    from obs import metrics as collector
    return PlainTextResponse(collector.render(), media_type=CONTENT_TYPE)
