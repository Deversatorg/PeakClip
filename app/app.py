"""Веб-приложение Peakclip: вставил ссылку, посмотрел на прогресс, забрал клипы.

Здесь осталась только сборка: создать приложение, подключить маршруты, отдать
файлы. Сами маршруты лежат в пакете api/ и разделены на две части:

    api/routers/public.py   продукт: то, чем пользуется человек
    api/routers/lab.py      инструменты разработки: обучение, слепые сравнения
    api/routers/spa.py      отдача собранного интерфейса

Лабораторная часть подключается только при PEAKCLIP_LAB=true. В публичной
сборке её маршрутов в приложении нет вообще — это не проверка прав, а их
отсутствие как таковое.

One job runs at a time (this is a Phase 0 local tool, not a multi-user
service) — a second submission is rejected with a clear message rather than
silently corrupting output, the same failure mode the CLI's run-lock guards
against.
"""
import os
import sys
import contextlib
import threading
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(BASE_DIR, "src")
for _p in (BASE_DIR, SRC_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routers import account, auth, metrics, public, spa
from config import missing_tools
from settings import settings


@contextlib.asynccontextmanager
async def _lifespan(_app):
    """Прогреть /api/health в фоне, как только сервер поднялся.

    Первый вызов догружает распознавание речи, детектор лиц и спрашивает
    Ollama — замер: 8 с, повторные — десятки миллисекунд. Без прогрева эти
    8 секунд ждал бы первый посетитель после каждого выката, глядя на
    страницу без кнопки входа. В фоне — чтобы не задерживать сам старт.
    """
    def run():
        try:
            public.health()
        except Exception as exc:  # noqa: BLE001 — прогрев не должен ронять старт
            print(f"Прогрев /api/health не удался ({exc})", flush=True)

    threading.Thread(target=run, daemon=True, name="warm-up").start()
    # Журнал настраивается здесь, а не при импорте, по той же причине, по
    # которой ниже ставится фильтр: uvicorn поднимает свои обработчики при
    # старте и снёс бы настройку, сделанную раньше.
    from obs import journal
    journal.configure("api")
    # Токены из писем не должны оседать в журнале доступа (api/logs.py).
    from api import logs
    logs.install()
    yield


# The interactive API schema exposes the pilot's internal routes. Keep it for
# the local tool, but do not publish it with the account-backed service.
app = FastAPI(
    title="Peakclip",
    lifespan=_lifespan,
    openapi_url=None if settings.database_url else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Сессия живёт в куках, а куки браузер отправляет и с чужой страницы. Проверка
# Origin — это и есть защита от подделки межсайтовых запросов, вместе с
# SameSite=Lax у самой куки. Запросы без Origin пропускаются: их шлют curl и
# сам интерфейс при переходе по ссылке, а браузер межсайтовый POST без Origin
# не отправляет.
#
# Проверка безусловная. Раньше она пропускала всё, пока в списке CORS стояла
# звёздочка, — то есть ровно в конфигурации по умолчанию не работала вовсе.
# Звёздочка теперь влияет только на заголовки CORS, а сервису с аккаунтами она
# и вовсе запрещена (см. settings.service_problems).
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _allowed_origins(request: Request) -> set[str]:
    listed = {origin.rstrip("/") for origin in settings.cors_origins if origin != "*"}
    # Свой же адрес разрешён всегда: интерфейс раздаётся с него, и запрещать
    # ему обращаться к собственному API было бы странно.
    return listed | {settings.base_url.rstrip("/"), str(request.base_url).rstrip("/")}


@app.middleware("http")
async def check_origin(request: Request, call_next):
    if request.method not in _SAFE_METHODS:
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") not in _allowed_origins(request):
            return JSONResponse({"detail": "Запрос с чужого адреса"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def tag_request(request: Request, call_next):
    """Пометить запрос, чтобы его записи в журнале нашлись одним поиском.

    Идентификатор берётся у обратного прокси, если он его выдал, и только
    иначе выдумывается свой: так одна и та же строка связывает запись Caddy и
    записи приложения. Ответу он тоже возвращается — человек, приславший
    жалобу со скриншотом, приносит с ней и ключ к своему случаю.
    """
    from obs import journal
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    journal.clear()
    journal.bind(request_id=request_id)
    response = await call_next(request)
    # Keep the browser cookie's expiry aligned with the server-side sliding
    # session. optional_user marks only sessions that crossed RENEW_AFTER, so
    # frequently polled endpoints do not emit a Set-Cookie on every request.
    refreshed_token = getattr(request.state, "session_cookie_refresh", None)
    if refreshed_token:
        from auth import sessions
        cookie_prefix = f"{sessions.COOKIE_NAME}=".encode("ascii")
        # Logout and account deletion can clear the cookie in the endpoint.
        # Their explicit Set-Cookie must win over an earlier renewal decision.
        replaced = any(name.lower() == b"set-cookie" and value.lstrip().startswith(cookie_prefix)
                       for name, value in response.raw_headers)
        if not replaced:
            sessions.set_cookie(
                response, refreshed_token,
                remember_me=getattr(request.state, "session_cookie_remember_me", True),
            )
    response.headers["X-Request-Id"] = request_id
    return response

# Готовые клипы раздаёт маршрут в api/routers/public.py, а не StaticFiles.
# Монтирование отдавало всю папку output кому угодно: маршруты API уже
# требовали входа, а файлы, на которые они ссылаются, — нет.

_MISSING = missing_tools()
if _MISSING:
    print("=" * 60)
    print(f"WARNING: missing external tool(s): {', '.join(_MISSING)}")
    print("The pipeline cannot download or inspect video without them.")
    print("=" * 60)

# Аккаунты существуют ровно тогда, когда настроена база. Без неё приложение
# остаётся локальным инструментом на одного человека — тем, чем было: маршруты
# открыты, входить некому и незачем. Об этом надо сказать вслух, иначе сервис,
# случайно поднятый без PEAKCLIP_DATABASE_URL, окажется открытым наружу.
_problems = settings.service_problems()
if _problems:
    print("=" * 60)
    print("Сервис не поднят: небезопасная конфигурация.")
    for _problem in _problems:
        print(f"  - {_problem}")
    print("=" * 60)
    raise SystemExit(1)

if settings.database_url:
    # Сервис с аккаунтами проверен до подключения маршрутов.
    for _warning in settings.service_warnings():
        print(f"ВНИМАНИЕ: {_warning}")

    app.include_router(auth.router)
    # История прогонов, ссылки на файлы, занятое место. Существует только у
    # сервиса: без базы нет ни владельцев, ни истории.
    app.include_router(account.router)
else:
    print("=" * 60)
    print("PEAKCLIP_DATABASE_URL не задан: аккаунтов нет, API открыт.")
    print("Это режим локального инструмента. Для сервиса задайте адрес базы.")
    print("=" * 60)

app.include_router(public.router)
# Метрики для Prometheus. Маршрут закрыт ключом и не виден снаружи (Caddy
# отвечает на этом пути 404), но подключён всегда: наблюдаемость не должна
# зависеть от того, вспомнили ли про неё при сборке.
app.include_router(metrics.router)


# Лаборатория — по флагу. Импорт тоже под флагом: в публичной сборке модуль не
# загружается, а не просто остаётся без маршрутов.
if settings.lab:
    from api.routers import lab
    app.include_router(lab.router)
    # Тесты лаборатории зовут обработчики напрямую, как функции.
    from api.routers.lab import (  # noqa: E402,F401
        create_training_job, save_training_annotations, save_training_labels,
        training_job_status, training_stats,
        _review_public_payload, _training_public_vod, _v3_validation_public_payload,
    )

# Интерфейс ловит все пути, поэтому подключается последним: стоя перед API, он
# съел бы и его.
app.include_router(spa.router)

# Дальше — имена для тестов: они импортируют app как модуль и зовут формы
# запросов и обработчики по коротким именам.
#
# Состояние прогонов здесь НЕ реэкспортируется, и это не забывчивость. Словарь,
# отданный по ссылке, работает ровно до первой подмены: тест, подставивший
# вместо него свой, поменял бы имя только здесь, а маршрут продолжил бы писать в
# старый объект — и проверка смотрела бы не туда, ничего не заметив. Состояние
# берут из api.state, у него один владелец.
from api.schemas import (  # noqa: E402,F401
    CandidateFeedback, ColorGrade, FeedbackRequest, JobRequest, ModelComparisonRequest,
    RerenderTitleRequest, TitleStyle, TrainingAnnotationsRequest,
    TrainingJobRequest, TrainingLabelsRequest,
)
from api.helpers import _attach_urls, _measure_title_box  # noqa: E402,F401
# Папка результатов: само приложение её больше не трогает (файлы раздаёт
# маршрут в public.py), но тесты зовут её по короткому имени.
from config import OUTPUT_DIR  # noqa: E402,F401
from api.routers.public import (  # noqa: E402,F401
    create_job, health, job_status, model_status, rerender_clip_title,
    rerender_clip_title_batch, save_feedback, title_style_defaults,
)

PORT = settings.port

if __name__ == "__main__":
    import uvicorn
    print(f"Peakclip UI: http://localhost:{PORT}")
    if settings.reload:
        uvicorn.run(
            "app:app",
            host="0.0.0.0",
            port=PORT,
            reload=True,
            reload_dirs=[BASE_DIR, SRC_DIR, os.path.join(BASE_DIR, "api")],
            # dist — собранный интерфейс, а не код сервера. Он лежит внутри
            # /app (в контейнере примонтирован), и без этой строки каждая
            # пересборка интерфейса роняла сервер на десятки секунд: старт
            # тянет torch и модели. В это окно страница не открывается вовсе —
            # человек видит пустой экран и думает, что сломан сайт.
            reload_excludes=["cache/*", "output/*", "dist/*", "bin/*",
                             "*.pyc", "__pycache__/*", "*.log"],
        )
    else:
        uvicorn.run(app, host="0.0.0.0", port=PORT)
