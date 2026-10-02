"""Популярные треки: разбор чарта Deezer, кэш и запасной список.

Без сети: запрос к Deezer подменён.

    py tests/test_music_trends.py
"""
import json
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
import music_trends as mt  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


CHART = {"data": [
    {"id": 1, "title": "Dracula (with JENNIE)", "title_short": "Dracula",
     "link": "https://www.deezer.com/track/1", "duration": 209, "position": 1,
     "explicit_lyrics": True,
     "preview": "https://cdnt-preview.dzcdn.net/api/1/x.mp3?hdnea=exp=1",
     "artist": {"name": "Tame Impala"},
     "album": {"cover_small": "https://cdn-images.dzcdn.net/images/cover/a/56x56.jpg"}},
    # Чужой адрес в поле ссылки не должен попасть в src/href интерфейса.
    {"id": 2, "title": "Song", "link": "https://evil.example/track/2", "position": 2,
     "preview": "http://cdnt-preview.dzcdn.net/plain-http.mp3",
     "artist": {"name": "Artist"}, "album": {"cover_small": "javascript:alert(1)"}},
    # Без исполнителя трек бесполезен для поиска в приложении — пропускаем.
    {"id": 3, "title": "Nameless", "artist": {}},
]}


class FakeResponse:
    def __init__(self, payload):
        self.body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def reset(tmp):
    mt._memory.update({"at": 0.0, "tracks": None})
    mt.CACHE_FILE = os.path.join(tmp, "music_trends.json")


tmp = tempfile.mkdtemp()
mt.CACHE_DIR = tmp

print("разбор чарта")
reset(tmp)
with mock.patch.object(mt.urllib.request, "urlopen", return_value=FakeResponse(CHART)) as net:
    answer = mt.trends(now=1000.0)
tracks = answer["tracks"]
check("пропущен трек без исполнителя", len(tracks), 2)
check("короткое название", tracks[0]["title"], "Dracula")
check("исполнитель", tracks[0]["artist"], "Tame Impala")
check("превью Deezer пропущено", tracks[0]["preview"].startswith("https://cdnt-preview.dzcdn.net/"), True)
check("поиск в TikTok по исполнителю и названию", tracks[0]["tiktok"],
      "https://www.tiktok.com/search?q=Tame%20Impala%20Dracula")
check("чужая ссылка отброшена", tracks[1]["link"], "")
check("превью по http отброшено", tracks[1]["preview"], "")
check("обложка javascript: отброшена", tracks[1]["cover"], "")
check("свежий ответ", answer["stale"], False)
check("один запрос к Deezer", net.call_count, 1)

print("кэш")
with mock.patch.object(mt.urllib.request, "urlopen") as net:
    again = mt.trends(now=1000.0 + 60)
check("в пределах шести часов Deezer не спрашиваем", net.call_count, 0)
check("тот же список", again["tracks"][0]["id"], "1")

print("кэш на диске переживает перезапуск")
mt._memory.update({"at": 0.0, "tracks": None})
with mock.patch.object(mt.urllib.request, "urlopen") as net:
    restored = mt.trends(now=1000.0 + 120)
check("список взят с диска без сети", (net.call_count, restored["tracks"][0]["id"]), (0, "1"))

print("Deezer не отвечает — показываем прошлый список")
with mock.patch.object(mt.urllib.request, "urlopen", side_effect=OSError("timeout")):
    stale = mt.trends(now=1000.0 + mt.TTL_SECONDS + 1)
check("прошлый список помечен устаревшим", (stale["stale"], stale["tracks"][0]["id"]), (True, "1"))

print("Deezer не отвечает, а списка ещё не было")
reset(tempfile.mkdtemp())
raised = None
with mock.patch.object(mt.urllib.request, "urlopen", side_effect=OSError("timeout")):
    try:
        mt.trends(now=5000.0)
    except mt.TrendsUnavailable as exc:
        raised = type(exc)
check("понятная ошибка вместо пустого списка", raised, mt.TrendsUnavailable)

print("Deezer ответил ошибкой")
reset(tempfile.mkdtemp())
raised = None
with mock.patch.object(mt.urllib.request, "urlopen",
                       return_value=FakeResponse({"error": {"type": "Exception", "code": 4}})):
    try:
        mt.trends(now=6000.0)
    except mt.TrendsUnavailable as exc:
        raised = type(exc)
check("ошибка Deezer — это недоступный чарт", raised, mt.TrendsUnavailable)

