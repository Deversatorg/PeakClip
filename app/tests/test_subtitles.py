"""Regression tests for word-level subtitle generation.

Pure functions only — no audio, no ffmpeg, no network. Word timings are passed
in directly, so these run instantly.

    py tests/test_subtitles.py
"""
import os
import re
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "src"))

import tempfile

import config  # noqa: F401 - forces UTF-8 stdout, so Cyrillic in a failure message prints
import subtitles as s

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


def words(*spec):
    """(text, start, end) triples -> the word dicts speech.py produces."""
    return [{"word": w, "start": a, "end": b} for w, a, b in spec]


def texts(chunks):
    return [" ".join(w["word"] for w in c) for c in chunks]


print("chunking: screens stay short so the text keeps up with the speaker")
flow = words(("раз", 0.0, 0.2), ("два", 0.2, 0.4), ("три", 0.4, 0.6),
             ("четыре", 0.6, 0.8), ("пять", 0.8, 1.0), ("шесть", 1.0, 1.2))
chunks = s.group_words_into_chunks(flow)
check_true("no screen holds more than 3 words",
           all(len(c) <= 3 for c in chunks), f"(got {[len(c) for c in chunks]})")
check("splits evenly", texts(chunks), ["раз два три", "четыре пять шесть"])

print("chunking: punctuation ends a screen")
# Real failure: "Он ему поверил, и" kept the comma inside and broke on the
# conjunction instead, so screens split mid-phrase.
punct = words(("Он", 0.0, 0.2), ("поверил,", 0.2, 0.5), ("и", 0.5, 0.6),
              ("там", 0.6, 0.8))
check("comma closes the screen", texts(s.group_words_into_chunks(punct)),
      ["Он поверил,", "и там"])
stop = words(("Всё.", 0.0, 0.3), ("Дальше", 0.3, 0.6))
check("full stop closes the screen", texts(s.group_words_into_chunks(stop)),
      ["Всё.", "Дальше"])

print("chunking: a real pause clears the screen")
paused = words(("раз", 0.0, 0.2), ("два", 2.0, 2.2))
check("silence splits", len(s.group_words_into_chunks(paused)), 2)

print("chunking: nothing lingers past the duration cap")
slow = words(("оооочень", 0.0, 1.6), ("длинное", 1.6, 3.0), ("слово", 3.0, 3.4))
capped = s.group_words_into_chunks(slow, max_seconds=2.0)
check_true("long screens are broken up", len(capped) >= 2,
           f"(got {texts(capped)})")

print("events: the phrase never blinks out between words")
# The measured defect: each event lasted only as long as its own word, so the
# gaps between words showed nothing — 32% of the subtitle span was blank.
gappy = words(("раз", 0.00, 0.20), ("два", 0.50, 0.70), ("три", 1.00, 1.20))
chunks = s.group_words_into_chunks(gappy)
events = s.chunk_events(chunks)
check("one event per word", len(events), 3)
within = [(b, events[i + 1][0]) for i, (a, b, c, h) in enumerate(events[:-1])
          if c is events[i + 1][2]]
check_true("no gap inside a screen", all(end == nxt for end, nxt in within),
           f"(got {within})")
check_true("highlight walks the words", [e[3] for e in events] == [0, 1, 2])
check_true("the screen holds past the last word",
           events[-1][1] > gappy[-1]["end"],
           f"(ends {events[-1][1]}, last word ends {gappy[-1]['end']})")

print("events: a blank too short to read as a pause is bridged away")
# Measured on a real clip: three blanks of 0.08-0.16s survived the first fix.
# At 60fps that is 5-10 black frames — a flicker, not a pause.
blink = words(("раз", 0.0, 0.2), ("два", 0.2, 0.4), ("три", 0.4, 0.6),
              ("четыре", 1.05, 1.3))
