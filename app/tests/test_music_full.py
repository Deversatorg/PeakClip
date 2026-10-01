"""Полный трек для вкладки «Музыка»: выбор находки, кэш и уборка.

Без сети: поиск и скачивание подменены, звук генерирует настоящий ffmpeg —
форма считается тем же кодом, что в работе.

    py tests/test_music_full.py
"""
import os
import subprocess
import sys
import tempfile
import time
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: E402
import music_full as mf  # noqa: E402
import music_trends as mt  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


def found(title, seconds, channel="Someone", url="https://www.youtube.com/watch?v=x"):
    return {"title": title, "duration": seconds, "channel": channel, "url": url}


print("какая находка — тот самый трек")
results = [
    found("Tame Impala - Dracula (Official Video)", 234),
    found("Tame Impala - Dracula (Lyrics)", 206, url="https://www.youtube.com/watch?v=lyrics"),
    found("Tame Impala - Dracula (JENNIE Remix)", 210, url="https://www.youtube.com/watch?v=remix"),
    found("Tame Impala - Dracula (slowed + reverb)", 209),
]
pick = mf.choose(results, "Tame Impala", "Dracula", 209)
check("ремикс и замедленная версия не подходят, хотя ближе по длине",
      pick["url"], "https://www.youtube.com/watch?v=lyrics")
pick = mf.choose(results, "Tame Impala", "Dracula (JENNIE Remix)", 210)
check("выбран ремикс — ищется ремикс", pick["url"], "https://www.youtube.com/watch?v=remix")
pick = mf.choose(results, "Tame Impala", "Dracula (with JENNIE)", 209)
check("трек с гостем — запись, где гость назван, хоть она и «Remix»",
      pick["url"], "https://www.youtube.com/watch?v=remix")
slowed_guest = [found("Dracula ft. JENNIE (slowed)", 209)]
check("гость в названии не прощает замедленную версию",
      mf.choose(slowed_guest, "Tame Impala", "Dracula (with JENNIE)", 209), None)
check("гости разбираются из пометки", mf._guests("Song (feat. Aya & Bo, Cy) [with Di]"),
      ["aya", "bo", "cy", "di"])
check("клип с заставкой на 25 секунд длиннее — мимо",
      mf.choose(results[:1], "Tame Impala", "Dracula", 209), None)
check("без адреса находка бесполезна",
      mf.choose([found("Dracula", 209, url="")], "Tame Impala", "Dracula", 209), None)
check("часовая версия — не трек",
      mf.choose([found("Dracula", 3600)], "Tame Impala", "Dracula", 0), None)
own = [found("Dracula", 205, url="https://www.youtube.com/watch?v=fan"),
       found("Dracula", 213, channel="Tame Impala - Topic", url="https://www.youtube.com/watch?v=own")]
check("канал исполнителя выигрывает у чуть более близкой по длине записи",
      mf.choose(own, "Tame Impala", "Dracula", 209)["url"], "https://www.youtube.com/watch?v=own")
same = [found("Dracula", 207, url="https://www.youtube.com/watch?v=first"),
        found("Dracula", 211, url="https://www.youtube.com/watch?v=second")]
check("при равенстве — та, что выше в выдаче",
      mf.choose(same, "Tame Impala", "Dracula", 209)["url"], "https://www.youtube.com/watch?v=first")
check("«Live» в самом названии трека — не пометка версии",
      mf.choose([found("Rihanna - Live Your Life", 338)], "Rihanna", "Live Your Life", 338) is None, False)

print("адрес находки")
check("чужой хост отброшен", mf._allowed("https://evil.example/watch?v=1", ("youtube.com",)), "")
check("http отброшен", mf._allowed("http://www.youtube.com/watch?v=1", ("youtube.com",)), "")
check("поддомен источника пропущен",
      mf._allowed("https://www.youtube.com/watch?v=1", ("youtube.com",)),
      "https://www.youtube.com/watch?v=1")

print("разбор выдачи yt-dlp")
listing = ("206\thttps://www.youtube.com/watch?v=a\thttps://www.youtube.com/watch?v=a\tNA\tUploader\tSong\twith tab\n"
           "NA\tNA\thttps://evil.example/x\tChan\tUp\tOther\n"
           "мусор\n")
with mock.patch.object(mf.subprocess, "run", return_value=mock.Mock(stdout=listing)) as run:
    parsed = mf._search("Artist Song", "ytsearch6:{query} audio", ("youtube.com",))
check("запрос — одним аргументом, без оболочки", run.call_args[0][0][-1], "ytsearch6:Artist Song audio")
check("строки не по форме пропущены", len(parsed), 2)
check("название с табуляцией не ломает разбор", parsed[0]["title"], "Song\twith tab")
check("нет канала — берётся автор загрузки", parsed[0]["channel"], "Uploader")
check("длина NA — ноль, чужой адрес — пусто", (parsed[1]["duration"], parsed[1]["url"]), (0.0, ""))

