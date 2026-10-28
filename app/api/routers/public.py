"""Продуктовые маршруты: то, чем пользуется человек с улицы.

Лабораторные маршруты — в соседнем lab.py, и подключаются они отдельно.
"""
import json
import os
import threading
import time
from typing import Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

import asd
import encoder
import footage
import framing
import music_full
import music_trends
import speech
import subtitles as subs
from api.deps import (accounts_enabled, current_user, optional_user, require_admin,
                      spend, verified_user)
from jobs import clip_versions, rerender, store
import sources
from api.helpers import _IMMUTABLE, _url_matches_platform  # noqa: F401 — имя зовут тесты
from api.schemas import (
    ClipAddRequest, ClipReplaceRequest,
    FeedbackRequest, FootageLinkRequest, JobRequest, RerenderFramingRequest,
    RerenderTitleBatchRequest, RerenderTitleRequest, RestoreTitleRequest, VersionRatingRequest,
)
from api.state import store as store_db
from config import OUTPUT_DIR, missing_tools
from obs.failures import strip_paths
from ml_inference import LocalCandidateRanker
from reranker import OllamaClient
from settings import settings
from youtube_analyzer import fetch_youtube_metadata

router = APIRouter()


def _check_version_access(run_id, candidate_id):
    """Лабораторные версии кандидата: рецепты и оценки 0–3 из SQLite.

    Кого пускать, решает require_admin на трёх маршрутах ниже. Без базы он
    пропускает всех: это локальный инструмент одного человека, оценка пишется
    под общим reviewer_id="local-user", и тут всё как было. Поэтому маршруты и
    живут здесь, а не в lab.py: блок оценки в окне клипа нужен локальному
    инструменту и без PEAKCLIP_LAB.

    В режиме сервиса — только администратор. Раньше хватало входа, а
    проверялось лишь, что кандидат есть в SQLite: любой вошедший, зная
    лабораторный run_id чужого прогона (`<vod_id>-<12 hex>`), читал рецепты
    его версий и дописывал оценки под тем же "local-user".

    Владельца (run_id → candidate_runs.job_id → Job.user_id) не сверяем:
    продуктовый интерфейс сюда больше не ходит — оценка беты теперь
    PUT /api/runs/{run}/clips/{key}/rating (jobs/clip_feedback.py), а
    лабораторную шкалу окно клипа у сервиса не рисует. Пустить владельца
    значило бы оставить открытым вход, которым никто не пользуется, и смешать
    оценки разных людей в лабораторной разметке под одним "local-user".
    Отказ — 403 на любой прогон: свой, чужой и несуществующий неразличимы.

    Версии слепого сравнения не отдаются никому — только через его
    review-процесс.
    """
    session = store_db().review_session(run_id)
    if session:
        raise HTTPException(409, "Версии слепого сравнения доступны только через его review-процесс")
    if not any(item['candidate_id'] == candidate_id for item in store_db().run_candidates(run_id)):
        raise HTTPException(404, "Кандидат не найден")


@router.get("/api/runs/{run_id}/candidates/{candidate_id}/versions", dependencies=[Depends(require_admin)])
def stored_clip_versions(run_id: str, candidate_id: str):
    _check_version_access(run_id, candidate_id)
    return {"versions": store_db().clip_versions(run_id, candidate_id)}


@router.post("/api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings", dependencies=[Depends(require_admin)])
def rate_stored_clip_version(run_id: str, candidate_id: str, version_id: str, payload: VersionRatingRequest):
    _check_version_access(run_id, candidate_id)
    try:
        rating_id = store_db().rate_clip_version(run_id, candidate_id, version_id,
            reviewer_id="local-user", **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"rating_id": rating_id, "version_id": version_id}


@router.get("/api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings", dependencies=[Depends(require_admin)])
def stored_clip_ratings(run_id: str, candidate_id: str, version_id: str):
    _check_version_access(run_id, candidate_id)
    return {"ratings": store_db().clip_rating_history(run_id, candidate_id, version_id)}


@router.api_route("/files/{path:path}", methods=["GET", "HEAD"],
                  include_in_schema=False)
def clip_file(path: str, user=Depends(current_user)):
    """Готовые клипы, вертикали, субтитры и график прогона.

    Раньше папку output раздавал StaticFiles без единой проверки: API уже
    требовал входа, а файлы, на которые он ссылается, скачивал кто угодно —
    имена папок предсказуемы (название стрима и vod_id).

    С хранилищем (этап 4) основная выдача — подписанные ссылки, а этот маршрут
    остаётся для локального инструмента и для сервиса без бакета. В режиме
    сервиса он проверяет не только вход, но и владельца папки: ниже.

    HEAD объявлен рядом с GET намеренно: StaticFiles отвечал на него сам, а
    FastAPI, в отличие от него, метод не подставляет — плеер и любой клиент,
    спрашивающий размер файла перед загрузкой, получили бы 405.
    """
    # В режиме сервиса папка результата называется идентификатором задачи
    # (этап 3), поэтому владельца видно по первой части пути. Без этой сверки
    # любой вошедший человек скачивал бы чужие клипы, зная адрес. Чужая и
    # несуществующая папка отвечают одинаково.
    if accounts_enabled():
        # С хранилищем маршрут молчит целиком: все ссылки сервиса подписанные,
        # и рабочая копия прогона на диске — внутреннее дело воркера, а не
        # второй вход к файлам в обход срока хранения и подписи.
        import blobs
        if blobs.enabled():
            raise HTTPException(404, "Файл не найден")
        from jobs.service import owns_folder
        if not owns_folder(path.split("/", 1)[0], user):
            raise HTTPException(404, "Файл не найден")

    target = os.path.normpath(os.path.join(OUTPUT_DIR, *path.split("/")))
    root = os.path.abspath(OUTPUT_DIR)
    # Сравнение с разделителем, а не по префиксу строки: иначе соседняя папка
    # `output-что-нибудь` прошла бы проверку как «внутри output».
    if not os.path.abspath(target).startswith(root + os.sep) or not os.path.isfile(target):
        raise HTTPException(404, "Файл не найден")
    return FileResponse(target)


# --- состояние Ollama для /api/health ------------------------------------------
#
# Проверка Ollama — это сетевой запрос с таймаутом 3 с, и когда Ollama не
# запущен (а в проде он не запускается вовсе, этап 6.2), КАЖДЫЙ /api/health
# ждал эти 3 секунды. Замер: 3–7 с на запрос при том, что всё остальное в
# маршруте укладывается в миллисекунды. Интерфейс спрашивает /api/health при
# каждой загрузке страницы, и столько же ждала кнопка входа.
#
# Поэтому состояние кешируется на OLLAMA_TTL и обновляется в фоне: запрос
# отдаёт последнее известное и не ждёт сеть. Самый первый запрос после старта
# спрашивает сам, но с коротким таймаутом — живой Ollama на той же машине
# отвечает за миллисекунды.
OLLAMA_TTL = 30.0
OLLAMA_FIRST_TIMEOUT = 0.5
_ollama_state = {"value": None, "at": 0.0, "refreshing": False}
_ollama_lock = threading.Lock()


