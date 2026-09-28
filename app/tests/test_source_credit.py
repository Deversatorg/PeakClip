"""Подпись автора записи: «twitch: ninja», «youtube: MrBeast».

Проверяется цепочка целиком, но без сети: разбор ответа yt-dlp, выбор имени
для каждой платформы, старый кэш без автора и запись описания в метаданные
mp4 (ffmpeg локальный, ролик синтетический на одну секунду).

    py tests/test_source_credit.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import cutter
import utils
from config import FFMPEG, FFPROBE

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


def fake_ytdlp(line):
    return mock.patch.object(utils.subprocess, "run",
                             return_value=SimpleNamespace(stdout=line + "\n"))


def fresh(cache_dir):
    utils._META_CACHE.clear()
    return mock.patch.object(utils, "BASE_DIR", cache_dir)


print("выбор имени автора")
with tempfile.TemporaryDirectory() as tmp:
    # Twitch: логин канала, а не отображаемое имя — по логину канал и находят.
    with fresh(tmp), fake_ytdlp("Большой стрим\t3600.0\tninja\tNA\tNinja"):
        check("twitch берёт логин", utils.source_credit("https://www.twitch.tv/videos/111"),
              "twitch: ninja")
    # YouTube: имя канала, каким его видят зрители, а не @-хендл.
    with fresh(tmp), fake_ytdlp("Video\t600\t@MrBeast\tMrBeast\tMrBeast"):
        check("youtube берёт имя канала",
              utils.source_credit("https://www.youtube.com/watch?v=abcdefghijk"),
              "youtube: MrBeast")
    # Автора не узнать — подписи нет вовсе, а не «twitch: » без имени.
    with fresh(tmp), fake_ytdlp("Video\t600\tNA\tNA\tNA"):
        check("нет автора — пустая строка",
              utils.source_credit("https://www.twitch.tv/videos/222"), "")

print("старый кэш без автора")
with tempfile.TemporaryDirectory() as tmp:
    os.makedirs(os.path.join(tmp, "cache"))
    with open(os.path.join(tmp, "cache", "meta_333.json"), "w", encoding="utf-8") as f:
        json.dump({"title": "Из кэша", "duration": 1234.0}, f)
    url = "https://www.twitch.tv/videos/333"
    # Название и длительность из старого кэша читаются без вызова yt-dlp.
    with fresh(tmp), mock.patch.object(utils.subprocess, "run",
                                       side_effect=AssertionError("yt-dlp не нужен")):
        check("название из старого кэша", utils.get_vod_info(url), ("Из кэша", 1234.0))
    # Автор нужен, а yt-dlp упал (нет сети): кэш не должен потерять данные.
    with fresh(tmp), mock.patch.object(utils.subprocess, "run", side_effect=OSError("offline")):
        check("без сети подписи нет", utils.source_credit(url), "")
        check("без сети название уцелело", utils.get_vod_info(url), ("Из кэша", 1234.0))
    # Сеть вернулась: автор дописывается в тот же кэш.
    with fresh(tmp), fake_ytdlp("Из кэша\t1234.0\tninja\tNA\tNinja"):
        check("автор дописан", utils.source_credit(url), "twitch: ninja")
    with open(os.path.join(tmp, "cache", "meta_333.json"), encoding="utf-8") as f:
        check("кэш с автором", json.load(f).get("author", {}).get("id"), "ninja")

print("описание в метаданных mp4")
tmp = tempfile.mkdtemp()
try:
    # Описание пишется при кодировании, аргументами на каждый выход — здесь
    # проверяется, что ffmpeg действительно кладёт их в mp4 (с +faststart,
    # как в настоящем проходе), а не только что аргументы собраны.
    clip = os.path.join(tmp, "clip_1.mp4")
    subprocess.run([FFMPEG, "-y", "-v", "error",
                    "-f", "lavfi", "-i", "color=c=black:s=320x240:d=1:r=25",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                    *cutter.metadata_args("twitch: ninja"), "-movflags", "+faststart", clip],
                   check=True, capture_output=True)
    probe = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format_tags",
                            "-of", "json", clip], capture_output=True, text=True,
                           encoding="utf-8", check=True)
    tags = {k.lower(): v for k, v in json.loads(probe.stdout)["format"].get("tags", {}).items()}
    check("description", tags.get("description"), "twitch: ninja")
    check("comment", tags.get("comment"), "twitch: ninja")
    check("пустое описание — никаких -metadata", cutter.metadata_args(""), [])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if failures:
    print(f"\n{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("\nвсе проверки пройдены")