print("кэш: трек качается один раз")
tmp = tempfile.mkdtemp()
mf.MUSIC_DIR = os.path.join(tmp, "music")
RAW = {"id": 7, "title": "Dracula", "duration": 4, "artist": {"name": "Tame Impala"}}
downloads = []


def fake_download(url, dest):
    downloads.append(url)
    # Три секунды тишины и секунда громкого звука: форма должна это показать.
    subprocess.run([config.FFMPEG, "-y", "-v", "error",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1", "-c:a", "aac", dest],
                   check=True)


listing = [found("Tame Impala - Dracula", 4, url="https://www.youtube.com/watch?v=ok")]
with mock.patch.object(mt, "track_raw", return_value=RAW) as deezer, \
        mock.patch.object(mf, "_search", return_value=listing) as search, \
        mock.patch.object(mf, "_download", side_effect=fake_download):
    first = mf.ensure("7")
    second = mf.ensure("7")
check("скачан один раз, второй ответ с диска", (len(downloads), search.call_count, deezer.call_count),
      (1, 1, 1))
check("источник и найденное название", (first["source"], first["title"]),
      ("youtube", "Tame Impala - Dracula"))
check("файл лежит в кэше под номером трека",
      (os.path.basename(first["path"]), os.path.isfile(first["path"])), ("7.m4a", True))
check("длина — четыре секунды", abs(first["duration"] - 4.0) < 0.2, True)
quiet, loud = first["peaks"][:len(first["peaks"]) // 2], first["peaks"][-3:]
check("тихое начало и громкий конец", (max(quiet) < 0.05, max(loud) > 0.8), (True, True))
check("второй ответ — тот же", second["peaks"], first["peaks"])
check("файл отдаётся маршруту звука", mf.audio_path("7"), first["path"])
check("не скачанный трек — без файла", mf.audio_path("8"), None)
check("кривой номер — без файла, а не ошибка", mf.audio_path("../7"), None)

print("не нашёлся")
mf._misses.clear()
with mock.patch.object(mt, "track_raw", return_value={**RAW, "id": 9}), \
        mock.patch.object(mf, "_search", return_value=[]) as search:
    for attempt in (1, 2):
        try:
            mf.ensure("9")
            check(f"попытка {attempt}: понятная ошибка", False, True)
        except mf.FullUnavailable:
            check(f"попытка {attempt}: понятная ошибка", True, True)
check("искали на обоих источниках один раз, повтор — из памяти", search.call_count, len(mf.SOURCES))
check("от неудачи файлов не осталось", sorted(os.listdir(mf.MUSIC_DIR)), ["7.json", "7.m4a"])

print("скачивание сорвалось на первом источнике")
mf._misses.clear()
calls = []


def flaky_download(url, dest):
    calls.append(url)
    if len(calls) == 1:
        raise subprocess.CalledProcessError(1, "yt-dlp")
    fake_download(url, dest)


with mock.patch.object(mt, "track_raw", return_value={**RAW, "id": 10}), \
        mock.patch.object(mf, "_search", return_value=listing), \
        mock.patch.object(mf, "_download", side_effect=flaky_download):
    rescued = mf.ensure("10")
check("трек взят со второго источника", rescued["source"], mf.SOURCES[1][0])

print("кривой номер трека")
try:
    mf.ensure("1/../2")
    check("отклонён до сети и диска", False, True)
except mt.BadQuery:
    check("отклонён до сети и диска", True, True)

print("уборка")
for number in range(20, 25):
    for ext in (".m4a", ".json"):
        with open(os.path.join(mf.MUSIC_DIR, f"{number}{ext}"), "w") as handle:
            handle.write("x")
    stamp = time.time() - 1000 + number
    os.utime(os.path.join(mf.MUSIC_DIR, f"{number}.m4a"), (stamp, stamp))
stale = os.path.join(mf.MUSIC_DIR, "_dl_dead.webm")
with open(stale, "w") as handle:
    handle.write("x")
os.utime(stale, (time.time() - 7200, time.time() - 7200))
with mock.patch.object(mf, "KEEP_FILES", 4):
    mf._prune(keep=os.path.join(mf.MUSIC_DIR, "20.m4a"))
left = sorted(os.listdir(mf.MUSIC_DIR))
check("старые треки ушли вместе с описаниями, нужный сейчас — остался",
      [name for name in left if name.startswith("2")],
      ["20.json", "20.m4a", "23.json", "23.m4a", "24.json", "24.m4a"])
check("брошенная загрузка убрана", "_dl_dead.webm" in left, False)

if failures:
    print(f"\n{len(failures)} проверок не прошли: {', '.join(failures)}")
    sys.exit(1)
print("\nвсе проверки прошли")