def _refresh_ollama(timeout=3):
    try:
        value = OllamaClient().health(timeout=timeout)
    except Exception:  # noqa: BLE001 — проверка не должна ронять маршрут
        value = None
    with _ollama_lock:
        if value is not None:
            _ollama_state["value"] = value
            _ollama_state["at"] = time.monotonic()
        _ollama_state["refreshing"] = False


def _ollama_status():
    with _ollama_lock:
        value = _ollama_state["value"]
        stale = time.monotonic() - _ollama_state["at"] > OLLAMA_TTL
        start = stale and value is not None and not _ollama_state["refreshing"]
        if start:
            _ollama_state["refreshing"] = True
    if value is None:
        _refresh_ollama(timeout=OLLAMA_FIRST_TIMEOUT)
        with _ollama_lock:
            return _ollama_state["value"]
    if start:
        threading.Thread(target=_refresh_ollama, daemon=True).start()
    return value


@router.get("/api/live", include_in_schema=False)
def live():
    """Процесс жив и отвечает. Для healthcheck контейнера.

    Ни базы, ни Redis, ни сети: моргнувшая база не должна приводить к тому,
    что оркестратор перезапускает здоровый веб-процесс (6.6 плана).
    """
    return {"ok": True}


@router.get("/api/ready", include_in_schema=False)
def ready(response: Response):
    """Готов ли сервис работать: база, очередь, хранилище, воркеры.

    Диагностика для человека, а не повод для перезапуска: 503 значит «что-то
    из нужного не отвечает», и в ответе видно что. Имён машин и адресов здесь
    нет — только да/нет и числа.
    """
    checks = {}

    if settings.database_url:
        try:
            from sqlalchemy import text as sql
            from db import session_factory
            with session_factory()() as db:
                db.execute(sql("SELECT 1"))
            checks["database"] = True
        except Exception:  # noqa: BLE001
            checks["database"] = False

    if settings.redis_url:
        from jobs import bus
        try:
            client = bus.raw_client()
            checks["redis"] = bool(client and client.ping())
        except Exception:  # noqa: BLE001
            checks["redis"] = False
        workers = _live_workers() if checks["redis"] else {}
        checks["workers"] = workers

    import blobs
    if blobs.enabled():
        try:
            blobs.client().head_bucket(Bucket=settings.storage_bucket)
            checks["storage"] = True
        except Exception:  # noqa: BLE001
            checks["storage"] = False

    required = [value for key, value in checks.items() if key != "workers"]
    workers = checks.get("workers")
    # Без воркера очереди `gpu` прогон примут и он будет стоять вечно — это
    # неготовность, а не мелочь.
    if workers is not None:
        required.append(workers.get("gpu", {}).get("count", 0) > 0)
    ok = all(required)
    if not ok:
        response.status_code = 503
    return {"ok": ok, "checks": checks}


def _live_workers():
    """Сколько живых воркеров слушает каждую очередь и что они умеют.

    Не «да/нет», а перечень (7.5 плана). Разница существенная: воркер без
    видеокарты — это работающий воркер, просто в разы медленнее, и без
    распознавания речи он тоже работает — просто отдаёт клипы без субтитров и
    без автоназваний. «Не готов» тут было бы неправдой, а молчание — хуже
    неправды: именно так тихие деградации и остаются незамеченными.
    """
    from jobs import bus
    from jobs.queue import QUEUE_NAME, RENDER_QUEUE
    from rq import Worker
    connection = bus.raw_client()
    caps = bus.worker_caps()
    blank = {"count": 0, "gpu": False, "asr": False, "faces": False, "asd": False,
             "encoders": []}
    summary = {QUEUE_NAME: dict(blank, encoders=[]), RENDER_QUEUE: dict(blank, encoders=[])}
    for worker in Worker.all(connection=connection):
        own = caps.get(worker.name) or {}
        for name in worker.queue_names():
            if name not in summary:
                continue
            line = summary[name]
            line["count"] += 1
            for key, source in (("gpu", "nvenc"), ("asr", "asr"),
                                ("faces", "faces"), ("asd", "asd")):
                line[key] = line[key] or bool(own.get(source))
            encoder_name = own.get("encoder")
            if encoder_name and encoder_name not in line["encoders"]:
                line["encoders"].append(encoder_name)
    return summary


def _sees_internals(user) -> bool:
    """Кому можно показывать устройство установки (8.4 плана).

    Двум: администратору и владельцу машины. Второе — это режим локального
    инструмента, где аккаунтов нет вовсе и «посторонних» не существует: там
    человек сам ставил ffmpeg и сам будет чинить, и прятать от него причину
    было бы издевательством.

    Всем остальным те же поля отвечают да/нет. Постороннему список
    отсутствующих программ, пути к файлам модели и идентификаторы записей,
    на которых она обучалась, не говорят ничего полезного — зато вполне
    описывают, что у нас внутри и куда стучаться.
    """
    if not accounts_enabled():
        return True
    return bool(user is not None and getattr(user, "role", "") == "admin")


