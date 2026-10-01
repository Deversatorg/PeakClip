"""Популярные треки для подсказки «что поставить на клип».

В рабочем сервисе звук сюда не скачивается и в клип не вшивается (исключения —
только для личного просмотра: вшивание превью при PEAKCLIP_MUSIC_BURN и полный
трек при PEAKCLIP_MUSIC_FULL, см. music_full.py). Популярную музыку TikTok,
YouTube и Instagram узнают по отпечатку и глушат или блокируют видео, если трек
вшит без лицензии, а сервису, который раздаёт такие файлы, прилетают жалобы.
Поэтому Peakclip только подсказывает трек и место под дроп, а сам трек человек
добавляет в приложении площадки — там лицензия есть (план:
docs/superpowers/plans/2026-09-29-music-trends.md).

Источник — открытый чарт Deezer: без ключа, с позицией, обложкой и официальным
30-секундным превью для прослушивания на странице. Spotify закрыл чарты и
превью для новых приложений, у SoundCloud нет чартов в API и запрещено хранить
треки. Чарт меняется за день, поэтому ответ живёт в кэше шесть часов, а копия
на диске переживает перезапуск и выручает, когда Deezer не отвечает.
"""
import json
import os
import subprocess
import threading
import time
import urllib.parse
import urllib.request

from config import CACHE_DIR, FFMPEG

CHART_URL = "https://api.deezer.com/chart/0/tracks?limit={limit}"
SEARCH_URL = "https://api.deezer.com/search?q={query}&limit={limit}"
TRACK_URL = "https://api.deezer.com/track/{track_id}"
LIMIT = 30
SEARCH_LIMIT = 25
SEARCH_TTL_SECONDS = 600
SEARCH_CACHE_SIZE = 200
QUERY_MAX_LENGTH = 100
TTL_SECONDS = 6 * 3600
TIMEOUT_SECONDS = 8
CACHE_FILE = os.path.join(CACHE_DIR, "music_trends.json")

# Ссылки из ответа уходят в интерфейс как src и href. Пропускаем только то, что
# ведёт на сам Deezer и его CDN: чужой адрес в чарте — повод не показывать поле.
_ALLOWED_HOSTS = ("deezer.com", "dzcdn.net")

_lock = threading.Lock()
_memory = {"at": 0.0, "tracks": None}


class TrendsUnavailable(Exception):
    """Чарта нет ни свежего, ни сохранённого."""


def _safe_url(value):
    if not isinstance(value, str) or not value.startswith("https://"):
        return ""
    host = urllib.parse.urlsplit(value).hostname or ""
    return value if any(host == h or host.endswith("." + h) for h in _ALLOWED_HOSTS) else ""


def _normalize(item):
    artist = ((item.get("artist") or {}).get("name") or "").strip()
    title = (item.get("title_short") or item.get("title") or "").strip()
    if not artist or not title:
        return None
    album = item.get("album") or {}
    return {
        "id": str(item.get("id", "")),
        "title": title,
        "artist": artist,
        "position": int(item.get("position") or 0),
        "duration": int(item.get("duration") or 0),
        "explicit": bool(item.get("explicit_lyrics")),
        "cover": _safe_url(album.get("cover_small") or album.get("cover_medium")),
        "link": _safe_url(item.get("link")),
        # Официальное превью Deezer: слушать на странице, не хранить и не вшивать.
        # Ссылка подписана и живёт около суток — дольше кэша.
        "preview": _safe_url(item.get("preview")),
        # Трек добавляют в приложении, и найти его там проще всего поиском по
        # «исполнитель + название»: у открытого чарта нет идентификаторов TikTok.
        "tiktok": "https://www.tiktok.com/search?q=" + urllib.parse.quote(f"{artist} {title}"),
    }


def _get_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Peakclip/1.0"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or "error" in payload:
        raise ValueError(f"Deezer ответил ошибкой: {payload.get('error') if isinstance(payload, dict) else payload}")
    return payload


def _fetch_chart(limit=LIMIT):
    payload = _get_json(CHART_URL.format(limit=limit))
    tracks = [t for t in (_normalize(item) for item in payload.get("data") or []) if t]
    if not tracks:
        raise ValueError("Deezer вернул пустой чарт")
    return tracks


