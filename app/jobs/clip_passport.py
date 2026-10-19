"""Паспорт файла клипа — что в нём на самом деле (бета, 2026-10-19).

Оценка «0 · сломан» говорит, что человек увидел: нет звука, плохая картинка,
звук не совпадает с картинкой. Чинить по ней нечего, если файла уже нет, а
файлы живут retention_days и уходят с уборкой; хранить сломанные клипы дольше
ради разбора — дорого и почти всегда лишне. Поэтому в минуту такой оценки с
файлов, которые человек видел (активная версия под главными именами в папке
прогона), снимается паспорт: дорожки, длительности, сдвиг звука, громкость. Он
весит сотни байт, лежит в снимке момента оценки (clip_feedback.rate) и
переживает и файлы, и нарезку; по нему ищут закономерности — у какого
источника, кодера или версии клипы ломаются (cli.py beta-broken).

Здесь только факты. Что из них считать поломкой, решает findings() — в минуту
разбора, а не записи: пороги можно поправить и пересчитать по старым паспортам.
"""
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

from config import FFMPEG, FFPROBE, OUTPUT_DIR
from jobs import clip_versions

# Оценка ждёт паспорт, поэтому у каждого вызова потолок по времени. Звук
# клипа на 45 с раскодируется за доли секунды; потолок — для больного файла.
PROBE_SECONDS = 15
VOLUME_SECONDS = 30

# Пороги находок. Цифровая тишина у volumedetect — −91 дБ; речь и игра —
# около −30…−15 дБ в среднем, пики — у нуля.
SILENT_PEAK_DB = -50.0
OFFSET_SECONDS = 0.1
LENGTH_GAP_SECONDS = 0.5

# Находки словами — для отчёта. Порядок — порядок важности.
FINDING_WORDS = {
    "missing": "файла нет на диске",
    "unreadable": "файл не читается",
    "no_video": "нет видео",
    "no_audio": "нет звуковой дорожки",
    "silent": "звук — тишина",
    "offset": "звук сдвинут",
    "length": "звук и видео разной длины",
}


