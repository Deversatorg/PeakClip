"""Отдача собранного интерфейса.

Маршрут ловит все пути, поэтому в app.py его роутер обязан подключаться
последним — иначе он съест и API.
"""
import os

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from api.helpers import _IMMUTABLE, _REVALIDATE
from config import BASE_DIR
from settings import settings

router = APIRouter()


# Интерфейс — React-приложение из ../frontend. В контейнере его собирает
# Dockerfile в /app/dist, локально — `npm run build` в frontend/. Раздаёт его
# маршрут frontend() в самом конце файла: он ловит все пути, поэтому обязан
# стоять после API.
_DIST_DIR = next((os.path.abspath(path) for path in (
    os.path.join(BASE_DIR, "dist"),
    os.path.join(BASE_DIR, "..", "frontend", "dist"),
) if os.path.isfile(os.path.join(path, "index.html"))), None)
if not _DIST_DIR:
    print("WARNING: frontend is not built — run `npm install && npm run build` in frontend/")


_NO_FRONTEND = """<!doctype html><meta charset="utf-8"><title>Peakclip</title>
<p>Интерфейс не собран. Выполните в папке <code>frontend/</code>:
<pre>npm install
npm run build</pre>
<p>или запускайте через Docker — образ собирает интерфейс сам.
Для разработки интерфейса: <code>npm run dev</code> (http://localhost:3000).</p>"""


@router.api_route("/{path:path}", methods=["POST", "PUT", "PATCH", "DELETE"],
                  include_in_schema=False)
def unknown_write(path: str):
    """Несуществующий маршрут — это 404, каким бы методом в него ни постучали.

    Без этого POST на выключенный маршрут лаборатории получал 405: путь-то
    ловит отдача интерфейса, а она объявлена только для GET. Ответ «метод не
    поддерживается» подсказывает, что по этому адресу что-то есть, — а его тут
    нет вовсе.
    """
    raise HTTPException(404, "Not Found")


# HEAD рядом с GET: мониторинг доступности и проверки ссылок спрашивают
# страницу именно им, а без него получали 405, будто сайта нет.
@router.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def frontend(path: str):
    """Файлы собранного интерфейса; любой другой путь — маршрут React (/training, /compare...)."""
    if path == "api" or path.startswith("api/"):
        raise HTTPException(404, "Not Found")
    if settings.database_url and path in {"openapi.json", "docs", "redoc"}:
        raise HTTPException(404, "Not Found")
    if not _DIST_DIR:
        return HTMLResponse(_NO_FRONTEND, status_code=503)
    file = os.path.normpath(os.path.join(_DIST_DIR, path))
    if path and file.startswith(_DIST_DIR + os.sep) and os.path.isfile(file):
        return FileResponse(file, headers=_IMMUTABLE if path.startswith("assets/") else _REVALIDATE)
    return FileResponse(os.path.join(_DIST_DIR, "index.html"), headers=_REVALIDATE)
