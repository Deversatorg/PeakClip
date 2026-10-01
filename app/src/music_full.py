"""Полный трек для подбора фрагмента — только при PEAKCLIP_MUSIC_FULL.

Deezer отдаёт 30 секунд превью, а нужный кусок трека часто лежит вне них:
дроп, второй куплет, концовка. Здесь трек ищется по «исполнитель название» на
YouTube (не нашёлся — на SoundCloud) тем же yt-dlp, которым качаются записи
стримов, и кладётся в кэш: интерфейс рисует по нему ленту и играет любой
фрагмент, прожиг берёт тот же файл.

Лицензии на такой звук нет. Это режим машины, где клипы режут для себя
(settings.music_full, docker-compose.yml); в проде он выключен, и вкладка
«Музыка» работает на превью (план:
docs/superpowers/plans/2026-09-29-music-trends.md).
"""
import glob
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import uuid

import music_trends
from config import CACHE_DIR, FFMPEG, yt_dlp_cmd

MUSIC_DIR = os.path.join(CACHE_DIR, "music")
KEEP_FILES = 40            # треков в кэше; самые давно не тронутые уходят первыми
MAX_SECONDS = 600          # длиннее десяти минут — это уже не трек, а сборник
DURATION_SLACK = 15        # на сколько секунд находка может разойтись с Deezer
MISS_TTL_SECONDS = 600     # не нашёлся — десять минут не ищем заново
SEARCH_TIMEOUT = 45
DOWNLOAD_TIMEOUT = 180

# Порядок — порядок попыток. На YouTube студийная запись есть почти всегда
# («Artist - Topic», официальное аудио); SoundCloud выручает, когда YouTube
# просит вход или трека там нет. «audio» в запросе YouTube сдвигает выдачу от
# клипов с заставками к самой записи.
SOURCES = (
    ("youtube", "ytsearch6:{query} audio", ("youtube.com",)),
    ("soundcloud", "scsearch6:{query}", ("soundcloud.com",)),
)

# Пометки «это другая версия». Находка с такой пометкой годится, только если
# она же есть в названии из Deezer: выбрал ремикс — ищем ремикс, выбрал
# оригинал — замедленная версия той же длины не подходит.
_VERSIONS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"\bslowed\b", r"\bsped\b", r"\bspeed\s*up\b",
    r"\bnightcore\b", r"\breverb\b", r"\b8d\b", r"\blive\b", r"\bcover\b", r"\bkaraoke\b",
    r"\binstrumental\b", r"\bmashup\b", r"\bhours?\b", r"\bloop(ed)?\b", r"\bboosted\b",
    r"432\s*hz", r"\bacoustic\b", r"\bextended\b", r"\btiktok\b", r"\bdemo\b",
    r"\bparody\b", r"\breaction\b", r"\btutorial\b",
))
# Эти пометки прощаются записи, в названии которой есть гость трека: версию
# «(with JENNIE)» на YouTube называют «JENNIE Remix», и это она и есть.
_RELABELS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"\bremix\b", r"\bmix\b", r"\bedit\b",
))
_GUESTS = re.compile(r"[(\[]\s*(?:with|feat\.?|ft\.?|featuring)\s+([^)\]]+)[)\]]", re.IGNORECASE)

_lock = threading.Lock()
_track_locks = {}   # id трека -> замок: два запроса одного трека качают его один раз
_misses = {}        # id трека -> когда не нашёлся


class FullUnavailable(Exception):
    """Полный трек не нашёлся или не скачался — интерфейс остаётся на превью."""


def _paths(track_id):
    return (os.path.join(MUSIC_DIR, f"{track_id}.m4a"),
            os.path.join(MUSIC_DIR, f"{track_id}.json"))


def _cached(track_id):
    audio, meta_path = _paths(track_id)
    if not os.path.isfile(audio):
        return None
    try:
        with open(meta_path, encoding="utf-8") as handle:
            meta = json.load(handle)
        if not meta.get("peaks") or not meta.get("duration"):
            return None
    except (OSError, ValueError):
        return None
    try:
        os.utime(audio)   # «тронут»: уборка убирает давно не тронутые
    except OSError:
        pass
    return {**meta, "path": audio}


