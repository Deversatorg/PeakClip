"""Продуктовые маршруты: то, чем пользуется человек с улицы.

Лабораторные маршруты — в соседнем lab.py, и подключаются они отдельно.
"""
import asyncio
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from redis.exceptions import LockError

import asd
import encoder
import footage
import framing
import music_full
import music_trends
import speech
import subtitles as subs
from api.deps import (accounts_enabled, current_user, optional_user,
                      spend, verified_user)
from api.footage_slots import capacity as footage_capacity, encode_slot as footage_encode_slot, live_owner_slot
from api.footage_slots import UPLOAD_ENCODE_WAIT, upload_capacity as footage_upload_capacity
from jobs import clip_versions, output_budget, rerender, store
from obs import failures
import sources
from api.helpers import _IMMUTABLE, _url_matches_platform  # noqa: F401 — имя зовут тесты
from api.schemas import (
    ClipAddRequest, ClipReplaceRequest,
    FeedbackRequest, FootageLinkRequest, JobRequest, RerenderFramingRequest,
    RerenderTitleBatchRequest, RerenderTitleRequest, RestoreTitleRequest, VersionRatingRequest,
)
from api.state import store as store_db
from api.source_preview import slot as source_preview_slot
from api import subtitle_frame
from config import OUTPUT_DIR, missing_tools
from obs.failures import strip_paths
from disk_capacity import DiskCapacityError, require_free_disk
from ml_inference import LocalCandidateRanker
from reranker import OllamaClient
from settings import settings
from youtube_analyzer import fetch_youtube_metadata

router = APIRouter()


def _render_http_error(exc):
    """Preserve the refusal code without exposing an encoder or storage path."""
    return HTTPException(exc.status, failures.describe(exc)["human"])


def _require_pilot_open():
    """Reject new work while preserving history, downloads and cancellation."""
    if settings.pilot_paused:
        raise HTTPException(503, "pilot_paused")
    try:
        require_free_disk()
    except DiskCapacityError as exc:
        raise HTTPException(503, exc.code, headers={"Retry-After": "300"}) from exc


def _require_output_admission(user, db=None):
    """Avoid starting GPU work for an account already at its storage limit."""
    if not accounts_enabled():
        return
    try:
        output_budget.require_admission(user.id, db=db)
    except output_budget.OutputBudgetExceeded as exc:
        raise HTTPException(402, {"code": "storage_exhausted",
                                  "usedBytes": exc.used, "limitBytes": exc.limit}) from exc


@router.get("/api/auth/legal")
def legal_status():
    """Expose only fully published legal URLs; never leak partial drafts."""
    if not settings.legal_published:
        return {"published": False, "termsVersion": None,
                "termsUrl": None, "privacyUrl": None}
    return {"published": True,
            "termsVersion": settings.legal_terms_version,
            "termsUrl": settings.legal_terms_url,
            "privacyUrl": settings.legal_privacy_url}


def _check_version_access(run_id, candidate_id):
    """Лабораторные версии кандидата: рецепты и оценки 0–3 из SQLite.

    У общей SQLite нет владельца. В сервисном режиме скрываем маршрут даже
    от администратора: оценки продукта идут через owner-scoped clip rating.
    Локальный инструмент одного человека сохраняет лабораторный доступ.
    """
    if accounts_enabled():
        raise HTTPException(404, "Кандидат не найден")
    session = store_db().review_session(run_id)
    if session:
        raise HTTPException(409, "Версии слепого сравнения доступны только через его review-процесс")
    if not any(item['candidate_id'] == candidate_id for item in store_db().run_candidates(run_id)):
        raise HTTPException(404, "Кандидат не найден")


@router.get("/api/runs/{run_id}/candidates/{candidate_id}/versions", dependencies=[Depends(current_user)])
def stored_clip_versions(run_id: str, candidate_id: str):
    _check_version_access(run_id, candidate_id)
    return {"versions": store_db().clip_versions(run_id, candidate_id)}


@router.post("/api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings", dependencies=[Depends(current_user)])
def rate_stored_clip_version(run_id: str, candidate_id: str, version_id: str, payload: VersionRatingRequest):
    _check_version_access(run_id, candidate_id)
    try:
        rating_id = store_db().rate_clip_version(run_id, candidate_id, version_id,
            reviewer_id="local-user", **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"rating_id": rating_id, "version_id": version_id}


@router.get("/api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings", dependencies=[Depends(current_user)])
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

    from jobs.file_access import output_file
    target = output_file(path, expected_folder=path.split("/", 1)[0]
                         if accounts_enabled() else None)
    if target is None or not os.path.isfile(target):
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
_OLLAMA_UNAVAILABLE = {"provider": "ollama", "reachable": False,
                       "model_available": False, "embedding_model_available": False}
_ollama_lock = threading.Lock()


def _refresh_ollama(timeout=3):
    try:
        value = OllamaClient().health(timeout=timeout)
    except Exception:  # noqa: BLE001 — проверка не должна ронять маршрут
        value = None
    with _ollama_lock:
        if value is not None:
            _ollama_state["value"] = value
        # Cache even an unexpected failure. Otherwise every public /health
        # request retries the network probe while Ollama is unavailable.
        _ollama_state["at"] = time.monotonic()
        _ollama_state["refreshing"] = False


