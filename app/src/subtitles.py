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

# --- Заголовок клипа ----------------------------------------------------------
# Заголовок рисует тот же libass, что и субтитры: отдельный стиль TitleOverlay и
# одно событие в начале клипа. Собирается это ТОЛЬКО функциями ниже.
#
# Раньше ту же строку стиля собирал ещё и эндпоинт перерисовки в app.py своей
# копией кода — и копии разошлись: там не было множителя холста, а поля были
# вбиты числом. Одинаковый на вид заголовок получался разного размера в
# зависимости от того, каким путём он попал в файл.
TITLE_DURATION = 2.5          # сколько заголовок держится в кадре, секунды
TITLE_SIZE_RATIO = 1.08       # кегль относительно кегля субтитров
TITLE_FADE_IN_MS = 150
TITLE_FADE_OUT_MS = 300
TITLE_MARGIN_H = 60           # поля слева и справа в единицах холста

# ShadowColour — это именно цвет ТЕНИ, а не заливка подложки, и путать их здесь
# особенно легко: в ASS поле называется BackColour, но при BorderStyle=1 (а он
# здесь 1) libass использует его как цвет тени. Настоящая плашка под текстом —
# это BorderStyle=3, другой режим отрисовки; сейчас его нет ни у одного профиля.
TITLE_LOOKS = {
    # Жёлтый на чёрной обводке: узнаваемая подача коротких видео, переживает
    # любой кадр под собой.
    "tiktok_classic": {
        "Colour": YELLOW,
        "Outline": 8,
        "Shadow": 3,
        "ShadowColour": "&H90000000",
    },
    # Белый и толще обводка: в этом профиле на экране больше ничего нет, и
    # заголовок держит кадр один.
    "minimal_pop": {
        "Colour": WHITE,
        "Outline": STYLES["minimal_pop"]["Outline"] + 2,
        "Shadow": 0,
        "ShadowColour": "&H80000000",
    },
    # Кислотный акцент проекта, тень того же цвета — продолжение неонового
    # профиля субтитров.
    "neon_drop": {
        "Colour": ACID,
        "Outline": 4,
        "Shadow": 4,
        "ShadowColour": "&H403EFFD8",
    },
}


# Кегль в ASS — это НЕ размер em, а высота win-бокса шрифта (usWinAscent +
# usWinDescent). Замерено на Montserrat Black: строка, нарисованная libass при
# Fontsize 108, в 0.634 раза уже, чем та же строка в PIL при em=108, и
# отношение держится на всех размерах. Метрика шрифта даёт 1000/1562 = 0.640 —
# расхождение меньше процента, то есть формула та.
#
# Это нужно интерфейсу: без коэффициента живое превью рисовало заголовок в
# полтора раза крупнее, чем он ложится в кадр, и переносило его на две строки
# там, где прожиг оставлял одну.
_EM_SCALE_FALLBACK = 0.64
_em_scale_cache = {}


def font_em_scale(font_path):
    """Во сколько раз нарисованный глиф меньше кегля, заявленного в ASS."""
    if not font_path:
        return _EM_SCALE_FALLBACK
    if font_path in _em_scale_cache:
        return _em_scale_cache[font_path]
    scale = _EM_SCALE_FALLBACK
    try:
        from fontTools.ttLib import TTFont

        font = TTFont(font_path, lazy=True)
        units = font["head"].unitsPerEm
        box = font["OS/2"].usWinAscent + font["OS/2"].usWinDescent
        if units and box:
            scale = units / box
        font.close()
    except Exception:
        # fontTools приходит вместе с matplotlib; если его нет — берём замер
        # для Montserrat Black. Ошибка в пару процентов лучше, чем в полтора раза.
        pass
    _em_scale_cache[font_path] = scale
    return scale


def title_look(style_key):
    """Параметры заголовка для профиля субтитров."""
    return TITLE_LOOKS.get(style_key or DEFAULT_STYLE_ID, TITLE_LOOKS[DEFAULT_STYLE_ID])


def css_colour(ass_colour):
    """`&HAABBGGRR` → `#RRGGBB`.

    Нужна не ради красоты: тем же цветом, что уходит в кадр, интерфейс рисует
    живое превью заголовка, и сверяет их тест (test_title_style.py). Иначе
    превью и результат расходятся молча, как это уже было с жёлтым.
    """
    value = str(ass_colour).strip().lstrip("&").lstrip("Hh").rstrip("&")
    value = value.zfill(8)[-6:]          # отбрасываем альфу, остаётся BBGGRR
    blue, green, red = value[0:2], value[2:4], value[4:6]
    return f"#{red}{green}{blue}".upper()