@router.get("/api/health")
def health(user=Depends(optional_user)):
    # `asr` is reported separately from `ok`: the pipeline still runs without
    # faster-whisper, it just silently produces no subtitles and no auto-titles
    # (the Docker image skips it unless built with WITH_ASR=true). The page
    # needs to know that up front instead of letting the user tick "burn
    # subtitles" and get a clip with nothing on it.
    # `faces` — по той же причине, что и `asr`: без opencv и модели YuNet режим
    # «Умный 9:16» не падает, а тихо сводится к размытым полям. Человек выбирает
    # умное кадрирование, получает блюр и не понимает почему — это должно быть
    # видно в форме, а не только в журнале прогона.
    # `asd` — третий по счёту и той же природы: без модели распознавания
    # говорящего кадрирование не падает, а работает хуже (замер на 15
    # размеченных клипах: 69% против 61% времени речи с говорящим в кадре).
    # Разница видна только на готовом клипе, поэтому о ней надо сказать заранее.
    missing = missing_tools()
    ollama = _ollama_status()
    model = LocalCandidateRanker().status()
    detailed = _sees_internals(user)
    answer = {
        "ok": not missing, "asr": speech.is_available(),
        # Есть ли в этой сборке лабораторные маршруты. Интерфейс должен узнавать
        # это явно, а не выяснять по 404 на странице обучения: страницы, которой
        # некуда ходить, быть не должно вовсе.
        "lab": settings.lab,
        # Есть ли в этой установке аккаунты. Аккаунты существуют ровно тогда,
        # когда настроена база: без неё хранить пользователей негде, и
        # приложение работает как локальный инструмент на одного человека —
        # тем, чем было раньше. Интерфейс по этому полю решает, показывать ли
        # кнопку входа вообще.
        "auth": bool(settings.database_url),
        # Можно ли войти через Google: заданы ли ключи клиента. Без них кнопки
        # в окне входа нет — она вела бы в отказ.
        "google": settings.google_enabled,
        "faces": framing.faces_available(),
        "asd": asd.available(),
        # Из всего состояния ранкера форме нужны два поля: можно ли выбрать
        # «Умный отбор» и что написать, если нельзя. Остальное — пути к
        # файлам модели, хеш датасета и номера записей, на которых её учили, —
        # это внутренняя кухня, и посторонний человек в ней не участвует.
        # Причина — без путей: «Файл модели не найден: /app/models/…» иначе
        # отдавал бы постороннему ровно то, что здесь обещано не показывать.
        "local_ml": {"available": model.get("available", False),
                     "reason": strip_paths(model.get("reason", ""))},
        "reranker": {"reachable": ollama.get("reachable", False),
                     "model_available": ollama.get("model_available", False)},
    }
    if detailed:
        # Владельцу машины и администратору — всё как было: без причин
        # словами («No module named 'scipy'») чинить нечего.
        answer.update({
            "missing_tools": missing,
            "faces_status": framing.faces_status(),
            "asd_status": asd.status(),
            "asd_problems": asd.problems(),
            "reranker": ollama,
            "local_ml": model,
            "context": {
                "asr_available": speech.is_available(),
                "twitch_clips": "public_graphql",
                "model_modes": model.get("modes", {}),
            },
        })
    return answer


@router.get("/api/youtube/info", dependencies=[Depends(current_user)])
def youtube_info(url: str):
    """Duration + Most-Replayed heatmap for a YouTube video, fetched (and
    cached, see fetch_youtube_metadata) ahead of a run so the 'Sequential'
    mode timeline can be drawn before the user commits to a job."""
    try:
        url = sources.normalize(url, "youtube")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        data = fetch_youtube_metadata(url)
    except Exception as e:
        # Текст yt-dlp бывает с путями к кэшу и файлу cookies — их наружу не надо.
        raise HTTPException(502, f"Не удалось получить данные видео: {strip_paths(e)}")
    return {
        "id": data.get("id"),
        "title": data.get("title"),
        "duration": data.get("duration"),
        "heatmap": data.get("heatmap"),
        # Пусто, если дорожка одна: форма тогда выбор озвучки не показывает.
        "audio_tracks": data.get("audio_tracks") or [],
    }


@router.get("/api/twitch/info", dependencies=[Depends(current_user)])
def twitch_info(url: str):
    """Название и длительность Twitch-записи — до запуска.

    Нужен форме, чтобы сказать «этот стрим — 4 часа, у вас осталось 2 часа 10
    минут» ДО нажатия, а не отказом после (5.5 плана). Отдельный запрос по
    ссылке, а не часть запуска: yt-dlp ходит на площадку, и тормозить из-за
    неё весь POST /api/jobs нельзя. Ответ кешируется на диске — прогон потом
    возьмёт его же, второго похода на площадку не будет.
    """
    try:
        url = sources.normalize(url, "twitch")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    from utils import get_vod_info
    try:
        title, duration = get_vod_info(url)
    except Exception as e:
        raise HTTPException(502, f"Не удалось получить данные записи: {strip_paths(e)}")
    if not duration:
        raise HTTPException(502, "Площадка не отдала длительность записи")
    return {"title": title, "duration": duration}


@router.get("/api/twitch/clip-info", dependencies=[Depends(current_user)])
def twitch_clip_info(url: str):
    """Название, канал и длительность готового Twitch Clip — для формы.

    Тот же разговор, что /api/twitch/info: сколько минут уйдёт, человек видит
    до запуска. Ответ кешируется на диске, и прогон берёт его же.
    """
    try:
        url = sources.normalize(url, "twitch_clip")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    from twitch_clip import TwitchClipError, metadata
    try:
        info = metadata(url)
    except TwitchClipError as exc:
        raise HTTPException(502, str(exc)) from None
    return {"title": info["title"], "duration": info["duration"],
            "channel": info["channel"]}


@router.get("/api/kick/info", dependencies=[Depends(current_user)])
def kick_info(url: str):
    """Validate a completed Kick VOD and return data for the quota preview."""
    try:
        url = sources.normalize(url, "kick")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    from kick_vod import KickSourceError, metadata
    try:
        info = metadata(url)
    except KickSourceError as exc:
        raise HTTPException(502, str(exc)) from None
    return {"title": info["title"], "duration": info["duration"]}


@router.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str, user=Depends(current_user)):
    """Отменить свой прогон.

    Раньше отмена не принимала идентификатор вовсе и гасила единственную
    задачу сервера: любой вошедший человек мог оборвать чужую работу.
    """
    answer = store.cancel(job_id, user)
    if answer is None:
        raise HTTPException(404, "Задача не найдена")
    return answer


@router.delete("/api/jobs/{job_id}/clips/{key}", status_code=204)
def delete_job_clip(job_id: str, key: str, user=Depends(current_user)):
    """Удалить клип из набора прогона — навсегда, вместе с версиями и местом.

    `key` — `uid` клипа, у прогонов до него — имя файла (jobs/clip_files).
    «Отменить» живёт на странице: запрос уходит через 5 секунд после нажатия.
    Подтверждённая почта не нужна: удаление своих файлов не тратит ничего
    общего, в отличие от прогона и перерисовки.
    """
    from jobs.clip_manage import ClipManageError
    try:
        store.delete_clip(job_id, user, key)
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc
    return Response(status_code=204)


def _clip_ops(job_id, user, request, specs):
    """Общее у «дорезать» и «заменить»: только сервис, частота, тариф."""
    if not store.service_mode():
        raise HTTPException(501, {"code": "local_mode",
                                  "message": "Дорезка клипов есть только в режиме сервиса"})
    # Дорезка занимает видеокарту, как перерисовка: тот же часовой счётчик.
    spend(request, user, "clip-ops", settings.renders_per_hour)
    from jobs import extend, quota
    from jobs.clip_manage import ClipManageError
    try:
        return extend.request_ops(job_id, user, specs,
                                  unlimited=quota.unlimited(user, request))
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc
    except quota.QuotaError as exc:
        raise HTTPException(402, exc.payload()) from exc


@router.post("/api/jobs/{job_id}/clips", status_code=202)
def add_job_clips(job_id: str, payload: ClipAddRequest, request: Request,
                  user=Depends(verified_user)):
    """Дорезать клипы к готовому прогону. 202 — операции приняты, режутся в
    очереди; страница следит за ними по полю `extension` прогона."""
    if payload.candidate_id and payload.count != 1:
        raise HTTPException(400, "Выбранный момент — это один клип")
    specs = ([{"op": "add", "candidate_id": payload.candidate_id}] if payload.candidate_id
             else [{"op": "add"} for _ in range(payload.count)])
    return _clip_ops(job_id, user, request, specs)


