"""Unit tests for the contextual title engine and ASS center title overlay."""
import os
import sys
import tempfile

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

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
    check_true("action keyword found", any("заезд" in a.lower() for a in ctx["actions"]))


def test_offline_title_generation():
    print("title_engine: offline title synthesis")
    chat = [
        {"time": 100.0, "text": "бустер и эвелон заезд!!"},
        {"time": 101.0, "text": "гонка огонь"},
    ]
    title = te.generate_clip_title(segments=[], punchline_time=100.0, chat_messages=chat, provider="offline")
    check_true("title mentions action and streamers", "Бустер" in title and any(w in title.lower() for w in ("заезд", "гонка")), f"got {title!r}")

    # Fallback to transcript
    segs = [{"start": 95.0, "end": 98.0, "text": "Погнали быстрее на финиш"}]
    title_fallback = te.generate_clip_title(segments=segs, punchline_time=96.0, chat_messages=[], provider="offline")
    check("transcript fallback", title_fallback, "Погнали быстрее на финиш")


def test_title_formatting():
    print("subtitles: title text formatting and line balancing")
    short_t = "Заезд Бустера"
    check("short title uppercase", subs.format_title_for_overlay(short_t), "ЗАЕЗД БУСТЕРА")

    long_t = "Мелстрой теперь покоряет нарезки твича"
    formatted = subs.format_title_for_overlay(long_t)
    check_true("contains \\N line split", "\\N" in formatted, f"got {formatted!r}")
    check_true("all uppercase", formatted == formatted.upper())


def test_ass_title_overlay():
    print("subtitles: ASS center title overlay generation across styles")
    for style_name in ("tiktok_classic", "neon_drop", "minimal_pop"):
        with tempfile.NamedTemporaryFile(suffix=".ass", delete=False) as f:
            ass_path = f.name

        try:
            count = subs.write_ass(
                segments=[],
                clip_start=0.0,
                clip_end=10.0,
                ass_path=ass_path,
                style_id=style_name,
                title_text="Мелстрой теперь покоряет нарезки твича",
                title_duration=2.5
            )
            check_true(f"{style_name}: events written", count > 0)
            with open(ass_path, "r", encoding="utf-8") as file:
                content = file.read()

            check_true(f"{style_name}: TitleOverlay style present", "Style: TitleOverlay" in content)
            check_true(f"{style_name}: Alignment 5 (center)", ",5," in [l for l in content.splitlines() if l.startswith("Style: TitleOverlay")][0])
            check_true(f"{style_name}: Title dialogue event present", "TitleOverlay" in content and "Dialogue:" in content)
            check_true(f"{style_name}: Fade animation tag present", "\\fad(150,300)" in content)
            check_true(f"{style_name}: Title text in uppercase and split", "МЕЛСТРОЙ" in content)

        finally:
            if os.path.exists(ass_path):
                os.remove(ass_path)


def test_title_uniqueness_across_clips():
    print("title_engine: per-moment uniqueness across clips from the same VOD")
    vod_title = "ОФФ-РОУД НА НИВАХ С ПАЦАНАМИ"
    used_titles = []

    # Clip 1: TeamSpeak question
    segs_1 = [{"start": 98.0, "end": 103.0, "text": "А как ты вот у меня спрашивает друг мой в TeamSpeak"}]
    chat_1 = [{"time": 101.0, "text": "ахаха спросил в тимспике"}, {"time": 102.0, "text": "бустер орет"}]
    t1 = te.generate_clip_title(segs_1, 101.0, chat_messages=chat_1, vod_title=vod_title, used_titles=used_titles, provider="offline")
    used_titles.append(t1)

    # Clip 2: Beatbox drop
    segs_2 = [{"start": 198.0, "end": 202.0, "text": "И че, можно? Давай битбокс!"}]
    chat_2 = [{"time": 200.0, "text": "дикий битбокс"}, {"time": 201.0, "text": "бустер разнос"}]
    t2 = te.generate_clip_title(segs_2, 200.0, chat_messages=chat_2, vod_title=vod_title, used_titles=used_titles, provider="offline")
    used_titles.append(t2)

    # Clip 3: Hand off wheel
    segs_3 = [{"start": 298.0, "end": 302.0, "text": "Руки на руле держи!"}]
    chat_3 = [{"time": 300.0, "text": "руль отпустил"}, {"time": 301.0, "text": "бустер авария"}]
    t3 = te.generate_clip_title(segs_3, 300.0, chat_messages=chat_3, vod_title=vod_title, used_titles=used_titles, provider="offline")
    used_titles.append(t3)

    # Clip 4: Stuck in ditch/mud
    segs_4 = [{"start": 398.0, "end": 402.0, "text": "Хорошо, и налево в яму заехали"}]
    chat_4 = [{"time": 400.0, "text": "налево застряли в грязи"}, {"time": 401.0, "text": "бустер яма"}]
    t4 = te.generate_clip_title(segs_4, 400.0, chat_messages=chat_4, vod_title=vod_title, used_titles=used_titles, provider="offline")
    used_titles.append(t4)

    print("  Generated titles for 4 clips from 1 stream:")
    for idx, t in enumerate(used_titles, 1):
        print(f"    Clip {idx}: {t}")

    check("all 4 titles are completely unique", len(set(used_titles)), 4)
    check_true("t1 is specific to teamspeak/voice", "тимспик" in t1.lower() or "разговор" in t1.lower() or "спросил" in t1.lower() or "teamspeak" in t1.lower(), f"got {t1!r}")
    check_true("t2 is specific to beatbox", "битбокс" in t2.lower() or "бит" in t2.lower(), f"got {t2!r}")
    check_true("t3 is specific to steering wheel", "рул" in t3.lower(), f"got {t3!r}")
    check_true("t4 is specific to turn/stuck", "повернул" in t4.lower() or "налев" in t4.lower() or "ям" in t4.lower() or "гряз" in t4.lower() or "офф-роуд" in t4.lower(), f"got {t4!r}")


if __name__ == "__main__":
    test_chat_extraction()
    test_offline_title_generation()
    test_title_formatting()
    test_ass_title_overlay()
    test_title_uniqueness_across_clips()

    if failures:
        print(f"\n{len(failures)} checks failed:")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)
    else:
        print("\nall checks passed")