def audio_path(track_id):
    """Файл уже скачанного трека или None. Сам ничего не качает."""
    try:
        track_id = music_trends.valid_id(track_id)
    except music_trends.BadQuery:
        return None
    audio = _paths(track_id)[0]
    return audio if os.path.isfile(audio) else None


def _plain(text):
    return re.sub(r"[^\w]+", " ", str(text or "").lower()).strip()


def _other_version(found_title, wanted_text, with_guest):
    rules = _VERSIONS if with_guest else _VERSIONS + _RELABELS
    return any(rule.search(found_title) and not rule.search(wanted_text) for rule in rules)


def _guests(title):
    """Гости трека из пометок «(with …)», «(feat. …)» в названии Deezer."""
    names = []
    for match in _GUESTS.finditer(title):
        names += [_plain(name) for name in re.split(r",|&|\band\b|\bx\b", match.group(1))]
    return [name for name in names if name]


def choose(candidates, artist, title, seconds):
    """Какая находка — тот самый трек, или None.

    Длина почти как у Deezer, пометки версии совпадают. Из подходящих — ближе
    всех по длине; запись с канала самого исполнителя получает фору в пять
    секунд, при равенстве побеждает та, что выше в выдаче. У трека с гостем
    запись, где гость назван, обходит любую без него: у оригинала и версии с
    гостем длина почти одна, и по длине их не различить.
    """
    wanted_text = f"{artist} {title}"
    artist_plain = _plain(artist)
    guests = _guests(title)
    best = None
    for found in candidates:
        length = found.get("duration") or 0
        if not found.get("url") or not 0 < length <= MAX_SECONDS:
            continue
        found_title = found.get("title") or ""
        found_plain = _plain(found_title)
        with_guest = any(name in found_plain for name in guests)
        if _other_version(found_title, wanted_text, with_guest):
            continue
        gap = abs(length - seconds) if seconds else 0.0
        if gap > DURATION_SLACK:
            continue
        own_channel = artist_plain and _plain(found.get("channel")).startswith(artist_plain)
        rank = gap - (5 if own_channel else 0) - (2 * DURATION_SLACK if with_guest else 0)
        if best is None or rank < best[0]:
            best = (rank, found)
    return best[1] if best else None


def _allowed(url, hosts):
    if not isinstance(url, str) or not url.startswith("https://"):
        return ""
    host = urllib.parse.urlsplit(url).hostname or ""
    return url if any(host == h or host.endswith("." + h) for h in hosts) else ""


def _search(query, pattern, hosts):
    """Выдача поиска одним вызовом yt-dlp: без захода на страницу каждой записи."""
    fields = "\t".join(("%(duration)s", "%(webpage_url)s", "%(url)s", "%(channel)s",
                        "%(uploader)s", "%(title)s"))
    done = subprocess.run(
        yt_dlp_cmd("--flat-playlist", "--skip-download", "--no-warnings", "--print", fields,
                   pattern.format(query=query)),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=SEARCH_TIMEOUT)
    found = []
    for line in (done.stdout or "").splitlines():
        parts = line.split("\t", 5)
        if len(parts) != 6:
            continue
        raw_length, page, direct, channel, uploader, title = (p.strip() for p in parts)
        try:
            length = float(raw_length)
        except ValueError:
            length = 0.0
        # yt-dlp печатает NA на месте поля, которого у источника нет.
        channel = channel if channel not in ("NA", "None", "") else uploader
        found.append({"duration": length, "title": title,
                      "channel": "" if channel in ("NA", "None") else channel,
                      "url": _allowed(page, hosts) or _allowed(direct, hosts)})
    return found


