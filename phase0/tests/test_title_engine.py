"""Unit tests for the contextual title engine and ASS center title overlay."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import title_engine as te
import subtitles as subs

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


def test_chat_extraction():
    print("chat_context: extraction of streamer names and action keywords")
    chat = [
        {"time": 100.0, "text": "ахаха бустер и эвелон устроили заезд!"},
        {"time": 102.0, "text": "жесть гонка на машинах Бустер тащи"},
        {"time": 104.0, "text": "эвелон ппц улетел"},
    ]
    ctx = te._extract_chat_context(chat, punchline_time=102.0)
    check("streamers found", set(ctx["streamers"]), {"Бустер", "Эвелон"})
    check_true("action keyword found", "Заезд" in ctx["actions"])


def test_offline_title_generation():
    print("title_engine: offline title synthesis")
    chat = [
        {"time": 100.0, "text": "бустер и эвелон заезд!!"},
        {"time": 101.0, "text": "гонка огонь"},
    ]
    title = te.generate_clip_title(segments=[], punchline_time=100.0, chat_messages=chat, provider="offline")
    check_true("title mentions action and streamers", "Заезд" in title and "Бустер" in title, f"got {title!r}")

    # Fallback to transcript
    segs = [{"start": 95.0, "end": 98.0, "text": "Погнали быстрее на финиш"}]
    title_fallback = te.generate_clip_title(segments=segs, punchline_time=96.0, chat_messages=[], provider="offline")
    check("transcript fallback", title_fallback, "Погнали быстрее на финиш")


def test_ass_title_overlay():
    print("subtitles: ASS center title overlay generation")
    with tempfile.NamedTemporaryFile(suffix=".ass", delete=False) as f:
        ass_path = f.name

    try:
        count = subs.write_ass(
            segments=[],
            clip_start=0.0,
            clip_end=10.0,
            ass_path=ass_path,
            title_text="Заезд Бустера и Эвелона",
            title_duration=2.5
        )
        check_true("events written", count > 0)
        with open(ass_path, "r", encoding="utf-8") as file:
            content = file.read()

        check_true("TitleOverlay style present", "Style: TitleOverlay" in content)
        check_true("Title dialogue event present", "TitleOverlay" in content and "Dialogue:" in content)
        check_true("Fade animation tag present", "\\fad(200,400)" in content)
        check_true("Title text present in event", "Заезд Бустера и Эвелона" in content)

    finally:
        if os.path.exists(ass_path):
            os.remove(ass_path)


if __name__ == "__main__":
    test_chat_extraction()
    test_offline_title_generation()
    test_ass_title_overlay()

    if failures:
        print(f"\n{len(failures)} checks failed:")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)
    else:
        print("\nall checks passed")
