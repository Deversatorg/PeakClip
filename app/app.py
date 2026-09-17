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

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(BASE_DIR, "src")
for _p in (BASE_DIR, SRC_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from api.routers import public, spa
from config import OUTPUT_DIR, missing_tools
from settings import settings

app = FastAPI(title="Peakclip")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/files", StaticFiles(directory=OUTPUT_DIR), name="files")

_MISSING = missing_tools()
if _MISSING:
    print("=" * 60)
    print(f"WARNING: missing external tool(s): {', '.join(_MISSING)}")
    print("The pipeline cannot download or inspect video without them.")
    print("=" * 60)

app.include_router(public.router)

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
            reload_excludes=["cache/*", "output/*", "*.pyc", "__pycache__/*", "*.log"],
        )
    else:
        uvicorn.run(app, host="0.0.0.0", port=PORT)
