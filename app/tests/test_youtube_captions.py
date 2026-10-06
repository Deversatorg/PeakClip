"""Субтитры YouTube: прямой запрос отбит — тот же трек берётся через yt-dlp.

Без сети: прямой запрос и yt-dlp подменены.

    py tests/test_youtube_captions.py
"""
import json
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
import youtube_captions as yc  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


JSON3 = {"events": [{"tStartMs": 1000, "dDurationMs": 2000,
                     "segs": [{"utf8": "привет"}, {"utf8": "мир", "tOffsetMs": 800}]}]}
INFO = {"subtitles": {}, "automatic_captions": {"ru": [{"url": "https://yt.invalid/tt?lang=ru"}]}}
ytdlp_cmds = []


def fake_ytdlp(cmd, **kw):
    ytdlp_cmds.append(cmd)
    out = cmd[cmd.index("-o") + 1]
    with open(f"{out}.ru.json3", "w", encoding="utf-8") as f:
        json.dump(JSON3, f)
    return mock.Mock(returncode=0)


print("прямой запрос получил 429 — субтитры всё равно есть")
with mock.patch.object(yc, "_fetch_json3", side_effect=OSError("HTTP Error 429")), \
        mock.patch.object(yc.subprocess, "run", side_effect=fake_ytdlp):
    segments, _lang = yc.fetch_captions("https://youtube.com/watch?v=x", "ru", info=INFO,
                                        info_path="/tmp/_ytinfo.json")
check("одна реплика", len(segments), 1)
check("слова и время из трека", [(w["word"], w["start"]) for w in segments[0]["words"]],
      [("привет", 1.0), ("мир", 1.8)])
cmd = ytdlp_cmds[0]
check("автоматические субтитры просятся как автоматические", "--write-auto-subs" in cmd, True)
check("язык трека", cmd[cmd.index("--sub-langs") + 1], "ru")
check("страница видео не разбирается заново", cmd[cmd.index("--load-info-json") + 1],
      "/tmp/_ytinfo.json")

print("и yt-dlp не смог — распознавание речи, как раньше")
with mock.patch.object(yc, "_fetch_json3", side_effect=OSError("HTTP Error 429")), \
        mock.patch.object(yc.subprocess, "run", side_effect=OSError("yt-dlp упал")):
    check("пустой результат, без исключения",
          yc.fetch_captions("https://youtube.com/watch?v=x", "ru", info=INFO), ([], None))

print("прямой запрос прошёл — yt-dlp не нужен")
ytdlp_cmds.clear()
with mock.patch.object(yc, "_fetch_json3", return_value=JSON3), \
        mock.patch.object(yc.subprocess, "run", side_effect=fake_ytdlp):
    segments, _lang = yc.fetch_captions("https://youtube.com/watch?v=x", "ru", info=INFO)
check("реплика есть", len(segments), 1)
check("yt-dlp не вызывался", ytdlp_cmds, [])

print("дорожка — только оригинал на языке речи, не машинный перевод (2026-10-04)")
# Так YouTube отдаёт английское видео (QMzxNfX-uAg): оригинал помечен -orig,
# рядом ~150 переводов, среди них `ru`. Прежний выбор по language="ru" брал перевод.
EN_INFO = {"language": "en", "subtitles": {},
           "automatic_captions": {k: [{"url": f"https://yt.invalid/tt?lang={k}"}]
                                  for k in ("en-orig", "en", "ru", "de", "ab")}}
requested = []


def remember_url(url):
    requested.append(url)
    return JSON3


with mock.patch.object(yc, "_fetch_json3", side_effect=remember_url):
    segments, lang = yc.fetch_captions("https://youtube.com/watch?v=x", None, info=EN_INFO)
check("язык речи определён сам", lang, "en")
check("взят оригинал en-orig", requested[-1].startswith("https://yt.invalid/tt?lang=en-orig"), True)
check("язык речи из пометки -orig", yc.original_language(EN_INFO), "en")

with mock.patch.object(yc, "_fetch_json3", side_effect=remember_url):
    check("просьба о ru на английском видео — не перевод, а отказ (будет ASR)",
          yc.fetch_captions("https://youtube.com/watch?v=x", "ru", info=EN_INFO), ([], None))

MANUAL = {"language": "en", "subtitles": {"ru": [{"url": "https://yt.invalid/m?lang=ru"}],
                                          "en-US": [{"url": "https://yt.invalid/m?lang=en-US"}]},
          "automatic_captions": EN_INFO["automatic_captions"]}
with mock.patch.object(yc, "_fetch_json3", side_effect=remember_url):
    segments, lang = yc.fetch_captions("https://youtube.com/watch?v=x", None, info=MANUAL)
check("авторская дорожка на языке речи важнее автоматической",
      requested[-1].startswith("https://yt.invalid/m?lang=en-US"), True)

UNKNOWN = {"subtitles": {}, "automatic_captions": {"ru": [{"url": "u"}], "en": [{"url": "u"}]}}
check("язык речи не понять — ASR, а не случайная дорожка",
      yc.fetch_captions("https://youtube.com/watch?v=x", None, info=UNKNOWN), ([], None))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
