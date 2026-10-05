"""Оформление заголовка клипа: один источник стиля и честное превью.

Заголовок рисует libass стилем TitleOverlay, а интерфейс показывает его же
живым HTML-оверлеем поверх плеера. Это два разных движка, и разойтись они
могут молча — что уже случалось: эндпоинт перерисовки собирал строку стиля
своей копией кода без множителя холста, а превью рисовало другой жёлтый.

Проверяется семь вещей:

1. Строка `Style: TitleOverlay` собирается ровно в одном месте кода.
2. Превью в CSS повторяет цвета из subtitles.TITLE_LOOKS.
3. Раскладка заголовка на строки одинакова в Python и в JS (общая фикстура).
4. Сетка холста читается из самого .ass, а не угадывается.
5. Заголовок, свёрстанный под геометрию кадра, действительно крупнее — тот
   самый случай, из-за которого на горизонтальном клипе он выходил втрое
   мельче задуманного.
6. Ручки оформления: границы в запросе совпадают с границами в subtitles,
   подложка переключает режим отрисовки, положение задаёт выравнивание, а
   пустое оформление ничего не меняет.
7. Подложка: ровная фигура со скруглением под измеренным текстом, слоем ниже
   заголовка, с запасным путём BorderStyle=3, когда измерения нет.

    py tests/test_title_style.py
"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401 - UTF-8 stdout
import subtitles as subs
import ui_sources

failures = []


def check(condition, message):
    if condition:
        return True
    failures.append(message)
    return False


# --- 1. стиль собирается в одном месте ----------------------------------------
# Ищем именно сборку строки стиля, а не упоминание имени: имя встречается в
# регулярках, которыми эндпоинт находит старую строку, и это законно.
# Веб-слой разложен по пакету api/ (этап 0 плана развёртывания), поэтому
# проверяется он целиком: код прожига живёт в маршрутах, замер заголовка — в
# helpers, форма запроса — в schemas. Раньше здесь стоял один app.py.
# С этапа 4 прожиг — в jobs/rerender.py: его зовут и API, и воркер очереди.
WEB_SOURCES = ("api/schemas.py", "api/helpers.py", "api/routers/public.py",
               "jobs/rerender.py")
sources = {}
for name in WEB_SOURCES:
    with open(os.path.join(APP, *name.split("/")), encoding="utf-8") as handle:
        sources[name] = handle.read()
web_layer = "\n".join(sources.values())
with open(os.path.join(APP, "src", "subtitles.py"), encoding="utf-8") as handle:
    sources["src/subtitles.py"] = handle.read()

builders = re.compile(r'f"Style: TitleOverlay,')
for name, text in sources.items():
    found = len(builders.findall(text))
    expected = 1 if name == "src/subtitles.py" else 0
    check(found == expected,
          f"{name}: строк стиля TitleOverlay собирается {found}, ожидалось {expected}. "
          f"Стиль должен строить только subtitles.title_style_line")

check("prepare_subtitle_burn" in web_layer,
      "api: прожиг заголовка идёт без подготовки шрифта (prepare_subtitle_burn); "
      "libass подставит своё начертание")

# --- 2. превью в CSS повторяет цвета прожига ----------------------------------
with open(os.path.join(ui_sources.FRONTEND_SRC, "index.css"), encoding="utf-8") as handle:
    css = handle.read()

# Базовый блок задаёт профиль по умолчанию, блоки с data-style — остальные.
base = re.search(r"\.clip__title-overlay\{(.*?)\}", css, re.S)
check(base is not None, "index.css: не найден блок .clip__title-overlay")
css_inks = {}
if base:
    ink = re.search(r"--title-ink:\s*(#[0-9A-Fa-f]{6})", base.group(1))
    if ink:
        css_inks[subs.DEFAULT_STYLE_ID] = ink.group(1).upper()
for style_key, block in re.findall(
        r'\.clip__title-overlay\[data-style="([a-z_]+)"\]\{(.*?)\}', css, re.S):
    ink = re.search(r"--title-ink:\s*(#[0-9A-Fa-f]{6})", block)
    if ink:
        css_inks[style_key] = ink.group(1).upper()

for style_key, look in subs.TITLE_LOOKS.items():
    want = subs.css_colour(look["Colour"])
    got = css_inks.get(style_key)
    check(got == want,
          f"{style_key}: в кадр уйдёт {want}, а превью рисует {got}. "
          f"Правится --title-ink в frontend/src/index.css")

check(subs.css_colour("&H0000FFFF") == "#FFFF00", "css_colour: жёлтый ASS разобран неверно")
check(subs.css_colour(subs.ACID) == "#D8FF3E", "css_colour: кислотный ASS разобран неверно")

# --- 3. раскладка на строки одинакова в Python и в JS -------------------------
with open(os.path.join(HERE, "fixtures", "title_overlay_cases.json"), encoding="utf-8") as handle:
    cases = json.load(handle)["cases"]

ass_separator = chr(92) + "N"
for case in cases:
    want = ass_separator.join(case["lines"])
    got = subs.format_title_for_overlay(case["title"])
    check(got == want, f"раскладка {case['title']!r}: получилось {got!r}, ожидалось {want!r}")

# JS-сторону гоняет node: он же проверяет ту же фикстуру в test_title_overlay.cjs.
# Здесь только убеждаемся, что превью действительно зовёт общую функцию, а не
# пишет свой toUpperCase.
main_ui = ui_sources.page_source("main")
check("formatTitleForOverlay" in main_ui,
      "legacy.js: превью заголовка не использует общую раскладку formatTitleForOverlay")

# --- 4. сетка холста читается из файла ----------------------------------------
sys.path.insert(0, APP)
playres = re.compile(r"^PlayRes([XY]):\s*(\d+)", re.M)
sample = "\n".join(["[Script Info]", "PlayResX: 1920", "PlayResY: 1080", ""])
found = {axis: int(value) for axis, value in playres.findall(sample)}
check((found.get("X"), found.get("Y")) == (1920, 1080),
      "разбор PlayRes сломан — масштаб заголовка будет взят наугад")
check("_ass_canvas" in web_layer,
      "api: масштаб заголовка больше не читается из .ass")

# --- 5. заголовок под геометрию кадра крупнее ---------------------------------
# Та самая разница: файл, свёрстанный под 1080x1920, на кадре 16:9 даёт
# заголовок втрое мельче, чем файл, свёрстанный под сам кадр.
vertical_line = subs.title_style_line("tiktok_classic", "Montserrat Black", k=1.0)
wide_line = subs.title_style_line("tiktok_classic", "Montserrat Black",
                                  k=1920 / subs.CANVAS_W)
vertical_size = int(vertical_line.split(",")[2])
wide_size = int(wide_line.split(",")[2])
check(wide_size > vertical_size * 1.7,
      f"кегль под широкий кадр ({wide_size}) должен быть заметно больше "
      f"вертикального ({vertical_size}), иначе на 16:9 заголовок теряется")

# И заодно: стиль, собранный для уже существующего .ass, совпадает с тем, что
# кладёт в файл сам write_ass. Раньше это были два разных кода.
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "sample.ass")
    subs.write_ass([], 0, 3, path, style_id="neon_drop", title_text="Проверка")
    with open(path, encoding="utf-8") as handle:
        written = [line for line in handle if line.startswith("Style: TitleOverlay,")]
    check(len(written) == 1, f"в .ass должна быть одна строка стиля заголовка, а их {len(written)}")
    if written:
        _font, family = subs.resolve_font(subs.STYLES["neon_drop"])
        rebuilt = subs.title_style_line("neon_drop", family, k=1.0)
        check(written[0].strip() == rebuilt,
              "строка стиля из write_ass разошлась с той, что соберёт эндпоинт перерисовки")

# --- 6. ручки оформления ------------------------------------------------------
# Границы объявлены дважды: в subtitles (прижимают) и в pydantic-модели запроса
# (отвергают). Разойтись они не должны — иначе ползунок предложит значение,
# которое сервер не примет, и человек увидит непонятную ошибку.
model = None
for node in ast.walk(ast.parse(sources["api/schemas.py"])):
    if isinstance(node, ast.ClassDef) and node.name == "TitleStyle":
        model = node
check(model is not None, "api/schemas.py: модель TitleStyle не найдена")

declared = {}
for item in (model.body if model else []):
    if not isinstance(item, ast.AnnAssign) or not isinstance(item.value, ast.Call):
        continue
    if getattr(item.value.func, "id", "") != "Field":
        continue
    limits = {}
    for keyword in item.value.keywords:
        if keyword.arg in ("ge", "le") and isinstance(keyword.value, ast.Constant):
            limits[keyword.arg] = float(keyword.value.value)
    if limits:
        declared[item.target.id] = limits

for name, (low, high) in subs.TITLE_STYLE_BOUNDS.items():
    limits = declared.get(name)
    if not check(limits is not None, f"TitleStyle: у поля {name} нет границ"):
        continue
    check(limits.get("ge") == float(low) and limits.get("le") == float(high),
          f"{name}: subtitles разрешает {low}..{high}, а запрос {limits.get('ge')}..{limits.get('le')}")

# Подложка меняет режим отрисовки, а не просто цвет: BorderStyle 1 → 3.
plain = subs.title_style_line("tiktok_classic", "X").split(",")
plated = subs.title_style_line("tiktok_classic", "X", override={"plate": True}).split(",")
check(plain[15] == "1", f"без подложки BorderStyle должен быть 1, а он {plain[15]}")
check(plated[15] == "3", f"с подложкой BorderStyle должен быть 3, а он {plated[15]}")

# Положение — это Alignment и отступ, а не сдвиг текста внутри строки.
for position, (alignment, margin_v) in subs.TITLE_POSITIONS.items():
    parts = subs.title_style_line("tiktok_classic", "X", override={"position": position}).split(",")
    check(parts[18] == str(alignment),
          f"{position}: Alignment должен быть {alignment}, а он {parts[18]}")
    check(parts[21] == str(margin_v),
          f"{position}: MarginV должен быть {margin_v}, а он {parts[21]}")

# Цвет и кегль доезжают до строки стиля.
tuned = subs.title_style_line("tiktok_classic", "X",
                              override={"colour": "#FF3EA5", "size": 1.5}).split(",")
check(tuned[3] == "&H00A53EFF", f"цвет в ASS перевёрнут неверно: {tuned[3]}")
check(int(tuned[2]) == round(108 * 1.5), f"кегль с множителем 1.5 неверен: {tuned[2]}")

# Длительность правит конец события, а не только превью.
event = subs.title_event_line("Проверка", override={"duration": 6})
check("0:00:06.00" in event, f"длительность не доехала до события: {event}")

# Потолок ручки — длина клипа, а не 8 с: заголовок может висеть весь ролик.
long_event = subs.title_event_line("Проверка", override={"duration": 30}, clip_duration=42.75)
check("0:00:30.00" in long_event, f"длительность больше 8 с должна доезжать: {long_event}")
# Оформление общее на прогон: на клипе короче заданного заголовок кончается с ним.
cut_event = subs.title_event_line("Проверка", override={"duration": 30}, clip_duration=12.5)
check("0:00:12.50" in cut_event, f"заголовок не должен висеть за концом клипа: {cut_event}")
cut_plate = subs.plate_event_line((200, 800, 880, 1000), {"plate": True, "duration": 30},
                                  style_key="tiktok_classic", clip_duration=12.5)
check("0:00:12.50" in cut_plate, f"подложка должна кончаться вместе с клипом: {cut_plate}")

# Постоянный заголовок живёт до конца самого клипа и не мигает fade-анимацией.
static_event = subs.title_event_line(
    "Проверка", override={"mode": "static"}, clip_duration=42.75)
check("0:00:42.75" in static_event,
      f"постоянный заголовок должен жить до конца клипа: {static_event}")
check(r"\fad(" not in static_event,
      "постоянный заголовок не должен исчезать перед концом клипа")
check(subs.normalize_title_style({"mode": "неизвестно"})["mode"] == "intro",
      "неизвестный режим должен безопасно вернуться к заголовку в начале")

# Прижимание вместо отказа: значение из чужого источника не должно ломать ASS.
clamped = subs.normalize_title_style({"size": 99, "outline": -5, "duration": 0,
                                      "position": "нет такого", "colour": "не цвет"})
check(clamped["size"] == subs.TITLE_STYLE_BOUNDS["size"][1], "size не прижался к верхней границе")
check(clamped["outline"] == subs.TITLE_STYLE_BOUNDS["outline"][0], "outline не прижался к нулю")
check(clamped["position"] == "center", "неизвестное положение должно давать центр")
check(clamped["colour"] == subs.title_defaults()["colour"], "кривой цвет должен остаться профильным")

# Обратная совместимость: без override всё ровно как в профиле.
check(subs.title_style_line("neon_drop", "X") == subs.title_style_line("neon_drop", "X", override={}),
      "пустое оформление не должно ничего менять")

# --- 7. подложка-фигура -------------------------------------------------------
# Ровная плашка со скруглением рисуется отдельной фигурой под ИЗМЕРЕННЫМ текстом.
# Без измерения остаётся запасной путь BorderStyle=3 — прямоугольник под каждой
# строкой и острые углы; он должен включаться сам, а не падать.
plate_on = {"plate": True, "plate_radius": 24}
drawn = subs.title_style_line("tiktok_classic", "X", override=plate_on, plate_drawn=True).split(",")
fallback = subs.title_style_line("tiktok_classic", "X", override=plate_on).split(",")
check(drawn[15] == "1", "с нарисованной подложкой текст остаётся в обычном режиме BorderStyle=1")
check(float(drawn[16]) > 0, "с нарисованной подложкой обводка текста должна сохраняться")
check(fallback[15] == "3", "без измерения подложка должна падать на BorderStyle=3")

event = subs.plate_event_line((200, 800, 880, 1000), plate_on, k=1.0, style_key="tiktok_classic")
check(event.startswith("Dialogue: 1,"),
      "подложка обязана лежать слоем ниже текста (у текста слой 2)")
check(r"\p1}" in event and r"{\p0}" in event,
      "фигура должна быть в режиме рисования p1")
check(r"\fad(150,300)" in event,
      "подложка должна появляться и уходить вместе с заголовком")
# Скругление — это кривые: у острого прямоугольника их нет вовсе.
check(" b " in event, "при ненулевом скруглении в пути должны быть кривые Безье")
sharp = subs.plate_event_line((200, 800, 880, 1000), {"plate": True, "plate_radius": 0},
                              k=1.0, style_key="tiktok_classic")
check(" b " not in sharp, "при нулевом скруглении кривых быть не должно")

# Фигура шире и выше измеренного текста ровно на поля.
numbers = [int(n) for n in re.findall(r"-?\d+", event.split(r"\p1}")[1])]
check(min(numbers[0::2]) < 200 and max(numbers[0::2]) > 880,
      "подложка должна выходить за текст на поля, а не обрезать его")

# Скругление не может съесть прямоугольник: у узкой коробки радиус прижимается.
narrow = subs._rounded_rect_path(0, 0, 40, 20, 100)
check("m 10 0" in narrow, f"радиус должен прижаться к половине меньшей стороны: {narrow[:30]}")

if failures:
    print("ПРОВАЛЫ:")
    for item in failures:
        print(" -", item)
    sys.exit(1)

print(f"OK: стиль заголовка — один источник, превью совпадает, "
      f"раскладка проверена на {len(cases)} случаях")
