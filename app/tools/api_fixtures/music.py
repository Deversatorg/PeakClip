"""Сценарии: вкладка «Музыка» — чарт, поиск, трек, форма звука.

Запросы шлёт musicCatalogController (чарт и поиск) и legacy.js: loadShape
(peaks) и retryMusicPreview (track). Сторона — M.

Deezer не трогаем: подменён один вызов `music_trends._get_json` — он отдаёт
ответ в форме Deezer (чарт, поиск, трек) или ошибку сети. Разбор ответа,
фильтр ссылок, проверка запроса и номера трека, кэш и тексты отказов —
настоящий код. Кэши модуля очищаются перед каждым сценарием.
"""
import os
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace

from .engine import scenario, skipped

AREA = "music"
TRENDS = "GET /api/music/trends"
SEARCH = "GET /api/music/search"
TRACK = "GET /api/music/track/{track_id}"
PEAKS = "GET /api/music/peaks/{track_id}"

# updatedAt — целое unix-время: нормализация меняет только строки, поэтому часы модуля
# стоят на месте, иначе каждый запуск давал бы новый файл.
NOW = 1_800_000_000
DEEZER_NOTE = ("Подмена: music_trends._get_json отдаёт ответ в форме Deezer вместо "
               "сетевого запроса; разбор и фильтр ссылок — настоящие. Часы модуля "
               "(music_trends.time) стоят на 1800000000.")


def deezer_track(n, *, preview=True, foreign_link=False):
    return {
        "id": 3135550 + n, "title": f"Track {n}", "title_short": f"Track {n}", "position": n,
        "duration": 180 + n, "explicit_lyrics": n == 2,
        "artist": {"name": f"Artist {n}"},
        "album": {"cover_small": f"https://e-cdns-images.dzcdn.net/images/cover/{n}/56x56.jpg"},
        # Чужой адрес в ответе Deezer интерфейс не получает: _safe_url его снимает.
        "link": "https://evil.example/track" if foreign_link else f"https://www.deezer.com/track/{3135550 + n}",
        "preview": f"https://cdnt-preview.dzcdn.net/api/1/1/{n}/preview.mp3" if preview else "",
    }


CHART = {"data": [deezer_track(1), deezer_track(2), deezer_track(3, foreign_link=True)]}


def answers(url):
    """Ответ «Deezer» по адресу запроса, как его строит music_trends."""
    if "/chart/" in url:
        return CHART
    if "/search?" in url:
        return {"data": [deezer_track(7)]}
    if url.endswith("/track/3135599"):
        return deezer_track(49, preview=False)
    if "/track/" in url:
        return deezer_track(int(url.rsplit("/", 1)[1]) - 3135550)
    raise ValueError(f"нет ответа для {url}")


@contextmanager
def deezer(w, reply=answers):
    """Чистые кэши music_trends и подменённый вызов Deezer на время сценария."""
    import music_trends
    music_trends._memory.update({"at": 0.0, "tracks": None})   # noqa: SLF001 — кэш модуля
    music_trends._searches.clear()                               # noqa: SLF001
    music_trends._peaks.clear()                                  # noqa: SLF001
    try:
        os.remove(music_trends.CACHE_FILE)
    except OSError:
        pass
    from .footage import forget_counters
    try:
        with ExitStack() as stack:
            stack.enter_context(w.patched(music_trends, "_get_json", reply))
            stack.enter_context(w.patched(music_trends, "time", SimpleNamespace(time=lambda: NOW)))
            yield music_trends
    finally:
        # Поиск, трек и форма звука считаются по вошедшему (music-search).
        forget_counters(w, ("music-search",))


def offline(_url):
    raise OSError("сеть недоступна")


# --- GET /api/music/trends -------------------------------------------------------

@scenario(TRENDS, "ok", 200, area=AREA,
          notes="Три трека; у третьего чужая ссылка — поле link пустое. burn и full — настройки по умолчанию (false). "
                + DEEZER_NOTE)
def trends_ok(w):
    with deezer(w):
        return w.guest.get("/api/music/trends")


@scenario(TRENDS, "stale", 200, area=AREA,
          notes="Deezer не ответил, показан прошлый удачный чарт: stale = true. Возраст кэша сдвинут "
                "назад на семь часов (TTL шесть). " + DEEZER_NOTE)
def trends_stale(w):
    with deezer(w) as music_trends:
        music_trends.trends()
        music_trends._memory["at"] -= 7 * 3600   # noqa: SLF001
        with w.patched(music_trends, "_get_json", offline):
            return w.guest.get("/api/music/trends")


@scenario(TRENDS, "unavailable", 503, area=AREA,
          notes="Deezer не ответил, а прошлого чарта нет. " + DEEZER_NOTE)
def trends_unavailable(w):
    with deezer(w, offline):
        return w.guest.get("/api/music/trends")


# --- GET /api/music/search -------------------------------------------------------

@scenario(SEARCH, "ok", 200, area=AREA, notes=DEEZER_NOTE)
def search_ok(w):
    with deezer(w):
        return w.owner.client.get("/api/music/search", params={"q": "night drive"})


@scenario(SEARCH, "bad_query", 400, code="Запрос — от 2 до 100 символов", area=AREA,
          notes="Одна буква: отказ до запроса в Deezer.")
def search_bad_query(w):
    with deezer(w):
        return w.owner.client.get("/api/music/search", params={"q": "a"})


@scenario(SEARCH, "invalid_body", 422, area=AREA, notes="Нет параметра q.")
def search_no_query(w):
    with deezer(w):
        return w.owner.client.get("/api/music/search")


@scenario(SEARCH, "unavailable", 503, area=AREA, notes=DEEZER_NOTE)
def search_unavailable(w):
    with deezer(w, offline):
        return w.owner.client.get("/api/music/search", params={"q": "night drive"})


# --- GET /api/music/track/{track_id} -----------------------------------------------

@scenario(TRACK, "ok", 200, area=AREA, notes="Свежая ссылка на превью. " + DEEZER_NOTE)
def track_ok(w):
    with deezer(w):
        return w.owner.client.get("/api/music/track/3135551")


@scenario(TRACK, "not_found", 404, code="Нет такого трека", area=AREA,
          notes="Номер не из цифр: отказ до запроса в Deezer.")
def track_bad_id(w):
    with deezer(w):
        return w.owner.client.get("/api/music/track/abc")


@scenario(TRACK, "unavailable", 503, area=AREA, notes=DEEZER_NOTE)
def track_unavailable(w):
    with deezer(w, offline):
        return w.owner.client.get("/api/music/track/3135551")


# --- GET /api/music/peaks/{track_id} -----------------------------------------------

@scenario(PEAKS, "not_found", 404, code="Нет такого трека", area=AREA,
          notes="Номер не из цифр: отказ до запроса в Deezer.")
def peaks_bad_id(w):
    with deezer(w):
        return w.owner.client.get("/api/music/peaks/abc")


@scenario(PEAKS, "no_preview", 503, code="У трека нет превью", area=AREA,
          notes="У трека Deezer пустое превью. " + DEEZER_NOTE)
def peaks_no_preview(w):
    with deezer(w):
        return w.owner.client.get("/api/music/peaks/3135599")


skipped(PEAKS, "ok", "Успешная форма звука: ffmpeg читает превью прямо с CDN Deezer по https, "
        "без сети снятие невозможно, а подмена ffmpeg сделала бы ответ выдуманным.")
