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
    "top":    (8, 300),    # upper part of the frame, clear of the platform's top bar
}

# Положение, которое человек выбирает во вкладке «Субтитры» (план
# 2026-10-07), — зоной выше. «auto» — зона самого стиля, а у раскладки «вебка
# + экран» — у стыка зон (position_y).
PLACEMENTS = {"auto": None, "bottom": "under", "middle": "center", "top": "top"}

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

# Шрифты трёх профилей второго набора (все под OFL, лицензии рядом с файлами в
# assets/fonts). Запасной путь у каждого — те же тяжёлые гротески, что выше:
# потерянный файл даст другой характер, но не сломанный прожиг.
#
# Unbounded в репозитории — статичный ExtraBold, вырезанный из вариативного
# файла Google Fonts (fontTools instancer, wght=800). Вариативный libass
# открыл бы в начертании по умолчанию, то есть Regular.
UNBOUNDED_FONTS = (("Unbounded-ExtraBold.ttf", "Unbounded ExtraBold"),) + HEAVY_FONTS
RUSSO_FONTS = (("RussoOne-Regular.ttf", "Russo One"),) + HEAVY_FONTS
LORA_FONTS = (("Lora-Bold.ttf", "Lora"),) + HEAVY_FONTS
# Курсив — отдельный файл того же семейства: \i1 в тексте libass разрешает в
# него, если файл лежит рядом в fontsdir. Без файла курсив был бы наклонённым
# прямым начертанием, у засечного шрифта это заметно сразу.
LORA_ITALIC = (("Lora-BoldItalic.ttf", "Lora"),)

# Шрифт «Подкаста» (OFL, лицензия рядом) — статичное начертание, вырезанное из
# вариативного файла Google Fonts (fontTools instancer), как Unbounded.
MANROPE_FONTS = (("Manrope-ExtraBold.ttf", "Manrope ExtraBold"),) + HEAVY_FONTS
# Трендовые (2026-10-12, по пресетам Opus Clip, Submagic, CapCut): все три —
# статичные начертания из вариативных файлов Google Fonts, записанные обычным
# начертанием своего семейства, как и остальные.
#  - Rubik Black Italic — кириллическая замена Komika Axis из субтитров MrBeast;
#  - Oswald Bold — высокий узкий капс, как Anton/Bebas у Hormozi 2.0
#    (у Anton нет кириллицы);
#  - TikTok Sans Bold — шрифт самого TikTok (OFL, выложен TikTok в 2024).
RUBIK_FONTS = (("Rubik-BlackItalic.ttf", "Rubik Black Italic"),) + HEAVY_FONTS
OSWALD_FONTS = (("Oswald-Bold.ttf", "Oswald Bold"),) + HEAVY_FONTS
TIKTOK_FONTS = (("TikTokSans-Bold.ttf", "TikTok Sans Bold"),) + HEAVY_FONTS

