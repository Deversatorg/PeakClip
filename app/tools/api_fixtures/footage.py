"""Сценарии: вкладка «Вставка» — каталог, загрузка своего ролика, подготовка, удаление.

Эти запросы шлют frontend/src/features/clip-editor/FootageUpload.jsx (загрузка),
footageCatalogController (каталог) и legacy.js: prepareFootage и deleteFootage.
Сторона — M.

Настоящие: маршруты, проверки входа и почты, разбор тела загрузки, ffprobe и
ffmpeg подготовки, файлы библиотеки во временном кэше снятия. Подменено и
названо в notes: идентификатор нового ролика (`footage.uuid` — иначе он
случаен и попадает в путь запроса) и фоновый прогрев отрывков в каталоге.
"""
import os
import shutil
import subprocess
import uuid as _uuid
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace

from .engine import scenario, skipped

AREA = "footage"
CATALOG = "GET /api/footage"
UPLOAD = "POST /api/footage/upload"
PREPARE = "POST /api/footage/{item_id}/prepare"
DELETE = "DELETE /api/footage/{item_id}"

FIXED = _uuid.UUID("00000000-0000-4000-8000-00000000f001")
OWN_ID = "u_" + FIXED.hex[:12]
ID_NOTE = ("Подмена: footage.uuid отдаёт постоянный UUID — идентификатор ролика иначе "
           "случаен и попадает в путь запроса.")
WARM_NOTE = "Подмена: footage.warm_teasers не запускается — фоновый ffmpeg не меняет ответ."


# --- мир -------------------------------------------------------------------------

@contextmanager
def library(w):
    """Пустая библиотека у владельца и чужого; постоянный id и без фоновых отрывков."""
    import footage
    for account in (w.owner, w.other):
        shutil.rmtree(os.path.join(footage.STORE_DIR, "users", str(account.user_id).lower()),
                      ignore_errors=True)
    forget_counters(w, ("footage-upload", "footage-prepare"))
    try:
        with ExitStack() as stack:
            stack.enter_context(w.patched(footage, "uuid", SimpleNamespace(uuid4=lambda: FIXED)))
            stack.enter_context(w.patched(footage, "warm_teasers", lambda *args: None))
            yield footage
    finally:
        forget_counters(w, ("footage-upload", "footage-prepare"))


def forget_counters(w, actions):
    """Счётчики частоты владельца и чужого — до и после сценария: сценарии не
    делят лимит, и в Redis DB 15 после снятия ничего не остаётся."""
    from auth import ratelimit
    client = ratelimit._client()   # noqa: SLF001 — чистим то, что заполнили сами
    for account in (w.owner, w.other, w.unverified):
        for action in actions:
            key = f"{action}:{account.user_id}"
            ratelimit._local_hits.pop(key, None)   # noqa: SLF001
            if client is not None:
                client.delete(key)


def clip_bytes():
    """Секунда видео 320x180 со звуком — настоящий файл для ffprobe и ffmpeg."""
    from config import FFMPEG
    done = subprocess.run([
        FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "color=c=green:s=320x180:d=1:r=25",
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
        "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1",
    ], check=True, capture_output=True)
    return done.stdout


def upload(w, content, who=None, name="Мой ролик.mp4"):
    from urllib.parse import quote
    return (who or w.owner.client).post("/api/footage/upload", content=content, headers={
        "Content-Type": "application/octet-stream", "X-Footage-Name": quote(name)})


def accepted(answer):
    if answer.status_code not in (200, 201):
        raise RuntimeError(f"подготовка не удалась: {answer.status_code} {answer.text}")
    return answer


def own_item(w, who=None):
    """Свой ролик владельца (или `who`) в библиотеке — через настоящую загрузку."""
    return accepted(upload(w, clip_bytes(), who=who)).json()["id"]


def exhaust(w, action, limit):
    """Счётчик частоты действия до упора — следующий запрос владельца получит 429."""
    from auth import ratelimit
    key = f"{action}:{w.owner.user_id}"
    w.limited.append(key)
    for _ in range(limit):
        ratelimit.hit(key, limit, 3600)


# --- GET /api/footage --------------------------------------------------------------

@scenario(CATALOG, "empty", 200, area=AREA, notes="Своих роликов нет, пресеты выключены (настройка по умолчанию). " + WARM_NOTE)
def catalog_empty(w):
    with library(w):
        return w.owner.client.get("/api/footage")


@scenario(CATALOG, "own", 200, area=AREA, notes="Один свой ролик после загрузки. " + ID_NOTE + " " + WARM_NOTE)
def catalog_own(w):
    with library(w):
        own_item(w)
        return w.owner.client.get("/api/footage")