# Положение заголовка в кадре: выравнивание ASS и отступ от края. У центра
# (5) MarginV игнорируется — это устройство формата, а не упущение.
TITLE_MARGIN_V = 160          # отступ сверху или снизу в единицах холста
TITLE_POSITIONS = {
    "top": (8, TITLE_MARGIN_V),
    "center": (5, 0),
    "bottom": (2, TITLE_MARGIN_V),
}

# Границы ручек оформления. Ими же ограничивает запрос эндпоинт: кривое
# значение не должно доезжать до ASS — libass молча отрисует мусор.
TITLE_STYLE_BOUNDS = {
    "size": (0.6, 1.8),       # множитель к кеглю профиля
    "outline": (0, 16),       # единицы холста; при подложке это её поля
    "shadow": (0, 16),
    "plate_alpha": (0.0, 1.0),
    "plate_radius": (0, 48),   # скругление углов в единицах холста
    # Верх — с запасом на самый длинный клип: интерфейс ставит потолок
    # ползунка по длине клипа, а событие всё равно режется по его концу.
    "duration": (0.5, 600.0),
}

# Поля подложки вокруг измеренного текста, долями кегля. Не ручка: подложка
# должна обнимать текст одинаково при любом кегле, а лишний ползунок здесь —
# это выбор, который человеку нечем обосновать.
PLATE_PAD_X = 0.20
PLATE_PAD_Y = 0.16

_HEX_COLOUR = re.compile(r"^#?([0-9A-Fa-f]{6})$")


def ass_colour(css, alpha=0):
    """`#RRGGBB` → `&HAABBGGRR`.

    Обратная css_colour. Альфа в ASS перевёрнута: 0 — непрозрачно, 255 —
    полностью прозрачно, и это главный источник ошибок при ручной правке.
    """
    match = _HEX_COLOUR.match(str(css).strip())
    if not match:
        return None
    value = match.group(1).upper()
    red, green, blue = value[0:2], value[2:4], value[4:6]
    return f"&H{max(0, min(255, int(alpha))):02X}{blue}{green}{red}"


def _clamp(value, bounds, fallback):
    low, high = bounds
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


def title_defaults(style_key=None):
    """Оформление заголовка профиля в том же виде, в каком его правят ручки.

    Один и тот же словарь отдаётся интерфейсу для стартовых значений превью,
    принимается обратно из запроса и превращается в строку стиля. Пока форма
    одна на всех троих, превью и прожиг не могут понимать её по-разному.
    """
    look = title_look(style_key)
    return {
        "colour": css_colour(look["Colour"]),
        "size": 1.0,
        "outline": float(look["Outline"]),
        "shadow": float(look["Shadow"]),
        "plate": False,
        "plate_colour": "#000000",
        "plate_alpha": 0.55,
        "plate_radius": 16.0,
        "position": "center",
        "duration": TITLE_DURATION,
        # intro — привычная плашка в начале; static — держится до конца клипа;
        # off — заголовка в кадре нет (крестик на вкладке «Заголовок»). Само
        # название клипа при этом остаётся: имя файла, список, история.
        "mode": "intro",
    }


TITLE_MODES = ("intro", "static", "off")


def title_hidden(override=None):
    """Убран ли заголовок из кадра."""
    return bool(override) and dict(override).get("mode") == "off"


def normalize_title_style(override=None, style_key=None):
    """Полный набор параметров из частичного: пустое берётся из профиля,
    вышедшее за границы прижимается к ним.

    Прижимает, а не отвергает: значения приходят не только из формы, но и из
    памяти браузера и из чужого .ass, и терять из-за одного странного числа
    весь заголовок незачем.
    """
    values = title_defaults(style_key)
    if not override:
        return values

    raw = dict(override)
    colour = ass_colour(raw.get("colour", ""))
    if colour:
        values["colour"] = css_colour(colour)
    plate_colour = ass_colour(raw.get("plate_colour", ""))
    if plate_colour:
        values["plate_colour"] = css_colour(plate_colour)

    for name in ("size", "outline", "shadow", "plate_alpha", "plate_radius", "duration"):
        if raw.get(name) is not None:
            values[name] = _clamp(raw[name], TITLE_STYLE_BOUNDS[name], values[name])

    if raw.get("position") in TITLE_POSITIONS:
        values["position"] = raw["position"]
    if raw.get("mode") in TITLE_MODES:
        values["mode"] = raw["mode"]
    if raw.get("plate") is not None:
        values["plate"] = bool(raw["plate"])
    return values