def _ollama_status():
    with _ollama_lock:
        value = _ollama_state["value"]
        stale = time.monotonic() - _ollama_state["at"] > OLLAMA_TTL
        start = stale and not _ollama_state["refreshing"]
        if start:
            _ollama_state["refreshing"] = True
    if not start:
        return value or _OLLAMA_UNAVAILABLE
    if value is None:
        _refresh_ollama(timeout=OLLAMA_FIRST_TIMEOUT)
        with _ollama_lock:
            return _ollama_state["value"] or _OLLAMA_UNAVAILABLE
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
    diagnostics = {}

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
            checks["storage"] = blobs.probe_write_delete()
            if not checks["storage"]:
                diagnostics["storage"] = (
                    blobs.readiness_diagnostic() or "storage_probe_failed")
        except blobs.StorageReadinessError as exc:
            checks["storage"] = False
            diagnostics["storage"] = exc.code
        except Exception:  # noqa: BLE001 — keep provider details out of public readiness
            checks["storage"] = False
            diagnostics["storage"] = "storage_probe_failed"

    try:
        require_free_disk()
        checks["disk"] = True
    except DiskCapacityError:
        checks["disk"] = False

    required = [value for key, value in checks.items() if key != "workers"]
    workers = checks.get("workers")
    # Без воркера очереди `gpu` прогон примут и он будет стоять вечно — это
    # неготовность, а не мелочь.
    if workers is not None:
        required.append(workers.get("gpu", {}).get("count", 0) > 0)
    ok = all(required)
    if not ok:
        response.status_code = 503
    return {"ok": ok, "checks": checks, "diagnostics": diagnostics}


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


def _public_model_reason(reason: str) -> str:
    # Missing model files are an operator problem; their absolute paths must
    # not travel to the guest UI or an invited account in an error response.
    if reason.startswith(("Файл модели не найден:",
                          "Препроцессор модели не найден:")):
        return "Файлы модели недоступны на сервере. Повторите позже."
    return reason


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
        "pilotPaused": settings.pilot_paused,
        "stream": bool(settings.stream and accounts_enabled()),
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
                     "reason": _public_model_reason(model.get("reason", ""))},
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


@router.get("/api/youtube/info")
def youtube_info(url: str, request: Request, user=Depends(verified_user)):
    """Duration + Most-Replayed heatmap for a YouTube video, fetched (and
    cached, see fetch_youtube_metadata) ahead of a run so the 'Sequential'
    mode timeline can be drawn before the user commits to a job."""
    spend(request, user, "source-info:minute", 5, window_seconds=60)
    spend(request, user, "source-info", 30)
    try:
        url = sources.normalize(url, "youtube")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    with source_preview_slot():
        try:
            data = fetch_youtube_metadata(url)
        except Exception as exc:
            raise HTTPException(502, "Не удалось получить данные видео. Проверьте ссылку или повторите позже") from exc
    return {
        "id": data.get("id"),
        "title": data.get("title"),
        "duration": data.get("duration"),
        "heatmap": data.get("heatmap"),
        # Пусто, если дорожка одна: форма тогда выбор озвучки не показывает.
        "audio_tracks": data.get("audio_tracks") or [],
    }


@router.get("/api/twitch/info")
def twitch_info(url: str, request: Request, user=Depends(verified_user)):
    """Название и длительность Twitch-записи — до запуска.

    Нужен форме, чтобы сказать «этот стрим — 4 часа, у вас осталось 2 часа 10
    минут» ДО нажатия, а не отказом после (5.5 плана). Отдельный запрос по
    ссылке, а не часть запуска: yt-dlp ходит на площадку, и тормозить из-за
    неё весь POST /api/jobs нельзя. Ответ кешируется на диске — прогон потом
    возьмёт его же, второго похода на площадку не будет.
    """
    spend(request, user, "source-info:minute", 5, window_seconds=60)
    spend(request, user, "source-info", 30)
    try:
        url = sources.normalize(url, "twitch")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    from utils import get_vod_info
    with source_preview_slot():
        try:
            title, duration = get_vod_info(url)
        except Exception as exc:
            raise HTTPException(502, "Не удалось получить данные записи. Проверьте ссылку или повторите позже") from exc
    if not duration:
        raise HTTPException(502, "Площадка не отдала длительность записи")
    return {"title": title, "duration": duration}


@router.get("/api/twitch/clip-info")
def twitch_clip_info(url: str, request: Request, user=Depends(verified_user)):
    """Название, канал и длительность готового Twitch Clip — для формы.

    Тот же разговор, что /api/twitch/info: сколько минут уйдёт, человек видит
    до запуска. Ответ кешируется на диске, и прогон берёт его же.
    """
    spend(request, user, "source-info:minute", 5, window_seconds=60)
    spend(request, user, "source-info", 30)
    try:
        url = sources.normalize(url, "twitch_clip")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    from twitch_clip import TwitchClipError, metadata
    with source_preview_slot():
        try:
            info = metadata(url)
        except TwitchClipError as exc:
            raise HTTPException(502, "Не удалось получить данные клипа Twitch. Повторите позже") from exc
    return {"title": info["title"], "duration": info["duration"],
            "channel": info["channel"]}