@router.post("/api/jobs/{job_id}/clips/{key}/replace", status_code=202)
def replace_job_clip(job_id: str, key: str, payload: ClipReplaceRequest, request: Request,
                     user=Depends(verified_user)):
    """Заменить клип другим моментом. Старый остаётся, пока новый не готов."""
    return _clip_ops(job_id, user, request,
                     [{"op": "replace", "target": key, "candidate_id": payload.candidate_id}])


@router.get("/api/jobs/{job_id}/moments")
def job_moments(job_id: str, user=Depends(current_user)):
    """Свободные моменты прогона для панели «Выбрать момент»: время, сила,
    несколько сообщений чата. Без моментов клипов набора, отвергнутых и тех,
    что режутся сейчас (jobs/moment_pool)."""
    from jobs.clip_manage import ClipManageError
    try:
        return store.moments_for(job_id, user)
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc


@router.post("/api/jobs", status_code=202)
def create_job(req: JobRequest, request: Request, user=Depends(verified_user)):
    if req.platform == "kick" and req.mode != "highlights":
        raise HTTPException(400, "Kick поддерживает только завершённые записи с поиском моментов по чату")
    if req.mode == "clip":
        if req.platform != "twitch":
            raise HTTPException(400, "Готовый клип поддерживается только для Twitch")
        # Один клип целиком: число роликов, отбор и пропуск начала/конца
        # записи здесь не значат ничего. Приводятся к одному виду, чтобы
        # тариф и история видели то, что на самом деле будет сделано.
        req = req.model_copy(update={
            "top": 1, "reranker": "off", "comparison_mode": False,
            "ignore_start": 0, "ignore_end": 0, "dynamic_duration": False,
        })
    if req.reranker in ('local_ml', 'local_ml_only'):
        if req.platform not in {'twitch', 'kick'} or req.mode != 'highlights' or req.comparison_mode:
            raise HTTPException(400, 'Локальная ML: только Twitch/Kick highlights, не слепое A/B')
        # Экспериментальная модель — служебная настройка: переключатель DEV
        # виден любому посетителю, а пускает к ней сервер (jobs/quota).
        if req.model_track != 'active':
            from jobs import quota
            if not quota.dev_options(user, request):
                raise HTTPException(403, 'Экспериментальная модель умного отбора доступна '
                                         'только в режиме разработчика')
        from local_ml_output import ready_model
        try:
            ready_model(req.platform, req.model_track)
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        min_pool, max_pool = 2 * req.top, 10 * req.top
        if not (min_pool <= req.candidate_count <= max_pool):
            raise HTTPException(
                400, f"Пул кандидатов для локальной ML должен быть от {min_pool} до "
                     f"{max_pool} (2–10× числа клипов)")
        req = req.model_copy(update={'signal_mode': 'early'})
    elif req.model_track != 'active':
        # Модель есть только у умного отбора. У остальных методов поле ни на
        # что не влияет, и в параметрах прогона его быть не должно: иначе
        # прогон по чату потом читался бы как «отбирала graded v3».
        req = req.model_copy(update={'model_track': 'active'})
    missing = missing_tools()
    if missing:
        raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}. "
                                 f"Пересоберите образ: docker compose up --build")

    idempotency_key = request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")
    redis_client = None
    idempotency_cache_key = None
    if idempotency_key and len(idempotency_key) <= 128 and accounts_enabled():
        from jobs import bus
        redis_client = bus.raw_client()
        if redis_client:
            user_prefix = str(user.id) if user else "anon"
            idempotency_cache_key = f"idempotency:job:{user_prefix}:{idempotency_key}"
            try:
                cached_job_id = redis_client.get(idempotency_cache_key)
                if cached_job_id:
                    return {"job_id": cached_job_id.decode("utf-8") if isinstance(cached_job_id, bytes) else str(cached_job_id)}
            except Exception:
                pass

    # Разобранный и очищенный адрес заменяет присланный. Не «проверили и
    # пошли дальше со старой строкой»: именно расхождение между тем, что
    # проверили, и тем, что использовали, и обходит любую проверку (8.1).
    source_kind = "twitch_clip" if req.mode == "clip" else req.platform
    try:
        req = req.model_copy(update={"url": sources.normalize(req.url, source_kind)})
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    if req.platform in {"twitch", "kick"} and req.candidate_count < req.top:
        raise HTTPException(400, "candidate_count must be at least top")

    # Тариф — отдельно от проверки формы и другим кодом: 422 значит «запрос
    # бессмысленный», 402 — «запрос нормальный, но тариф его не покрывает».
    # Это разные разговоры с человеком (5.4 плана). Ответ — код и числа, а
    # текст собирает интерфейс: «превышен лимит» без чисел — тупик.
    #
    # Режим разработчика (DEV в шапке плюс разрешение сервера) снимает все
    # лимиты тарифа, а остальное оставляет как есть: очередь, историю,
    # хранилище и запись расхода — её воркер пометит как «без счёта».
    unmetered = False
    if accounts_enabled():
        from jobs import quota
        unmetered = quota.unlimited(user, request)
        try:
            quota.check_start(user, req, unlimited=unmetered)
        except quota.QuotaError as exc:
            raise HTTPException(402, exc.payload()) from exc

    # Прогон занимает видеокарту, то есть стоит денег и места в очереди для
    # остальных (8.5 плана). Часовой лимит защищает от перегрузки, минутный — от клик-спама.
    # Считаются только запуски, прошедшие проверку адреса и тарифа: раньше
    # счётчик шёл первым, и человек, подбиравший параметры после отказов
    # тарифа («столько клипов тариф не даёт»), на шестой попытке получал
    # «слишком часто», не запустив ни одного прогона. Повтор с тем же
    # Idempotency-Key выше тоже не считается.
    spend(request, user, "jobs:minute", settings.job_starts_per_minute, window_seconds=60)
    spend(request, user, "jobs", settings.job_starts_per_hour)

    job_id = store.create(req, user, unmetered=unmetered)
    if job_id is None:
        # Локальный режим: прогон на машине один, и второй запуск ждёт первый.
        raise HTTPException(409, "Уже выполняется другой запуск. Дождись его завершения.")

    if idempotency_cache_key and redis_client:
        try:
            redis_client.setex(idempotency_cache_key, 60, job_id)
        except Exception:
            pass

    # 202, а не 200: задача принята, но ещё не сделана. Ответ приходит до того,
    # как воркер вообще её увидел.
    return {"job_id": job_id}


