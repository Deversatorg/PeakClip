"""Залипательное видео для сплит-скрина: каталог, рабочие копии, свои ролики.

Вкладка «Вставка» в окне клипа ставит под клип или над ним второе видео —
нарезку мыла, GTA, Subway Surfers или то, что человек принёс сам. Здесь всё,
что для этого нужно до прожига: что можно выбрать, где лежит файл и в каком он
виде (спека: docs/superpowers/specs/2026-09-30-footage-insert-design.md).

Роликов два вида.

Пресеты — библиотека assets/retention_footage: записи manifest.json и ролики,
которые лежат в папках категорий, но в манифест не попали. Они скачаны с чужих
каналов, поэтому показываются только там, где клипы режут для себя
(settings.footage_presets); решает это вызывающий, сюда приходит готовое
«с пресетами или без».

Свои — загруженные файлом или по ссылке. У каждого владельца своя папка, и
чужой ролик по идентификатору не достать: путь собирается из владельца запроса,
а не из того, что прислал клиент.

Из каждого ролика один раз делаются рабочая копия для прожига и лёгкая копия
для предпросмотра в окне клипа. Исходники бывают 4K на четверть гигабайта —
декодировать такое при каждом прожиге и тем более отдавать в браузер незачем.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from contextlib import nullcontext

import encoder
from config import BASE_DIR, CACHE_DIR, FFMPEG, FFPROBE, yt_dlp_cmd

PRESETS_DIR = os.path.abspath(os.environ.get(
    "PEAKCLIP_FOOTAGE_DIR", os.path.join(BASE_DIR, "assets", "retention_footage")))
STORE_DIR = os.path.join(CACHE_DIR, "footage")

MAX_SECONDS = 180          # длиннее трёх минут вставка не нужна: дальше она идёт по кругу
OWN_LIMIT = 30             # своих видео или фото у одного владельца
OWN_RETENTION_DAYS = 10    # после 7 суток клипов ещё запас для позднего render
INCOMING_RETENTION_HOURS = 24
# Полоса вставки при наибольшей доле: 60% кадра 1080x1920. Рабочая копия
# уменьшается так, чтобы покрывать её, — и никогда не увеличивается.
WORK_W, WORK_H = 1080, 1152
PREVIEW_SIDE = 360         # короткая сторона копии для предпросмотра
MAX_SOURCE_SIDE = 8192     # сжатое фото может декодироваться в сотни МБ
MAX_SOURCE_PIXELS = 36_000_000
MAX_ASPECT_RATIO = 16
MAX_WORK_SIDE = 4096
MAX_PREVIEW_SIDE = 1280
WORK_FPS = 30
PREPARE_TIMEOUT = 600
VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv", ".m4v")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
MEDIA_EXT = VIDEO_EXT + IMAGE_EXT
IMAGE_CODECS = ("mjpeg", "jpeg", "png", "webp", "bmp", "tiff")

# ffmpeg узнаёт формат загрузки по содержимому, а в образе собраны все
# демуксеры: вместо видео можно прислать плейлист (ffconcat, HLS) или SDP, и
# ffmpeg пойдёт читать то, на что тот ссылается. Поэтому любое чтение
# исходника — только этими демуксерами и только с диска. mov — это и mp4,
# matroska — и webm. image2 открывает фото пресетов по расширению; загрузка
# лежит как .upload, и её фото ffmpeg узнаёт как *_pipe.
INPUT_FORMATS = ("mov", "matroska", "image2", "jpeg_pipe", "png_pipe", "webp_pipe", "bmp_pipe")
INPUT_GUARD = ["-protocol_whitelist", "file", "-format_whitelist", ",".join(INPUT_FORMATS)]

ID_RE = re.compile(r"^(p|u)_[a-z0-9_]{1,80}$")
_OWNER_RE = re.compile(r"^(local|[a-f0-9-]{1,40})$")

# Папка библиотеки -> раздел в интерфейсе. Незнакомая папка — «другое»: новую
# категорию можно положить на диск, не трогая код.
CATEGORIES = {
    "01_soap_cutting": "asmr",
    "07_kinetic_sand_slime": "asmr",
    "02_hydraulic_press": "press",
    "03_water_in_mouth_challenge": "challenge",
    "04_subway_surfers": "games",
    "05_minecraft_parkour": "games",
    "06_gta_mega_ramp": "games",
}

_lock = threading.Lock()
_item_locks = {}
_presets = {"at": 0.0, "items": None}
PRESETS_TTL = 30


class FootageError(Exception):
    """Отказ с кодом ответа и текстом для человека."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def owner_of(user):
    """Чья библиотека: идентификатор вошедшего или «local» у локального инструмента."""
    owner = str(getattr(user, "id", "") or "local").lower()
    if not _OWNER_RE.match(owner):
        raise FootageError(400, "Неизвестный владелец")
    return owner