def _download(url, dest):
    """Скачать звук и перекодировать в m4a.

    Один формат на всё: AAC в MP4 с таблицей в начале файла. Браузер в нём
    перематывает точно и по частям (Range), и прожиг режет тот же файл с той
    же секунды — примерка и результат совпадают. В mp3 с переменным битрейтом
    перемотка браузера гуляла бы на доли секунды.
    """
    stem = os.path.join(MUSIC_DIR, f"_dl_{uuid.uuid4().hex[:8]}")
    try:
        subprocess.run(
            yt_dlp_cmd("--no-playlist", "--no-warnings", "-q", "-f", "bestaudio/best",
                       "--max-filesize", "80M", "-o", stem + ".%(ext)s", url),
            capture_output=True, timeout=DOWNLOAD_TIMEOUT, check=True)
        sources = [p for p in glob.glob(stem + ".*") if not p.endswith(".part")]
        if not sources:
            raise FullUnavailable("yt-dlp ничего не сохранил")
        packed = stem + "_out.m4a"
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-nostdin", "-i", sources[0], "-vn",
             "-t", str(MAX_SECONDS), "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2",
             "-movflags", "+faststart", packed],
            capture_output=True, timeout=DOWNLOAD_TIMEOUT, check=True)
        os.replace(packed, dest)
    finally:
        for leftover in glob.glob(stem + "*"):
            try:
                os.remove(leftover)
            except OSError:
                pass


def _shape(audio):
    done = subprocess.run(
        [FFMPEG, "-v", "error", "-nostdin", "-i", audio, "-ac", "1",
         "-ar", str(music_trends.PEAK_RATE), "-f", "s16le", "-"],
        capture_output=True, timeout=120, check=True)
    return music_trends.loudness(done.stdout)


def _prune(keep):
    """Оставить KEEP_FILES самых свежих треков и убрать брошенные загрузки."""
    try:
        tracks = sorted(glob.glob(os.path.join(MUSIC_DIR, "*.m4a")), key=os.path.getmtime)
    except OSError:
        return
    now = time.time()
    doomed = [p for p in tracks if not os.path.basename(p).startswith("_dl_")]
    doomed = [p for p in doomed[:max(0, len(doomed) - KEEP_FILES)] if p != keep]
    doomed += [p[:-4] + ".json" for p in doomed]
    doomed += [p for p in glob.glob(os.path.join(MUSIC_DIR, "_dl_*"))
               if now - os.path.getmtime(p) > 3600]
    for path in doomed:
        try:
            os.remove(path)
        except OSError:
            pass


def _track_lock(track_id):
    with _lock:
        return _track_locks.setdefault(track_id, threading.Lock())


def ensure(track_id):
    """Полный трек в кэше: путь к файлу, длина, форма звука и что именно нашлось.

    {"id", "path", "duration", "peaks", "source", "title"}. Первый вызов для
    трека ищет и качает его (обычно 5–15 секунд), следующие отвечают с диска.
    """
    track_id = music_trends.valid_id(track_id)
    with _track_lock(track_id):
        ready = _cached(track_id)
        if ready:
            return ready
        missed = _misses.get(track_id)
        if missed and time.time() - missed < MISS_TTL_SECONDS:
            raise FullUnavailable("Полный трек не нашёлся")

        raw = music_trends.track_raw(track_id)
        artist = ((raw.get("artist") or {}).get("name") or "").strip()
        title = (raw.get("title") or raw.get("title_short") or "").strip()
        if not artist or not title:
            raise FullUnavailable("У трека нет названия или исполнителя")
        seconds = float(raw.get("duration") or 0)

        os.makedirs(MUSIC_DIR, exist_ok=True)
        audio, meta_path = _paths(track_id)
        problems = []
        for source, pattern, hosts in SOURCES:
            try:
                found = choose(_search(f"{artist} {title}", pattern, hosts), artist, title, seconds)
                if not found:
                    problems.append(f"{source}: подходящей записи нет")
                    continue
                _download(found["url"], audio)
                meta = {"id": track_id, "source": source, "title": found["title"],
                        **_shape(audio)}
                temporary = meta_path + ".tmp"
                with open(temporary, "w", encoding="utf-8") as handle:
                    json.dump(meta, handle, ensure_ascii=False)
                os.replace(temporary, meta_path)
                _prune(keep=audio)
                return {**meta, "path": audio}
            except (OSError, ValueError, subprocess.SubprocessError, FullUnavailable) as exc:
                problems.append(f"{source}: {exc}")
                try:
                    os.remove(audio)
                except OSError:
                    pass
        _misses[track_id] = time.time()
        print(f"Full track {track_id} ({artist} — {title}) not found: {'; '.join(problems)}")
        raise FullUnavailable("Полный трек не нашёлся")