@scenario(CATALOG, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def catalog_unauthorized(w):
    with library(w):
        return w.guest.get("/api/footage")


# --- POST /api/footage/upload ------------------------------------------------------

@scenario(UPLOAD, "ok", 200, area=AREA, notes="Настоящий файл, ffprobe и ffmpeg подготовки. " + ID_NOTE)
def upload_ok(w):
    with library(w):
        return upload(w, clip_bytes())


@scenario(UPLOAD, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def upload_unauthorized(w):
    with library(w):
        return upload(w, b"x", who=w.guest)


@scenario(UPLOAD, "email_not_verified", 403, code="email_not_verified", area=AREA)
def upload_unverified(w):
    with library(w):
        return upload(w, b"x", who=w.unverified.client)


@scenario(UPLOAD, "empty", 400, code="Файл пустой", area=AREA)
def upload_empty(w):
    with library(w):
        return upload(w, b"")


@scenario(UPLOAD, "not_media", 400, code="Файл не читается как видео или изображение", area=AREA,
          notes="Текст вместо видео: отказ ffprobe.")
def upload_not_media(w):
    with library(w):
        return upload(w, b"not a video at all")


@scenario(UPLOAD, "too_big", 413, area=AREA,
          notes="Подмена: settings.footage_upload_mb = 1, тело — 1 МБ и один байт.")
def upload_too_big(w):
    from settings import settings
    with library(w), w.patched(settings, "footage_upload_mb", 1):
        return upload(w, b"\0" * (1024 * 1024 + 1))


@scenario(UPLOAD, "own_limit", 409, area=AREA,
          notes="Подмена: footage.OWN_LIMIT = 0 — потолок своих роликов уже достигнут.")
def upload_own_limit(w):
    with library(w) as footage, w.patched(footage, "OWN_LIMIT", 0):
        return upload(w, clip_bytes())


@scenario(UPLOAD, "rate_limited", 429, area=AREA,
          notes="Счётчик footage-upload (30 в час) заполнен настоящими ratelimit.hit в Redis DB 15.")
def upload_rate_limited(w):
    with library(w):
        exhaust(w, "footage-upload", 30)
        return upload(w, b"x")


# --- POST /api/footage/{item_id}/prepare ---------------------------------------------

@scenario(PREPARE, "own_ready", 200, area=AREA,
          notes="Свой ролик готов с загрузки: ответ приходит с диска. " + ID_NOTE)
def prepare_own(w):
    with library(w):
        item = own_item(w)
        return w.owner.client.post(f"/api/footage/{item}/prepare")


@scenario(PREPARE, "not_found", 404, code="Нет такого ролика", area=AREA,
          notes="Чужой ролик неотличим от несуществующего. " + ID_NOTE)
def prepare_foreign(w):
    with library(w):
        item = own_item(w, who=w.other.client)
        return w.owner.client.post(f"/api/footage/{item}/prepare")


@scenario(PREPARE, "preset_disabled", 404, code="Нет такого ролика", area=AREA,
          notes="Пресет при выключенных пресетах (настройка по умолчанию).")
def prepare_preset_disabled(w):
    with library(w):
        return w.owner.client.post("/api/footage/p_rain_loop/prepare")


@scenario(PREPARE, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def prepare_unauthorized(w):
    with library(w):
        return w.guest.post(f"/api/footage/{OWN_ID}/prepare")


@scenario(PREPARE, "email_not_verified", 403, code="email_not_verified", area=AREA)
def prepare_unverified(w):
    with library(w):
        return w.unverified.client.post(f"/api/footage/{OWN_ID}/prepare")


# --- DELETE /api/footage/{item_id} ---------------------------------------------------

@scenario(DELETE, "ok", 200, area=AREA, notes="Свой ролик удалён вместе с подготовленными копиями. " + ID_NOTE)
def delete_ok(w):
    with library(w):
        item = own_item(w)
        return w.owner.client.delete(f"/api/footage/{item}")


@scenario(DELETE, "not_found", 404, code="Нет такого ролика", area=AREA,
          notes="Повторное удаление того же ролика (удалён с другой вкладки). " + ID_NOTE)
def delete_twice(w):
    with library(w):
        item = own_item(w)
        accepted(w.owner.client.delete(f"/api/footage/{item}"))
        return w.owner.client.delete(f"/api/footage/{item}")


@scenario(DELETE, "foreign", 404, code="Нет такого ролика", area=AREA,
          notes="Ролик другого человека с тем же id: удаляется только своё. " + ID_NOTE)
def delete_foreign(w):
    with library(w):
        item = own_item(w, who=w.other.client)
        return w.owner.client.delete(f"/api/footage/{item}")


@scenario(DELETE, "unauthorized", 401, code="Нужно войти", area=AREA, notes="Гость.")
def delete_unauthorized(w):
    with library(w):
        return w.guest.delete(f"/api/footage/{OWN_ID}")


skipped(PREPARE, "preset_prepared", "Пресеты включаются настройкой только на машине для себя, а их файлы "
        "(assets/retention_footage) зависят от образа; ответ не закрепляем как стабильный.")
skipped(UPLOAD, "prepare_failed", "502 «Не удалось подготовить файл» — сбой ffmpeg на читаемом файле, "
        "без подмены кодировщика не воспроизводится.")