def _read_disk():
    try:
        with open(CACHE_FILE, encoding="utf-8") as handle:
            saved = json.load(handle)
        return float(saved["at"]), list(saved["tracks"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0, None


def _write_disk(at, tracks):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        temporary = CACHE_FILE + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump({"at": at, "tracks": tracks}, handle, ensure_ascii=False)
        os.replace(temporary, CACHE_FILE)
    except OSError:
        pass   # кэш на диске — удобство, а не условие работы


def trends(now=None):
    """Список треков и возраст данных.

    {"tracks": [...], "updatedAt": <unix>, "stale": bool, "source": "deezer"}.
    stale — Deezer сейчас не ответил и показан прошлый удачный список.
    """
    now = time.time() if now is None else now
    with _lock:
        if _memory["tracks"] is None:
            _memory["at"], _memory["tracks"] = _read_disk()
        if _memory["tracks"] and now - _memory["at"] < TTL_SECONDS:
            return {"tracks": _memory["tracks"], "updatedAt": int(_memory["at"]),
                    "stale": False, "source": "deezer"}
        try:
            tracks = _fetch_chart()
        except (OSError, ValueError) as exc:
            if _memory["tracks"]:
                return {"tracks": _memory["tracks"], "updatedAt": int(_memory["at"]),
                        "stale": True, "source": "deezer"}
            raise TrendsUnavailable(f"Чарт сейчас недоступен: {exc}") from exc
        _memory["at"], _memory["tracks"] = now, tracks
        _write_disk(now, tracks)
        return {"tracks": tracks, "updatedAt": int(now), "stale": False, "source": "deezer"}


class BadQuery(ValueError):
    """Пустой или слишком длинный поисковый запрос."""


_searches = {}   # запрос -> (когда, треки); самый старый вытесняется первым


def search(query, now=None):
    """Поиск трека по исполнителю или названию — тот же вид ответа, что у чарта.

    Человек ищет то, что услышал в ленте, — чарт этого не покроет. Ответ
    кэшируется на десять минут: одинаковые запросы подряд (набрал, стёр
    букву, вернул) не должны каждый раз уходить в Deezer.
    """
    now = time.time() if now is None else now
    query = " ".join(str(query or "").split())
    if len(query) < 2 or len(query) > QUERY_MAX_LENGTH:
        raise BadQuery("Запрос — от 2 до 100 символов")
    key = query.lower()
    with _lock:
        cached = _searches.get(key)
        if cached and now - cached[0] < SEARCH_TTL_SECONDS:
            return {"tracks": cached[1], "query": query}
    try:
        payload = _get_json(SEARCH_URL.format(query=urllib.parse.quote(query), limit=SEARCH_LIMIT))
    except (OSError, ValueError) as exc:
        raise TrendsUnavailable(f"Поиск сейчас недоступен: {exc}") from exc
    tracks = [t for t in (_normalize(item) for item in payload.get("data") or []) if t]
    with _lock:
        _searches[key] = (now, tracks)
        while len(_searches) > SEARCH_CACHE_SIZE:
            _searches.pop(min(_searches, key=lambda k: _searches[k][0]))
    return {"tracks": tracks, "query": query}


def valid_id(track_id):
    """Номер трека Deezer — только цифры: он попадает в адрес запроса и в имя файла."""
    track_id = str(track_id)
    if not track_id.isdigit() or len(track_id) > 20:
        raise BadQuery("Нет такого трека")
    return track_id


def track_raw(track_id):
    """Трек, как его отдаёт Deezer: с полным названием («… (Remix)») и длиной.

    Полное название нужно поиску полного трека (music_full.py): в коротком
    пометки версии нет, и вместо ремикса нашёлся бы оригинал.
    """
    track_id = valid_id(track_id)
    try:
        return _get_json(TRACK_URL.format(track_id=track_id))
    except (OSError, ValueError) as exc:
        raise TrendsUnavailable(f"Трек сейчас недоступен: {exc}") from exc


def track(track_id):
    """Один трек со свежей ссылкой на превью.

    Выбор трека для клипа хранится дольше, чем живёт подписанная ссылка на
    превью (около суток). Когда «Примерить» упирается в протухшую ссылку,
    интерфейс берёт свежую отсюда.
    """
    item = _normalize(track_raw(track_id))
    if item is None:
        raise TrendsUnavailable("Трек сейчас недоступен")
    return item


PREVIEW_MAX_BYTES = 8 * 1024 * 1024   # 30 секунд mp3 — около полумегабайта


def download_preview(track_id, dest):
    """Скачать превью трека во временный файл — для вшивания в клип.

    Только при PEAKCLIP_MUSIC_BURN (личный просмотр, см. settings.py): файл
    живёт ровно один прожиг и удаляется вызывающим (jobs/rerender.py).
    """
    item = track(track_id)
    if not item["preview"]:
        raise TrendsUnavailable("У трека нет превью")
    request = urllib.request.Request(item["preview"], headers={"User-Agent": "Peakclip/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response, open(dest, "wb") as out:
            total = 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > PREVIEW_MAX_BYTES:
                    raise TrendsUnavailable("Превью больше ожидаемого")
                out.write(chunk)
    except (OSError, TrendsUnavailable) as exc:
        try:
            os.remove(dest)
        except OSError:
            pass
        if isinstance(exc, TrendsUnavailable):
            raise
        raise TrendsUnavailable(f"Не удалось скачать превью: {exc}") from exc
    return item


BARS_PER_SECOND = 6     # столбик на 1/6 секунды: лента не грубеет и на коротком клипе
MIN_BARS = 24
MAX_BARS = 3600         # десять минут трека
PEAK_RATE = 8000
PEAK_CACHE_SIZE = 300
_peaks = {}   # id трека -> {"peaks": [...], "duration": секунды}


def loudness(pcm):
    """Форма звука из моно s16le на PEAK_RATE: громкость по отрезкам и длина.

    Столбиков — шесть на секунду, а не фиксированное число: лента в интерфейсе
    рисуется в масштабе клипа, и у трека на три минуты столбик иначе накрывал
    бы две секунды. Общая для превью и полного трека (music_full.py).
    """
    import numpy as np

    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    duration = samples.size / PEAK_RATE
    bars = max(MIN_BARS, min(MAX_BARS, int(round(duration * BARS_PER_SECOND))))
    if samples.size < bars:
        raise ValueError("звук пустой")
    # Громкость отрезка — среднеквадратичная, а не пиковая: пик одного щелчка
    # сделал бы тихое место «громким», а дроп — это плотность, а не щелчок.
    rms = np.array([float(np.sqrt(np.mean(part ** 2)))
                    for part in np.array_split(samples, bars)])
    top = float(rms.max()) or 1.0
    return {"peaks": [round(float(v) / top, 3) for v in rms], "duration": round(duration, 2)}


def peaks(track_id):
    """Форма звука превью — для ленты выбора фрагмента.

    Лента без формы — просто полоса, и где в треке дроп, приходится искать на
    слух. С ней видно громкие места, и они ставятся под пик реакции глазами.
    Превью читается ffmpeg потоком и не сохраняется: наружу уходят только числа.
    """
    item = track(track_id)
    track_id = item["id"]
    with _lock:
        if track_id in _peaks:
            return _peaks[track_id]
    if not item["preview"]:
        raise TrendsUnavailable("У трека нет превью")
    # Адрес уже проверен _safe_url: только https и только CDN Deezer.
    command = [FFMPEG, "-v", "error", "-nostdin", "-protocol_whitelist", "https,tls,tcp",
               "-i", item["preview"], "-ac", "1", "-ar", str(PEAK_RATE), "-f", "s16le", "-"]
    try:
        done = subprocess.run(command, capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise TrendsUnavailable(f"Не удалось прочитать превью: {exc}") from exc
    try:
        answer = loudness(done.stdout)
    except ValueError as exc:
        raise TrendsUnavailable("Превью пустое") from exc
    with _lock:
        _peaks[track_id] = answer
        while len(_peaks) > PEAK_CACHE_SIZE:
            _peaks.pop(next(iter(_peaks)))
    return answer
