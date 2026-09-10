"""Subtitle generation, styling, and ASS format rendering."""
import os
import re

# --- Chunking behaviour -------------------------------------------------------
# Screens hold 2-3 words, not a full phrase: the text then moves with the
# speaker instead of lagging a sentence behind, which is what makes short-form
# captions feel live.
DEFAULT_MAX_WORDS = 3
DEFAULT_MAX_PAUSE = 0.4      # silence long enough that the screen should clear
DEFAULT_MAX_SECONDS = 2.0    # nothing stays up longer than this

# A comma is as strong a screen break as a full stop here: without it screens
# split on whatever word happens to be fourth, e.g. "Он ему поверил, и".
BREAK_PUNCTUATION = ".?!,;:…"

# How long the last word of a screen stays up after it is spoken. Long enough
# to finish reading, short enough not to hang over the next line.
TAIL_HOLD = 0.30

# Never leave the screen blank for less than this. A short gap does not read as
# a pause — it reads as a glitch. Measured on a real clip after the first fix:
# blanks of 0.08-0.16s, which at 60fps is 5-10 black frames of flicker.
MIN_BLANK = 0.35

# --- Canvas -------------------------------------------------------------------
# Everything is authored against the 9:16 output. Sizes and margins below are in
# these units, so they mean the same thing whatever the source resolution was.
CANVAS_W, CANVAS_H = 1080, 1920

# --- Placement ----------------------------------------------------------------
# Named zones rather than raw numbers, because the two ASS knobs interact:
# MarginV is simply ignored for alignment 5, so "centre with a margin" silently
# does nothing. Each zone therefore owns both values.
#
# `under` is the default, chosen by looking at all three on a real gameplay clip:
#   center — readable, but sits on top of the action
#   lower  — lands exactly on the game HUD (ammo, money) in blur mode
#   under  — clears the letterboxed video band entirely and reads cleanly against
#            the blurred backdrop; in full-frame modes (crop/smart) the same
#            value is simply a low caption, still above the platform's own UI
POSITIONS = {
    "center": (5, 0),      # dead centre of the frame
    "lower":  (2, 620),    # lower part of a full-frame video
    "under":  (2, 340),    # below the video band  <- default
    "bottom": (2, 220),    # classic subtitle position, hard against the edge
}

# --- Fonts --------------------------------------------------------------------
# libass resolves families through fontconfig, which is absent on Windows and
# minimal in the container. So the font FILE is shipped to ffmpeg via
# `fontsdir` instead of trusted to name lookup. Each style names its preferred
# files in order; the first that exists on this machine wins.
#
# The project's own folder comes first, and that is the point of it: the face
# the captions are designed around ships WITH the code, so a local run and the
# container burn the very same file. Before, Windows picked Arial Black and the
# image picked Liberation Sans — the same clip came out looking different
# depending on where it was cut.
PROJECT_FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "assets", "fonts")
FONT_DIRS = (
    PROJECT_FONT_DIR,
    "C:/Windows/Fonts",
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/liberation",
    "/usr/share/fonts/truetype/noto",
    "/usr/share/fonts",
)

# Heavy sans faces with full Cyrillic coverage (verified on this machine).
#
# Montserrat Black (SIL Open Font License, assets/fonts/OFL.txt) is the one in
# use: redistributable, so it can live in the repository and the image, unlike
# the Microsoft faces. It sets within 0-4% of Arial Black's width on real
# caption lines, so the sizes tuned below still fit the same text column. The
# rest are fallbacks for a checkout that lost the file.
HEAVY_FONTS = (
    ("Montserrat-Black.ttf", "Montserrat Black"),
    ("ariblk.ttf", "Arial Black"),
    ("seguibl.ttf", "Segoe UI Black"),
    ("DejaVuSans-Bold.ttf", "DejaVu Sans"),
    ("LiberationSans-Bold.ttf", "Liberation Sans"),
)

ACID = "&H003EFFD8"      # the project's own accent #d8ff3e, as ASS BGR
YELLOW = "&H0000FFFF"
WHITE = "&H00FFFFFF"
BLACK = "&H00000000"

# The highlight must not be carried by colour alone — a viewer who cannot
# separate yellow from white would see no emphasis at all. A small scale bump
# gives the same beat a second, colour-independent channel. 100 disables it.
DEFAULT_HIGHLIGHT_SCALE = 106

