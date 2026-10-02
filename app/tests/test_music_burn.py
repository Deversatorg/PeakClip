"""Вшивание выбранного трека в клип (вкладка «Музыка», jobs/rerender.py).

Граф фильтров и предохранитель PEAKCLIP_MUSIC_BURN проверяются без сети; затем
настоящий ffmpeg сводит сгенерированные видео и трек тем же графом — чтобы
синтаксис графа и длина результата были проверены делом, а не чтением.

    py tests/test_music_burn.py
"""
import os
import subprocess
import sys
import tempfile
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for path in (BASE, os.path.join(BASE, "src")):
    if path not in sys.path:
        sys.path.insert(0, path)

import config  # noqa: E402
import music_trends  # noqa: E402
from jobs import rerender  # noqa: E402
from settings import settings  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


print("граф сведения")
graph = rerender.music_graph("scale=320:240", start=5, volume=0.4, clip_volume=0.8, window=20)
check("видео идёт своей цепочкой", graph.startswith("[0:v]scale=320:240[v];"), True)
check("трек с выбранного места", "atrim=start=5.00" in graph, True)
check("громкость музыки с ползунка", "volume=0.40" in graph, True)
check("громкость клипа с ползунка", "[0:a]volume=0.80[o]" in graph, True)
check("уход трека за 1,5 с до конца окна", "afade=t=out:st=18.50:d=1.5" in graph, True)
check("amix не делит громкость на входы", "normalize=0" in graph, True)
check("длина звука — по клипу", "duration=first" in graph, True)
check("короткое окно — уход с нуля, не с минуса",
      "afade=t=out:st=0.00" in rerender.music_graph("", 0, 1, 1, 1.0), True)
check("пустая цепочка видео — null", rerender.music_graph("", 0, 1, 1, 5).startswith("[0:v]null[v]"), True)
check("фрагмент обрезан по выбранной длине", "atrim=start=5.00:duration=20.00" in graph, True)
check("без вступления — без задержки", "adelay" in graph, False)
delayed = rerender.music_graph("null", 2, 1, 1, 10, offset=3.25)
check("вступление на 3,25 с клипа — задержка 3250 мс", "adelay=3250:all=1" in delayed, True)
check("задержка после затуханий, до добивки тишиной",
      delayed.index("afade=t=out") < delayed.index("adelay") < delayed.index("apad"), True)

print("предохранитель PEAKCLIP_MUSIC_BURN")
folder = tempfile.mkdtemp()
check("без трека — звук клипа как есть", rerender._fetch_music({}, folder), None)
with mock.patch.object(settings, "music_burn", False):
    try:
        rerender._fetch_music({"music": {"track_id": "1"}}, folder)
        check("выключено — отказ, а не молчаливый прожиг без музыки", False, True)
    except rerender.RerenderError as exc:
        check("выключено — отказ, а не молчаливый прожиг без музыки", exc.status, 403)


def fake_download(track_id, dest):
    with open(dest, "wb") as handle:
        handle.write(b"mp3")
    return {"id": track_id}


with mock.patch.object(settings, "music_burn", True), \
        mock.patch.object(music_trends, "download_preview", side_effect=fake_download), \
        mock.patch.object(rerender, "_media_duration", return_value=30.0):
    got = rerender._fetch_music({"music": {"track_id": "42", "start": 3, "volume": 0.5,
                                           "clip_volume": 0.9}}, folder)
check("превью скачано во временный файл в папке клипа",
      (os.path.dirname(got["path"]), os.path.isfile(got["path"])), (folder, True))
check("параметры сведения", (got["start"], got["volume"], got["clip_volume"], got["length"]),
      (3.0, 0.5, 0.9, 30.0))
check("превью — временный файл", got["temp"], True)
rerender._drop_music(got)
check("после прожига превью удалено", os.path.exists(got["path"]), False)

print("полный трек (PEAKCLIP_MUSIC_FULL)")
import music_full  # noqa: E402

cached = os.path.join(folder, "42.m4a")
with open(cached, "wb") as handle:
    handle.write(b"m4a")
full_pick = {"music": {"track_id": "42", "source": "full", "start": 95.5, "length": 22}}
with mock.patch.object(settings, "music_burn", True), \
        mock.patch.object(settings, "music_full", False):
    try:
        rerender._fetch_music(full_pick, folder)
        check("полный трек выключен — отказ", False, True)
    except rerender.RerenderError as exc:
        check("полный трек выключен — отказ", exc.status, 403)
with mock.patch.object(settings, "music_burn", True), \
        mock.patch.object(settings, "music_full", True), \
        mock.patch.object(music_full, "ensure",
                          return_value={"path": cached, "duration": 209.0}) as ensure:
    got = rerender._fetch_music(full_pick, folder)
check("файл — из кэша полного трека", (got["path"], ensure.call_args[0][0]), (cached, "42"))
check("секунда начала — дальше тридцати секунд превью",
      (got["start"], got["fragment"], got["length"]), (95.5, 22.0, 209.0))
rerender._drop_music(got)
check("кэш полного трека после прожига цел", os.path.exists(cached), True)
with mock.patch.object(settings, "music_burn", True), \
        mock.patch.object(settings, "music_full", True), \
        mock.patch.object(music_full, "ensure",
                          side_effect=music_full.FullUnavailable("не нашёлся")):
    try:
        rerender._fetch_music(full_pick, folder)
        check("полный трек не нашёлся — понятный отказ", False, True)
    except rerender.RerenderError as exc:
        check("полный трек не нашёлся — понятный отказ", exc.status, 502)

with mock.patch.object(settings, "music_burn", True), \
        mock.patch.object(music_trends, "download_preview",
                          side_effect=music_trends.TrendsUnavailable("нет сети")):
    try:
        rerender._fetch_music({"music": {"track_id": "42"}}, folder)
        check("трек не скачался — понятный отказ", False, True)
    except rerender.RerenderError as exc:
        check("трек не скачался — понятный отказ", exc.status, 502)

print("настоящий ffmpeg: видео 3 с + трек 5 с")
work = tempfile.mkdtemp()
clip = os.path.join(work, "clip.mp4")
track = os.path.join(work, "track.mp3")
out = os.path.join(work, "out.mp4")
subprocess.run([config.FFMPEG, "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=320x240:d=3",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", clip], check=True)
subprocess.run([config.FFMPEG, "-y", "-v", "error",
                "-f", "lavfi", "-i", "sine=frequency=880:duration=5", track], check=True)
graph = rerender.music_graph("null", start=1, volume=0.6, clip_volume=1.0, window=1.5, offset=1.0)
done = subprocess.run([config.FFMPEG, "-y", "-v", "error", "-i", clip, "-i", track,
                       "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                       "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", out],
                      capture_output=True, text=True)
check("ffmpeg принял граф", (done.returncode, done.stderr.strip()), (0, ""))
probe = subprocess.run([config.FFPROBE, "-v", "error", "-show_entries", "stream=codec_type",
                        "-show_entries", "format=duration", "-of", "default=nw=1", out],
                       capture_output=True, text=True).stdout
check("в результате есть звук", "codec_type=audio" in probe, True)
duration = float([line for line in probe.splitlines() if line.startswith("duration=")][0].split("=")[1])
check("длина — по клипу, а не по треку", abs(duration - 3.0) < 0.25, True)

if failures:
    print(f"\n{len(failures)} проверок не прошли: {', '.join(failures)}")
    sys.exit(1)
print("\nвсе проверки прошли")