ev = s.chunk_events(s.group_words_into_chunks(blink))
blanks = [b[0] - a[1] for a, b in zip(ev, ev[1:]) if b[0] - a[1] > 0.001]
check_true("no flicker-length blanks", all(g >= s.MIN_BLANK for g in blanks),
           f"(got {[round(g, 2) for g in blanks]})")

print("events: a genuine silence still clears the screen")
far = words(("раз", 0.0, 0.2), ("два", 5.0, 5.2))
ev = s.chunk_events(s.group_words_into_chunks(far))
check_true("blank during the pause", ev[0][1] < ev[1][0],
           f"(first ends {ev[0][1]}, next starts {ev[1][0]})")
check_true("hold never runs into the next screen",
           all(a < b for a, b, _, _ in ev))

print("colour override tags are valid ASS")
check("drops the alpha byte and closes the tag",
      s._override_colour("&H00FFFFFF"), "&HFFFFFF&")
check("yellow highlight", s._override_colour("&H0000FFFF"), "&H00FFFF&")
check("already-short form survives", s._override_colour("&H00FFFF&"), "&H00FFFF&")

print("word joining keeps clitics attached")
# Whisper emits "-то" as its own word; " ".join rendered "как-то" as "как -то".
check("hyphen clitic", s._join_words(["ну", "как", "-то"]), "ну как-то")
check("ordinary words still spaced", s._join_words(["у", "него"]), "у него")
check("trailing punctuation binds", s._join_words(["да", ","]), "да,")
check_true("ASS tags do not confuse the check",
           s._join_words([r"{\c&HFF&}ну{\c&H0&}", "-то"]).endswith("ну{\\c&H0&}-то"),
           f"(got {s._join_words([r'{\c&HFF&}ну{\c&H0&}', '-то'])!r})")

print("the highlight is not carried by colour alone")
# A viewer who cannot separate yellow from white must still see the beat.
check_true("default style scales the highlighted word",
           s.STYLES[s.DEFAULT_STYLE_ID]["HighlightScale"] > 100)
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "hl.ass")
    s.write_ass([{"start": 0.0, "end": 2.0, "text": "раз два",
                  "words": words(("раз", 0.0, 0.5), ("два", 0.5, 1.0))}],
                0.0, 2.0, path)
    body = open(path, encoding="utf-8").read()
    check_true("scale tag is emitted", "\\fscx106" in body, "(got no \\fscx)")
    check_true("and reset afterwards", "\\fscx100\\fscy100" in body)

print("style profiles are complete and self-consistent")
required = {"Name", "Fonts", "Fontsize", "PrimaryColour", "HighlightColour",
            "OutlineColour", "Bold", "Outline", "Shadow", "Position", "MaxWords",
            "HighlightScale"}
for sid, st in s.STYLES.items():
    check_true(f"{sid} has every field", required <= set(st),
               f"(missing {required - set(st)})")
    check_true(f"{sid} names a known position", st["Position"] in s.POSITIONS,
               f"(got {st['Position']!r})")
check_true("the default style exists", s.DEFAULT_STYLE_ID in s.STYLES)

print("placement: MarginV only means something where ASS honours it")
align, margin = s.POSITIONS["center"]
check("centre alignment", align, 5)
check("centre carries no margin", margin, 0)  # alignment 5 ignores it anyway
check_true("under sits above the frame edge", s.POSITIONS["under"][1] > s.POSITIONS["bottom"][1])
check_true("under uses bottom alignment", s.POSITIONS["under"][0] == 2)

print("font resolution prefers a real file over a bare family name")
path, family = s.resolve_font(s.STYLES[s.DEFAULT_STYLE_ID])
check_true("found a font file on this machine", path is not None and os.path.exists(path),
           f"(got {path!r})")
check_true("reports the family that goes in the ASS header", bool(family))
# The same file must be picked on Windows and in the container, otherwise the
# same clip gets different captions depending on where it was cut.
check("the project's own font wins over whatever the system has",
      (os.path.normcase(os.path.dirname(path or "")), family),
      (os.path.normcase(s.PROJECT_FONT_DIR), "Montserrat Black"))