INK = "&H00100B0B"           # #0B0B10 — чернила интерфейса, мягче чистого чёрного
VIOLET = "&H00FF5C7B"        # #7B5CFF — плашка; белый на ней 4.4:1, для кегля 90+ с запасом
VIOLET_DEEP = "&H004D0F1B"   # #1B0F4D — жёсткая тень под плашкой
SUN = "&H000AD6FF"           # #FFD60A
CORAL = "&H006D4DFF"         # #FF4D6D
AQUA = "&H00D6E62E"          # #2EE6D6
PAPER = "&H00E7F1F6"         # #F6F1E7 — тёплая бумага вместо чистого белого
APRICOT = "&H005CB3FF"       # #FFB35C
BEAST_GREEN = "&H005AFF39"   # #39FF5A — ключевое слово MrBeast
BEAST_YELLOW = "&H0000E6FF"  # #FFE600
IMPACT_YELLOW = "&H0000E1FF" # #FFE100
TIKTOK_INK = "&H00231816"    # #161823 — «чёрный» TikTok
TIKTOK_RED = "&H00552CFE"    # #FE2C55 — фирменный розово-красный TikTok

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

    # --- второй набор: многослойные профили (Layers, см. _layered_passes) ---
    # У всех троих раскладка строки не меняется внутри экрана: ударное слово
    # не растёт вширь (HighlightScale 100), а движение идёт по вертикали,
    # цвету и прозрачности. Иначе каждое слово сдвигало бы соседей.

    # Плашка: ударное слово стоит на фиолетовой плашке с жёсткой тенью, как
    # наклейка. Два слова на экране — Unbounded широкий, и плашке нужен воздух.
    "marker_box": dict(
        _BASE_STYLE,
        Name="MarkerBox",
        Fonts=UNBOUNDED_FONTS,
        Fontsize=92,                 # заглавные той же высоты, что у Montserrat 100
        OutlineColour=INK,
        Outline=4,                   # тонкая обводка у слов вне плашки
        HighlightColour=WHITE,       # ударное слово остаётся белым: удар несёт плашка
        HighlightScale=100,
        MaxWords=2,
        Uppercase=True,
        Layers="marker",
        PlateColour=VIOLET,
        PlateShadowColour=VIOLET_DEEP,
        PlatePad=18,                 # поля плашки по бокам слова
        WordGap=22,                  # добавка к пробелу, чтобы плашка не касалась соседа
        PlateShadow=(9, 9),          # сдвиг тени плашки вниз-вправо
        PlateStamp=(122, 130),       # плашка «штампуется»: высота 122% → 100% за 130 мс
        ShadeColour=BLACK,
        ShadeBorder=6,
        ShadeBlur=16,
        ShadeAlpha="&H58&",
    ),

    # Сохраняем прежний стиль для уже созданных клипов и сохранённых настроек.
    "hype_bounce": dict(
        _BASE_STYLE,
        Name="HypeBounce",
        Fonts=RUSSO_FONTS,
        Fontsize=84,
        OutlineColour=INK,
        Outline=7,
        HighlightColour=SUN,
        HighlightCycle=(SUN, CORAL, AQUA),
        HighlightScale=100,
        Uppercase=True,
        Layers="hype",
        ExtrudeColour=INK,
        ExtrudeSteps=3,
        ExtrudeStep=(3, 4),
        Tilt=3,
        Pop=(40, 118, 90, 170),
        PopFadeMs=60,
    ),

    # Редакция: засечки, обычный регистр, тёплая палитра. Ещё не сказанные слова
    # уже видны, но приглушены; ударное — курсивом, абрикосовая заливка затекает
    # в него слева направо, пока слово звучит (\kf).
    "editorial_serif": dict(
        _BASE_STYLE,
        Name="EditorialSerif",
        Fonts=LORA_FONTS,
        ExtraFonts=(LORA_ITALIC,),
        Fontsize=108,                # строчные засечного мельче: x-высота 0.5 em
        Bold=-1,                     # в папке только Bold, это его и просит
        PrimaryColour=PAPER,
        HighlightColour=APRICOT,
        HighlightScale=100,
        Outline=0,
        Layers="editorial",
        # Непрозрачность ~53%. На 45% несказанные слова тонули в светлом кадре:
        # их надо успеть прочитать заранее, а не угадать.
        AheadAlpha="&H78&",
        # Обводки нет, поэтому тёмная подложка здесь плотнее, чем у неона: на
        # светлом кадре бумажный текст без неё терял контраст.
        ShadeColour=BLACK,
        ShadeBorder=10,
        ShadeBlur=24,
        ShadeAlpha="&H38&",
    ),

    # --- третий набор (2026-10-12): что сейчас ставят в вирусные ролики ---
    # Подкаст: чистые строчные без обводки, как у подкастов и разговорных
    # клипов. Слова загораются по мере речи: сказанные чуть приглушены,
    # звучащее — в полную силу, ещё не сказанные — едва видны. Удар несёт
    # яркость, а не цвет: стиль спокойный, и цветное слово его бы ломало.
    "podcast_clean": dict(
        _BASE_STYLE,
        Name="PodcastClean",
        Fonts=MANROPE_FONTS,
        Fontsize=82,                 # строчные: x-высота Manrope ~0.54 em
        HighlightColour=WHITE,
        HighlightScale=100,
        Outline=0,
        MaxWords=4,                  # фразой, а не словом: так читают подкасты
        Lowercase=True,
        Layers="podcast",
        SaidAlpha="&H50&",           # ~69%: уже прочитано, но звучащее ярче заметно
        AheadAlpha="&H9C&",          # ~39%: видно, что дальше, и не мешает
        LightMs=90,                  # слово загорается, а не вспыхивает
        ShadeColour=BLACK,
        ShadeBorder=9,
        ShadeBlur=24,
        ShadeAlpha="&H48&",
    ),

    # --- трендовые (2026-10-12): то, что реально стоит в топовых клипах ---
    # Бист: подача MrBeast (пресеты Beast/Beasty у Submagic и Opus Clip).
    # Жирные наклонные капсы, толстая чёрная обводка и жёсткая тень вниз,
    # по два слова; слово выпрыгивает, когда звучит, и горит зелёным
    # (через экран — жёлтым). Ещё не сказанное место держит, но не видно.
    "beast_mode": dict(
        _BASE_STYLE,
        Name="BeastMode",
        Fonts=RUBIK_FONTS,
        Fontsize=100,
        OutlineColour=BLACK,
        Outline=9,
        HighlightColour=BEAST_GREEN,
        HighlightCycle=(BEAST_GREEN, BEAST_YELLOW),
        HighlightScale=100,
        MaxWords=2,
        Uppercase=True,
        Layers="beast",
        DropShadow=(0, 8),           # жёсткая тень прямо вниз, единицы холста
        Pop=(55, 116, 90, 160),      # высота 55% → 116% → 100%: прыжок без смены ширины
        PopFadeMs=50,
    ),

    # Импакт: высокий узкий капс (Hormozi 2.0, хайп-нарезки, спорт). Фраза
    # видна целиком, звучащее слово жёлтое и «встаёт» из строки.
    "impact_caps": dict(
        _BASE_STYLE,
        Name="ImpactCaps",
        Fonts=OSWALD_FONTS,
        Fontsize=124,                # узкий шрифт: крупнее при той же ширине строки
        OutlineColour=BLACK,
        Outline=7,
        HighlightColour=IMPACT_YELLOW,
        HighlightScale=100,
        MaxWords=3,
        Uppercase=True,
        Layers="impact",
        DropShadow=(3, 7),
        DropShadowAlpha="&H60&",
        Rise=(78, 106, 70, 140),     # высота звучащего слова: 78% → 106% → 100%
    ),

    # ТикТок: родная подача приложения — тёмный текст на белой скруглённой
    # плашке, шрифт самого TikTok. Плашка одна на фразу и считается по
    # метрикам шрифта (_text_width); звучащее слово — фирменным красным,
    # ещё не сказанные чуть светлее.
    "tiktok_box": dict(
        _BASE_STYLE,
        Name="TikTokBox",
        Fonts=TIKTOK_FONTS,
        Fontsize=84,
        PrimaryColour=TIKTOK_INK,
        HighlightColour=TIKTOK_RED,
        HighlightScale=100,
        Outline=0,
        MaxWords=4,
        Layers="tiktok",
        BoxColour=WHITE,
        BoxPad=(0.42, 0.22, 0.30),   # поля плашки: бока, верх, низ — доли кегля
        BoxRadius=0.30,              # скругление — доля высоты плашки
        AheadAlpha="&H50&",          # ещё не сказанные — ~69%
        FadeMs=90,                   # экран появляется, а не вспыхивает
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
    # Белый с фиолетовой тенью — та же наклейка, что у плашки в субтитрах.
    "marker_box": {
        "Colour": WHITE,
        "Outline": 5,
        "Shadow": 7,
        "ShadowColour": VIOLET,
    },
    "hype_bounce": {
        "Colour": SUN,
        "Outline": 8,
        "Shadow": 6,
        "ShadowColour": INK,
    },
    # Бумага с мягкой тенью: заголовок не должен кричать громче субтитров.
    "editorial_serif": {
        "Colour": PAPER,
        "Outline": 3,
        "Shadow": 4,
        "ShadowColour": "&H80000000",
    },
    # Белый, тонкая обводка, мягкая тень — так же тихо, как сами субтитры.
    "podcast_clean": {
        "Colour": WHITE,
        "Outline": 3,
        "Shadow": 4,
        "ShadowColour": "&H80000000",
    },
    # Жёлтый с толстой обводкой и тенью — заголовок в духе MrBeast.
    "beast_mode": {
        "Colour": BEAST_YELLOW,
        "Outline": 9,
        "Shadow": 7,
        "ShadowColour": BLACK,
    },
    # Белый узкий капс с мягкой тенью — как сами субтитры «Импакта».
    "impact_caps": {
        "Colour": WHITE,
        "Outline": 6,
        "Shadow": 5,
        "ShadowColour": "&H80000000",
    },
    # Белый с тонкой обводкой: заголовок над белой плашкой субтитров.
    "tiktok_box": {
        "Colour": WHITE,
        "Outline": 5,
        "Shadow": 4,
        "ShadowColour": "&H80000000",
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


_advance_cache = {}


def _text_width(font_path, text):
    """Ширина строки в кеглях ASS: сумма продвижений глифов на win-бокс шрифта.

    Кегль в ASS — высота win-бокса (см. font_em_scale), поэтому ширина в
    единицах холста — это результат, умноженный на кегль. Кернинг не
    учитывается: на подписи из нескольких слов это проценты, и их забирают
    поля плашки. Нужна «ТикТоку»: его плашка рисуется по ширине фразы, а
    пробный кадр, как у плашки заголовка, для живого предпросмотра слишком
    долог.
    """
    data = _advance_cache.get(font_path)
    if data is None:
        data = ({}, {}, 1.0)
        if font_path:
            try:
                from fontTools.ttLib import TTFont

                font = TTFont(font_path)
                box = font["OS/2"].usWinAscent + font["OS/2"].usWinDescent
                widths = {name: adv for name, (adv, _lsb) in font["hmtx"].metrics.items()}
                data = (font.getBestCmap(), widths, float(box or 1))
                font.close()
            except Exception:
                pass
        _advance_cache[font_path] = data
    cmap, widths, box = data
    if not cmap:
        return len(text) * 0.55     # шрифта нет: средняя ширина знака гротеска
    return sum(widths.get(cmap.get(ord(ch), ".notdef"), box * 0.55) for ch in text) / box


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


def font_faces(style):
    """Все файлы шрифта профиля: основное начертание и дополнительные (курсив).

    Прожиг кладёт рядом с .ass каждый из них: libass выбирает начертание по
    тегам текста только среди файлов из fontsdir.
    """
    path, _family = resolve_font(style)
    faces = [path] if path else []
    for options in style.get("ExtraFonts", ()):
        extra, _family = resolve_font({"Fonts": options})
        if extra:
            faces.append(extra)
    return faces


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


# --- Многослойные профили ------------------------------------------------------
# Плашка, хайп и редакция собираются из нескольких событий на одном якоре, как
# неон: каждый слой рисует свою часть (тень, плашку, объём, чистую букву). Чтобы
# слои совпали, у всех одинаковы теги, влияющие на раскладку (\i, \fscx), а
# каждое слово несёт полный набор тегов — от соседа ничего не протекает.

def _anchor_point(alignment, margin_v, canvas_w, canvas_h):
    """Точка \\pos для выравнивания: у низа кадра, у верха или в центре.

    \\pos отсчитывается от угла кадра, а не от поля, поэтому верхний якорь
    (раскладка «вебка + экран» ставит его через position_y) — это сам отступ,
    а нижний — высота кадра минус отступ.
    """
    x = round(canvas_w / 2)
    if alignment in (7, 8, 9):
        return x, margin_v
    if alignment in (4, 5, 6):
        return x, round(canvas_h / 2)
    return x, canvas_h - margin_v


def _num(value):
    """Число для тега: без хвоста «.0» у целых."""
    value = round(float(value), 1)
    return str(int(value)) if value == int(value) else str(value)


def _compose(words, tags_for, target, head, seal=False, gap=""):
    """Текст одного слоя: у каждого слова свой полный набор тегов.

    `seal` закрывает ударное слово тегами следующего. Плашке это нужно, потому
    что в BorderStyle=3 libass рисует фон под каждым символом отдельно, пробел
    тоже символ — и без печати плашка вылезала бы за слово вправо.

    `gap` расширяет только пробелы между словами (\\fsp на самом пробеле):
    плашка выступает за слово на свои поля, и при обычном пробеле она
    упиралась в соседа.
    """
    parts = []
    for j, word in enumerate(words):
        reset = "\\fsp0" if gap else ""
        part = "{" + (head if not parts else "") + reset + tags_for(j) + "}" + word
        if seal and j == target and j + 1 < len(words):
            part += "{" + tags_for(j + 1) + "}"
        if gap and j + 1 < len(words):
            part += "{\\fsp" + gap + "}"
        parts.append(part)
    return _join_words(parts)


def _layered_passes(style, chunk, target, chunk_no, anchor, k):
    """Слои одного события: [(слой, имя стиля, текст)] снизу вверх."""
    kind = style["Layers"]
    upper = style.get("Uppercase")
    lower = style.get("Lowercase")
    words = [w["word"].upper() if upper else w["word"].lower() if lower else w["word"]
             for w in chunk]
    alignment, x, y = anchor

    def head(dx=0, dy=0, extra=""):
        return (f"\\an{alignment}\\pos({_num(x + dx * k)},{_num(y + dy * k)})"
                f"{extra}")

    def shade(italic_on_target=False):
        colour = _override_colour(style["ShadeColour"])
        alpha = style["ShadeAlpha"]
        common = (f"\\c{colour}\\3c{colour}\\1a{alpha}\\3a{alpha}\\4a&HFF&"
                  f"\\bord{_num(style['ShadeBorder'] * k)}"
                  f"\\blur{_num(style['ShadeBlur'] * k)}\\shad0")

        def tags(j):
            if italic_on_target:
                return ("\\i1" if j == target else "\\i0") + common
            return common
        return tags

    name = style["Name"]
    primary = _override_colour(style["PrimaryColour"])
    outline = _override_colour(style["OutlineColour"])
    bord = _num(style["Outline"] * k)

    if kind == "marker":
        plate_name = name + "Plate"
        pad = _num(style["PlatePad"] * k)
        stamp_from, stamp_ms = style["PlateStamp"]
        stamp = f"\\fscy{stamp_from}\\t(0,{stamp_ms},\\fscy100)"

        def plate(colour):
            colour = _override_colour(colour)

            def tags(j):
                if j == target:
                    return (f"\\1a&HFF&\\3c{colour}\\3a&H00&\\4a&HFF&"
                            f"\\bord{pad}\\shad0\\blur0{stamp}")
                return f"\\1a&HFF&\\3a&HFF&\\4a&HFF&\\bord{pad}\\shad0\\blur0\\fscy100"
            return tags

        def text(j):
            if j == target:
                return f"\\c{primary}\\alpha&H00&\\bord0\\shad0\\blur0"
            return f"\\c{primary}\\3c{outline}\\alpha&H00&\\bord{bord}\\shad0\\blur0"

        dx, dy = style["PlateShadow"]
        gap = _num(style["WordGap"] * k)
        return [
            (0, name, _compose(words, shade(), target, head(), gap=gap)),
            (1, plate_name, _compose(words, plate(style["PlateShadowColour"]), target,
                                     head(dx, dy), seal=True, gap=gap)),
            (2, plate_name, _compose(words, plate(style["PlateColour"]), target,
                                     head(), seal=True, gap=gap)),
            (3, name, _compose(words, text, target, head(), gap=gap)),
        ]

    if kind == "hype":
        cycle = style.get("HighlightCycle") or (style["HighlightColour"],)
        accent = _override_colour(cycle[chunk_no % len(cycle)])
        tilt = style["Tilt"] if chunk_no % 2 == 0 else -style["Tilt"]
        lean = f"\\frz{_num(tilt)}"
        start, over, mid_ms, end_ms = style["Pop"]
        pop = (f"\\alpha&HFF&\\t(0,{style['PopFadeMs']},\\alpha&H00&)"
               f"\\fscy{start}\\t(0,{mid_ms},\\fscy{over})\\t({mid_ms},{end_ms},\\fscy100)")

        def letters(fill, edge, hot_fill=None):
            def tags(j):
                if j > target:
                    return f"\\alpha&HFF&\\bord{bord}\\shad0\\blur0\\fscy100"
                colour = hot_fill if (j == target and hot_fill) else fill
                body = f"\\c{colour}\\3c{edge}\\bord{bord}\\shad0\\blur0"
                return body + (pop if j == target else "\\alpha&H00&\\fscy100")
            return tags

        depth = _override_colour(style["ExtrudeColour"])
        step_x, step_y = style["ExtrudeStep"]
        steps = style["ExtrudeSteps"]
        passes = []
        for layer, n in enumerate(range(steps, 0, -1)):
            passes.append((layer, name, _compose(words, letters(depth, depth), target,
                                                  head(step_x * n, step_y * n, lean))))
        passes.append((steps, name, _compose(words, letters(primary, outline, accent),
                                             target, head(extra=lean))))
        return passes

    if kind == "beast":
        cycle = style.get("HighlightCycle") or (style["HighlightColour"],)
        accent = _override_colour(cycle[chunk_no % len(cycle)])
        start, over, mid_ms, end_ms = style["Pop"]
        shad_x, shad_y = style["DropShadow"]
        shadow = (f"\\4c{outline}\\4a&H00&\\xshad{_num(shad_x * k)}"
                  f"\\yshad{_num(shad_y * k)}")
        pop = (f"\\alpha&HFF&\\t(0,{style['PopFadeMs']},\\alpha&H00&)"
               f"\\fscy{start}\\t(0,{mid_ms},\\fscy{over})\\t({mid_ms},{end_ms},\\fscy100)")

        def text(j):
            if j > target:
                # Ещё не прозвучало: место в строке держит, но не видно.
                return f"\\alpha&HFF&\\bord{bord}\\blur0\\fscy100"
            colour = accent if j == target else primary
            body = f"\\c{colour}\\3c{outline}\\bord{bord}\\blur0" + shadow
            return body + (pop if j == target else "\\alpha&H00&\\fscy100")

        return [(0, name, _compose(words, text, target, head()))]

    if kind == "impact":
        highlight = _override_colour(style["HighlightColour"])
        start, over, mid_ms, end_ms = style["Rise"]
        shad_x, shad_y = style["DropShadow"]
        shadow = (f"\\4c{outline}\\4a{style['DropShadowAlpha']}"
                  f"\\xshad{_num(shad_x * k)}\\yshad{_num(shad_y * k)}")
        rise = (f"\\fscy{start}\\t(0,{mid_ms},\\fscy{over})"
                f"\\t({mid_ms},{end_ms},\\fscy100)")

        def text(j):
            colour = highlight if j == target else primary
            body = f"\\c{colour}\\3c{outline}\\alpha&H00&\\bord{bord}\\blur0" + shadow
            return body + (rise if j == target else "\\fscy100")

        return [(0, name, _compose(words, text, target, head()))]

    if kind == "tiktok":
        highlight = _override_colour(style["HighlightColour"])
        ahead = style["AheadAlpha"]
        size = style["Fontsize"] * k
        font_path = resolve_font(style)[0]
        width = _text_width(font_path, _TAG_RE.sub("", _join_words(words))) * size
        pad_x, pad_top, pad_bottom = (v * size for v in style["BoxPad"])
        # Фраза шире колонки — экран целиком чуть мельче: libass иначе перенёс
        # бы её на вторую строку, а плашка осталась бы однострочной.
        column = (CANVAS_W - 2 * 60) * k
        fit = min(1.0, column / (width + 2 * pad_x)) if width else 1.0
        scale = f"\\fscx{_num(fit * 100)}\\fscy{_num(fit * 100)}" if fit < 1 else ""
        box_w = (width + 2 * pad_x) * fit
        box_h = (size + pad_top + pad_bottom) * fit
        # Где строка по вертикали: \an2 — низ строки на якоре, \an8 — верх,
        # \an5 — середина. Строка ASS высотой в кегль.
        line_h = size * fit
        if alignment in (1, 2, 3):
            line_top = y - line_h
        elif alignment in (4, 5, 6):
            line_top = y - line_h / 2
        else:
            line_top = y
        top = line_top - pad_top * fit
        radius = style["BoxRadius"] * box_h
        path = _rounded_rect_path(0, 0, round(box_w), round(box_h), round(radius))
        fade = (f"\\alpha&HFF&\\t(0,{style['FadeMs']},\\alpha&H00&)"
                if target == 0 else "\\alpha&H00&")
        box_colour = _override_colour(style["BoxColour"])
        plate = (f"{{\\an7\\pos({_num(x - box_w / 2)},{_num(top)})\\c{box_colour}"
                 f"\\bord0\\shad0\\blur0{fade}\\p1}}{path}{{\\p0}}")

        def text(j):
            colour = highlight if j == target else primary
            if j > target:
                alpha = (f"\\alpha&HFF&\\t(0,{style['FadeMs']},\\alpha{ahead})"
                         if target == 0 else f"\\alpha{ahead}")
            else:
                alpha = (f"\\alpha&HFF&\\t(0,{style['FadeMs']},\\alpha&H00&)"
                         if target == 0 else "\\alpha&H00&")
            return f"\\c{colour}{alpha}\\bord0\\shad0\\blur0" + scale

        return [(0, name, plate), (1, name, _compose(words, text, target, head()))]

    if kind == "editorial":
        highlight = _override_colour(style["HighlightColour"])
        dim = style["AheadAlpha"]
        word = chunk[target]
        sweep = max(1, round((word["end"] - word["start"]) * 100))
        flat = "\\bord0\\shad0\\blur0"

        def text(j):
            if j < target:
                return f"\\i0\\1c{primary}\\1a&H00&" + flat
            if j == target:
                # Непропетая часть — бумага, пропетая — абрикос: \kf ведёт
                # границу между ними слева направо за время звучания слова.
                return (f"\\i1\\1c{highlight}\\1a&H00&\\2c{primary}\\2a&H00&" + flat
                        + f"\\kf{sweep}")
            # Слог после ударного не начнётся раньше конца события: всё, что
            # дальше, остаётся «непропетым», то есть приглушённым.
            later = "\\k1000" if j == target + 1 else ""
            return (f"\\i0\\1c{primary}\\1a{dim}\\2c{primary}\\2a{dim}" + flat + later)

        return [
            (0, name, _compose(words, shade(italic_on_target=True), target, head())),
            (1, name, _compose(words, text, target, head())),
        ]

    if kind == "podcast":
        highlight = _override_colour(style["HighlightColour"])
        said, ahead = style["SaidAlpha"], style["AheadAlpha"]
        flat = "\\bord0\\shad0\\blur0"

        def text(j):
            if j < target:
                return f"\\1c{primary}\\1a{said}" + flat
            if j == target:
                # Загорается из приглушённого: то же слово, только ярче.
                return (f"\\1c{highlight}\\1a{ahead}"
                        f"\\t(0,{style['LightMs']},\\1a&H00&)" + flat)
            return f"\\1c{primary}\\1a{ahead}" + flat

        return [
            (0, name, _compose(words, shade(), target, head())),
            (1, name, _compose(words, text, target, head())),
        ]

    raise ValueError(f"unknown layered style: {kind}")


def _extra_style_lines(style, family, font_size, alignment, margin_h, margin_v):
    """Дополнительные строки стилей многослойного профиля.

    Плашке нужен свой стиль: фон под символами — это BorderStyle=3, режим всей
    строки стиля, тегом его не включить.
    """
    if style.get("Layers") != "marker":
        return []
    bold = style.get("Bold", 0)
    return [(f"Style: {style['Name']}Plate,{family},{font_size},"
             f"{WHITE},&H000000FF,{style['PlateColour']},{BLACK},{bold},0,0,0,"
             f"100,100,0,0,3,0,0,{alignment},{margin_h},{margin_h},{margin_v},1")]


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


def clip_words(segments, clip_start, clip_end):
    """Слова распознавания в шкале клипа: [{word, start, end}].

    Слово, задевающее границу клипа, обрезается по ней; целиком снаружи —
    отбрасывается. Тот же отбор, что всегда делал прожиг, — теперь его
    результат можно сохранить (words.json) и собирать субтитры любого стиля
    позже, без повторного распознавания (план 2026-10-07).
    """
    words = []
    for seg in segments or []:
        for w in seg.get("words", []):
            start = max(w["start"], clip_start) - clip_start
            end = min(w["end"], clip_end) - clip_start
            if end > start:
                words.append({"word": w["word"], "start": start, "end": end})
    return words


# Формат words.json. Номер растёт, когда меняется смысл полей: читатель
# старого формата должен отказаться, а не прочитать чужое.
WORDS_FORMAT = 1


def save_words(path, words, duration, language="", anchor_y=None, canvas=None):
    """Слова клипа рядом с ним — words.json (план 2026-10-07, этап 1.1).

    `anchor_y` — верхний якорь подписи у раскладки «вебка + экран» (в единицах
    холста 1080x1920), `canvas` — {"horizontal": [w, h], "vertical": [w, h]}:
    под какую геометрию собирать субтитры каждой версии клипа. Пустой список
    слов — тоже ответ: речь в клипе искали и не нашли.
    """
    import json
    doc = {
        "format": WORDS_FORMAT,
        "duration": round(float(duration or 0), 3),
        "language": language or "",
        "anchor_y": anchor_y,
        "canvas": canvas or {},
        "words": [{"word": w["word"], "start": round(float(w["start"]), 3),
                   "end": round(float(w["end"]), 3)} for w in words],
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    os.replace(tmp, path)
    return doc


def load_words(path):
    """words.json клипа или None (нет файла, чужой формат, битый файл)."""
    import json
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("format") != WORDS_FORMAT:
        return None
    if not isinstance(doc.get("words"), list):
        return None
    return doc


def subtitles_ass(doc, style_id=None, target="vertical", placement="auto"):
    """Субтитры клипа одним стилем — текст .ass без заголовка.

    Предпросмотр в браузере (libass в WebAssembly) и прожиг собирают субтитры
    одной и той же функцией из одних и тех же слов, поэтому то, что человек
    видит, — ровно то, что ляжет в кадр. Холст — геометрия выбранной версии
    клипа; якорь «вебка + экран» — только у вертикали, где он и считался.
    Пусто (слов нет) — None.
    """
    canvas = (doc.get("canvas") or {}).get(target)
    canvas = tuple(canvas) if canvas else (
        (CANVAS_H, CANVAS_W) if target == "horizontal" else (CANVAS_W, CANVAS_H))
    duration = float(doc.get("duration") or 0) or 10 * 60 * 60
    anchor = doc.get("anchor_y") if target == "vertical" else None
    text, _count = build_ass([{"words": doc.get("words") or []}], 0.0, duration,
                             style_id=style_id, canvas=canvas, title_text=None,
                             position_y=anchor, placement=placement)
    return text


def write_ass(segments, clip_start, clip_end, ass_path, style_id=None, canvas=None,
              title_text=None, title_duration=TITLE_DURATION, title_style=None,
              plate_box=None, position_y=None, placement=None, title_profile=None):
    """Собрать субтитры (и заголовок) и записать .ass. Возвращает число событий.

    Нечего рисовать (ни слов, ни заголовка) — файл не пишется, ответ 0, как
    и раньше. Сборка — build_ass.
    """
    text, count = build_ass(segments, clip_start, clip_end, style_id=style_id,
                            canvas=canvas, title_text=title_text,
                            title_duration=title_duration, title_style=title_style,
                            plate_box=plate_box, position_y=position_y,
                            placement=placement, title_profile=title_profile)
    if text is None:
        return 0
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(text)
    return count


def build_ass(segments, clip_start, clip_end, style_id=None, canvas=None,
              title_text=None, title_duration=TITLE_DURATION, title_style=None,
              plate_box=None, position_y=None, placement=None, title_profile=None):
    """Clip-relative dynamic subtitles in ASS format: (text, events_count).

    (None, 0) — when there is nothing to draw (no words and no title).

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

    `placement`: положение, выбранное во вкладке «Субтитры» (PLACEMENTS).
    Явное «низ / середина / верх» сильнее и зоны стиля, и якоря раскладки;
    «auto» или None — как раньше.

    `title_profile`: профиль оформления заголовка (шрифт и базовый вид).
    Заголовок независим от субтитров (решение 2026-10-07): смена стиля
    субтитров не меняет его вид. None — как раньше, профиль = стиль субтитров.
    """
    style_key = style_id or DEFAULT_STYLE_ID
    style = STYLES.get(style_key, STYLES[DEFAULT_STYLE_ID])
    canvas_w, canvas_h = canvas or (CANVAS_W, CANVAS_H)
    # Type size follows the frame width (that is what makes a caption read as
    # "big" on screen), the vertical offset follows the frame height.
    k = canvas_w / CANVAS_W
    ky = canvas_h / CANVAS_H
    
    # Extract all valid words in the clip window
    all_words = clip_words(segments, clip_start, clip_end)

    if not all_words and not title_text:
        return None, 0
    # Заголовок убран из кадра: файл всё равно пишется (прожиг «только
    # заголовка» ждёт его), но без надписи и подложки.
    if title_hidden(title_style):
        title_text = None
        
    chunks = group_words_into_chunks(all_words,
                                     max_words=style.get("MaxWords", DEFAULT_MAX_WORDS)) if all_words else []

    _font_path, family = resolve_font(style)
    alignment, margin_v = resolve_position(style)
    zone = PLACEMENTS.get(placement or "auto")
    if zone:
        alignment, margin_v = POSITIONS[zone]
    elif position_y is not None:
        alignment, margin_v = 8, max(0, int(position_y))
    # Заголовок — своим профилем: его шрифт и базовый вид не следуют за
    # стилем субтитров.
    title_key = title_profile if title_profile in STYLES else style_key
    title_family = family if title_key == style_key else resolve_font(STYLES[title_key])[1]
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
    lines.extend(_extra_style_lines(style, family, font_size, alignment, margin_h, margin_v))

    # Стиль заголовка — из общего сборщика (см. TITLE_LOOKS выше). Он же
    # используется при перерисовке заголовка в уже готовом клипе, поэтому
    # разойтись эти два пути больше не могут.
    plate_values = normalize_title_style(title_style, title_key)
    plate_drawn = bool(title_text and plate_values["plate"] and plate_box)
    lines.append(title_style_line(title_key, title_family, k, margin_h,
                                  override=title_style, plate_drawn=plate_drawn))
    if plate_drawn:
        lines.append(plate_style_line(plate_values, title_family))
    lines.append("")
    
    # Events
    lines.append("[Events]")
    lines.append("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text")
    
    events_count = 0

    # Событие заголовка — из того же общего сборщика, что и стиль. Подложка идёт
    # первой и лежит слоем ниже, чтобы текст оказался поверх неё.
    if plate_drawn:
        lines.append(plate_event_line(plate_box, title_style, k, title_duration, title_key,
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
    # Точка якоря считается от выравнивания: раньше здесь всегда стояло
    # «высота минус отступ», и при верхнем якоре (position_y у раскладки
    # «вебка + экран») неон зеркально уезжал от стыка зон.
    anchor_x, anchor_y = _anchor_point(alignment, margin_v, canvas_w, canvas_h)
    anchor = f"\\an{alignment}\\pos({anchor_x},{anchor_y})" if stacked else ""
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

    layered = bool(style.get("Layers"))
    if layered:
        layer_anchor = (alignment, *_anchor_point(alignment, margin_v, canvas_w, canvas_h))
        chunk_numbers = {id(chunk): number for number, chunk in enumerate(chunks)}

    for start_time, end_time, chunk, target in chunk_events(chunks):
        ass_start = _ass_timestamp(start_time)
        ass_end = _ass_timestamp(end_time)

        if layered:
            for layer, layer_style, text in _layered_passes(
                    style, chunk, target, chunk_numbers[id(chunk)], layer_anchor, k):
                lines.append(f"Dialogue: {layer},{ass_start},{ass_end},{layer_style},,0,0,0,,{text}")
            events_count += 1
            continue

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

    return "\n".join(lines), events_count
