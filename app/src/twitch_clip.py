"""Готовый Twitch Clip: данные клипа и откуда его резать.

Режется тот же отрезок, что в клипе, но из записи стрима, а не из файла клипа.
Файл клипа — это то, что получилось в редакторе Twitch: туда впаиваются
субтитры Twitch (замер 2026-10-15: в клипе «Кастинг ******» внизу кадра, в
записи на тех же кадрах — чистая картинка). Нам нужен чистый кадр, чтобы
положить своё оформление.

Где клип лежит в записи, Twitch говорит неточно: videoOffsetSeconds — это
примерно КОНЕЦ клипа, а не начало, и с ошибкой в несколько секунд (замер на
трёх клипах: 9733 при настоящем начале 9708 и длине 25 с; 9776 при 9742 и
30 с; 3866 при 3851 и 15 с). Поэтому начало находится сопоставлением кадров:
клип и окно записи вокруг подсказки Twitch качаются в низком качестве и
сравниваются кадр за кадром.

Файл самого клипа остаётся запасным путём: запись живёт 7–60 дней, а клип —
пока его не удалят; запись бывает только для подписчиков; кадры могут не
совпасть (клип собран в редакторе по-другому). Тогда режется клип целиком,
а если в нём нашлись субтитры Twitch — без нижней полосы, где они лежат
(prepare_clip_file). Чистого варианта Twitch не отдаёт: у клипа два ассета,
горизонтальный SOURCE и вертикальный RECOMPOSED, и субтитры впаяны в оба
(проверено 2026-10-15). Закрашивание текста пробовали — на движущемся теле
остаются заметные пятна, поэтому полоса срезается, а кадр приближается.

Данные берутся тем же открытым GraphQL Twitch, что и снимки клипов записи
(twitch_clips.py), а не через yt-dlp: у клипа yt-dlp называет «автором»
того, кто нарезал клип, а не стримера, и подпись источника вышла бы чужой.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile

import numpy as np
import requests

from config import CACHE_DIR, FFMPEG, FFPROBE, yt_dlp_cmd
from twitch_clips import GQL_HEADERS, GQL_URL

_QUERY = """
query PeakclipClip($slug: ID!) {
  clip(slug: $slug) {
    slug
    title
    durationSeconds
    createdAt
    broadcaster { login displayName }
    video { id }
    videoOffsetSeconds
  }
}
"""

# Twitch режет клипы до минуты. Запас — на случай, если площадка поднимет
# потолок; длиннее этого «клип» — уже не клип, и тариф считать по нему нельзя.
MAX_DURATION = 180


class TwitchClipError(ValueError):
    """Клипа нет или Twitch не ответил. Текст — для человека."""


def _cache_path(slug):
    return os.path.join(CACHE_DIR, f"twitch_clip_{slug}.json")


def _read_cache(slug):
    try:
        with open(_cache_path(slug), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("duration") else None


def _write_cache(slug, info):
    os.makedirs(CACHE_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=CACHE_DIR, prefix=".twitch_clip_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(info, handle, ensure_ascii=False)
        os.replace(tmp, _cache_path(slug))
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _request(slug, session=None):
    session = session or requests
    try:
        response = session.post(
            GQL_URL, json={"query": _QUERY, "variables": {"slug": slug}},
            headers=GQL_HEADERS, timeout=(8, 20), allow_redirects=False)
    except requests.RequestException:
        raise TwitchClipError("Twitch не ответил. Попробуйте ещё раз.") from None
    if response.status_code != 200:
        raise TwitchClipError(
            f"Twitch не отдал данные клипа (HTTP {response.status_code})")
    try:
        payload = response.json()
    except ValueError:
        raise TwitchClipError("Twitch вернул данные клипа неожиданного формата") from None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise TwitchClipError("Twitch не отдал данные клипа")
    return data.get("clip")


def metadata(url, *, use_cache=True, session=None):
    """{slug, url, title, duration, channel, vod_id, vod_offset} клипа.

    `url` — уже проверенный адрес (sources.normalize(..., "twitch_clip")):
    slug берётся из него, а не из присланной строки.
    """
    import sources
    url = sources.normalize(url, "twitch_clip")
    slug = url.rsplit("/", 1)[-1]
    if use_cache:
        cached = _read_cache(slug)
        if cached:
            return cached

    clip = _request(slug, session)
    if not isinstance(clip, dict):
        raise TwitchClipError("Клип не найден: его удалили или ссылка с ошибкой")
    try:
        duration = float(clip.get("durationSeconds") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if not 0 < duration <= MAX_DURATION:
        raise TwitchClipError("Twitch не отдал длительность клипа")
    broadcaster = clip.get("broadcaster") or {}
    video = clip.get("video") or {}
    info = {
        "slug": slug,
        "url": url,
        "title": (clip.get("title") or "").strip(),
        "duration": duration,
        "channel": broadcaster.get("login") or "",
        "channel_name": broadcaster.get("displayName") or "",
        "created_at": clip.get("createdAt") or "",
        # Запись, из которой сделан клип, — только для справки: режется сам клип.
        "vod_id": str(video.get("id") or "") or None,
        "vod_offset": clip.get("videoOffsetSeconds"),
    }
    _write_cache(slug, info)
    return info


def vod_url(vod_id):
    return f"https://www.twitch.tv/videos/{vod_id}"


def twitch_stream(info, where=None):
    """Запись стрима, из которой сделан клип: {slug, channel, created_at,
    vod_id, vod_offset, window}.

    Признаки момента считаются по записи стрима, а не по файлу клипа, —
    по этому их потом и собирают (jobs/beta_export). `vod_offset` —
    подсказка Twitch (примерно конец клипа, с ошибкой в секунды), `window` —
    где кадры клипа нашлись в записи (source); без сверки — None. Работает и
    по `info` из кэша метаданных, где `where` нет.
    """
    where = where or {}
    try:
        offset = float(info.get("vod_offset"))
    except (TypeError, ValueError):
        offset = None
    window = ({"start": float(where["start"]), "end": float(where["end"])}
              if where.get("from_vod") else None)
    return {"slug": info.get("slug") or "", "channel": info.get("channel") or "",
            "created_at": info.get("created_at") or "",
            "vod_id": str(info.get("vod_id") or "") or None,
            "vod_offset": offset, "window": window}


def cached_stream(slug):
    """twitch_stream по кэшу метаданных клипа или None — для оценок, снятых
    до того, как запись стрима легла в момент (2026-11-07)."""
    # slug — имя файла кэша: только знаки, из которых Twitch их составляет.
    if not slug or not str(slug).replace("-", "").replace("_", "").isalnum():
        return None
    info = _read_cache(str(slug))
    return twitch_stream(info) if info else None


# Окно записи, где ищется клип: подсказка Twitch — примерно конец клипа, с
# ошибкой до ~4 с в замерах. Запас с обеих сторон втрое больше ошибки.
SEARCH_BEFORE = 15
SEARCH_AFTER = 15
# Сравнение идёт на крошечных серых кадрах 10 раз в секунду: точность
# начала — 0.1 с, а сравнение минутного клипа занимает доли секунды.
MATCH_FPS = 10
MATCH_W, MATCH_H = 64, 36
# Нижняя четверть кадра не сравнивается: там субтитры Twitch, которых в
# записи нет, — ради них всё и затевается.
MATCH_ROWS = int(MATCH_H * 0.75)
# Совпадение засчитывается, только если оно и близкое (средняя разница
# яркости по 0–255; у настоящих совпадений в замерах 1.6–3.7), и заметно
# лучше остальных сдвигов: на почти неподвижной картинке «лучший» сдвиг
# найдётся всегда, но верить ему нельзя.
MAX_DIFF = 8.0
MAX_DIFF_TO_MEDIAN = 0.6


def _run(cmd, **kwargs):
    return subprocess.run(cmd, check=True, capture_output=True, timeout=600, **kwargs)


def _download_low(url, path, section=None):
    args = ["--no-playlist", "-q", "--no-warnings",
            "-f", "best[height<=360]/worst", "-o", path]
    if section:
        args += ["--download-sections", f"*{section[0]}-{section[1]}"]
    _run(yt_dlp_cmd(*args, "--", url))


def _duration(path):
    out = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=nw=1:nk=1", path], text=True).stdout
    return float(out.strip())


def _grey_frames(path):
    raw = _run([FFMPEG, "-v", "error", "-i", path, "-an",
                "-vf", f"fps={MATCH_FPS},scale={MATCH_W}:{MATCH_H},format=gray",
                "-f", "rawvideo", "-"]).stdout
    frames = np.frombuffer(raw, dtype=np.uint8)
    frames = frames[: frames.size - frames.size % (MATCH_W * MATCH_H)]
    return frames.reshape(-1, MATCH_H, MATCH_W)[:, :MATCH_ROWS].astype(np.float32)


def best_shift(clip_frames, vod_frames):
    """(сдвиг в кадрах, разница) лучшего совпадения клипа с окном записи, или None."""
    count = len(clip_frames)
    if count < MATCH_FPS or len(vod_frames) < count:
        return None
    diffs = np.array([float(np.mean(np.abs(vod_frames[shift:shift + count] - clip_frames)))
                      for shift in range(len(vod_frames) - count + 1)])
    shift = int(np.argmin(diffs))
    best = float(diffs[shift])
    # Строго меньше: на застывшей картинке все сдвиги равны (и медиана — тоже),
    # и тогда «лучший» — любой.
    if best > MAX_DIFF or not best < MAX_DIFF_TO_MEDIAN * float(np.median(diffs)):
        return None
    return shift, best


def source(info, workdir=None):
    """Откуда резать клип: {url, start, end, from_vod, reason}.

    `start`/`end` — секунды в источнике. Из записи — если она доступна и
    кадры клипа в ней нашлись; иначе сам клип целиком. Длина берётся из файла
    клипа, а не из ответа Twitch: Twitch округляет её вниз (25 с у клипа
    длиной 25.9 с), и хвост клипа терялся бы.
    """
    duration = float(info["duration"])
    fallback = {"url": info["url"], "start": 0.0, "end": duration, "from_vod": False}
    with tempfile.TemporaryDirectory(dir=workdir, prefix="twitch_clip_") as tmp:
        clip_path = os.path.join(tmp, "clip.mp4")
        try:
            _download_low(info["url"], clip_path)
            duration = _duration(clip_path)
            fallback["end"] = duration
        except (subprocess.SubprocessError, OSError, ValueError):
            return dict(fallback, reason="не удалось заранее скачать клип для сверки")
        offset = info.get("vod_offset")
        if not info.get("vod_id") or offset is None:
            return dict(fallback, reason="у клипа нет записи стрима")
        lo = max(0, math.floor(float(offset) - duration - SEARCH_BEFORE))
        hi = math.ceil(float(offset) + SEARCH_AFTER)
        vod_path = os.path.join(tmp, "vod.mp4")
        try:
            _download_low(vod_url(info["vod_id"]), vod_path, (lo, hi))
        except (subprocess.SubprocessError, OSError):
            return dict(fallback, reason="запись стрима недоступна")
        try:
            match = best_shift(_grey_frames(clip_path), _grey_frames(vod_path))
        except (subprocess.SubprocessError, OSError, ValueError):
            match = None
        if match is None:
            return dict(fallback, reason="кадры клипа в записи не нашлись")
    start = lo + match[0] / MATCH_FPS
    return {"url": vod_url(info["vod_id"]), "start": round(start, 2),
            "end": round(start + duration, 2), "from_vod": True,
            "reason": f"найден в записи на {start:.1f} с (разница кадров {match[1]:.1f})"}


# --- Субтитры Twitch в файле клипа -----------------------------------------

# Поиск идёт на уменьшенных кадрах 4 раза в секунду: этого хватает, чтобы
# заметить подписи, которые держатся на экране по секунде и дольше.
CAPTION_W, CAPTION_H, CAPTION_FPS = 480, 270, 4
# Где ищутся субтитры: нижние 22% кадра, без краёв. Субтитры Twitch стоят
# по центру внизу (замер на клипе 3: строка букв на 91.5–95% высоты); вторая
# строка, если Twitch её делает, легла бы выше — она тоже в этой полосе.
CAPTION_SEARCH_TOP = 0.78
CAPTION_X = (0.15, 0.85)
# Признак подписи Twitch — белые буквы с тёмной обводкой: белый пиксель рядом
# с почти чёрным. Фиолетовая подсветка слова как признак не годится: у
# стримеров фиолетовый свет, и она «находилась» почти в каждом кадре.
CAPTION_WHITE, CAPTION_DARK = 225, 50
CAPTION_MIN_PIXELS = 40       # пикселей текста на кадр 480×270
# Клип с субтитрами — если подписи есть хотя бы в 3 кадрах и в 3% кадров:
# одиночный белый блик внизу не должен стоить человеку обрезанного кадра.
CAPTION_MIN_FRAMES = 3
CAPTION_MIN_SHARE = 0.03
# Запас над измеренным верхом букв: подсветка слова и обводка выше букв.
CAPTION_MARGIN = 0.025
# Больше четверти кадра не срезается: такую «подпись» лучше оставить, чем
# отдать человеку половину картинки.
CAPTION_MIN_KEEP = 0.75


def _rgb_frames(path):
    raw = _run([FFMPEG, "-v", "error", "-i", path, "-an",
                "-vf", f"fps={CAPTION_FPS},scale={CAPTION_W}:{CAPTION_H}",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]).stdout
    frames = np.frombuffer(raw, dtype=np.uint8)
    size = CAPTION_W * CAPTION_H * 3
    frames = frames[: frames.size - frames.size % size]
    return frames.reshape(-1, CAPTION_H, CAPTION_W, 3)


def _near(mask, radius=2):
    """Пиксели, у которых в квадрате ±radius есть пиксель маски."""
    out = np.zeros_like(mask)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            out |= np.roll(np.roll(mask, dy, 0), dx, 1)
    return out


def caption_tops(frames):
    """Верх строки подписи (доля высоты) в каждом кадре, где она есть."""
    top = int(CAPTION_H * CAPTION_SEARCH_TOP)
    left, right = (int(CAPTION_W * x) for x in CAPTION_X)
    tops = []
    for frame in frames:
        band = frame[top:, left:right].astype(np.int16)
        white = (band > CAPTION_WHITE).all(axis=2)
        dark = (band < CAPTION_DARK).all(axis=2)
        text = (white & _near(dark)) | (dark & _near(white))
        if text.sum() <= CAPTION_MIN_PIXELS:
            continue
        rows = np.nonzero(text.sum(axis=1) > 2)[0]
        if rows.size:
            tops.append((top + rows.min()) / CAPTION_H)
    return tops


def caption_band(frames):
    """Верх полосы субтитров Twitch (доля высоты) или None, если их нет."""
    tops = caption_tops(frames)
    if len(tops) < max(CAPTION_MIN_FRAMES, CAPTION_MIN_SHARE * len(frames)):
        return None
    # Нижний перцентиль, а не минимум: один кадр с бликом выше строки не
    # должен срезать лишнее у всего клипа.
    return float(np.percentile(tops, 5))


def _dimensions(path):
    out = _run([FFPROBE, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
               text=True).stdout
    width, height = (int(v) for v in out.strip().split(",")[:2])
    return width, height


def crop_filter(keep, width, height):
    """Срезать низ кадра, оставив долю `keep` высоты, и вернуть прежний размер.

    Ширина урезается в той же доле и по центру: пропорции кадра не меняются,
    и кадрирование дальше работает с обычной картинкой 16:9, просто ближе.
    """
    crop_w = int(width * keep) // 2 * 2
    crop_h = int(height * keep) // 2 * 2
    x = (width - crop_w) // 2 // 2 * 2
    return (f"crop={crop_w}:{crop_h}:{x}:0,"
            f"scale={width}:{height}:flags=lanczos,setsar=1")


def prepare_clip_file(info, workdir, resolution="1080p"):
    """Файл клипа для нарезки, без субтитров Twitch: {path, cropped, keep, note}.

    Клип качается целиком в выбранном качестве. Если в нём нашлись субтитры
    Twitch, нижняя полоса с ними срезается с запасом, а кадр возвращается к
    исходному размеру. Нарезка дальше берёт буфер из этого файла (cutter,
    `local_source`), так что и горизонтальная версия, и вертикаль, и чистый
    мастер для перерисовок уже без них.
    """
    import encoder
    height = int(str(resolution).rstrip("p") or 1080)
    source_path = os.path.join(workdir, "buffer_twitch_clip_source.mp4")
    _run(yt_dlp_cmd("--no-playlist", "-q", "--no-warnings",
                    "-f", f"best[height<={height}]/best", "-o", source_path,
                    "--", info["url"]))
    band = caption_band(_rgb_frames(source_path))
    if band is None:
        return {"path": source_path, "cropped": False, "keep": 1.0,
                "note": "субтитров Twitch в клипе нет"}
    keep = round(band - CAPTION_MARGIN, 3)
    if keep < CAPTION_MIN_KEEP:
        return {"path": source_path, "cropped": False, "keep": 1.0,
                "note": (f"субтитры Twitch не убраны: полоса начинается на "
                         f"{band:.0%} высоты, срезать пришлось бы слишком много")}
    width, full_height = _dimensions(source_path)
    clean_path = os.path.join(workdir, "buffer_twitch_clip_clean.mp4")
    _run([FFMPEG, "-v", "error", "-y", "-i", source_path,
          "-vf", crop_filter(keep, width, full_height), *encoder.intermediate_args(),
          "-c:a", "copy", clean_path])
    try:
        os.remove(source_path)
    except OSError:
        pass
    return {"path": clean_path, "cropped": True, "keep": keep,
            "note": (f"субтитры Twitch срезаны: убрано {1 - keep:.0%} высоты снизу, "
                     f"кадр приближен в {1 / keep:.2f} раза")}


def moment(info, where=None):
    """Единственный момент прогона: весь клип, без подгонки границ.

    Окно зафиксировано (final_window): нарезка не сдвигает его по речи и не
    добавляет разгон перед событием — границы выбрал тот, кто делал клип.
    `where` — ответ source(); без него окно — файл клипа от нуля до длины.
    """
    from clip_contract import with_final_window
    where = where or {"start": 0.0, "end": float(info["duration"])}
    start, end = float(where["start"]), float(where["end"])
    whole = int(start)
    candidate = {
        "candidate_id": f"{info['slug']}-clip",
        "vod_id": info["slug"],
        "mode": "clip",
        "time": f"{whole // 3600:02d}:{whole % 3600 // 60:02d}:{whole % 60:02d}",
        "event_seconds": start,
        "clip_start": start,
        "clip_end": end,
        "title": info.get("title") or "",
        "score": 1.0,
    }
    return with_final_window(candidate, start, end, source="twitch_clip")