@router.get("/api/kick/info")
def kick_info(url: str, request: Request, user=Depends(verified_user)):
    """Validate a completed Kick VOD and return data for the quota preview."""
    spend(request, user, "source-info:minute", 5, window_seconds=60)
    spend(request, user, "source-info", 30)
    try:
        url = sources.normalize(url, "kick")
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from None
    from kick_vod import KickSourceError, metadata
    with source_preview_slot():
        try:
            info = metadata(url)
        except KickSourceError as exc:
            raise HTTPException(502, str(exc)) from None
        except Exception as exc:
            raise HTTPException(502, "Не удалось получить данные записи Kick. Повторите позже") from exc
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
    from jobs import extend, quota
    from jobs.clip_manage import ClipManageError
    raw_key = (request.headers.get("Idempotency-Key")
               or request.headers.get("X-Idempotency-Key"))
    try:
        idempotency = extend.idempotency_for(job_id, specs, raw_key) if raw_key is not None else None
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc
    try:
        replay = extend.lookup_request(user.id, idempotency, job_id)
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc
    if replay is not None:
        replay.pop("_idempotent_replay", None)
        return replay
    _require_pilot_open()
    _require_output_admission(user)
    # Дорезка занимает видеокарту, как перерисовка: тот же часовой счётчик.
    rate_token = spend(request, user, "clip-ops", settings.renders_per_hour)
    try:
        outcome = extend.request_ops(job_id, user, specs,
                                     unlimited=quota.unlimited(user, request),
                                     idempotency=idempotency)
        replayed = bool(outcome.pop("_idempotent_replay", False))
        if replayed:
            from auth import ratelimit
            ratelimit.refund(*rate_token)
        return outcome
    except ClipManageError as exc:
        from auth import ratelimit
        ratelimit.refund(*rate_token)
        raise HTTPException(exc.status, exc.payload()) from exc
    except quota.QuotaError as exc:
        from auth import ratelimit
        ratelimit.refund(*rate_token)
        raise HTTPException(402, exc.payload()) from exc
    except Exception:
        from auth import ratelimit
        ratelimit.refund(*rate_token)
        raise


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
    idempotency_key = request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")
    if req.source_stream_job_id is not None and (
            req.mode != "highlights" or req.platform not in ("twitch", "kick") or not store.service_mode()):
        raise HTTPException(422, "invalid_stream_archive")
    if req.mode == "stream":
        if not store.service_mode():
            raise HTTPException(501, "stream_requires_service")
        if not settings.stream:
            raise HTTPException(404, "stream_unavailable")
        if user is None or user.role != "admin":
            raise HTTPException(403, "stream_admin_required")
        try:
            channel_url = sources.normalize_stream(req.url, req.platform)
        except sources.SourceError as exc:
            raise HTTPException(400, str(exc)) from None
        if req.density != 10 or req.max_duration > 60 or req.vertical not in ("off", "crop"):
            raise HTTPException(422, "stream_options_not_supported")
        req = req.model_copy(update={"url": channel_url, "dynamic_duration": False})
        return _create_job(req, request, user, idempotency_key)
    with _job_key_slot(user, idempotency_key):
        return _create_job(req, request, user, idempotency_key)


@contextmanager
def _job_key_slot(user, key):
    """Keep a concurrent replay behind its first request without a DB lease."""
    if not key or not accounts_enabled():
        yield
        return
    from jobs import bus
    connection = bus.raw_client()
    if connection is None:
        raise HTTPException(503, "queue_unavailable", headers={"Retry-After": "10"})
    digest = hashlib.sha256(f"{user.id}:{key}".encode("utf-8")).hexdigest()
    # Admission has no external metadata request; the lock only covers the
    # short DB/queue decision. Expiry is still tolerated on release below.
    lock = connection.lock(f"peakclip:job:key:{digest}", timeout=60)
    if not lock.acquire(blocking=True, blocking_timeout=10):
        raise HTTPException(503, "queue_unavailable", headers={"Retry-After": "10"})
    try:
        yield
    finally:
        _release_key_lock(lock, "job")


def _release_key_lock(lock, kind):
    try:
        lock.release()
    except LockError:
        # An expired/reassigned lock no longer belongs to this request. The
        # completed response (or original error) must not become a 500 here.
        logging.getLogger(__name__).warning("%s idempotency lock expired before release",
                                            kind, exc_info=True)


def _create_job(req, request, user, idempotency_key):
    # Charge before any database work. User-caused 4xx refusals consume the
    # attempt; server-side 5xx failures return exactly the charged tokens.
    rate_tokens = []
    rate_refusal = None
    try:
        rate_tokens.append(spend(request, user, "jobs:minute",
                                 settings.job_starts_per_minute,
                                 window_seconds=60))
        rate_tokens.append(spend(request, user, "jobs", settings.job_starts_per_hour))
    except HTTPException as exc:
        if exc.status_code != 429 or not (idempotency_key and accounts_enabled()):
            raise
        # A replay of an already committed key still returns its receipt.
        # Under the service lock, admit() refuses a fresh start with this key.
        rate_refusal = exc
    try:
        return _create_job_after_charge(req, request, user, idempotency_key,
                                        rate_refusal)
    except HTTPException as exc:
        if exc.status_code >= 500:
            _refund_job_attempts(rate_tokens)
        raise
    except Exception:
        # Includes pool timeout (mapped to database_busy 503 at the app edge)
        # and unexpected service errors, never malformed client requests.
        _refund_job_attempts(rate_tokens)
        raise


def _refund_job_attempts(tokens):
    from auth import ratelimit
    for token in reversed(tokens):
        ratelimit.refund(*token)