_BASE_STYLE = {
    "Name": "TikTokClassic",
    "Fonts": HEAVY_FONTS,
    "Fontsize": 100,                # ~5% of frame height; matches short-form norms
    "PrimaryColour": WHITE,
    "HighlightColour": YELLOW,      # ASS is &HAABBGGRR, not RGB
    "OutlineColour": BLACK,         # the only thing keeping text legible over an
                                    # arbitrary video frame — white on black is
                                    # 21:1, far past the 4.5:1 floor
    "BackColour": "&H80000000",
    "Bold": 0,                      # the face is already black; fake bold smears it
    "Outline": 6,                   # scales with Fontsize via ScaledBorderAndShadow
    "Shadow": 0,
    "HighlightScale": DEFAULT_HIGHLIGHT_SCALE,
    "Position": "under",
    "MaxWords": 3,
}

# The three looks from the subtitle plan. Adding a fourth is one dict entry —
# that is the whole point of keeping style as data rather than code.
STYLES = {
    # White on black outline, yellow beat. The format's default for a reason:
    # it survives any footage behind it.
    "tiktok_classic": dict(_BASE_STYLE),

    # One word at a time, dead centre, very large. Nothing else on screen, so
    # the word itself has to carry the frame.
    "minimal_pop": dict(
        _BASE_STYLE,
        Name="MinimalPop",
        Fontsize=140,
        HighlightColour=ACID,
        Position="center",
        MaxWords=1,
        Outline=8,
        HighlightScale=112,         # more room to move with a single word
    ),

    # The project's own accent as real neon: white words with a soft dark
    # backing, the beat word glowing acid. Reads as branded rather than stock.
    "neon_drop": dict(
        _BASE_STYLE,
        Name="NeonDrop",
        # Deliberately the same size as tiktok_classic. At 104 a three-word
        # screen overflowed the 960px text column and wrapped to two lines,
        # while the classic profile did not — the profiles would then differ by
        # accident of line-breaking rather than by the one thing meant to
        # distinguish them.
        HighlightColour=ACID,

        # --- the glow -------------------------------------------------------
        # An ASS border is a hard stroke, so a halo only exists if libass is
        # asked for \blur. The ratio between the two is the whole look: a thick
        # border closes the gaps between letters before the blur ever runs and
        # the word comes out as a green highlighter slab (which is exactly what
        # bord8/blur9 produced). A thin border blurred wide leaves the counters
        # open and lets the light fall off, and that is what reads as neon.
        GlowColour=ACID,
        GlowBorder=5,
        GlowBlur=18,
        GlowAlpha="&H20&",

        # --- the dark backing ------------------------------------------------
        # No black outline in this profile — it fights the glow and boxes every
        # letter. But with nothing behind them, white letters over a bright
        # frame come out looking grey: the fill really is #ffffff, only the
        # edges are not, and the eye averages the two. A blurred black shape
        # under the whole line separates the text from the footage without
        # drawing a stroke around anything, so the white stays white.
        ShadeColour=BLACK,
        ShadeBorder=6,
        ShadeBlur=18,
        ShadeAlpha="&H30&",
        Outline=0,
        Shadow=0,
    ),
}

DEFAULT_STYLE_ID = "tiktok_classic"
STYLE_IDS = tuple(STYLES)


def _ass_timestamp(seconds):
    """Format seconds as ASS time: H:MM:SS.cc"""
    total_ms = max(0, int(round(seconds * 1000)))
    cs = (total_ms % 1000) // 10
    total_s = total_ms // 1000
    h = total_s // 3600
    m = (total_s % 3600) // 60
    s = total_s % 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def group_words_into_chunks(words, max_words=DEFAULT_MAX_WORDS,
                            max_pause=DEFAULT_MAX_PAUSE,
                            max_seconds=DEFAULT_MAX_SECONDS):
    """Group individual words into chunks (screens) based on rules."""
    chunks = []
    current_chunk = []

    for i, word_data in enumerate(words):
        if not word_data["word"]:
            continue

        current_chunk.append(word_data)

        # Check if we should break the chunk
        should_break = False

        # 1. Max words reached
        if len(current_chunk) >= max_words:
            should_break = True

        # 2. Punctuation — a phrase boundary the ear already expects
        elif word_data["word"][-1] in BREAK_PUNCTUATION:
            should_break = True

        # 3. Screen has been up too long
        elif word_data["end"] - current_chunk[0]["start"] >= max_seconds:
            should_break = True

        # 4. Long pause after this word (don't leave stale text over silence)
        elif i < len(words) - 1:
            next_word = words[i+1]
            if next_word["start"] - word_data["end"] > max_pause:
                should_break = True

        if should_break:
            chunks.append(current_chunk)
            current_chunk = []

    if current_chunk:
        chunks.append(current_chunk)

    return chunks


