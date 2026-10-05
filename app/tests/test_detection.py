"""Regression tests for the detection algorithm.

Pure-function tests only — no network. The chat scan is cached, and scoring a
whole 3.6h VOD takes ~0.1s, so these run instantly.

    py tests/test_detection.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import analyzer as a
import speech
from cutter import parse_time, _normalize_moment, _adopt_detected_language
from utils import sanitize_filename

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


print("message_weight: real reactions still score (multilingual)")
for text in (
    # EN / Global
    "ахахахаха", "KEKW KEKW KEKW", "ору немогу 😂😂", "ржу в голос лол", "OMEGALUL",
    # ES
    "jajajaja que bueno", "jajaja nooo 💀", "madre mia que golazo", "ostia puta",
    # FR
    "mdrrr c'est trop drole", "ptdrrr jpp", "ouah c'est dingue",
    # DE
    "hahaha wie geil", "rofl alter das ist krass", "heftig",
    # PL
    "ale beka xddd", "masakra co on zrobil", "kozak akcja",
    # UK
    "ахаха це смішно", "капець він дав", "нічого собі"
):
    check_true(f"reaction {text!r} > 1.0", a.message_weight(text, 4) > 1.0,
               f"(got {a.message_weight(text, 4)})")

print("message_weight: ordinary words must NOT count as reactions")
# These were real false positives or potential collisions:
# giant -> 'iant', молол -> 'лол', погоди -> 'ого', ja (DE yes) != jaja (ES laugh),
# ah (generic) != ahahah, etc.
for text in (
    "giant robot", "молол зерно", "погоди немного", "обычный текст",
    "a giant leap", "разговор о погоде",
    "ja das ist gut", "ich gehe nach hause", "un beau voyage", "la maison bleue",
    "es una casa grande", "jak sie masz dzisiaj"
):
    check("plain %r == 1.0" % text, a.message_weight(text, 4), 1.0)

print("message_weight: laughter outranks hype")
check_true("laugh > hype", a.message_weight("kekw", 4) > a.message_weight("pog", 4))
check("empty text", a.message_weight("", 4), 1.0)

print("interval bookkeeping")
check("merge overlapping", a._merge_intervals([(0, 10), (5, 20), (30, 40)]), [[0, 20], [30, 40]])
check("merge empty", a._merge_intervals([]), [])
merged = a._merge_intervals([(0, 8), (15, 30)])
check("observed partial", a._observed_seconds(merged, 0, 15), 8.0)
check("observed full", a._observed_seconds(merged, 15, 30), 15.0)
check("observed none", a._observed_seconds(merged, 30, 45), 0.0)

print("spike extent")
import numpy as np
vals = np.full(80, 10.0)
for p, v in zip((39, 40, 41, 42), (40, 60, 50, 25)):
    vals[p] = v
base = np.full(80, 10.0)
idx = np.arange(80) * 15.0
start, end = a._spike_extent(vals, base, idx, 40, 15)
check_true("covers the whole reaction", start <= 585 and end >= 645, f"(got {start}..{end})")

print("clip boundary helpers")
check("parse h:m:s", parse_time("0:09:45"), 585)
check("parse m:s", parse_time("9:45"), 585)
m = _normalize_moment({'time': '0:09:45', 'event_seconds': 585, 'clip_start': 570.0, 'clip_end': 650.0})
check("moment dict", (m['event_sec'], m['clip_start'], m['clip_end']), (585.0, 570.0, 650.0))
check("legacy string moment", _normalize_moment("0:09:45")['event_sec'], 585.0)

print("phrase snapping never cuts mid-word")


def seg(start, end, text):
    """A transcript segment in the shape get_speech_segments now returns:
    dicts with word-level timings, not the old (start, end, text) tuples."""
    words = [{"word": w, "start": start, "end": end, "probability": 0.9}
             for w in text.split()]
    return {"start": start, "end": end, "text": text, "words": words}


segs = [seg(2.0, 9.5, 'setup'), seg(10.0, 18.0, 'punchline'), seg(19.0, 26.0, 'reaction')]
check("snaps outward to phrase edges", speech.snap_to_phrases(segs, 12.0, 20.0), (10.0, 26.0))
check("leaves boundaries in a gap alone", speech.snap_to_phrases(segs, 9.7, 18.5), (9.7, 18.5))
check("no segments -> unchanged", speech.snap_to_phrases([], 12.0, 20.0), (12.0, 20.0))

print("the subtitles module is reachable from the cutter")
# Regression: create_clips takes a boolean parameter named `subtitles`, which
# shadowed the module of the same name and made every write_ass call raise
# "'bool' object has no attribute 'write_ass'" on the default path.
import inspect
import cutter
check_true("cutter holds a real module, not a shadowed bool",
           inspect.ismodule(cutter.subs), f"(got {type(cutter.subs).__name__})")
check_true("and it exposes write_ass", hasattr(cutter.subs, "write_ass"))

import tempfile
with tempfile.TemporaryDirectory() as tmp:
    ass_path = os.path.join(tmp, "t.ass")
    written = cutter.subs.write_ass(segs, 10.0, 26.0, ass_path)
    check_true("write_ass produces subtitle events", written > 0, f"(got {written})")
    body = open(ass_path, encoding="utf-8").read()
    check_true("ASS canvas is the 9:16 target",
               "PlayResX: 1080" in body and "PlayResY: 1920" in body)

print("subtitle burn-in survives punctuation in auto-titles")
# A real failure: the title "Он ему поверил, и там от комментарии..." became the
# filename, and ffmpeg read everything after the first comma as another filter.
nasty = "clip_1_0-59-00_Он ему поверил, и там: зацеп.ass"
safe = cutter._safe_sub_name(nasty)
for ch in (",", ":", " ", "'"):
    check_true(f"safe name has no {ch!r}", ch not in safe, f"(got {safe!r})")
check("keeps the .ass extension", os.path.splitext(safe)[1], ".ass")
check("keeps .srt when that is what was written",
      os.path.splitext(cutter._safe_sub_name("a, b.srt"))[1], ".srt")

print("language pinning: auto-detect once per run, not once per clip")
# Whisper's language ID is unreliable on a lone 15-45s buffer full of
# game/music audio — pin whatever the FIRST clip detects and reuse it, rather
# than re-rolling that risk on every clip.
check("first detection is adopted", _adopt_detected_language(None, "ru"), "ru")
check("no detection this clip leaves it unset", _adopt_detected_language(None, None), None)
check("already-pinned language is never overwritten",
      _adopt_detected_language("ru", "en"), "ru")
check("a user's explicit --language is never touched by later detections",
      _adopt_detected_language("en", "ru"), "en")
# 5 с речи дали ru с уверенностью 0.31 — верно, но ставить на это весь прогон
# нельзя: такой клип берёт язык себе, а закрепляет следующий.
check("unsure detection is not pinned", _adopt_detected_language(None, "ru", 0.31), None)
check("confident detection is pinned", _adopt_detected_language(None, "en", 0.97), "en")

print("filename sanitising")
check("strips illegal chars", sanitize_filename('  Ранкед!! *топ1*? <chill>  '), 'Ранкед!! топ1 chill')

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