# Открыт намеренно, как и /api/health с /api/title-style. Решение записано
# здесь, а не подразумевается: план этапа 2.6 требовал закрыть всё, кроме
# здоровья, входа, шрифта и страницы.
#
# Эти три маршрута нужны форме запуска ДО входа: она рисуется на главной у
# гостя и обязана честно показывать, какие методы нарезки доступны в этой
# установке и как выглядят заголовки. Данных человека в них нет — только
# состав самой установки. Закрытие дало бы гостю форму, которая врёт про свои
# возможности, ничего при этом не защитив.
#
# Открыт — не значит «рассказывает всё» (8.4 плана): полное состояние ранкера
# содержит пути к файлам, хеш датасета и номера записей, на которых модель
# училась. Это данные лаборатории, и посторонним они не показываются.
@router.get("/api/model/status")
def model_status(request: Request, track: Literal["active", "staged_v3"] = "active",
                 user=Depends(optional_user)):
    status = LocalCandidateRanker(model_track=track).status()
    if _sees_internals(user):
        answer = dict(status)
    else:
        answer = {"available": status.get("available", False),
                  "reason": strip_paths(status.get("reason", ""))}
    if track != "active":
        # Выбрать экспериментальную модель можно не всем, кто видит DEV, —
        # форма спрашивает заранее, чтобы не предлагать то, от чего
        # /api/jobs откажет (тот же замок, jobs/quota.dev_options).
        from jobs import quota
        answer["allowed"] = quota.dev_options(user, request)
    return answer


# Объявлен раньше /api/jobs/{job_id} намеренно: маршруты сверяются по порядку,
# и иначе слово «active» ушло бы туда идентификатором задачи.
@router.get("/api/jobs/active")
def active_job(request: Request):
    """Идущий прогон человека — или {"job": null} (план 2026-10-07).

    По нему главная, открытая заново, возвращается к прогону, который не
    прерывался, а шапка сайта показывает, что нарезка идёт. «Прогона нет» —
    обычный ответ, а не 404. Гость получает тот же пустой ответ, а не 401:
    шапка спрашивает на каждой странице, и отказ сыпался бы в консоль.
    """
    user = optional_user(request)
    if accounts_enabled() and user is None:
        return {"job": None}
    return {"job": store.active_for(user)}


@router.get("/api/jobs/{job_id}")
def job_status(job_id: str, request: Request, log_from: int = 0):
    """Состояние прогона: прогресс, журнал, готовые клипы.

    `log_from` — номер строки журнала, с которой клиент хочет продолжить.
    Раньше в каждый ответ уезжал весь журнал целиком, а опрос идёт раз в 1.2
    секунды: к концу прогона это сотни килобайт на каждый опрос и на каждого
    человека.
    """
    user = optional_user(request)
    if accounts_enabled() and user is None:
        raise HTTPException(401, "Нужно войти")

    state = store.view(job_id, user, log_from)
    if state is None:
        raise HTTPException(404, "Задача не найдена")

    result = state["result"] or {}
    reveal = state["feedback_submitted"]
    comparison = result.get("comparison")
    if comparison:
        comparison = {key: value for key, value in comparison.items() if key != "mapping"}
        if reveal:
            comparison = store_db().comparison(comparison["comparison_id"], reveal=True)

    registry = {}
    for candidate in result.get("candidates", []):
        registry[candidate["candidate_id"]] = candidate
    for candidate in result.get("reranked_all", result.get("reranked", [])):
        registry[candidate["candidate_id"]] = candidate

    public_candidates = {}
    for cid, candidate in registry.items():
        public = {key: candidate.get(key) for key in (
            "candidate_id", "time", "event_seconds", "clip_start", "clip_end",
            "rank_score", "rank_percentile", "coverage", "reaction_share",
        )}
        if reveal:
            public["rerank"] = candidate.get("rerank", {})
            public["lore"] = candidate.get("lore", [])
            public["acoustic"] = candidate.get("acoustic", {})
        public_candidates[cid] = public

    return {
        "status": state["status"],
        "run_id": result.get("run_id"),
        "progress": state["progress"],
        # Журнал приходит кусками, поэтому строк две: что добавилось и сколько
        # всего. Клиент возвращает log_total в следующем запросе как log_from.
        "log_lines": state["log_lines"],
        "log_total": state["log_total"],
        # История версий каждого клипа (исходник, прожиги, перекадрирование)
        # живёт на диске рядом с ним — полоса «Версии» под плеером берёт её
        # отсюда. Папка результата прогона называется его идентификатором.
        "clips": clip_versions.attach(state["clips"], job_id) if state["clips"] else state["clips"],
        "plot_url": state["plot_url"],
        "error": state["error"],
        "run_status": result.get("status"),
        "degradation_reason": result.get("degradation_reason", ""),
        "comparison": comparison,
        "ranking_groups": result.get("ranking_groups"),
        "candidates": public_candidates,
        "feedback_submitted": reveal,
        # Дорезка клипов этого прогона (активная или последняя) — у локального
        # инструмента её не бывает.
        "extension": state.get("extension"),
        "sequential": bool(state.get("sequential")),
        "single_clip": bool(state.get("single_clip")),
        # Время старта и параметры запуска: страница, открытая заново посреди
        # прогона, восстанавливает по ним часы и ожидания без формы.
        "job": state.get("job"),
    }