def title_style_line(style_key, family, k=1.0, margin_h=None, override=None,
                     plate_drawn=False):
    """Строка `Style: TitleOverlay` — единственное место, где она собирается."""
    look = title_look(style_key)
    style = STYLES.get(style_key or DEFAULT_STYLE_ID, STYLES[DEFAULT_STYLE_ID])
    values = normalize_title_style(override, style_key)
    if margin_h is None:
        margin_h = round(TITLE_MARGIN_H * k)

    font_size = round(style["Fontsize"] * TITLE_SIZE_RATIO * values["size"] * k)
    outline = round(values["outline"] * k, 1)
    shadow = round(values["shadow"] * k, 1)
    alignment, margin_v = TITLE_POSITIONS[values["position"]]
    margin_v = round(margin_v * k)
    primary = ass_colour(values["colour"]) or look["Colour"]

    # Подложка рисуется отдельной фигурой (см. plate_event_line), поэтому текст
    # всегда остаётся в обычном режиме BorderStyle=1 и сохраняет свою обводку.
    #
    # Запасной путь — BorderStyle=3, когда фигуру построить не из чего (нет
    # измерения текста). Он рисует прямоугольник под КАЖДОЙ строкой, углы
    # только острые, а Outline в этом режиме означает поля прямоугольника, а не
    # обводку: это ограничение формата, из-за него измерение и появилось.
    if values["plate"] and not plate_drawn:
        border_style = 3
        back = ass_colour(values["plate_colour"],
                          alpha=round((1.0 - values["plate_alpha"]) * 255)) or "&H80000000"
    else:
        border_style = 1
        back = look["ShadowColour"]

    # Порядок полей — как в строке Format у [V4+ Styles].
    return (f"Style: TitleOverlay,{family},{font_size},"
            f"{primary},&H000000FF,{BLACK},"
            f"{back},1,0,0,0,100,100,0,0,{border_style},"
            f"{outline},{shadow},{alignment},{margin_h},{margin_h},{margin_v},1")


def plate_style_line(values, family):
    """Стиль фигуры-подложки: заливка цветом, без обводки и тени.

    Alignment 7 и нулевые поля нужны, чтобы координаты фигуры читались как
    абсолютные от левого верхнего угла кадра, а не от края текстовой колонки.
    """
    fill = ass_colour(values["plate_colour"],
                      alpha=round((1.0 - values["plate_alpha"]) * 255)) or "&H80000000"
    return (f"Style: TitlePlate,{family},20,"
            f"{fill},&H000000FF,{fill},{fill},0,0,0,0,100,100,0,0,1,"
            f"0,0,7,0,0,0,1")