def _number(value, cast=float):
    try:
        number = cast(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None   # NaN — тоже «не знаем»


def _fps(rate):
    """«30000/1001» → 29.97; «0/0» и мусор → None."""
    try:
        top, _, bottom = str(rate or "").partition("/")
        value = float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return None
    return round(value, 3) if value > 0 else None


def _volume(path):
    """(средняя, пиковая) громкость первой звуковой дорожки, дБ, или (None, None).

    Раскодируется только звук (-map 0:a:0): видео volumedetect не нужно, а его
    декодирование заняло бы в десять раз больше (см. cutter.get_mean_volume).
    """
    try:
        done = subprocess.run(
            [FFMPEG, "-hide_banner", "-nostdin", "-nostats", "-i", path,
             "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=VOLUME_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None, None
    found = {name: float(value) for name, value in
             re.findall(r"(mean|max)_volume:\s*(-?\d+(?:\.\d+)?) dB", done.stderr or "")}
    return found.get("mean"), found.get("max")


def describe(path):
    """Паспорт одного файла: размер, дорожки видео и звука, сдвиг и громкость.

    Не бросает: нет файла — {"error": "missing"}, не читается — "unreadable".
    Путь в паспорт не пишется: он про сервер, а не про клип.
    """
    if not os.path.isfile(path):
        return {"error": "missing"}
    try:
        done = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries",
             "format=duration,bit_rate:stream=codec_type,codec_name,width,height,"
             "avg_frame_rate,pix_fmt,channels,sample_rate,start_time,duration,nb_frames",
             "-of", "json", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=PROBE_SECONDS, check=True)
        data = json.loads(done.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"error": "unreadable", "size": os.path.getsize(path)}
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    passport = {"size": os.path.getsize(path), "duration": _number(fmt.get("duration")),
                "bit_rate": _number(fmt.get("bit_rate"), int), "video": None, "audio": None}
    if video:
        passport["video"] = {
            "codec": video.get("codec_name"), "width": video.get("width"),
            "height": video.get("height"), "fps": _fps(video.get("avg_frame_rate")),
            "pix_fmt": video.get("pix_fmt"), "start": _number(video.get("start_time")),
            "duration": _number(video.get("duration")),
            "frames": _number(video.get("nb_frames"), int)}
    if audio:
        mean_db, max_db = _volume(path)
        passport["audio"] = {
            "codec": audio.get("codec_name"), "channels": audio.get("channels"),
            "sample_rate": _number(audio.get("sample_rate"), int),
            "start": _number(audio.get("start_time")), "duration": _number(audio.get("duration")),
            "mean_db": mean_db, "max_db": max_db}
    if video and audio:
        for key, field in (("offset", "start"), ("gap", "duration")):
            a, v = passport["audio"][field], passport["video"][field]
            passport[key] = round(a - v, 3) if a is not None and v is not None else None
    return passport


def passport(job, record, kept=None):
    """Паспорт клипа на минуту оценки: какая версия активна и что в её файлах.

    Файлы — под главными именами в папке прогона: там всегда активная версия
    (jobs/clip_versions), та самая, что играет окно клипа и отдаёт «Скачать».

    `kept` — паспорт прежней оценки 0 этого клипа. Каждое нажатие на причину
    шлёт оценку целиком заново, а паспорт клипа 45 с 1080p снимается секунды
    (замер 2026-10-19 на dev-стеке: 1,6 с вертикаль и 2,8 с горизонталь).
    Пока активна та же версия и её файлы прочитались, он берётся как есть:
    прожиг, перекадрирование и переключение дают другую версию.
    """
    folder = os.path.join(OUTPUT_DIR, str(job.id))
    names = {"vertical": record.get("vertical_file"), "horizontal": record.get("clip")}
    any_name = next((name for name in names.values() if name), None)
    history = (clip_versions.load(folder, clip_versions.clean_base_of(any_name))
               if any_name else None)
    active = (history or {}).get("active") or "v1"
    if (kept and kept.get("version") == active
            and not any((item or {}).get("error") for item in (kept.get("files") or {}).values())):
        return kept
    entry = clip_versions.entry_of(history, active) if history else None
    paths = {kind: os.path.join(folder, os.path.basename(str(name)))
             for kind, name in names.items() if name}
    # Файлы читаются разом: ждёт человек, а не очередь.
    with ThreadPoolExecutor(max_workers=max(1, len(paths))) as pool:
        files = dict(zip(paths, pool.map(describe, paths.values())))
    return {"version": active, "version_kind": (entry or {}).get("kind") or "original",
            "encoder": (job.facts or {}).get("encoder") or "", "files": files}


def findings(described):
    """Что в паспорте одного файла похоже на поломку — коды FINDING_WORDS."""
    if not described:
        return []
    if described.get("error"):
        return ["missing" if described["error"] == "missing" else "unreadable"]
    found = []
    if not described.get("video"):
        found.append("no_video")
    audio = described.get("audio")
    if not audio:
        found.append("no_audio")
    elif audio.get("max_db") is not None and audio["max_db"] <= SILENT_PEAK_DB:
        found.append("silent")
    if abs(described.get("offset") or 0) >= OFFSET_SECONDS:
        found.append("offset")
    if abs(described.get("gap") or 0) >= LENGTH_GAP_SECONDS:
        found.append("length")
    return found


def summary(described):
    """Паспорт одного файла одной строкой — для отчёта."""
    if not described:
        return "паспорта нет"
    if described.get("error"):
        return FINDING_WORDS["missing" if described["error"] == "missing" else "unreadable"]
    parts = []
    video = described.get("video")
    if video:
        parts.append(f"{video.get('width')}×{video.get('height')}"
                     + (f", {video['fps']:g} к/с" if video.get("fps") else "")
                     + f", {video.get('codec') or '?'}"
                     + (f", {video['duration']:.1f} с" if video.get("duration") else ""))
    else:
        parts.append("видео нет")
    audio = described.get("audio")
    if not audio:
        parts.append("звуковой дорожки нет")
    else:
        level = (f"{audio['mean_db']:.0f} дБ, пик {audio['max_db']:.0f}"
                 if audio.get("mean_db") is not None and audio.get("max_db") is not None
                 else "громкость не измерена")
        parts.append(f"звук {audio.get('codec') or '?'}, {level}")
    if abs(described.get("offset") or 0) >= OFFSET_SECONDS:
        parts.append(f"звук сдвинут на {described['offset']:+.2f} с")
    gap = described.get("gap") or 0
    if abs(gap) >= LENGTH_GAP_SECONDS:
        parts.append(f"звук {'длиннее' if gap > 0 else 'короче'} видео на {abs(gap):.1f} с")
    return " · ".join(parts)