@router.post("/api/jobs/{job_id}/feedback")
def save_feedback(job_id: str, payload: FeedbackRequest, request: Request):
    user = optional_user(request)
    if accounts_enabled() and user is None:
        raise HTTPException(401, "Нужно войти")

    state = store.view(job_id, user)
    if state is None or not state["result"]:
        raise HTTPException(404, "Задача не найдена")
    comparison = state["result"].get("comparison")
    if not comparison:
        raise HTTPException(409, "Для этого запуска A/B-сравнение не создавалось")
    valid_ids = set(comparison["set_a"]) | set(comparison["set_b"])
    submitted_ids = {rating.candidate_id for rating in payload.ratings}
    if not submitted_ids.issubset(valid_ids):
        raise HTTPException(400, "Оценка содержит неизвестного кандидата")
    if len(submitted_ids) != len(payload.ratings):
        raise HTTPException(400, "Каждый кандидат должен встречаться в оценке один раз")
    if submitted_ids != valid_ids:
        raise HTTPException(
            400,
            "Нужно оценить каждый показанный клип; если не уверены, выберите skip",
        )
    try:
        revealed = store_db().save_feedback(
            comparison["comparison_id"], payload.overall_choice,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc
    store.mark_feedback(job_id, user)
    return {"ok": True, "comparison": revealed}


@router.get("/api/title-style")
def title_style_defaults():
    """Стартовые значения ручек оформления и их границы.

    Интерфейс берёт их отсюда, а не держит свою копию: иначе ползунок обещал бы
    диапазон, которого сервер не примет, а превью стартовало бы не с того
    оформления, которое уйдёт в кадр.
    """
    return {
        "profiles": {key: subs.title_defaults(key) for key in subs.STYLE_IDS},
        "bounds": {name: {"min": low, "max": high}
                   for name, (low, high) in subs.TITLE_STYLE_BOUNDS.items()},
        "positions": list(subs.TITLE_POSITIONS),
        # Кегль в единицах холста: интерфейсу он нужен, чтобы пересчитать превью
        # в доли кадра — так же, как это делает libass при прожиге.
        "base_size": {key: round(subs.STYLES[key]["Fontsize"] * subs.TITLE_SIZE_RATIO)
                      for key in subs.STYLE_IDS},
        "canvas": {"width": subs.CANVAS_W, "height": subs.CANVAS_H},
        "margin_v": subs.TITLE_MARGIN_V,
        "margin_h": subs.TITLE_MARGIN_H,
        # Кегль в ASS — высота win-бокса шрифта, а не размер em. Без этого
        # коэффициента превью рисует заголовок в полтора раза крупнее кадра.
        "em_scale": round(subs.font_em_scale(
            subs.resolve_font(subs.STYLES[subs.DEFAULT_STYLE_ID])[0]), 4),
        # У профилей второго набора свои шрифты, и коэффициент у каждого свой:
        # у Russo One он 0.83 против 0.64 у Montserrat.
        "em_scales": {key: round(subs.font_em_scale(subs.resolve_font(subs.STYLES[key])[0]), 4)
                      for key in subs.STYLE_IDS},
        "plate_pad": {"x": subs.PLATE_PAD_X, "y": subs.PLATE_PAD_Y},
        "color_grade": {
            "defaults": dict(encoder.COLOR_GRADE_DEFAULTS),
            "bounds": {name: {"min": low, "max": high}
                       for name, (low, high) in encoder.COLOR_GRADE_BOUNDS.items()},
        },
    }


def _require_music_trends():
    if not settings.music_trends:
        raise HTTPException(404, "Музыкальный каталог на этом сервере выключен")


@router.get("/api/music/trends")
def music_trends_list():
    """Популярные треки для вкладки «Музыка» в окне клипа (music_trends.py).

    Без входа: это открытый чарт, ответ один на всех и из кэша, пользовательского
    ввода нет — прокси из маршрута не сделать. Звук здесь не отдаётся.

    `burn` — можно ли на этом сервере вшить выбранный трек в клип
    (PEAKCLIP_MUSIC_BURN), `full` — доступен ли полный трек вместо превью
    (PEAKCLIP_MUSIC_FULL). Оба — только для личного просмотра.
    """
    _require_music_trends()
    try:
        return {**music_trends.trends(), "burn": settings.music_burn,
                "full": settings.music_full}
    except music_trends.TrendsUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/api/music/search")
def music_search(q: str, request: Request):
    """Поиск трека для вкладки «Музыка». Запрос уходит только в Deezer (адрес
    зашит в music_trends.py), но это ввод человека — поэтому счётчик частоты."""
    _require_music_trends()
    spend(request, optional_user(request), "music-search", 300)
    try:
        return music_trends.search(q)
    except music_trends.BadQuery as exc:
        raise HTTPException(400, str(exc)) from exc
    except music_trends.TrendsUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/api/music/peaks/{track_id}")
def music_peaks(track_id: str, request: Request):
    """Форма звука превью для дорожки выбора фрагмента — только числа, без звука."""
    _require_music_trends()
    spend(request, optional_user(request), "music-search", 300)
    try:
        return music_trends.peaks(track_id)
    except music_trends.BadQuery as exc:
        raise HTTPException(404, str(exc)) from exc
    except music_trends.TrendsUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/api/music/full/{track_id}")
def music_full_track(track_id: str, request: Request):
    """Полный трек для ленты выбора фрагмента: длина, форма звука и что нашлось.

    Первый запрос трека ищет и качает его — ответ приходит через 5–15 секунд,
    следующие берутся из кэша. Звук отдаёт соседний маршрут. Только при
    PEAKCLIP_MUSIC_FULL; без него интерфейс работает на превью.
    """
    _require_music_trends()
    if not settings.music_full:
        raise HTTPException(404, "Полный трек на этом сервере выключен")
    spend(request, optional_user(request), "music-full", 60)
    try:
        found = music_full.ensure(track_id)
    except music_trends.BadQuery as exc:
        raise HTTPException(404, str(exc)) from exc
    except (music_trends.TrendsUnavailable, music_full.FullUnavailable) as exc:
        raise HTTPException(503, str(exc)) from exc
    return {key: found[key] for key in ("id", "duration", "peaks", "source", "title")}


@router.get("/api/music/audio/{track_id}")
def music_full_audio(track_id: str):
    """Звук полного трека из кэша — для примерки на клипе. Сам ничего не качает:
    файл появляется после `/api/music/full/{id}`."""
    _require_music_trends()
    path = music_full.audio_path(track_id) if settings.music_full else None
    if not path:
        raise HTTPException(404, "Трек не загружен")
    return FileResponse(path, media_type="audio/mp4",
                        headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/music/track/{track_id}")
def music_track(track_id: str, request: Request):
    """Свежая ссылка на превью выбранного трека (старая живёт около суток)."""
    _require_music_trends()
    spend(request, optional_user(request), "music-search", 300)
    try:
        return music_trends.track(track_id)
    except music_trends.BadQuery as exc:
        raise HTTPException(404, str(exc)) from exc
    except music_trends.TrendsUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


# --- вкладка «Вставка»: залипательное видео под клипом или над ним -----------
#
# Каталог и подготовка роликов — src/footage.py, сведение — jobs/rerender.py.
# Пресеты и вставка по ссылке — чужие ролики, они включаются настройками только
# на машине, где клипы режут для себя; загрузка своего файла работает везде.

def _footage_refusal(exc):
    return HTTPException(exc.status, exc.message)


@router.get("/api/footage")
def footage_catalog(user=Depends(current_user)):
    """Что можно поставить во вставку: свои ролики и, если разрешено, пресеты."""
    try:
        owner = footage.owner_of(user)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    # Отрывки для наведения на обложки готовятся в фоне, пока человек смотрит
    # на сетку: первое наведение тогда не ждёт ffmpeg.
    footage.warm_teasers(owner, settings.footage_presets)
    return {"items": footage.catalog(owner, settings.footage_presets),
            "presets": settings.footage_presets, "links": settings.footage_links,
            "upload_mb": settings.footage_upload_mb, "own_limit": footage.OWN_LIMIT}


@router.get("/api/footage/{item_id}/thumb")
def footage_thumb(item_id: str, user=Depends(current_user)):
    path = footage.thumb_path(item_id, footage.owner_of(user), settings.footage_presets)
    if not path:
        raise HTTPException(404, "Обложки нет")
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/footage/{item_id}/preview")
def footage_preview(item_id: str, user=Depends(current_user)):
    """Лёгкая копия ролика для предпросмотра в окне клипа. Сама ничего не
    готовит: файл появляется после `prepare` или загрузки."""
    path = footage.preview_path(item_id, footage.owner_of(user), settings.footage_presets)
    if not path:
        raise HTTPException(404, "Ролик не подготовлен")
    return FileResponse(path, media_type="video/mp4",
                        headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/footage/{item_id}/teaser")
def footage_teaser(item_id: str, user=Depends(current_user)):
    """Немой отрывок на шесть секунд — играет на обложке при наведении."""
    try:
        path = footage.teaser_path(item_id, footage.owner_of(user), settings.footage_presets)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    return FileResponse(path, media_type="video/mp4",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.post("/api/footage/{item_id}/prepare")
def footage_prepare(item_id: str, request: Request, user=Depends(verified_user)):
    """Подготовить рабочую копию и копию для предпросмотра. Пресет в 4K
    готовится до минуты — один раз, дальше ответ приходит с диска."""
    spend(request, user, "footage-prepare", 120)
    try:
        ready = footage.ensure(item_id, footage.owner_of(user), settings.footage_presets)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    return {key: ready[key] for key in ("id", "title", "duration", "has_audio")}


@router.post("/api/footage/upload")
async def footage_upload(request: Request, user=Depends(verified_user)):
    """Загрузить своё видео. Тело запроса и есть файл, название — в заголовке
    X-Footage-Name: разбор multipart потребовал бы новой зависимости в образе.

    Размер считается по пришедшим байтам, а не по заголовку Content-Length:
    заголовку верить нельзя, а диск у сервера один на всех.
    """
    spend(request, user, "footage-upload", 30)
    try:
        owner = footage.owner_of(user)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    limit = settings.footage_upload_mb * 1024 * 1024
    too_big = HTTPException(413, f"Файл больше {settings.footage_upload_mb} МБ")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_big
    path = footage.new_upload_path()
    size = 0
    try:
        with open(path, "wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise too_big
                out.write(chunk)
        if not size:
            raise HTTPException(400, "Файл пустой")
    except BaseException:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    name = unquote(request.headers.get("x-footage-name", ""))
    try:
        return await run_in_threadpool(footage.add_own, owner, path,
                                       os.path.splitext(os.path.basename(name))[0])
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc


@router.post("/api/footage/link")
def footage_link(payload: FootageLinkRequest, request: Request, user=Depends(verified_user)):
    """Своё видео по ссылке YouTube (PEAKCLIP_FOOTAGE_LINKS). Адрес проходит
    ту же проверку, что ссылка на запись для нарезки: хост из списка, и дальше
    идёт разобранный адрес, а не строка из запроса."""
    if not settings.footage_links:
        raise HTTPException(404, "Вставка по ссылке на этом сервере выключена")
    spend(request, user, "footage-link", 20)
    try:
        url = sources.normalize(payload.url, "youtube")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        return footage.add_link(footage.owner_of(user), url)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc


@router.delete("/api/footage/{item_id}")
def footage_delete(item_id: str, user=Depends(current_user)):
    try:
        footage.remove_own(footage.owner_of(user), item_id)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    return {"ok": True}


@router.get("/fonts/subtitle.ttf", include_in_schema=False)
def subtitle_font():
    """Тот самый файл шрифта, которым заголовок вжигается в видео.

    Интерфейс рисует живое превью заголовка, и показывать его другим
    начертанием — значит обещать не то, что получится. Файл отдаётся отсюда, а
    не копируется в frontend/public: копия рано или поздно разойдётся с
    оригиналом, а так их физически один.
    """
    path, _family = subs.resolve_font(subs.STYLES[subs.DEFAULT_STYLE_ID])
    if not path or not os.path.isfile(path):
        raise HTTPException(404, "Шрифт субтитров не найден")
    return FileResponse(path, media_type="font/ttf", headers=_IMMUTABLE)


@router.get("/fonts/subtitle/{face}.ttf", include_in_schema=False)
def subtitle_style_font(face: str):
    """Шрифт конкретного профиля: `marker_box.ttf`, курсив — `editorial_serif-italic.ttf`.

    Превью карточек и заголовка рисуется тем же файлом, что уходит в прожиг.
    Имя проверяется по списку профилей: путь к файлу собирает только
    font_faces, из запроса в него ничего не попадает.
    """
    style_key, _, variant = face.partition("-")
    style = subs.STYLES.get(style_key)
    index = {"": 0, "italic": 1}.get(variant)
    faces = subs.font_faces(style) if style and index is not None else []
    if index is None or index >= len(faces) or not os.path.isfile(faces[index]):
        raise HTTPException(404, "Шрифт субтитров не найден")
    return FileResponse(faces[index], media_type="font/ttf", headers=_IMMUTABLE)


@router.get("/api/clips/source")
def clip_source(clip: str, request: Request,
                target: Literal["horizontal", "vertical"] = "vertical"):
    """Исходник клипа — файл без оформления, на крайний случай.

    «Скачать» в окне клипа отдаёт то, что вшито, а иногда нужен сам момент:
    без субтитров, заголовка, музыки, вставки и цветокора (меню у «Скачать»).
    Это чистый мастер, из которого прожиг и собирает оформление (*.clean.mp4,
    кадр 9:16 — тот, что выбран сейчас). У клипов, нарезанных до чистых
    мастеров, его нет — тогда отдаётся файл сразу после нарезки (версия v1).

    Хранилище в сервисе держит только главные файлы версий, а мастер лежит на
    диске рядом с клипом: поэтому файл отдаётся отсюда, после той же проверки
    владельца, что у прожига.
    """
    user = optional_user(request)
    if accounts_enabled() and user is None:
        raise HTTPException(401, "Нужно войти")
    try:
        clip_file = rerender._find_clip(clip, user)
    except rerender.RerenderError as exc:
        raise HTTPException(exc.status, exc.message) from exc

    folder = os.path.dirname(clip_file)
    cb = clip_versions.clean_base_of(clip_file)
    clean = f"{cb}_vertical.clean.mp4" if target == "vertical" else f"{cb}.clean.mp4"
    first = clip_versions.version_names(cb, "v1")[target]
    for name in (clean, first):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return FileResponse(path, media_type="video/mp4",
                                filename=f"{cb}{'_vertical' if target == 'vertical' else ''}.source.mp4")
    raise HTTPException(404, {"code": "no_source", "message": "Исходника у этого клипа нет"})


@router.get("/api/clips/subtitles")
def clip_subtitles(clip: str, request: Request,
                   style: str = subs.DEFAULT_STYLE_ID,
                   target: Literal["horizontal", "vertical"] = "vertical",
                   position: Literal["auto", "bottom", "middle", "top"] = "auto"):
    """Субтитры клипа выбранным стилем — для живого предпросмотра (план 2026-10-07).

    Собираются из слов клипа (words.json) той же функцией, что и для прожига
    (subtitles.subtitles_ass), под геометрию выбранной версии клипа. Браузер
    рисует их libass-ом в WebAssembly поверх играющего клипа, поэтому то, что
    человек видит, совпадает с тем, что ляжет в кадр. Смена стиля — новый
    запрос (миллисекунды), а не рендер.

    `fonts` — файлы шрифта профиля: libass в браузере, как и ffmpeg с
    fontsdir, ищет начертание среди переданных ему файлов.

    404 — клипа нет, он чужой или у него нет слов (нарезан до переноса
    субтитров): у таких клипов предпросмотра нет, и это не ошибка.
    """
    user = optional_user(request)
    if accounts_enabled() and user is None:
        raise HTTPException(401, "Нужно войти")
    if style not in subs.STYLES:
        raise HTTPException(422, "Неизвестный стиль субтитров")
    try:
        clip_file = rerender._find_clip(clip, user)
    except rerender.RerenderError as exc:
        raise HTTPException(exc.status, exc.message) from exc

    base = os.path.splitext(os.path.basename(clip_file))[0]
    for suffix in (".clean", "_vertical"):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
    doc = subs.load_words(os.path.join(os.path.dirname(clip_file), base + ".words.json"))
    if doc is None:
        raise HTTPException(404, {"code": "no_words",
                                  "message": "У этого клипа нет слов для субтитров"})

    ass = subs.subtitles_ass(doc, style, target, position)
    faces = subs.font_faces(subs.STYLES[style])
    fonts = [f"/fonts/subtitle/{style}{'' if i == 0 else '-italic'}.ttf"
             for i in range(min(len(faces), 2))]
    body = {"style": style, "target": target, "position": position, "ass": ass, "fonts": fonts,
            "words": len(doc.get("words") or [])}
    # Ответ меняется, только если поменялись слова или код стилей: ETag по
    # самому тексту отдаёт повторный выбор стиля из кэша браузера.
    import hashlib
    tag = '"' + hashlib.sha1(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()[:20] + '"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    return JSONResponse(body, headers={"ETag": tag, "Cache-Control": "private, no-cache"})


def _render_in_queue():
    """Прожигать в очереди или на месте.

    Очередь есть только у сервиса: локальный инструмент прожигает, как прежде,
    в своём процессе — там человек один, и ждёт он ровно свою кнопку.
    """
    if not accounts_enabled():
        return False
    from jobs import queue
    return queue.available()


def _refuse_parallel_render(item, user):
    """Вторая перерисовка того же клипа, пока первая ждёт или идёт, — 409.

    Воркеров перерисовки два (render-worker и общий), и они взяли бы обе
    задачи одновременно: обе пишут главные файлы клипа и манифест его версий
    по принципу «прочитал — записал», и одна из версий пропадала. Так бывает,
    например, когда перекадрирование ещё в очереди, а человек жмёт «Вшить».
    """
    from jobs import clip_versions, queue
    from jobs.rerender import relative_clip_path
    folder, _, name = relative_clip_path(str(item.get("clip_url") or "")).partition("/")
    if not folder or not name:
        return
    names = set(clip_versions.main_names(clip_versions.clean_base_of(name)).values())
    if queue.render_touches(folder, names, user.id):
        raise HTTPException(409, "Клип уже перерисовывается — дождитесь конца и повторите")


@router.post("/api/clips/rerender-title", dependencies=[Depends(verified_user)])
def rerender_clip_title(payload: RerenderTitleRequest, request: Request, response: Response):
    """Перерисовать заголовок клипа. Сам прожиг — в jobs/rerender.py.

    В сервисе ответ — 202 и `render_id`: интерфейс опрашивает
    `GET /api/renders/{id}`. Пустое название и чужой клип отклоняются сразу,
    до очереди: ждать отказа через опрос незачем.
    """
    user = optional_user(request)
    spend(request, user, "render", settings.renders_per_hour)
    item = payload.model_dump()
    try:
        rerender.locate(item, user)
        if _render_in_queue():
            from jobs import queue
            _refuse_parallel_render(item, user)
            response.status_code = 202
            return {"render_id": queue.enqueue_render([item], user.id)}
        return rerender.burn(item, user)
    except rerender.RerenderError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@router.post("/api/clips/restore-title", dependencies=[Depends(verified_user)])
def restore_clip_title(payload: RestoreTitleRequest, request: Request):
    """Вернуть клип к виду до первого прожига заголовка.

    Без очереди даже в сервисе: возврат — это переименование файлов на диске
    (и выгрузка версии в хранилище), без ffmpeg, так что ждать нечего.
    """
    user = optional_user(request)
    try:
        return rerender.restore(payload.model_dump(), user)
    except rerender.RerenderError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@router.post("/api/clips/rerender-title-batch", dependencies=[Depends(verified_user)])
def rerender_clip_title_batch(payload: RerenderTitleBatchRequest, request: Request,
                              response: Response):
    """Пакетное вшивание заголовков: одна задача очереди на всю пачку."""
    user = optional_user(request)
    # У пачки свой счётчик и он строже: одна такая кнопка прожигает все клипы
    # прогона разом, то есть стоит как десяток одиночных.
    spend(request, user, "render-batch", max(1, settings.renders_per_hour // 10))
    items = [item.model_dump() for item in payload.items]
    if items and _render_in_queue():
        from jobs import queue
        response.status_code = 202
        return {"render_id": queue.enqueue_render(items, user.id)}
    return {"ok": True, "results": [rerender.attempt(item, user) for item in items]}


@router.post("/api/clips/rerender-framing", dependencies=[Depends(verified_user)])
def rerender_clip_framing(payload: RerenderFramingRequest, request: Request, response: Response):
    """Перекадрировать клип: ручная рамка, ASD, smart, blur, layout и сохранение новой версии."""
    user = optional_user(request)
    spend(request, user, "render", settings.renders_per_hour)
    item = payload.model_dump()
    try:
        from jobs import rerender_framing
        rerender_framing.locate_and_validate(item, user)
        if _render_in_queue():
            from jobs import queue
            _refuse_parallel_render(item, user)
            response.status_code = 202
            return {"render_id": queue.enqueue_framing_render(item, user.id)}
        return rerender_framing.render_framing(item, user)
    except rerender_framing.RerenderError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@router.post("/api/clips/switch-version", dependencies=[Depends(verified_user)])
def switch_clip_version(payload: dict, request: Request):
    """Переключить активное видео клипа на ранее сохранённую версию."""
    user = optional_user(request)
    try:
        from jobs import rerender_framing
        return rerender_framing.switch_version(payload, user)
    except rerender_framing.RerenderError as exc:
        raise HTTPException(exc.status, exc.message) from exc