def _rounded_rect_path(x0, y0, x1, y1, radius):
    """Путь ASS-рисования: прямоугольник со скруглёнными углами.

    Скругление даётся кубическими кривыми; 0.5523 — известный коэффициент
    контрольной точки, при котором кривая Безье почти совпадает с четвертью
    окружности.
    """
    radius = max(0, min(int(radius), (x1 - x0) // 2, (y1 - y0) // 2))
    if radius <= 0:
        return f"m {x0} {y0} l {x1} {y0} l {x1} {y1} l {x0} {y1}"
    k = round(radius * 0.5523)
    return (
        f"m {x0 + radius} {y0} "
        f"l {x1 - radius} {y0} "
        f"b {x1 - radius + k} {y0} {x1} {y0 + radius - k} {x1} {y0 + radius} "
        f"l {x1} {y1 - radius} "
        f"b {x1} {y1 - radius + k} {x1 - radius + k} {y1} {x1 - radius} {y1} "
        f"l {x0 + radius} {y1} "
        f"b {x0 + radius - k} {y1} {x0} {y1 - radius + k} {x0} {y1 - radius} "
        f"l {x0} {y0 + radius} "
        f"b {x0} {y0 + radius - k} {x0 + radius - k} {y0} {x0 + radius} {y0}"
    )


def plate_event_line(box, values, k=1.0, duration=None, style_key=None,
                     clip_duration=None):
    """Событие с фигурой подложки под измеренным текстом.

    `box` — коробка реально нарисованного заголовка в единицах холста
    (x0, y0, x1, y1). Меряется пробным кадром: предсказать её по метрикам
    шрифта нельзя, libass трактует кегль иначе и сам решает, где ломать строку.

    Слой 1 — под текстом (у текста слой 2), затухание то же, что у заголовка,
    иначе подложка будет появляться и уходить отдельно от него.
    """
    values = normalize_title_style(values, style_key)
    if values["mode"] == "static" and clip_duration is not None:
        duration = clip_duration
    elif duration is None:
        duration = values["duration"]
    if clip_duration is not None:
        duration = min(duration, clip_duration)
    style = STYLES.get(style_key or DEFAULT_STYLE_ID, STYLES[DEFAULT_STYLE_ID])
    font_size = style["Fontsize"] * TITLE_SIZE_RATIO * values["size"] * k
    pad_x = round(font_size * PLATE_PAD_X)
    pad_y = round(font_size * PLATE_PAD_Y)
    x0, y0, x1, y1 = (round(value) for value in box)
    path = _rounded_rect_path(x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y,
                              round(values["plate_radius"] * k))
    fade = ("" if values["mode"] == "static" else
            f"{{\\fad({TITLE_FADE_IN_MS},{TITLE_FADE_OUT_MS})}}")
    return (f"Dialogue: 1,0:00:00.00,{_ass_timestamp(duration)},TitlePlate,,0,0,0,,"
            f"{fade}{{\\pos(0,0)\\p1}}{path}{{\\p0}}")


def title_event_line(title_text, duration=TITLE_DURATION, override=None,
                     clip_duration=None):
    """Событие `Dialogue` с заголовком — тоже собирается только здесь."""
    values = normalize_title_style(override)
    if values["mode"] == "static" and clip_duration is not None:
        duration = clip_duration
    elif override:
        duration = values["duration"]
    # Оформление общее на прогон: «весь клип» длинного ролика на коротком
    # обязан закончиться вместе с ним, а не висеть за концом видео.
    if clip_duration is not None:
        duration = min(duration, clip_duration)
    fade = ("" if values["mode"] == "static" else
            f"{{\\fad({TITLE_FADE_IN_MS},{TITLE_FADE_OUT_MS})}}")
    return (f"Dialogue: 2,0:00:00.00,{_ass_timestamp(duration)},TitleOverlay,,0,0,0,,"
            f"{fade}{format_title_for_overlay(title_text)}")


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
              title_text=None, title_duration=TITLE_DURATION, title_style=None,
              plate_box=None, position_y=None):
    """Write clip-relative dynamic subtitles in ASS format.

    `canvas` is the (width, height) the captions are laid out for; it defaults
    to the 1080x1920 phone frame the styles are authored against. libass scales
    a script canvas onto the video, so reusing the vertical canvas on a 16:9
    clip renders the caption at roughly half its intended size. Passing the
    clip's real geometry scales the style with the frame width instead, so the
    caption takes up the same share of the picture in both aspect ratios.

    `title_text`: Optional clip title rendered in the center of the video frame
    during the first `title_duration` seconds (0-2.5s) with fade-in/fade-out.

    `title_style`: оформление заголовка поверх профиля — цвет, кегль, обводка,
    тень, подложка, положение, длительность (см. normalize_title_style). Пустое
    значение означает «как в профиле».

    `plate_box`: коробка реально нарисованного заголовка в единицах холста
    (x0, y0, x1, y1). С ней подложка рисуется отдельной фигурой — ровным
    прямоугольником со скруглением под всем заголовком, и текст сохраняет свою
    обводку. Без неё остаётся запасной путь BorderStyle=3: прямоугольник под
    каждой строкой, углы острые, обводка превращается в поля. Измерить коробку
    можно только пробным кадром, поэтому её передаёт вызывающий код.

    `position_y`: необязательная координата верхнего якоря субтитров. У
    раскладки «вебка + экран» она ставит текст рядом со стыком зон, где он не
    закрывает ни лицо, ни центр происходящего на экране.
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
    # Заголовок убран из кадра: файл всё равно пишется (прожиг «только
    # заголовка» ждёт его), но без надписи и подложки.
    if title_hidden(title_style):
        title_text = None
        
    chunks = group_words_into_chunks(all_words,
                                     max_words=style.get("MaxWords", DEFAULT_MAX_WORDS)) if all_words else []

    _font_path, family = resolve_font(style)
    alignment, margin_v = resolve_position(style)
    if position_y is not None:
        alignment, margin_v = 8, max(0, int(position_y))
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

    # Стиль заголовка — из общего сборщика (см. TITLE_LOOKS выше). Он же
    # используется при перерисовке заголовка в уже готовом клипе, поэтому
    # разойтись эти два пути больше не могут.
    plate_values = normalize_title_style(title_style, style_key)
    plate_drawn = bool(title_text and plate_values["plate"] and plate_box)
    lines.append(title_style_line(style_key, family, k, margin_h,
                                  override=title_style, plate_drawn=plate_drawn))
    if plate_drawn:
        lines.append(plate_style_line(plate_values, family))
    lines.append("")
    
    # Events
    lines.append("[Events]")
    lines.append("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text")
    
    events_count = 0

    # Событие заголовка — из того же общего сборщика, что и стиль. Подложка идёт
    # первой и лежит слоем ниже, чтобы текст оказался поверх неё.
    if plate_drawn:
        lines.append(plate_event_line(plate_box, title_style, k, title_duration, style_key,
                                      clip_duration=clip_end - clip_start))
        events_count += 1
    if title_text:
        lines.append(title_event_line(title_text, title_duration, override=title_style,
                                      clip_duration=clip_end - clip_start))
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