missing = dict(s.STYLES[s.DEFAULT_STYLE_ID], Fonts=(("definitely-not-here.ttf", "Nope"),))
check("falls back to the family name when no file exists",
      s.resolve_font(missing), (None, "Nope"))

print("write_ass end to end")
segs = [{"start": 0.0, "end": 3.0, "text": "раз два три четыре",
         "words": words(("раз", 0.0, 0.3), ("два", 0.5, 0.8),
                        ("три", 1.0, 1.3), ("четыре", 1.5, 1.9))}]
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "t.ass")
    n = s.write_ass(segs, 0.0, 3.0, path)
    body = open(path, encoding="utf-8").read()
    check_true("writes events", n > 0, f"(got {n})")
    check_true("9:16 canvas", "PlayResX: 1080" in body and "PlayResY: 1920" in body)
    check_true("has a style block", "[V4+ Styles]" in body and "Style: " in body)
    # The colour tag must carry its trailing '&'; other tags may follow it
    # inside the same override block, so don't anchor on the closing brace.
    check_true("highlights with a closed colour tag", "\\c&H00FFFF&" in body,
               "(the \\c tag needs its trailing &)")

    dialogues = [l for l in body.splitlines() if l.startswith("Dialogue:")]
    check("one dialogue per event", len(dialogues), n)

print("write_ass: smart-layout seam anchor")
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "seam.ass")
    s.write_ass(segs, 0.0, 3.0, path, position_y=740)
    body = open(path, encoding="utf-8").read()
    style = next(line for line in body.splitlines() if line.startswith("Style: "))
    fields = style.split(",")
    check("seam subtitles use a top anchor", fields[-5], "8")
    check("seam coordinate is written as MarginV", fields[-2], "740")

print("neon: the stacked passes must land on top of each other")
# Both failures this guards against were visible on burned frames: the halo
# sitting beside its own letters, and a second, offset copy of the line.
#   - a tag left open at the end of a word (the highlight's \fscx) widened
#     everything after it, so the passes measured different line widths and
#     centred at different x;
#   - two same-style events overlapping in time are candidates for libass
#     collision handling, which nudges one clear of the other.
# \pos on every pass answers both, and per-word tag blocks answer the first.
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "neon.ass")
    n = s.write_ass(segs, 0.0, 3.0, path, style_id="neon_drop")
    body = open(path, encoding="utf-8").read()
    neon = [l for l in body.splitlines() if l.startswith("Dialogue:")]

    check("three passes per event: backing, glow, crisp word", len(neon), n * 3)
    check("passes are layered bottom-up", sorted({l.split(",")[0] for l in neon}),
          ["Dialogue: 0", "Dialogue: 1", "Dialogue: 2"])

    check_true("every pass is anchored", all("\\pos(" in l for l in neon))
    anchors = {re.search(r"\\pos\([^)]*\)", l).group(0) for l in neon}
    check("all passes share one anchor", len(anchors), 1)

    texts = [l.split(",,", 1)[1].split(",", 4)[-1] for l in neon]
    tagged = [(re.findall(r"\{[^}]*\}", t),
               re.sub(r"\{[^}]*\}", " ", t).split()) for t in texts]
    check_true("every word carries its own tag block",
               all(len(blocks) == len(words_) for blocks, words_ in tagged))
    check_true("no word inherits a scale from the one before it",
               all("\\fscx" in b for blocks, _ in tagged for b in blocks),
               "(an open \\fscx changes the width of the rest of the line)")

    crisp = [l for l in neon if l.startswith("Dialogue: 2")]
    check_true("the crisp pass clears the blur it is drawn over",
               all("\\bord0\\blur0" in l for l in crisp))
    # A one-word screen is all highlight, so only the longer ones can show it.
    plain = [l for l in crisp if l.count("{") > 1]
    check_true("words that are not the beat stay pure white",
               plain and all("\\c&HFFFFFF&" in l for l in plain))

    st = s.STYLES["neon_drop"]
    check_true("no outline in this profile", st["Outline"] == 0 and st["Shadow"] == 0)
    check_true("the halo is blurred wider than it is drawn",
               st["GlowBlur"] > st["GlowBorder"],
               "(a border thick enough to close the gaps between letters turns "
               "the glow into a solid slab)")