def _create_job_after_charge(req, request, user, idempotency_key, rate_refusal):
    idempotency = None
    if idempotency_key and accounts_enabled():
        if len(idempotency_key) > 128:
            raise HTTPException(400, "invalid_idempotency_key")
        key_hash = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        request_bytes = json.dumps(req.launch_params(), sort_keys=True,
                                   separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        request_hash = hashlib.sha256(request_bytes).hexdigest()
        idempotency = (key_hash, request_hash)
        existing = store.idempotent_job(user, key_hash, request_hash)
        if existing is not None:
            return {"job_id": existing}

    if req.mode == "stream":
        return _create_stream(req, user, idempotency, rate_refusal)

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

    # The invite-pilot UI hides this expensive development method, but clients
    # can still post it directly. A full candidate pool triggers serial media
    # enrichment and model calls, so enforce the same boundary at the API.
    if req.reranker == "ollama" and not settings.lab:
        raise HTTPException(400, "ollama_requires_lab")

    if req.reranker in ('local_ml', 'local_ml_only'):
        if req.platform not in {'twitch', 'kick'} or req.mode != 'highlights' or req.comparison_mode:
            raise HTTPException(400, 'Локальная ML: только Twitch/Kick highlights, не слепое A/B')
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

    _require_pilot_open()

    # Тариф — отдельно от проверки формы и другим кодом: 422 значит «запрос
    # бессмысленный», 402 — «запрос нормальный, но тариф его не покрывает».
    # Это разные разговоры с человеком (5.4 плана). Ответ — код и числа, а
    # текст собирает интерфейс: «превышен лимит» без чисел — тупик.
    #
    # Режим разработчика (DEV в шапке плюс разрешение сервера) снимает все
    # лимиты тарифа, а остальное оставляет как есть: очередь, историю,
    # хранилище и запись расхода — её воркер пометит как «без счёта».
    from jobs import quota
    unmetered = False
    if accounts_enabled():
        unmetered = quota.unlimited(user, request)

    def admit(db=None):
        if rate_refusal is not None:
            raise rate_refusal
        # The service rechecks the key under the owner row lock before this
        # callback. A concurrent replay bypasses admission, including a pilot
        # pause or low disk reached after the first job was accepted.
        _require_pilot_open()
        if req.reranker in ('local_ml', 'local_ml_only'):
            # Staged ML is a DEV-only option even when the caller posts it directly.
            if req.model_track != 'active':
                if not quota.dev_options(user, request):
                    raise HTTPException(403, 'Экспериментальная модель умного отбора доступна '
                                             'только в режиме разработчика')
            from local_ml_output import ready_model
            try:
                ready_model(req.platform, req.model_track)
            except ValueError as exc:
                reason = str(exc) if _sees_internals(user) else _public_model_reason(str(exc))
                raise HTTPException(503, reason) from exc
        missing = missing_tools()
        if missing:
            raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}. "
                                     f"Пересоберите образ: docker compose up --build")
        _require_output_admission(user, db=db)
        if accounts_enabled():
            try:
                quota.check_start(user, req, unlimited=unmetered, db=db)
            except quota.QuotaError as exc:
                raise HTTPException(402, exc.payload()) from exc

    job_id = store.create(req, user, unmetered=unmetered,
                          idempotency=idempotency, admit=admit)
    if job_id is None:
        # Локальный режим: прогон на машине один, и второй запуск ждёт первый.
        raise HTTPException(409, "Уже выполняется другой запуск. Дождись его завершения.")

    # 202, а не 200: задача принята, но ещё не сделана. Ответ приходит до того,
    # как воркер вообще её увидел.
    return {"job_id": job_id}


def _create_stream(req, user, idempotency, rate_refusal):
    from jobs import service
    from stream.chat import ChatError, lookup_source
    from stream.hls import HlsError
    from stream.segments import SESSION_BYTES

    def admit(db=None):
        if rate_refusal is not None:
            raise rate_refusal
        if not settings.stream_host_id or settings.stream_host_id != settings.stream_host_id.strip():
            raise HTTPException(503, "stream_host_unavailable")
        if settings.pilot_paused:
            raise HTTPException(503, "pilot_paused")
        reserve = SESSION_BYTES + settings.stream_cut_reserve_mib * 1024**2
        floor = int(settings.min_free_disk_gib * 1024**3)
        try:
            require_free_disk(paths=(OUTPUT_DIR,), min_free_bytes=reserve + floor)
        except DiskCapacityError as error:
            raise HTTPException(503, error.code, headers={"Retry-After": "300"}) from None
        if db is not None:
            _require_output_admission(user, db=db)

    admit()
    try:
        source = asyncio.run(lookup_source(req.platform, req.url.rsplit("/", 1)[-1]))
    except (ChatError, HlsError, TimeoutError, OSError, ValueError):
        raise HTTPException(503, "stream_source_unavailable", headers={"Retry-After": "10"}) from None
    if source is None:
        raise HTTPException(409, {"code": "stream_offline", "message": "Канал сейчас не в эфире."})
    job_id = service.create(req, user, unmetered=True, idempotency=idempotency,
                            admit=admit, stream_source=source)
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
                  "reason": _public_model_reason(status.get("reason", ""))}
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
    # The account banner has a separate compact `/account/active-job` shape.
    # Resume on the main page needs the full public job descriptor (params and
    # server start time), so use that service lookup when persistence is on.
    if store.service_mode():
        from jobs.service import resume_active_for
        return {"job": resume_active_for(user)}
    return {"job": store.active_for(user)}