def _even(value):
    return max(2, int(round(value / 2.0)) * 2)


def _slug(stem):
    return re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_")[:80]


def _short_title(title):
    # В манифесте название двуязычное: «Нарезка мыла ASMR (Soap Cutting Cubes)».
    return re.sub(r"\s*\([^)]*\)\s*$", "", str(title or "")).strip()


def _inside(path, root):
    return os.path.abspath(path).startswith(os.path.abspath(root) + os.sep)


def _scan_presets():
    items = {}
    listed = set()
    try:
        with open(os.path.join(PRESETS_DIR, "manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError):
        manifest = []

    def add(path, title, category, duration=None):
        stem = os.path.splitext(os.path.basename(path))[0]
        item_id = "p_" + _slug(stem)
        if item_id in items or not ID_RE.match(item_id):
            return
        is_image = os.path.splitext(path)[1].lower() in IMAGE_EXT
        thumb = os.path.join(os.path.dirname(path), stem + "_thumb.jpg")
        items[item_id] = {
            "id": item_id, "kind": "preset", "title": title, "source": path,
            "category": CATEGORIES.get(category, "other"), "duration": duration,
            "media_type": "image" if is_image else "video",
            "thumb": thumb if os.path.isfile(thumb) else None,
        }

    for entry in manifest if isinstance(manifest, list) else []:
        path = os.path.normpath(os.path.join(PRESETS_DIR, str(entry.get("file") or "")))
        if not _inside(path, PRESETS_DIR) or not os.path.isfile(path):
            continue
        listed.add(os.path.abspath(path))
        add(path, _short_title(entry.get("title")) or os.path.basename(path),
            str(entry.get("category") or ""), entry.get("duration_sec"))

    # Ролики, которых нет в манифесте: положили файл в папку категории — он
    # появился. Недокачанное (temp_*, *.part) расширением не проходит.
    try:
        folders = sorted(name for name in os.listdir(PRESETS_DIR)
                         if os.path.isdir(os.path.join(PRESETS_DIR, name)))
    except OSError:
        folders = []
    for folder in folders:
        for name in sorted(os.listdir(os.path.join(PRESETS_DIR, folder))):
            path = os.path.join(PRESETS_DIR, folder, name)
            stem, ext = os.path.splitext(name)
            if (ext.lower() not in MEDIA_EXT or name.startswith("temp_")
                    or stem.endswith("_thumb")
                    or os.path.abspath(path) in listed or not os.path.isfile(path)):
                continue
            add(path, stem.replace("_", " ").strip().capitalize(), folder)
    return items


def _preset_items():
    now = time.time()
    with _lock:
        if _presets["items"] is None or now - _presets["at"] > PRESETS_TTL:
            _presets["items"] = _scan_presets() if os.path.isdir(PRESETS_DIR) else {}
            _presets["at"] = now
        return _presets["items"]


def _prepared_dir(item_id, owner):
    if item_id.startswith("p_"):
        return os.path.join(STORE_DIR, "presets", item_id[2:])
    return os.path.join(STORE_DIR, "users", owner, item_id[2:])


def _read_meta(folder):
    try:
        with open(os.path.join(folder, "meta.json"), encoding="utf-8") as handle:
            meta = json.load(handle)
    except (OSError, ValueError):
        return None
    if not os.path.isfile(os.path.join(folder, "work.mp4")):
        return None
    return meta


def _own_items(owner):
    root = os.path.join(STORE_DIR, "users", owner)
    items = []
    try:
        names = os.listdir(root)
    except OSError:
        return items
    for name in names:
        meta = _read_meta(os.path.join(root, name))
        if meta and ID_RE.match("u_" + name):
            items.append({**meta, "id": "u_" + name, "kind": "own", "category": "own"})
    return sorted(items, key=lambda item: item.get("created", 0), reverse=True)


def _public(item, owner):
    meta = _read_meta(_prepared_dir(item["id"], owner)) or {}
    return {
        "id": item["id"], "kind": item["kind"], "title": item.get("title") or "",
        "category": item["category"],
        "duration": meta.get("duration") or item.get("duration"),
        # None — ещё не знаем: звук ролика выясняется при подготовке.
        "has_audio": meta.get("has_audio"),
        "media_type": meta.get("media_type") or item.get("media_type") or "video",
        # Готов ли ролик к предпросмотру и прожигу: свой — сразу после загрузки,
        # пресет — после первого выбора.
        "ready": bool(meta),
    }


def catalog(owner, with_presets):
    """Что можно выбрать: сначала свои ролики, потом пресеты."""
    items = _own_items(owner)
    if with_presets:
        items += list(_preset_items().values())
    return [_public(item, owner) for item in items]


def _find(item_id, owner, with_presets):
    item_id = str(item_id or "")
    if not ID_RE.match(item_id):
        raise FootageError(404, "Нет такого ролика")
    if item_id.startswith("p_"):
        item = _preset_items().get(item_id) if with_presets else None
        if not item:
            raise FootageError(404, "Нет такого ролика")
        return item
    meta = _read_meta(_prepared_dir(item_id, owner))
    if not meta:
        raise FootageError(404, "Нет такого ролика")
    return {**meta, "id": item_id, "kind": "own", "category": "own"}


def available(item_id, owner, with_presets):
    """Whether a queued render can still resolve this prepared insert."""
    try:
        _find(item_id, owner, with_presets)
    except FootageError:
        return False
    return True


def _check_upload_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise FootageError(499, "Загрузка прервана")


def _stop_upload_process(proc):
    """A disconnected upload must not leave FFmpeg or its children running."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                return
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=2)
        else:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def _run_media(command, *, timeout, check, text=False, cancel_event=None):
    """Run upload media stages with a request-local cancellation signal."""
    if cancel_event is None:
        return subprocess.run(command, capture_output=True, text=text,
                              timeout=timeout, check=check)
    _check_upload_cancel(cancel_event)
    options = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": text}
    if os.name == "posix":
        options["start_new_session"] = True
    proc = subprocess.Popen(command, **options)
    try:
        deadline = time.monotonic() + timeout
        while True:
            _check_upload_cancel(cancel_event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                stdout, stderr = proc.communicate(timeout=min(0.25, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        _check_upload_cancel(cancel_event)
        result = subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)
        if check and result.returncode:
            raise subprocess.CalledProcessError(result.returncode, command,
                                                output=stdout, stderr=stderr)
        return result
    finally:
        _stop_upload_process(proc)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


def _probe(path, cancel_event=None):
    try:
        done = _run_media(
            [FFPROBE, "-v", "error", *INPUT_GUARD, "-show_entries",
             "stream=codec_type,codec_name,width,height:stream_tags=rotate:stream_side_data=rotation:"
             "format=duration,format_name", "-of", "json", path],
            text=True, timeout=30, check=True, cancel_event=cancel_event)
        data = json.loads(done.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise FootageError(400, "Файл не читается как видео или изображение") from exc
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video or not video.get("width") or not video.get("height"):
        raise FootageError(400, "В файле нет видео или изображения")
    try:
        width, height = int(video["width"]), int(video["height"])
    except (TypeError, ValueError, OverflowError) as exc:
        raise FootageError(400, "Некорректное разрешение файла") from exc
    if (min(width, height) < 1 or max(width, height) > MAX_SOURCE_SIDE
            or width * height > MAX_SOURCE_PIXELS
            or max(width, height) > min(width, height) * MAX_ASPECT_RATIO):
        raise FootageError(400, "Разрешение файла слишком велико: до 8192 пикселей по стороне, "
                                "36 Мп и пропорций 16:1")
    # Ролик с телефона часто лежит боком с пометкой поворота: ffmpeg при
    # обработке повернёт его сам, и считать размеры надо уже повёрнутыми.
    turn = (video.get("tags") or {}).get("rotate")
    for side in video.get("side_data_list") or []:
        turn = side.get("rotation", turn)
    try:
        if abs(int(float(turn or 0))) % 180 == 90:
            width, height = height, width
    except (TypeError, ValueError):
        pass
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0

    codec = (video.get("codec_name") or "").lower()
    fmt = ((data.get("format") or {}).get("format_name") or "").lower()
    # Второй замок после -format_whitelist: ffprobe назвал формат — он из списка.
    if fmt.split(",")[0] not in INPUT_FORMATS:
        raise FootageError(400, "Файл не читается как видео или изображение")
    is_image = (
        duration < 0.1 and (
            codec in IMAGE_CODECS or any(part in fmt for part in ("image", "jpeg", "png", "webp", "bmp"))
        )
    )
    if not is_image and duration < 1:
        raise FootageError(400, "Видео короче секунды")
    return {"width": width, "height": height,
            "duration": 5.0 if is_image else duration,
            "has_audio": False if is_image else any(s.get("codec_type") == "audio" for s in streams),
            "media_type": "image" if is_image else "video"}


def work_size(width, height):
    """Размер рабочей копии: покрывает полосу WORK_W x WORK_H, без увеличения."""
    factor = min(1.0, max(WORK_W / width, WORK_H / height),
                 MAX_WORK_SIDE / max(width, height))
    return _even(width * factor), _even(height * factor)


def preview_size(width, height):
    factor = min(1.0, PREVIEW_SIDE / min(width, height),
                 MAX_PREVIEW_SIDE / max(width, height))
    return _even(width * factor), _even(height * factor)


def _prepare(source, folder, title, thumb=True, source_digest=None, cancel_event=None):
    """Рабочая копия, копия для предпросмотра и описание — одним проходом ffmpeg."""
    info = _probe(source, cancel_event=cancel_event)
    is_image = info.get("media_type") == "image"
    work_w, work_h = work_size(info["width"], info["height"])
    prev_w, prev_h = preview_size(info["width"], info["height"])
    stage = folder + f".tmp{uuid.uuid4().hex[:6]}"
    os.makedirs(stage, exist_ok=True)
    audio = ["-map", "0:a:0?"] if info["has_audio"] else []
    graph = (f"[0:v:0]fps={WORK_FPS},split=2[a][b];"
             f"[a]scale={work_w}:{work_h},setsar=1,format=yuv420p[work];"
             f"[b]scale={prev_w}:{prev_h},setsar=1,format=yuv420p[prev]")
    loop_args = ["-loop", "1"] if is_image else []
    duration_val = str(5) if is_image else str(MAX_SECONDS)
    audio_out_args = (
        ["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"]
        if info["has_audio"] else []
    )
    audio_prev_args = (
        ["-c:a", "aac", "-b:a", "64k", "-ar", "44100", "-ac", "1"]
        if info["has_audio"] else []
    )
    command = [
        FFMPEG, "-y", "-v", "error", "-nostdin", *loop_args,
        "-t", duration_val, *INPUT_GUARD, "-i", source,
        "-filter_complex", graph,
        "-map", "[work]", *audio, *encoder.video_args(),
        *audio_out_args,
        "-movflags", "+faststart", os.path.join(stage, "work.mp4"),
        "-map", "[prev]", *audio, "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
        *audio_prev_args,
        "-movflags", "+faststart", os.path.join(stage, "preview.mp4"),
    ]
    try:
        _run_media(command, timeout=PREPARE_TIMEOUT, check=True,
                   cancel_event=cancel_event)
        if thumb:
            thumb_ss = "0" if is_image else "1"
            _run_media(
                [FFMPEG, "-y", "-v", "error", "-nostdin", "-ss", thumb_ss, *INPUT_GUARD, "-i",
                 os.path.join(stage, "preview.mp4"), "-frames:v", "1", "-q:v", "4",
                 os.path.join(stage, "thumb.jpg")],
                timeout=60, check=False, cancel_event=cancel_event)
        _check_upload_cancel(cancel_event)
        meta = {"title": title, "width": work_w, "height": work_h,
                "duration": round(min(info["duration"], MAX_SECONDS), 2),
                "has_audio": info["has_audio"],
                "media_type": info.get("media_type", "video"),
                "created": int(time.time())}
        if source_digest:
            meta["source_digest"] = source_digest
        with open(os.path.join(stage, "meta.json"), "w", encoding="utf-8") as handle:
            json.dump(meta, handle, ensure_ascii=False)
        # Папка встаёт на место целиком: наполовину готового ролика в каталоге
        # не бывает, и два процесса, готовящие один пресет, не мешают друг другу.
        os.makedirs(os.path.dirname(folder), exist_ok=True)
        if os.path.isdir(folder):
            shutil.rmtree(folder, ignore_errors=True)
        os.replace(stage, folder)
        return meta
    except (OSError, subprocess.SubprocessError) as exc:
        raise FootageError(502, "Не удалось подготовить файл") from exc
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _item_lock(key):
    with _lock:
        return _item_locks.setdefault(key, threading.Lock())


def ensure(item_id, owner, with_presets):
    """Ролик, готовый к прожигу и предпросмотру.

    {"id", "title", "duration", "has_audio", "work", "preview"}. Пресет при
    первом обращении готовится (у 4K — до минуты), дальше отвечает с диска.
    """
    item = _find(item_id, owner, with_presets)
    folder = _prepared_dir(item["id"], owner)
    with _item_lock(folder):
        meta = _read_meta(folder)
        if not meta:
            if item["kind"] != "preset":
                raise FootageError(404, "Нет такого ролика")
            meta = _prepare(item["source"], folder, item["title"], thumb=not item.get("thumb"))
    return {"id": item["id"], "title": meta.get("title") or item.get("title") or "",
            "duration": float(meta["duration"]), "has_audio": bool(meta.get("has_audio")),
            "media_type": meta.get("media_type") or item.get("media_type") or "video",
            # Размер рабочей копии: по нему прожиг считает масштаб меньше 100%.
            "width": int(meta.get("width") or 0), "height": int(meta.get("height") or 0),
            "work": os.path.join(folder, "work.mp4"),
            "preview": os.path.join(folder, "preview.mp4")}


def preview_path(item_id, owner, with_presets):
    """Копия для предпросмотра уже готового ролика или None. Сама не готовит."""
    try:
        item = _find(item_id, owner, with_presets)
    except FootageError:
        return None
    path = os.path.join(_prepared_dir(item["id"], owner), "preview.mp4")
    return path if os.path.isfile(path) else None


def thumb_path(item_id, owner, with_presets):
    try:
        item = _find(item_id, owner, with_presets)
    except FootageError:
        return None
    own = os.path.join(_prepared_dir(item["id"], owner), "thumb.jpg")
    for path in (item.get("thumb"), own):
        if path and os.path.isfile(path):
            return path
    return None


TEASER_SECONDS = 6
TEASER_SIDE = 240
_warming = threading.Lock()


def teaser_path(item_id, owner, with_presets, *, encode_guard=None):
    """Короткий немой отрывок ролика для обложки при наведении в библиотеке.

    Шесть секунд, короткая сторона 240 пикселей, без звука — сотня-другая
    килобайт: сетка обложек не грузит настоящие ролики, а наведение не ждёт
    подготовки 4K-пресета. Делается один раз из самого лёгкого, что есть:
    готовой копии для предпросмотра, иначе из исходника (у 4K это пара секунд
    — читаются только нужные шесть).
    """
    item = _find(item_id, owner, with_presets)
    folder = os.path.join(STORE_DIR, "teasers", "presets" if item["kind"] == "preset" else owner)
    path = os.path.join(folder, item["id"] + ".mp4")
    if os.path.isfile(path):
        return path
    with _item_lock(path):
        if os.path.isfile(path):
            return path
        # Cached reads stay available while upload/encode slots are occupied.
        # A cold teaser uses the same global capacity as other FFmpeg work.
        with encode_guard() if encode_guard else nullcontext():
            prepared = os.path.join(_prepared_dir(item["id"], owner), "preview.mp4")
            source = prepared if os.path.isfile(prepared) else item.get("source")
            if not source or not os.path.isfile(source):
                raise FootageError(404, "Нет такого ролика")
            info = _probe(source)
            width, height = info["width"], info["height"]
            factor = min(1.0, TEASER_SIDE / min(width, height))
            is_image = item.get("media_type") == "image" or info.get("media_type") == "image"
            # Отрывок не с первого кадра: у роликов бывает заставка, а суть — дальше.
            start = 0.0 if is_image else min(5.0, max(0.0, info["duration"] * 0.15))
            os.makedirs(folder, exist_ok=True)
            temporary = path + f".tmp{uuid.uuid4().hex[:6]}.mp4"
            try:
                loop_args = (["-stream_loop", "-1"] if is_image and source.endswith(".mp4")
                             else ["-loop", "1"] if is_image else [])
                subprocess.run(
                    [FFMPEG, "-y", "-v", "error", "-nostdin", *loop_args, "-ss", f"{start:.2f}",
                     "-t", str(TEASER_SECONDS), *INPUT_GUARD, "-i", source, "-an",
                     "-vf", f"fps=24,scale={_even(width * factor)}:{_even(height * factor)},"
                            "setsar=1,format=yuv420p",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "32",
                     "-movflags", "+faststart", temporary],
                    capture_output=True, timeout=120, check=True)
                os.replace(temporary, path)
            except (OSError, subprocess.SubprocessError) as exc:
                raise FootageError(502, "Не удалось сделать отрывок") from exc
            finally:
                try:
                    os.remove(temporary)
                except OSError:
                    pass
    return path


def warm_teasers(owner, with_presets, guard=None, encode_guard=None):
    """Отрывки для всей библиотеки — в фоне, по одному. Первое наведение на
    обложку тогда не ждёт ffmpeg. Второй прогрев, пока идёт первый, не нужен."""
    if not _warming.acquire(blocking=False):
        return

    def run():
        try:
            for item in catalog(owner, with_presets):
                try:
                    if guard is None:
                        teaser_path(item["id"], owner, with_presets,
                                    encode_guard=encode_guard)
                    else:
                        with guard():
                            teaser_path(item["id"], owner, with_presets,
                                        encode_guard=encode_guard)
                except FootageError:
                    pass
                except Exception as exc:  # noqa: BLE001 — optional background warmup
                    # A deleted account or a concurrent operation cancels
                    # warmup. The next catalog visit can try again.
                    print(f"Footage teaser warmup stopped ({type(exc).__name__})", flush=True)
                    break
        finally:
            _warming.release()

    threading.Thread(target=run, name="footage-teasers", daemon=True).start()


def new_upload_path():
    """Куда маршруту складывать тело загрузки, пока оно не проверено."""
    folder = os.path.join(STORE_DIR, "incoming")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, uuid.uuid4().hex + ".upload")


def add_own(owner, source, title, source_digest=None, cancel_event=None):
    """Принять свой ролик: проверить, подготовить копии, положить в библиотеку.

    Исходный файл удаляется в любом случае: хранить оригинал незачем, рабочая
    копия — всё, что нужно прожигу.

    Caller holds the owner lease through lookup and atomic publication. Uploads
    supply the SHA-256 computed while receiving the original body; transformed
    working copies cannot identify retries of older items without this digest.
    """
    try:
        _check_upload_cancel(cancel_event)
        title = " ".join(str(title or "").split())[:80] or "Свой файл"
        items = _own_items(owner)
        if source_digest:
            for item in items:
                if item.get("source_digest") == source_digest and item.get("title") == title:
                    return _public(item, owner)
        if len(items) >= OWN_LIMIT:
            raise FootageError(409, f"В библиотеке уже {OWN_LIMIT} своих файлов. "
                                    "Удалите ненужные и повторите.")
        item_id = "u_" + uuid.uuid4().hex[:12]
        _prepare(source, _prepared_dir(item_id, owner), title,
                 source_digest=source_digest, cancel_event=cancel_event)
        return _public(_find(item_id, owner, False), owner)
    finally:
        try:
            os.remove(source)
        except OSError:
            pass


def add_link(owner, url):
    """Свой ролик по ссылке: первые три минуты, не выше 1080p.

    Адрес сюда приходит уже проверенным (sources.normalize в маршруте): хост
    из списка, без логина, без чужого порта.
    """
    stem = new_upload_path()[:-len(".upload")]
    target = stem + ".mp4"
    try:
        done = subprocess.run(
            yt_dlp_cmd("--no-playlist", "--no-warnings", "--ffmpeg-location", FFMPEG,
                       "--download-sections", f"*0-{MAX_SECONDS}",
                       "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
                       "--merge-output-format", "mp4", "--max-filesize", "800M",
                       "--print", "after_move:%(title)s", "-o", target, url),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=PREPARE_TIMEOUT)
        if done.returncode != 0 or not os.path.isfile(target):
            raise FootageError(502, "Не удалось скачать видео по ссылке")
        title = (done.stdout or "").strip().splitlines()[-1:] or [""]
        return add_own(owner, target, title[0])
    except (OSError, subprocess.SubprocessError) as exc:
        raise FootageError(502, "Не удалось скачать видео по ссылке") from exc
    finally:
        for leftover in (target, target + ".part"):
            try:
                os.remove(leftover)
            except OSError:
                pass


def remove_own(owner, item_id):
    item = _find(item_id, owner, False)
    if item["kind"] != "own":
        raise FootageError(404, "Нет такого ролика")
    shutil.rmtree(_prepared_dir(item["id"], owner), ignore_errors=True)
    try:
        os.remove(os.path.join(STORE_DIR, "teasers", owner, item["id"] + ".mp4"))
    except OSError:
        pass


def remove_owner(owner):
    """Удалить все загруженные ролики удаляемого аккаунта, без preset/local."""
    try:
        owner = str(uuid.UUID(str(owner)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise FootageError(400, "Неизвестный владелец") from exc
    root = os.path.abspath(os.path.join(STORE_DIR, "users"))
    target = os.path.abspath(os.path.join(root, owner))
    if not target.startswith(root + os.sep):
        raise FootageError(400, "Неизвестный владелец")
    if os.path.isdir(target):
        shutil.rmtree(target)
    teaser_root = os.path.abspath(os.path.join(STORE_DIR, "teasers"))
    teaser_target = os.path.abspath(os.path.join(teaser_root, owner))
    if not teaser_target.startswith(teaser_root + os.sep):
        raise FootageError(400, "Неизвестный владелец")
    if os.path.isdir(teaser_target):
        shutil.rmtree(teaser_target)


def cleanup_expired(owner_guard=None):
    """Удалить старые собственные ролики и брошенные временные загрузки.

    Пресеты и локальная библиотека не относятся к данным аккаунтов. Имена
    проверяются до удаления; симлинки и посторонние файлы не обходятся.
    """
    cutoff_own = time.time() - OWN_RETENTION_DAYS * 86400
    cutoff_incoming = time.time() - INCOMING_RETENTION_HOURS * 3600
    counts = {"own": 0, "temporary": 0, "errors": 0}

    def entries(path):
        try:
            with os.scandir(path) as scanned:
                return list(scanned)
        except FileNotFoundError:
            return []
        except OSError as exc:
            counts["errors"] += 1
            print(f"Уборка footage: {path} не прочитан ({exc})", flush=True)
            return []

    def older(entry, cutoff):
        try:
            return entry.stat(follow_symlinks=False).st_mtime < cutoff
        except FileNotFoundError:
            return False
        except OSError as exc:
            counts["errors"] += 1
            print(f"Уборка footage: {entry.path} не проверен ({exc})", flush=True)
            return False

    def entry_is(entry, directory):
        try:
            return (entry.is_dir if directory else entry.is_file)(follow_symlinks=False)
        except OSError as exc:
            counts["errors"] += 1
            print(f"Уборка footage: {entry.path} не проверен ({exc})", flush=True)
            return False

    def remove(path, directory, key):
        try:
            if directory:
                shutil.rmtree(path)
            else:
                os.remove(path)
            counts[key] += 1
        except FileNotFoundError:
            pass  # другой процесс уже закончил или убрал временный файл
        except OSError as exc:
            counts["errors"] += 1
            print(f"Уборка footage: {path} не удалён ({exc})", flush=True)

    incoming = os.path.join(STORE_DIR, "incoming")
    if os.path.isdir(incoming):
        for entry in entries(incoming):
            if (re.fullmatch(r"[a-f0-9]{32}\.(?:upload|mp4|mp4\.part)", entry.name)
                    and entry_is(entry, False)
                    and older(entry, cutoff_incoming)):
                remove(entry.path, False, "temporary")

    users = os.path.join(STORE_DIR, "users")
    if not os.path.isdir(users):
        return counts
    for owner in entries(users):
        try:
            valid_owner = str(uuid.UUID(owner.name)) == owner.name
        except ValueError:
            valid_owner = False
        if not valid_owner or not entry_is(owner, True):
            continue
        try:
            # The service guard excludes account uploads/deletion and keeps
            # render admission fenced while old prepared files are removed.
            with (owner_guard(owner.name) if owner_guard else nullcontext(True)) as safe:
                if not safe:
                    continue
                for entry in entries(owner.path):
                    if not entry_is(entry, True):
                        continue
                    if re.fullmatch(r"[a-f0-9]{12}\.tmp[a-f0-9]{6}", entry.name):
                        if older(entry, cutoff_incoming):
                            remove(entry.path, True, "temporary")
                        continue
                    if not re.fullmatch(r"[a-f0-9]{12}", entry.name):
                        continue
                    meta = _read_meta(entry.path)
                    if meta is None:
                        # После убийства процесса могла остаться папка без готовой
                        # рабочей копии. За сутки новый ffmpeg не должен ещё работать.
                        if older(entry, cutoff_incoming):
                            remove(entry.path, True, "temporary")
                        continue
                    try:
                        created = float(meta["created"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if 0 < created < cutoff_own:
                        remove(entry.path, True, "own")
                        teaser = os.path.join(STORE_DIR, "teasers", owner.name,
                                              entry.name + ".mp4")
                        if os.path.isfile(teaser):
                            remove(teaser, False, "own")
        except Exception as exc:  # noqa: BLE001 — try other owners on an outage
            if (getattr(exc, "status_code", None) == 503
                    and getattr(exc, "detail", None) == "footage_busy"):
                continue  # active upload/preparation; next sweep can retry
            counts["errors"] += 1
            print(f"Уборка footage: владелец {owner.name} пропущен "
                  f"({type(exc).__name__})", flush=True)
    return counts