def chunk_events(chunks, tail_hold=TAIL_HOLD, min_blank=MIN_BLANK):
    """Turn chunks into (start, end, chunk, highlight_index) display events.

    One event per word, but each runs until the NEXT word starts — not until
    its own word ends. Timing them to the spoken word made the whole phrase
    blink out in every gap between words: measured on a real clip, 32% of the
    subtitle span had nothing on screen at all, with gaps up to 2.4s.

    The phrase must sit still while the highlight walks across it. Between
    chunks a gap is fine and wanted — that is a real pause, and stale text
    hanging over silence is the thing chunk rule 4 exists to prevent.
    """
    events = []
    for c_i, chunk in enumerate(chunks):
        # Hold the last word briefly so it can be finished reading.
        chunk_end = chunk[-1]["end"] + tail_hold

        if c_i + 1 < len(chunks):
            next_start = chunks[c_i + 1][0]["start"]
            # If what is left after the hold is too short to read as a pause,
            # carry the screen through to the next one instead of blinking.
            if next_start - chunk_end < min_blank:
                chunk_end = next_start
            chunk_end = min(chunk_end, next_start)

        for w_i, word in enumerate(chunk):
            start = word["start"]
            end = chunk[w_i + 1]["start"] if w_i + 1 < len(chunk) else chunk_end
            if end > start:
                events.append((start, end, chunk, w_i))
    return events


def resolve_font(style):
    """Find a real font file for this style. Returns (path, family) or (None, family).

    Name-based lookup is not trusted: fontconfig has no config file on Windows
    ("Cannot load default config file") and the container image ships no fonts
    at all, so libass would silently substitute something else. Handing ffmpeg
    the actual file via `fontsdir` is the only portable way to get the face we
    designed for.
    """
    for filename, family in style.get("Fonts", HEAVY_FONTS):
        for directory in FONT_DIRS:
            path = os.path.join(directory, filename)
            if os.path.exists(path):
                return path, family
    # Nothing found: let libass pick whatever it has rather than fail the burn.
    fallback = style.get("Fonts", HEAVY_FONTS)[0][1]
    return None, fallback


def resolve_position(style):
    """(Alignment, MarginV) for the style's named zone."""
    return POSITIONS.get(style.get("Position", "lower"), POSITIONS["lower"])


_TAG_RE = re.compile(r"\{[^}]*\}")

# Tokens that belong to the word before them. Whisper emits clitics like "-то"
# as separate words, so a plain " ".join renders "как-то" as "как -то".
_NO_SPACE_BEFORE = ("-", "—", "–", ",", ".", "!", "?", ":", ";",
                    ")", "»", "…")


def _join_words(parts):
    """Join rendered words, keeping bound tokens attached to the one before.

    `parts` may carry ASS override tags, so the leading character is checked
    on the tag-stripped text rather than on the raw string.
    """
    out = ""
    for part in parts:
        plain = _TAG_RE.sub("", part)
        if out and plain and not plain.startswith(_NO_SPACE_BEFORE):
            out += " "
        out += part
    return out


def _override_colour(ass_colour):
    """Convert a style colour to the form an inline \\c tag needs.

    Style lines carry &HAABBGGRR (with an alpha byte); the override tag wants
    &HBBGGRR& and a closing ampersand. libass tolerates the sloppy form, but
    only by accident.
    """
    value = str(ass_colour).strip()
    if value.upper().startswith("&H"):
        value = value[2:]
    value = value.rstrip("&")
    if len(value) == 8:          # drop the alpha byte
        value = value[2:]
    return f"&H{value.upper()}&"


def format_title_for_overlay(title_text, max_line_len=22):
    """Format title for center overlay: UPPERCASE, split into balanced lines with \\N."""
    if not title_text:
        return ""
    words = title_text.strip().upper().split()
    if not words:
        return ""
    if len(words) <= 3 and len(title_text) <= max_line_len:
        return " ".join(words)

    # Balance words across 2 lines
    total_len = sum(len(w) for w in words) + len(words) - 1
    mid_target = total_len / 2.0
    best_idx = 1
    best_diff = float("inf")
    cur_len = 0
    for i in range(len(words) - 1):
        cur_len += len(words[i]) + (1 if i > 0 else 0)
        diff = abs(cur_len - mid_target)
        if diff < best_diff:
            best_diff = diff
            best_idx = i + 1

    line1 = " ".join(words[:best_idx])
    line2 = " ".join(words[best_idx:])
    return f"{line1}\\N{line2}"