print("поиск")
mt._searches.clear()
with mock.patch.object(mt.urllib.request, "urlopen", return_value=FakeResponse(CHART)) as net:
    found = mt.search("  tame   impala  ", now=100.0)
    check("лишние пробелы убраны из запроса", found["query"], "tame impala")
    check("запрос ушёл закодированным", "q=tame%20impala" in net.call_args[0][0].full_url, True)
    mt.search("TAME IMPALA", now=150.0)
    check("тот же запрос в другом регистре — из кэша", net.call_count, 1)
    mt.search("tame impala", now=100.0 + mt.SEARCH_TTL_SECONDS + 1)
    check("через десять минут — заново", net.call_count, 2)
check("найденные треки разобраны так же, как чарт", found["tracks"][0]["artist"], "Tame Impala")
for bad in ("", "a", "x" * 101):
    try:
        mt.search(bad)
        check(f"запрос {bad[:5]!r} отклонён", False, True)
    except mt.BadQuery:
        check(f"запрос {bad[:5]!r} отклонён", True, True)
with mock.patch.object(mt.urllib.request, "urlopen", side_effect=OSError("timeout")):
    try:
        mt.search("новый запрос", now=200.0)
        check("Deezer молчит — понятная ошибка поиска", False, True)
    except mt.TrendsUnavailable:
        check("Deezer молчит — понятная ошибка поиска", True, True)

print("трек со свежим превью")
with mock.patch.object(mt.urllib.request, "urlopen", return_value=FakeResponse(CHART["data"][0])) as net:
    one = mt.track("1")
check("трек разобран", (one["id"], one["preview"].startswith("https://cdnt-preview.dzcdn.net/")), ("1", True))
check("номер трека в адресе запроса", net.call_args[0][0].full_url, "https://api.deezer.com/track/1")
for bad in ("abc", "1/../2", "9" * 21):
    try:
        mt.track(bad)
        check(f"номер {bad[:6]!r} отклонён", False, True)
    except mt.BadQuery:
        check(f"номер {bad[:6]!r} отклонён", True, True)

print("форма звука превью")
import numpy as np  # noqa: E402

# Три секунды тишины и секунда громкого звука в конце: громкие отрезки должны
# оказаться в последней четверти дорожки.
pcm = np.concatenate([np.zeros(3 * mt.PEAK_RATE, dtype=np.int16),
                      (np.sin(np.arange(mt.PEAK_RATE) / 3) * 20000).astype(np.int16)])
mt._peaks.clear()
with mock.patch.object(mt.urllib.request, "urlopen", return_value=FakeResponse(CHART["data"][0])), \
        mock.patch.object(mt.subprocess, "run", return_value=mock.Mock(stdout=pcm.tobytes())) as ff:
    shape = mt.peaks("1")
    mt.peaks("1")
check("ffmpeg запущен один раз, второй ответ из памяти", ff.call_count, 1)
command = ff.call_args[0][0]
check("ffmpeg читает только https", command[command.index("-protocol_whitelist") + 1], "https,tls,tcp")
check("вход ffmpeg — проверенное превью Deezer",
      command[command.index("-i") + 1].startswith("https://cdnt-preview.dzcdn.net/"), True)
bars = 4 * mt.BARS_PER_SECOND
check("шесть столбиков на секунду звука", len(shape["peaks"]), bars)
check("длительность из числа отсчётов", shape["duration"], 4.0)
# Отсчёты делятся на столбики не нацело: в пограничный попадает пара громких.
check("тишина — ноль", (max(shape["peaks"][:bars * 3 // 4 - 1]), shape["peaks"][bars * 3 // 4 - 1] < 0.05),
      (0.0, True))
check("громкий конец — до единицы", max(shape["peaks"][bars * 3 // 4:]), 1.0)

print("форма звука: границы числа столбиков")
second = np.ones(mt.PEAK_RATE, dtype=np.int16).tobytes()
check("короткий звук — не меньше минимума", len(mt.loudness(second)["peaks"]), mt.MIN_BARS)
try:
    mt.loudness(b"\x00\x00" * 5)
    check("пустой звук отклонён", False, True)
except ValueError:
    check("пустой звук отклонён", True, True)

print("трек, как его отдаёт Deezer")
with mock.patch.object(mt.urllib.request, "urlopen", return_value=FakeResponse(CHART["data"][0])):
    raw = mt.track_raw("1")
check("полное название с пометкой версии", raw["title"], "Dracula (with JENNIE)")
check("номер проверяется до сети", mt.valid_id("42"), "42")

if failures:
    print(f"\n{len(failures)} проверок не прошли: {', '.join(failures)}")
    sys.exit(1)
print("\nвсе проверки прошли")