print("neon's extra passes do not leak into the flat profiles")
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "classic.ass")
    n = s.write_ass(segs, 0.0, 3.0, path, style_id="tiktok_classic")
    body = open(path, encoding="utf-8").read()
    flat = [l for l in body.splitlines() if l.startswith("Dialogue:")]
    check("still one dialogue per event", len(flat), n)
    check_true("and still laid out by alignment, not \\pos", "\\pos(" not in body)

print("neon: a top anchor stays at the top")
# The webcam + screen layout anchors captions from the top (position_y). The
# stacked passes used to compute \pos as "height minus margin" regardless, so
# neon landed mirrored away from the seam.
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "neon_top.ass")
    s.write_ass(segs, 0.0, 3.0, path, style_id="neon_drop", position_y=740)
    body = open(path, encoding="utf-8").read()
    check_true("anchored at the seam", "\\an8\\pos(540,740)" in body,
               f"(got {set(re.findall(r'an[0-9]+.pos[(][^)]*[)]', body))})")

print("second set: every profile ships its own font files")
for sid in ("marker_box", "hype_bounce", "editorial_serif",
            "podcast_clean", "beast_mode", "impact_caps", "tiktok_box"):
    faces = s.font_faces(s.STYLES[sid])
    check_true(f"{sid}: font found in the project folder",
               faces and all(os.path.normcase(os.path.dirname(f)) == os.path.normcase(s.PROJECT_FONT_DIR)
                             for f in faces), f"(got {faces})")
check("editorial ships its italic face beside the upright one",
      [os.path.basename(f) for f in s.font_faces(s.STYLES["editorial_serif"])],
      ["Lora-Bold.ttf", "Lora-BoldItalic.ttf"])

print("the request schema lists exactly the profiles subtitles.py knows")
with open(os.path.join(APP, "api", "schemas.py"), encoding="utf-8") as handle:
    schema_src = handle.read()
declared = re.search(r"SubtitleStyleId = Literal\[(.*?)\]", schema_src, re.S)
check("SubtitleStyleId == STYLE_IDS",
      tuple(re.findall(r'"([a-z_]+)"', declared.group(1))) if declared else None,
      s.STYLE_IDS)


def layered(style_id, **kwargs):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, style_id + ".ass")
        n = s.write_ass(segs, 0.0, 3.0, path, style_id=style_id, **kwargs)
        body = open(path, encoding="utf-8").read()
    return n, body, [l for l in body.splitlines() if l.startswith("Dialogue:")]


def text_of(line):
    return line.split(",,0,0,0,,", 1)[1]


print("marker: the plate sits under the beat word only")
n, body, rows = layered("marker_box")
check("four passes per event: backing, plate shadow, plate, word", len(rows), n * 4)
check_true("the plate has its own BorderStyle=3 style",
           any(l.startswith("Style: MarkerBoxPlate,") and ",3,0,0,2," in l
               for l in body.splitlines()))
plates = [text_of(l) for l in rows if l.startswith("Dialogue: 2,")]
check_true("exactly one opaque plate per event",
           all(t.count("\\3a&H00&") == 1 for t in plates), f"(got {plates[:2]})")
stamp = f"\\fscy{s.STYLES['marker_box']['PlateStamp'][0]}"
sealed = []
for t in plates:
    rest = t[t.index(stamp):]
    if "\\fsp0" in rest:          # a word follows the beat, so a space does too
        sealed.append(bool(re.match(r"[^}]*\}[^{ ]+\{[^}]*\\3a&HFF&", rest)))
check_true("the plate is sealed before the following space", sealed and all(sealed),
           f"(got {sealed})")