@router.api_route("/api/jobs/{job_id}/clean/{filename}", methods=["GET", "HEAD"])
def clean_clip_master(job_id: str, filename: str, user=Depends(current_user)):
    """Private clean master for live subtitle and split preview in service mode."""
    if user is None or filename != os.path.basename(filename) or "\\" in filename \
            or not filename.endswith(".mp4") or filename.endswith(".clean.mp4"):
        raise HTTPException(404, "Файл не найден")
    try:
        key = uuid.UUID(job_id)
    except (ValueError, AttributeError):
        raise HTTPException(404, "Файл не найден") from None

    from auth.sessions import now
    from db import session_factory
    from jobs.file_access import output_file
    from models import Clip, Job

    with session_factory()() as db:
        job = db.get(Job, key)
        from jobs import clip_visibility
        if (job is None or not clip_visibility.available(job)
                or job.user_id != user.id or job.kind != "run"
                or job.retention_state != "live"):
            raise HTTPException(404, "Файл не найден")
        allowed = False
        for record in (job.result or {}).get("clips", []):
            if not isinstance(record, dict) or not record.get("words"):
                continue
            for field, kind in (("clip", "horizontal"), ("vertical_file", "vertical")):
                if record.get(field) != filename:
                    continue
                try:
                    file_id = uuid.UUID(str((record.get("files") or {}).get(kind)))
                except (ValueError, AttributeError, TypeError):
                    continue
                row = db.get(Clip, file_id)
                if (row is not None and row.user_id == user.id and row.job_id == key
                        and row.kind == kind and row.expires_at is not None
                        and row.expires_at > now()
                        and os.path.basename(row.storage_key) == filename):
                    allowed = True
                    break
            if allowed:
                break
    if not allowed:
        raise HTTPException(404, "Файл не найден")
    clean_name = os.path.splitext(filename)[0] + ".clean.mp4"
    target = output_file(f"{key}/{clean_name}", expected_folder=str(key))
    if target is None or not os.path.isfile(target):
        raise HTTPException(404, "Файл не найден")
    return FileResponse(target, media_type="video/mp4",
                        headers={"Cache-Control": "private, no-store"})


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
        "error_code": "queue_lost" if state.get("error_kind") == "QueueLost" else None,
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


def _footage_cache_headers(item_id, max_age):
    # A browser profile may switch accounts while retaining the same HTTP
    # cache. Owner-specific URLs must be re-authorized on every request.
    value = "private, no-store" if item_id.startswith("u_") else f"private, max-age={max_age}"
    return {"Cache-Control": value}


@router.get("/api/footage")
def footage_catalog(user=Depends(current_user)):
    """Что можно поставить во вставку: свои ролики и, если разрешено, пресеты."""
    try:
        owner = footage.owner_of(user)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    # Browsing is allowed before email verification, but background FFmpeg
    # work must wait until the account is verified.
    if user is None or user.email_verified_at is not None:
        footage.warm_teasers(owner, settings.footage_presets,
                            guard=lambda: live_owner_slot(owner),
                            encode_guard=footage_encode_slot)
    return {"items": footage.catalog(owner, settings.footage_presets),
            "presets": settings.footage_presets, "links": settings.footage_links,
            "upload_mb": settings.footage_upload_mb, "own_limit": footage.OWN_LIMIT,
            "own_retention_days": footage.OWN_RETENTION_DAYS}


@router.get("/api/footage/{item_id}/thumb")
def footage_thumb(item_id: str, user=Depends(current_user)):
    path = footage.thumb_path(item_id, footage.owner_of(user), settings.footage_presets)
    if not path:
        raise HTTPException(404, "Обложки нет")
    return FileResponse(path, media_type="image/jpeg",
                        headers=_footage_cache_headers(item_id, 3600))


@router.get("/api/footage/{item_id}/preview")
def footage_preview(item_id: str, user=Depends(current_user)):
    """Лёгкая копия ролика для предпросмотра в окне клипа. Сама ничего не
    готовит: файл появляется после `prepare` или загрузки."""
    path = footage.preview_path(item_id, footage.owner_of(user), settings.footage_presets)
    if not path:
        raise HTTPException(404, "Ролик не подготовлен")
    return FileResponse(path, media_type="video/mp4",
                        headers=_footage_cache_headers(item_id, 3600))


@router.get("/api/footage/{item_id}/teaser")
def footage_teaser(item_id: str, user=Depends(verified_user)):
    """Немой отрывок на шесть секунд — играет на обложке при наведении."""
    try:
        owner = footage.owner_of(user)
        with live_owner_slot(owner):
            path = footage.teaser_path(item_id, owner, settings.footage_presets,
                                      encode_guard=footage_encode_slot)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    return FileResponse(path, media_type="video/mp4",
                        headers=_footage_cache_headers(item_id, 86400))


@router.post("/api/footage/{item_id}/prepare", dependencies=[Depends(footage_capacity)])
def footage_prepare(item_id: str, request: Request, user=Depends(verified_user)):
    """Подготовить рабочую копию и копию для предпросмотра. Пресет в 4K
    готовится до минуты — один раз, дальше ответ приходит с диска."""
    _require_pilot_open()
    spend(request, user, "footage-prepare", 120)
    try:
        ready = footage.ensure(item_id, footage.owner_of(user), settings.footage_presets)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    return {key: ready[key] for key in ("id", "title", "duration", "has_audio")}


