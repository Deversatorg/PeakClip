"""Выбор озвучки YouTube: список дорожек, поле задачи, формат скачивания.

Моменты ищутся по оригиналу, а выбранная дорожка нужна только буферам клипов:
её язык встаёт фильтром в формат yt-dlp впереди прежней цепочки.

    py tests/test_audio_language.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

import cutter  # noqa: E402
from youtube_analyzer import audio_tracks  # noqa: E402
from api.schemas import JobRequest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

failures = []


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def audio(language, note="", preference=None, ext="m4a"):
    return {"language": language, "format_note": note, "language_preference": preference,
            "acodec": "mp4a.40.2", "vcodec": "none", "ext": ext}


print("список дорожек")
formats = [
    {"language": "en-US", "acodec": "none", "vcodec": "avc1", "format_note": "1080p"},
    audio("ru", "Русский - dubbed"),
    audio("en-US", "American English - original (original)", 10),
    audio("en-US", "American English - original (original)", 10, ext="webm"),
    audio("de", "Deutsch - dubbed"),
]
tracks = audio_tracks(formats)
check_true("оригинал первым, без повторов и видеоформатов",
           tracks == [{"language": "en-US", "original": True},
                      {"language": "de", "original": False},
                      {"language": "ru", "original": False}], repr(tracks))
check_true("одна дорожка — выбирать не из чего",
           audio_tracks([audio("en", "original", 10), audio("en", "", 10, "webm")]) == [])
check_true("без языка у форматов — пусто",
           audio_tracks([{"acodec": "opus", "vcodec": "none"}]) == [])
check_true("formats нет — пусто", audio_tracks(None) == [])
check_true("оригинал узнаётся и по одной пометке в format_note",
           audio_tracks([audio("ja", "日本語 - original"), audio("ru", "dubbed")])[0]
           == {"language": "ja", "original": True})

print("формат скачивания")
plain = cutter._format_selector(720)
check_true("без языка — прежняя цепочка", "language" not in plain and plain.endswith("/best"))
dubbed = cutter._format_selector(720, "ru")
check_true("с языком — дорожка впереди",
           dubbed.startswith("bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a][language=ru]/"),
           dubbed)
check_true("с языком — прежняя цепочка запасным вариантом", dubbed.endswith("/" + plain))
cmd = cutter._download_cmd("https://youtu.be/x", "buf.mp4", 0, 60, resolution="480p",
                           audio_language="es")
fmt = cmd[cmd.index("-f") + 1]
check_true("_download_cmd передаёт язык в -f", "[language=es]" in fmt and "<=480" in fmt, fmt)
cmd = cutter._download_cmd("https://youtu.be/x", "buf.mp4", 0, 60)
check_true("_download_cmd без языка — без фильтра", "language" not in cmd[cmd.index("-f") + 1])

print("субтитры при дубляже")
check_true("без дорожки — подсказки нет", cutter.dub_asr_language(None) is None)
try:
    import faster_whisper  # noqa: F401
    whisper = True
except ImportError:
    whisper = False
if whisper:
    check_true("en-US → en", cutter.dub_asr_language("en-US") == "en")
    check_true("ru → ru", cutter.dub_asr_language("ru") == "ru")
    check_true("незнакомый whisper язык — без подсказки", cutter.dub_asr_language("fil") is None)
else:
    print("  skip подсказка языка: faster-whisper не установлен")

# «Подряд» берёт субтитры YouTube — они под речь оригинала. С дубляжом их
# запрашивать нельзя: клип получил бы английский текст с чужими таймингами.
import tempfile  # noqa: E402
import youtube_captions  # noqa: E402

real = (youtube_captions.fetch_info, youtube_captions.fetch_captions, cutter._run_download)
asked = []


class Stop(Exception):
    pass


def no_download(*a, **kw):
    raise Stop()


youtube_captions.fetch_info = lambda url, save_to=None: {"id": "x"}
youtube_captions.fetch_captions = lambda *a, **kw: (asked.append(1), ([], None))[1]
cutter._run_download = no_download
moment = {"time": "0:01:00", "event_seconds": 75.0, "clip_start": 60.0, "clip_end": 90.0,
          "z": 0.0, "part_number": 1, "mode": "sequential"}
try:
    for dub, expect in ((None, 1), ("ru", 0)):
        asked.clear()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                cutter.create_clips("https://youtu.be/x", [dict(moment)], 30, output_dir=tmp,
                                    use_asr=False, auto_title=False, audio_language=dub)
            except Stop:
                pass
        check_true(f"озвучка {dub or 'оригинал'}: субтитры YouTube запрошены {expect} раз",
                   len(asked) == expect, repr(asked))
finally:
    youtube_captions.fetch_info, youtube_captions.fetch_captions, cutter._run_download = real

print("поле задачи")


def accepted(value):
    try:
        JobRequest(url="https://youtu.be/x", platform="youtube", audio_language=value)
        return True
    except ValidationError:
        return False


check_true("по умолчанию — оригинал",
           JobRequest(url="https://youtu.be/x").audio_language is None)
for value in ("ru", "en-US", "pt-BR", "zh-Hans", "fil"):
    check_true(f"код {value!r} принимается", accepted(value))
for value in ("", "r", "ru]+best", "ru/best", "en US", "x" * 30, "ru;"):
    check_true(f"{value!r} отклоняется — в формат yt-dlp попадает только код языка",
               not accepted(value))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