check_true("words are uppercased for this profile", "РАЗ" in body and "раз" not in body)
check_true("spaces are widened, words are not",
           all("\\fsp0" in t and "\\fsp22}" in t for t in plates if t.count("{") > 2))
anchors = {re.search(r"\\pos\([^)]*\)", l).group(0) for l in rows if not l.startswith("Dialogue: 1,")}
check("text, backing and plate share one anchor", len(anchors), 1)

print("existing hype style remains renderable after adding new styles")
n, body, rows = layered("hype_bounce")
check("three depth passes plus the face", len(rows), n * 4)
faces_ = [text_of(l) for l in rows if l.startswith("Dialogue: 3,")]
check_true("hype words still pop vertically", faces_ and
           all("\\fscx" not in t for t in faces_) and
           all("\\fscy40" in t for t in faces_))

print("editorial: the beat word fills while it is spoken")
n, body, rows = layered("editorial_serif")
check("backing plus text per event", len(rows), n * 2)
words_ = [text_of(l) for l in rows if l.startswith("Dialogue: 1,")]
check_true("the beat word is italic and swept with \\kf",
           all(re.search(r"\\i1[^}]*\\kf\d+\}", t) for t in words_))
check_true("words after the beat stay unsung (dimmed) until the event ends",
           all("\\k1000" in t for t in words_ if t.index("\\kf") < t.rindex("{")))
check_true("the backing pass uses the same italic switch, so both lay out alike",
           all(l.count("\\i1") == 1 for l in rows))
check_true("normal case is kept", "раз" in body)
check_true("the style asks for the bold face it ships",
           any(l.startswith("Style: EditorialSerif,Lora,108,") and ",-1,0,0,0," in l
               for l in body.splitlines()))

print("podcast: lowercase, words light up as they are spoken")
n, body, rows = layered("podcast_clean")
check("backing plus text per event", len(rows), n * 2)
check_true("words are lowercased", "раз" in body and "РАЗ" not in body)
texts = [text_of(l) for l in rows if l.startswith("Dialogue: 1,")]
said, ahead = s.STYLES["podcast_clean"]["SaidAlpha"], s.STYLES["podcast_clean"]["AheadAlpha"]
check_true("the spoken word fades up from the dim of words ahead",
           all(f"\\1a{ahead}\\t(0," in t for t in texts))
check_true("words already said stay lit, but below the spoken one",
           any(f"\\1a{said}" in t for t in texts))
check_true("no outline in this profile", all("\\bord0" in t for t in texts))

print("beast: uppercase, bounce pop on spoken word and drop shadow")
n, body, rows = layered("beast_mode")
check("one pass per event", len(rows), n)
check_true("words are uppercased for this profile", "РАЗ" in body and "раз" not in body)
texts = [text_of(l) for l in rows]
check_true("pop animation on the spoken word", any("\\fscy55" in t for t in texts))
check_true("hard drop shadow straight down", any("\\yshad8" in t for t in texts))

print("impact: tall uppercase with rise animation")
n, body, rows = layered("impact_caps")
check("one pass per event", len(rows), n)
check_true("words are uppercased", "РАЗ" in body and "раз" not in body)
texts = [text_of(l) for l in rows]
check_true("rise animation on the spoken word", any("\\fscy78" in t for t in texts))
check_true("drop shadow with alpha", any("\\4a&H60&" in t for t in texts))

print("tiktok: dark letters on a white plate")
n, body, rows = layered("tiktok_box")
check("plate plus text per event", len(rows), n * 2)
plates = [text_of(l) for l in rows if l.startswith("Dialogue: 0,")]
texts = [text_of(l) for l in rows if l.startswith("Dialogue: 1,")]
check_true("drawn plate with vector path", all("\\p1" in t for t in plates))
ahead_alpha = s.STYLES["tiktok_box"]["AheadAlpha"]
check_true("words ahead are semi-transparent", any(f"\\alpha{ahead_alpha}" in t for t in texts))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