def _add_uploaded_footage(owner, path, title, digest, cancel_event):
    """FFmpeg work for a received upload, under a shared encode slot."""
    try:
        with footage_encode_slot(wait=UPLOAD_ENCODE_WAIT, cancel_event=cancel_event):
            return footage.add_own(owner, path, title, source_digest=digest,
                                   cancel_event=cancel_event)
    finally:
        # add_own removes the body itself; a refused slot must not leave it.
        try:
            os.remove(path)
        except OSError:
            pass


# The body is received under the owner lease and an upload slot; the encode
# slot is taken only for FFmpeg. A slow client then cannot hold the two
# encode slots that preparation, links and teasers of everyone else need.
@router.post("/api/footage/upload", dependencies=[Depends(footage_upload_capacity)])
async def footage_upload(request: Request, user=Depends(verified_user)):
    """Загрузить своё видео. Тело запроса и есть файл, название — в заголовке
    X-Footage-Name: разбор multipart потребовал бы новой зависимости в образе.

    Размер считается по пришедшим байтам, а не по заголовку Content-Length:
    заголовку верить нельзя, а диск у сервера один на всех.
    """
    _require_pilot_open()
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
    digest = hashlib.sha256()
    try:
        async with asyncio.timeout(600):
            with open(path, "wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise too_big
                    out.write(chunk)
                    digest.update(chunk)
        if not size:
            raise HTTPException(400, "Файл пустой")
    except BaseException as exc:
        try:
            os.remove(path)
        except OSError:
            pass
        if isinstance(exc, TimeoutError):
            raise HTTPException(408, "Загрузка заняла слишком много времени") from exc
        raise
    name = unquote(request.headers.get("x-footage-name", ""))
    cancel_event = threading.Event() if callable(getattr(request, "is_disconnected", None)) else None

    async def watch_disconnect():
        try:
            while not cancel_event.is_set():
                if await request.is_disconnected():
                    cancel_event.set()
                    return
                await asyncio.sleep(0.2)
        except Exception:
            # A failed disconnect probe must not abort an otherwise valid upload.
            return

    watcher = asyncio.create_task(watch_disconnect()) if cancel_event is not None else None
    try:
        return await run_in_threadpool(_add_uploaded_footage, owner, path,
                                       os.path.splitext(os.path.basename(name))[0],
                                       digest.hexdigest(), cancel_event)
    except footage.FootageError as exc:
        raise _footage_refusal(exc) from exc
    finally:
        if watcher is not None:
            watcher.cancel()


@router.post("/api/footage/link", dependencies=[Depends(footage_capacity)])
def footage_link(payload: FootageLinkRequest, request: Request, user=Depends(verified_user)):
    """Своё видео по ссылке YouTube (PEAKCLIP_FOOTAGE_LINKS). Адрес проходит
    ту же проверку, что ссылка на запись для нарезки: хост из списка, и дальше
    идёт разобранный адрес, а не строка из запроса."""
    _require_pilot_open()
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
        owner = footage.owner_of(user)
        # Upload, preparation and teaser generation hold this owner lease.
        # Without it, a concurrent deletion can remove a file while FFmpeg
        # is reading it or recreate a teaser after the delete response.
        with live_owner_slot(owner):
            if settings.database_url:
                # Render admission takes the same User row lock. Hold it until
                # the file is gone so a queued/running render cannot read a
                # disappearing insert, and a new render cannot slip between
                # the active-request check and deletion.
                from db import session_factory
                from models import RenderRequest, User
                from sqlalchemy import select

                with session_factory()() as db:
                    account = db.execute(select(User).where(
                        User.id == uuid.UUID(owner)).with_for_update()).scalar_one_or_none()
                    if account is None or account.deleted_at is not None:
                        raise HTTPException(401, "Нужно войти")
                    active = db.execute(select(RenderRequest.id).where(
                        RenderRequest.user_id == account.id,
                        RenderRequest.status.in_(("pending", "queued", "running")),
                    ).limit(1)).first()
                    if active:
                        raise HTTPException(409, "footage_render_busy")
                    footage.remove_own(owner, item_id)
                    db.commit()
            else:
                footage.remove_own(owner, item_id)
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
        raise _render_http_error(exc) from exc

    folder = os.path.dirname(clip_file)
    cb = clip_versions.clean_base_of(clip_file)
    clean = f"{cb}_vertical.clean.mp4" if target == "vertical" else f"{cb}.clean.mp4"
    first = clip_versions.version_names(cb, "v1")[target]
    for name in (clean, first):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return FileResponse(path, media_type="video/mp4",
                                filename=f"{cb}{'_vertical' if target == 'vertical' else ''}.source.mp4",
                                content_disposition_type="inline",
                                headers={"Cache-Control": "private, no-store"})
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
    spend(request, user, "subtitle-preview:minute", 60, window_seconds=60)
    spend(request, user, "subtitle-preview", 600)
    if style not in subs.STYLES:
        raise HTTPException(422, "Неизвестный стиль субтитров")
    try:
        clip_file = rerender._find_clip(clip, user)
    except rerender.RerenderError as exc:
        raise _render_http_error(exc) from exc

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
    tag = '"' + hashlib.sha1(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()[:20] + '"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    return JSONResponse(body, headers={"ETag": tag, "Cache-Control": "private, no-cache"})


@router.get("/api/clips/subtitles/frame")
def clip_subtitle_frame(clip: str, request: Request, t: float,
                        style: str = subs.DEFAULT_STYLE_ID,
                        target: Literal["horizontal", "vertical"] = "vertical",
                        position: Literal["auto", "bottom", "middle", "top"] = "auto",
                        user=Depends(verified_user)):
    """A single transparent subtitle frame for browsers without live libass."""
    if style not in subs.STYLES:
        raise HTTPException(422, "Неизвестный стиль субтитров")
    try:
        clip_file = rerender._find_clip(clip, user)
    except rerender.RerenderError as exc:
        raise _render_http_error(exc) from exc
    base = os.path.splitext(os.path.basename(clip_file))[0]
    for suffix in (".clean", "_vertical"):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
    doc = subs.load_words(os.path.join(os.path.dirname(clip_file), base + ".words.json"))
    if doc is None:
        raise HTTPException(404, {"code": "no_words",
                                  "message": "У этого клипа нет слов для субтитров"})
    seconds = subtitle_frame.preview_time(t, doc)
    spend(request, user, "subtitle-frame:minute", 12, window_seconds=60)
    spend(request, user, "subtitle-frame", 120)
    with subtitle_frame.slot():
        image = subtitle_frame.render(doc, style, target, position, seconds)
    return Response(image, media_type="image/png",
                    headers={"Cache-Control": "private, no-store",
                             "X-Content-Type-Options": "nosniff"})


def _render_in_queue(rate_token):
    """Use RQ in service mode, or refuse work when its Redis is unavailable.

    Очередь есть только у сервиса: локальный инструмент прожигает, как прежде,
    в своём процессе — там человек один, и ждёт он ровно свою кнопку.
    """
    if not accounts_enabled():
        return False
    from jobs import queue
    if not queue.available():
        from auth import ratelimit
        ratelimit.refund(*rate_token)
        raise HTTPException(503, "render_queue_unavailable",
                            headers={"Retry-After": "30"})
    return True


def _render_idempotency(request, kind, payload):
    if not accounts_enabled():
        return None
    key = request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")
    if not key:
        raise HTTPException(400, "idempotency_key_required")
    if len(key) > 128:
        raise HTTPException(400, "invalid_idempotency_key")
    request_bytes = json.dumps({"kind": kind, "payload": payload}, sort_keys=True,
                               separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return (hashlib.sha256(key.encode("utf-8")).hexdigest(),
            hashlib.sha256(request_bytes).hexdigest())


@contextmanager
def _render_key_slot(user, idempotency):
    """Serialize same-key requests through replay lookup and rate charging."""
    if idempotency is None:
        yield
        return
    from jobs import bus

    digest = hashlib.sha256(f"{user.id}:{idempotency[0]}".encode("ascii")).digest()
    connection = bus.raw_client()
    if connection is None:
        raise HTTPException(503, "render_queue_unavailable",
                            headers={"Retry-After": "10"})
    lock = connection.lock(f"peakclip:render:key:{digest.hex()}", timeout=60)
    if not lock.acquire(blocking=True, blocking_timeout=10):
        raise HTTPException(503, "render_queue_unavailable",
                            headers={"Retry-After": "10"})
    try:
        yield
    finally:
        _release_key_lock(lock, "render")


def _render_replay(user, idempotency, response):
    if idempotency is None:
        return None
    from jobs import queue, render_requests
    prior = render_requests.lookup(user.id, *idempotency)
    if prior is None:
        return None
    render_id, _status = prior
    response.status_code = 202
    return _submit_render(queue.retry_render, None, render_id, user.id)


def _submit_render(enqueue, rate_token, *args, idempotency=None):
    """Give a retryable refusal when the shared render queue is saturated."""
    from redis.exceptions import RedisError
    from jobs.queue import (RenderOwnerDeleted, RenderQueueFull, RenderQueueUnavailable,
                            RenderQueueUserBusy, RenderTargetDeleted)

    try:
        render_id = (enqueue(*args, idempotency=idempotency)
                     if idempotency is not None else enqueue(*args))
    except RenderOwnerDeleted as exc:
        from auth import ratelimit
        if rate_token is not None:
            ratelimit.refund(*rate_token)
        raise HTTPException(401, "Нужно войти") from exc
    except RenderTargetDeleted as exc:
        from auth import ratelimit
        if rate_token is not None:
            ratelimit.refund(*rate_token)
        raise HTTPException(404, "Файл клипа не найден") from exc
    except RenderQueueUserBusy as exc:
        from auth import ratelimit
        if rate_token is not None:
            ratelimit.refund(*rate_token)
        raise HTTPException(503, "render_already_queued",
                            headers={"Retry-After": "120"}) from exc
    except RenderQueueFull as exc:
        from auth import ratelimit
        if rate_token is not None:
            ratelimit.refund(*rate_token)
        raise HTTPException(503, "render_queue_full",
                            headers={"Retry-After": "120"}) from exc
    except (RedisError, RenderQueueUnavailable) as exc:
        from auth import ratelimit
        if rate_token is not None:
            ratelimit.refund(*rate_token)
        raise HTTPException(503, "render_queue_unavailable",
                            headers={"Retry-After": "30"}) from exc
    except HTTPException as exc:
        if (rate_token is not None and exc.status_code == 409
                and exc.detail == "idempotency_conflict"):
            from auth import ratelimit
            ratelimit.refund(*rate_token)
        raise
    if render_id is None:
        from auth import ratelimit
        if rate_token is not None:
            ratelimit.refund(*rate_token)
        raise HTTPException(503, "render_queue_unavailable",
                            headers={"Retry-After": "30"})
    return {"render_id": render_id}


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
    item = payload.model_dump(mode="json")
    idempotency = _render_idempotency(request, "title", item)
    with _render_key_slot(user, idempotency):
        replay = _render_replay(user, idempotency, response)
        if replay is not None:
            return replay
        _require_pilot_open()
        _require_output_admission(user)
        rate_token = spend(request, user, "render", settings.renders_per_hour)
        try:
            rerender.locate(item, user)
            if _render_in_queue(rate_token):
                from jobs import queue
                response.status_code = 202
                return _submit_render(queue.enqueue_render, rate_token, [item], user.id,
                                      idempotency=idempotency)
            return rerender.burn(item, user)
        except rerender.RerenderError as exc:
            raise _render_http_error(exc) from exc


def _admit_clip_version_change(request: Request, user):
    """Bound synchronous disk/S3 work shared by restore and version switching."""
    _require_pilot_open()
    _require_output_admission(user)
    spend(request, user, "clip-version:minute", 12, window_seconds=60)
    spend(request, user, "clip-version", 120)


@router.post("/api/clips/restore-title", dependencies=[Depends(verified_user)])
def restore_clip_title(payload: RestoreTitleRequest, request: Request):
    """Вернуть клип к виду до первого прожига заголовка.

    Без очереди даже в сервисе: возврат — это переименование файлов на диске
    (и выгрузка версии в хранилище), без ffmpeg, так что ждать нечего.
    """
    user = optional_user(request)
    _admit_clip_version_change(request, user)
    try:
        return rerender.restore(payload.model_dump(), user)
    except rerender.RerenderError as exc:
        raise _render_http_error(exc) from exc
    except output_budget.OutputBudgetExceeded as exc:
        raise HTTPException(402, {"code": "storage_exhausted",
                                  "usedBytes": exc.used, "limitBytes": exc.limit}) from exc


@router.post("/api/clips/rerender-title-batch", dependencies=[Depends(verified_user)])
def rerender_clip_title_batch(payload: RerenderTitleBatchRequest, request: Request,
                              response: Response):
    """Пакетное вшивание заголовков: одна задача очереди на всю пачку."""
    user = optional_user(request)
    items = [item.model_dump(mode="json") for item in payload.items]
    idempotency = _render_idempotency(request, "title-batch", items)
    with _render_key_slot(user, idempotency):
        replay = _render_replay(user, idempotency, response)
        if replay is not None:
            return replay
        _require_pilot_open()
        _require_output_admission(user)
        if accounts_enabled() and items:
            from jobs import quota
            try:
                quota.check_clip_count(user, len(items))
            except quota.QuotaError as exc:
                raise HTTPException(402, exc.payload()) from exc
        # A batch is one RQ task, but can consume many clips.
        rate_token = spend(request, user, "render-batch", max(1, settings.renders_per_hour // 10))
        if items and _render_in_queue(rate_token):
            from jobs import queue
            response.status_code = 202
            return _submit_render(queue.enqueue_render, rate_token, items, user.id,
                                  idempotency=idempotency)
        return {"ok": True, "results": [rerender.attempt(item, user) for item in items]}


@router.post("/api/clips/rerender-framing", dependencies=[Depends(verified_user)])
def rerender_clip_framing(payload: RerenderFramingRequest, request: Request, response: Response):
    """Перекадрировать клип: ручная рамка, ASD, smart, blur, layout и сохранение новой версии."""
    user = optional_user(request)
    item = payload.model_dump(mode="json")
    idempotency = _render_idempotency(request, "framing", item)
    with _render_key_slot(user, idempotency):
        replay = _render_replay(user, idempotency, response)
        if replay is not None:
            return replay
        _require_pilot_open()
        _require_output_admission(user)
        rate_token = spend(request, user, "render", settings.renders_per_hour)
        try:
            from jobs import rerender_framing
            rerender_framing.locate_and_validate(item, user)
            if _render_in_queue(rate_token):
                from jobs import queue
                response.status_code = 202
                return _submit_render(queue.enqueue_framing_render, rate_token, item, user.id,
                                      idempotency=idempotency)
            return rerender_framing.render_framing(item, user)
        except rerender_framing.RerenderError as exc:
            raise _render_http_error(exc) from exc


@router.post("/api/clips/switch-version", dependencies=[Depends(verified_user)])
def switch_clip_version(payload: dict, request: Request):
    """Переключить активное видео клипа на ранее сохранённую версию."""
    user = optional_user(request)
    _admit_clip_version_change(request, user)
    try:
        from jobs import rerender_framing
        return rerender_framing.switch_version(payload, user)
    except rerender_framing.RerenderError as exc:
        raise _render_http_error(exc) from exc
    except output_budget.OutputBudgetExceeded as exc:
        raise HTTPException(402, {"code": "storage_exhausted",
                                  "usedBytes": exc.used, "limitBytes": exc.limit}) from exc