def write_ass(segments, clip_start, clip_end, ass_path, style_id=None, canvas=None,
              title_text=None, title_duration=2.5):
    """Write clip-relative dynamic subtitles in ASS format.

    `canvas` is the (width, height) the captions are laid out for; it defaults
    to the 1080x1920 phone frame the styles are authored against. libass scales
    a script canvas onto the video, so reusing the vertical canvas on a 16:9
    clip renders the caption at roughly half its intended size. Passing the
    clip's real geometry scales the style with the frame width instead, so the
    caption takes up the same share of the picture in both aspect ratios.

    `title_text`: Optional clip title rendered in the center of the video frame
    during the first `title_duration` seconds (0-2.5s) with fade-in/fade-out.
    """
    style_key = style_id or DEFAULT_STYLE_ID
    style = STYLES.get(style_key, STYLES[DEFAULT_STYLE_ID])
    canvas_w, canvas_h = canvas or (CANVAS_W, CANVAS_H)
    # Type size follows the frame width (that is what makes a caption read as
    # "big" on screen), the vertical offset follows the frame height.
    k = canvas_w / CANVAS_W
    ky = canvas_h / CANVAS_H
    
    # Extract all valid words in the clip window
    all_words = []
    if segments:
        for seg in segments:
            for w in seg.get("words", []):
                start = max(w["start"], clip_start) - clip_start
                end = min(w["end"], clip_end) - clip_start
                if end > start:
                    all_words.append({
                        "word": w["word"],
                        "start": start,
                        "end": end
                    })
                
    if not all_words and not title_text:
        return 0
        
    chunks = group_words_into_chunks(all_words,
                                     max_words=style.get("MaxWords", DEFAULT_MAX_WORDS)) if all_words else []

    _font_path, family = resolve_font(style)
    alignment, margin_v = resolve_position(style)
    # Everything below is authored against CANVAS_W and scaled to the target
    # frame, so the caption keeps its proportions on 9:16 and 16:9 alike.
    margin_v = round(margin_v * ky)
    # Side margins keep a long word off the very edge of a phone screen.
    margin_h = round(60 * k)
    font_size = round(style["Fontsize"] * k)
    outline = round(style["Outline"] * k, 1)
    shadow = round(style["Shadow"] * k, 1)

    lines = []
    # ASS Header
    lines.append("[Script Info]")
    lines.append("ScriptType: v4.00+")
    lines.append(f"PlayResX: {canvas_w}")
    lines.append(f"PlayResY: {canvas_h}")
    lines.append("WrapStyle: 1")
    lines.append("ScaledBorderAndShadow: yes")
    lines.append("")

    # Styles
    lines.append("[V4+ Styles]")
    lines.append("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding")

    # Note: SecondaryColour unused, ScaleX/Y = 100, Spacing/Angle = 0, BorderStyle = 1
    style_line = (f"Style: {style['Name']},{family},{font_size},"
                  f"{style['PrimaryColour']},&H000000FF,{style['OutlineColour']},"
                  f"{style['BackColour']},{style['Bold']},0,0,0,100,100,0,0,1,"
                  f"{outline},{shadow},{alignment},"
                  f"{margin_h},{margin_h},{margin_v},1")
    lines.append(style_line)

    # TitleOverlay style: center of screen (Alignment 5), style-specific matching
    title_font_size = round(style["Fontsize"] * 1.08 * k)
    if style_key == "neon_drop":
        t_primary = ACID
        t_outline = round(4 * k, 1)
        t_shadow = round(4 * k, 1)
        t_back = "&H403EFFD8"
    elif style_key == "minimal_pop":
        t_primary = WHITE
        t_outline = round((style["Outline"] + 2) * k, 1)
        t_shadow = 0
        t_back = "&H80000000"
    else:  # tiktok_classic (Matches screenshot: bright yellow text on bold black stroke)
        t_primary = YELLOW
        t_outline = round(8 * k, 1)
        t_shadow = round(3 * k, 1)
        t_back = "&H90000000"

    title_style_line = (f"Style: TitleOverlay,{family},{title_font_size},"
                        f"{t_primary},&H000000FF,{BLACK},"
                        f"{t_back},1,0,0,0,100,100,0,0,1,"
                        f"{t_outline},{t_shadow},5,"
                        f"{margin_h},{margin_h},0,1")
    lines.append(title_style_line)
    lines.append("")
    
    # Events
    lines.append("[Events]")
    lines.append("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text")
    
    events_count = 0

    # Inhibit title overlay event if title_text provided
    if title_text:
        formatted_title = format_title_for_overlay(title_text)
        t_end = _ass_timestamp(title_duration)
        lines.append(f"Dialogue: 2,0:00:00.00,{t_end},TitleOverlay,,0,0,0,,{{\\fad(150,300)}}{formatted_title}")
        events_count += 1

    # One event per word: the chunk stays on screen, the highlight moves across
    # it. Timings come from chunk_events so there is no blank frame mid-phrase.
    highlight = _override_colour(style["HighlightColour"])
    primary = _override_colour(style["PrimaryColour"])

    # Second, colour-independent channel for the beat (see DEFAULT_HIGHLIGHT_SCALE).
    scale = int(style.get("HighlightScale", 100))
    scale_on = f"\\fscx{scale}\\fscy{scale}" if scale != 100 else ""
    scale_off = "\\fscx100\\fscy100" if scale != 100 else ""

    # Neon stacks passes over one anchor: a blurred dark backing, a blurred
    # coloured halo, then the crisp word on top. One pass cannot do all three —
    # a border thick enough to glow also closes the gaps between the letters,
    # and the beat word comes out as a coloured slab instead of a glow.
    glow_tags = shade_tags = ""
    if style.get("GlowBlur"):
        glow_colour = _override_colour(style["GlowColour"])
        glow_alpha = style.get("GlowAlpha", "&H00&")
        glow_tags = (f"\\c{glow_colour}\\3c{glow_colour}"
                     f"\\1a{glow_alpha}\\3a{glow_alpha}\\4a&HFF&"
                     f"\\bord{style['GlowBorder']}\\blur{style['GlowBlur']}\\shad0")
    if style.get("ShadeBlur"):
        shade_colour = _override_colour(style["ShadeColour"])
        shade_alpha = style.get("ShadeAlpha", "&H60&")
        shade_tags = (f"\\c{shade_colour}\\3c{shade_colour}"
                      f"\\1a{shade_alpha}\\3a{shade_alpha}\\4a&HFF&"
                      f"\\bord{style['ShadeBorder']}\\blur{style['ShadeBlur']}\\shad0")

    stacked = bool(glow_tags or shade_tags)
    # Stacked passes must not be laid out independently of each other. Two
    # events of the same style overlapping in time are candidates for libass
    # collision handling, which nudges one clear of the other; and any tag left
    # open at the end of a word — the highlight's own \fscx, for one — changes
    # the width of everything after it, so two passes centre at different x.
    # Both showed up on real frames as a glow sitting beside its own letters.
    # Anchoring every pass with \pos settles it: the layers land on the same
    # point whatever each one measures. Every word additionally carries its
    # full tag set, so nothing a previous word set can leak into the next.
    anchor = (f"\\an{alignment}\\pos({round(canvas_w / 2)},{canvas_h - margin_v})"
              if stacked else "")
    scale_reset = "\\fscx100\\fscy100"
    hidden = "\\alpha&HFF&"

    def render_pass(chunk, target, on_tags, off_tags):
        parts = []
        for j, w in enumerate(chunk):
            tags = (on_tags + scale_on) if j == target else (off_tags + scale_reset)
            if not parts:
                tags = anchor + tags
            parts.append("{" + tags + "}" + w["word"])
        return _join_words(parts)

    crisp_on = f"\\c{highlight}\\alpha&H00&\\bord0\\blur0\\shad0"
    crisp_off = f"\\c{primary}\\alpha&H00&\\bord0\\blur0\\shad0"

    for start_time, end_time, chunk, target in chunk_events(chunks):
        ass_start = _ass_timestamp(start_time)
        ass_end = _ass_timestamp(end_time)

        if stacked:
            if shade_tags:
                # The backing sits under every word, not just the beat: it is
                # what keeps plain white letters reading as white over bright
                # footage now that the profile draws no outline.
                lines.append(f"Dialogue: 0,{ass_start},{ass_end},{style['Name']},,0,0,0,,"
                             f"{render_pass(chunk, target, shade_tags, shade_tags)}")
            if glow_tags:
                lines.append(f"Dialogue: 1,{ass_start},{ass_end},{style['Name']},,0,0,0,,"
                             f"{render_pass(chunk, target, glow_tags, hidden)}")
            text_str = render_pass(chunk, target, crisp_on, crisp_off)
            layer = 2
        else:
            text_parts = []
            for j, w in enumerate(chunk):
                if j == target:
                    text_parts.append(f"{{\\c{highlight}{scale_on}}}{w['word']}"
                                      f"{{\\c{primary}{scale_off}}}")
                else:
                    text_parts.append(w["word"])
            text_str = _join_words(text_parts)
            layer = 0

        lines.append(f"Dialogue: {layer},{ass_start},{ass_end},{style['Name']},,0,0,0,,{text_str}")
        events_count += 1

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
        
    return events_count
