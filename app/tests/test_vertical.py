"""Regression tests for vertical (9:16) frame geometry.

Pure-function tests only — no video files, no ffprobe, no network. Geometry is
exactly the part that fails silently and expensively: an odd crop width makes
libx264 refuse the stream, and an off-by-one puts the crop window outside the
frame, so ffmpeg renders a black bar instead of erroring.

    py tests/test_vertical.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import numpy as np

import framing
import vertical as v
import webcam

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


print("crop geometry: 1920x1080 (every clip currently in output/)")
c = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 45.0))
check("crop width", c.crop_w, 608)
check("crop height", c.crop_h, 1080)
check("x_max", c.x_max, 1312)
check("target size", (c.target_w, c.target_h), (1080, 1920))
check_true("needs vertical", c.needed)

print("crop geometry: 720p source")
c = v.crop_geometry(v.Geometry(1280, 720, 30.0, 20.0))
check_true("width is even", c.crop_w % 2 == 0, f"(got {c.crop_w})")
check_true("window fits in frame", c.crop_w <= 1280, f"(got {c.crop_w})")
check_true("x_max non-negative", c.x_max >= 0, f"(got {c.x_max})")
check_true("needs vertical", c.needed)

print("crop geometry: sources that must be left alone")
check_true("exact 9:16 is skipped",
           not v.crop_geometry(v.Geometry(1080, 1920, 30.0, 20.0)).needed)
check_true("near-9:16 is skipped",
           not v.crop_geometry(v.Geometry(608, 1080, 30.0, 20.0)).needed,
           "(cropping 2px is not worth a re-encode)")
check_true("taller than 9:16 is skipped",
           not v.crop_geometry(v.Geometry(600, 1600, 30.0, 20.0)).needed)

print("crop geometry: square source")
c = v.crop_geometry(v.Geometry(1000, 1000, 30.0, 20.0))
check("square crop width", c.crop_w, 562)
check_true("width is even", c.crop_w % 2 == 0)
check_true("needs vertical", c.needed)

print("x clamping keeps the crop window inside the frame")
c = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 45.0))
check("negative x", v.clamp_x(-500, c), 0)
check("x past the right edge", v.clamp_x(99999, c), 1312)
check("x_max itself survives", v.clamp_x(1312, c), 1312)
check_true("odd x is made even", v.clamp_x(101, c) % 2 == 0,
           f"(got {v.clamp_x(101, c)})")
check("float x", v.clamp_x(655.7, c), 656)

print("frame-rate parsing")
check("normal fraction", v._parse_fraction("60/1"), 60.0)
check("ntsc fraction", round(v._parse_fraction("30000/1001"), 2), 29.97)
check("degenerate fraction", v._parse_fraction("0/0"), 0.0)
check("missing value", v._parse_fraction(None), 0.0)

print("layout geometry: арифметика зон")
geom_1080 = v.Geometry(1920, 1080, 60.0, 45.0)
crop_1080 = v.crop_geometry(geom_1080, resolution="1080p")
wb_ref = webcam.Webcam(box=(0, 0, 532, 352), corner="top-left", confidence=0.99)
lg = v.layout_geometry(crop_1080, wb_ref, geom_1080)
check_true("геометрия раскладки построена", lg is not None)
check("сумма высот зон ровно target_h", lg.top_h + lg.bottom_h, 1920)
check_true("обе высоты чётные", lg.top_h % 2 == 0 and lg.bottom_h % 2 == 0)
check("W_game чётный", lg.game_w % 2, 0)
check("W_game не шире источника", lg.game_w <= 1920, True)

print("layout geometry: обе зоны занимают половину кадра")
wb_wide = webcam.Webcam(box=(0, 0, 840, 360), corner="top-left", confidence=0.9)
lg_wide = v.layout_geometry(crop_1080, wb_wide, geom_1080)
check("широкая панель заполняет верхнюю половину", lg_wide.top_h, 960)
check("широкая панель сохраняет всю высоту", lg_wide.pane_crop[3], wb_wide.box[3])
check("сумма высот при минимуме ровно 1920", lg_wide.top_h + lg_wide.bottom_h, 1920)

wb_tall = webcam.Webcam(box=(0, 0, 400, 400), corner="top-left", confidence=0.9)
lg_tall = v.layout_geometry(crop_1080, wb_tall, geom_1080)
check("квадратная панель заполняет верхнюю половину", lg_tall.top_h, 960)
check("квадратная панель сохраняет всю ширину", lg_tall.pane_crop[2], wb_tall.box[2])
check("сумма высот при максимуме ровно 1920", lg_tall.top_h + lg_tall.bottom_h, 1920)

print("layout geometry: разрешения 720p и 480p")
geom_720 = v.Geometry(1280, 720, 30.0, 20.0)
crop_720 = v.crop_geometry(geom_720, resolution="720p")
wb_720 = webcam.Webcam(box=(0, 0, 350, 230), corner="top-left", confidence=0.9)
lg_720 = v.layout_geometry(crop_720, wb_720, geom_720)
check("720p: сумма высот", lg_720.top_h + lg_720.bottom_h, 1280)
check_true("720p: обе высоты чётные", lg_720.top_h % 2 == 0 and lg_720.bottom_h % 2 == 0)

geom_480 = v.Geometry(854, 480, 30.0, 20.0)
crop_480 = v.crop_geometry(geom_480, resolution="480p")
wb_480 = webcam.Webcam(box=(0, 0, 240, 160), corner="top-left", confidence=0.9)
lg_480 = v.layout_geometry(crop_480, wb_480, geom_480)
check("480p: сумма высот", lg_480.top_h + lg_480.bottom_h, 854)
check_true("480p: обе высоты чётные", lg_480.top_h % 2 == 0 and lg_480.bottom_h % 2 == 0)

print("layout geometry: узкий экран сохраняется целиком")
geom_narrow = v.Geometry(600, 1080, 60.0, 20.0)
crop_narrow = v.crop_geometry(geom_narrow, resolution="1080p")
wb_narrow = webcam.Webcam(box=(0, 0, 300, 200), corner="top-left", confidence=0.9)
lg_narrow = v.layout_geometry(crop_narrow, wb_narrow, geom_narrow)
check_true("узкий источник не отклоняется", lg_narrow is not None)
check("нижняя зона содержит всю ширину", lg_narrow.game_roi, (0, 0, 600, 1080))

print("framing.best_static_x: avoid на панели вебки")
sample_w = 480
profile_test = np.zeros(sample_w)
profile_test[0:50] = 10.0      # пик слева (где вебка)
profile_test[250:300] = 6.0    # второй пик справа
x_no_avoid, _ = framing.best_static_x(profile_test[None, :], crop_w=608, src_w=1920, avoid=None)
check_true("без avoid окно ставится на глобальный максимум", x_no_avoid < 200)

x_avoid, _ = framing.best_static_x(profile_test[None, :], crop_w=608, src_w=1920, avoid=(0, 0, 532, 352))
check_true("с avoid окно уходит от вебки", x_avoid > 500)

x_fallback, _ = framing.best_static_x(profile_test[None, :], crop_w=1920, src_w=1920, avoid=(0, 0, 1920, 1080))
check("когда все окна перекрывают avoid, берётся лучшее из всех", x_fallback, 0)

print("rung 0: blur letterbox filter graph")
c = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 45.0))
f = v.build_blur_filter(c)
check_true("keeps yuv420p", "format=yuv420p" in f,
           "(without it players and social platforms reject the file)")
check_true("background is the 9:16 centre crop", f"crop={c.crop_w}:{c.crop_h}" in f)
check_true("background fills the target", f"scale={c.target_w}:{c.target_h}" in f)
check_true("foreground keeps its aspect", f"scale={c.target_w}:-2" in f)
check_true("foreground is centred", "overlay=(W-w)/2:(H-h)/2" in f)
check_true("background is blurred", "boxblur=" in f)
check_true("blurred on a quarter-size copy, then stretched back cheaply",
           f"scale={c.target_w // 4}:{c.target_h // 4}:flags=area" in f
           and f"scale={c.target_w}:{c.target_h}:flags=bilinear" in f, f"(got {f})")
tiny = v.blur_fill(96, 64)
check_true("boxblur radius stays within the chroma plane of a tiny fill",
           "boxblur=4:" in tiny, f"(got {tiny})")

c720 = v.crop_geometry(v.Geometry(1280, 720, 30.0, 20.0))
f720 = v.build_blur_filter(c720)
check_true("geometry is not hardcoded to 1080p",
           f"crop={c720.crop_w}:" in f720 and "crop=608:" not in f720,
           f"(got {f720})")

print("rung 1a: static centre crop")
c = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 45.0))
check("centre of the frame", v.centre_x(c), 656)
f = v.build_crop_filter(c, 656)
check_true("crops at the requested x", f"crop={c.crop_w}:{c.crop_h}:656:0" in f,
           f"(got {f})")
check_true("scales up to the target", f"scale={c.target_w}:{c.target_h}" in f)
check_true("keeps yuv420p", "format=yuv420p" in f)
check_true("x past the right edge is clamped, not passed through",
           f"crop={c.crop_w}:{c.crop_h}:{c.x_max}:0" in v.build_crop_filter(c, 99999),
           f"(got {v.build_crop_filter(c, 99999)})")
check_true("negative x is clamped to 0",
           f"crop={c.crop_w}:{c.crop_h}:0:0" in v.build_crop_filter(c, -10))

c720 = v.crop_geometry(v.Geometry(1280, 720, 30.0, 20.0))
check_true("centre stays inside a 720p frame",
           0 <= v.centre_x(c720) <= c720.x_max,
           f"(got {v.centre_x(c720)}, x_max {c720.x_max})")

print("output naming")
check("vertical file sits next to the clip",
      os.path.basename(v.vertical_path("a/b/clip_1_0-09-45.mp4")),
      "clip_1_0-09-45_vertical.mp4")
check("extension is preserved",
      os.path.basename(v.vertical_path("clip.mkv")), "clip_vertical.mkv")
# Without a per-mode suffix a bench run would silently overwrite each variant
# with the next one, and the comparison would be of one mode against itself.
check("bench variants do not collide",
      os.path.basename(v.vertical_path("clip.mp4", mode="blur")),
      "clip_vertical_blur.mp4")

print("rung -1: bench comparison strip")
f = v.build_bench_filter(["blur", "crop"], 480, font_file="_bench_font.ttf")
check_true("stacks every panel", "hstack=inputs=2" in f, f"(got {f})")
check_true("scales panels down", "scale=480:-2" in f)
check_true("labels each panel", "text='blur'" in f and "text='crop'" in f)
check_true("font path stays relative", "fontfile=_bench_font.ttf" in f,
           "(absolute Windows paths break ffmpeg's filter parser)")

f_nofont = v.build_bench_filter(["blur", "crop"], 480, font_file=None)
check_true("still works with no font available",
           "drawtext" not in f_nofont and "hstack=inputs=2" in f_nofont,
           f"(got {f_nofont})")

check_true("handles three panels",
           "hstack=inputs=3" in v.build_bench_filter(["a", "b", "c"], 320))
single = v.build_bench_filter(["only"], 480)
check_true("a single panel needs no stacking",
           "hstack" not in single and single.endswith("[v]"), f"(got {single})")

print("cascade: what auto is allowed to pick")
check("auto falls back to blur last", v._candidates_for("auto")[-1], "blur")
check_true("centre crop is never picked automatically",
           "crop" not in v.AUTO_CASCADE_WITH_FACES
           and "crop" not in v.AUTO_CASCADE_PLAIN,
           "(the bench showed it cuts people out of frame — it is a measurement "
           "baseline, not a default)")

# Ступени по карте важности включаются в auto только с детекцией лиц. Без неё
# эталон показал регресс: анимированные баннеры у края перетягивают карту
# движения, и рамка уезжает от человека. Явный выбор человека при этом
# уважается — подменять его молча нельзя.
_real = framing.faces_available
framing.faces_available = lambda: False
try:
    check("без лиц auto сводится к блюру", v._candidates_for("auto"), ["blur"])
    check("но явный smart всё равно работает",
          v._candidates_for("smart"), ["smart", "blur"])
finally:
    framing.faces_available = _real
check_true("с лицами auto пробует ступени сверху вниз",
           len(v.AUTO_CASCADE_WITH_FACES) > 1
           and v.AUTO_CASCADE_WITH_FACES[-1] == v.TERMINAL_MODE)
check("an explicit rung still degrades to blur",
      v._candidates_for("crop"), ["crop", "blur"])
check("blur is not chained after itself", v._candidates_for("blur"), ["blur"])
check("off renders nothing", v._candidates_for("off"), [])

print("файл команд для sendcmd")
# Время в файле — секунды от начала ОБРЕЗАННОГО клипа: ключ -ss стоит до -i,
# и таймлайн для фильтров начинается с нуля. Ошибка здесь сдвинула бы всю
# траекторию на clip_start секунд — тот же класс бага, что уже был у субтитров.
def _commands(text):
    """[(секунда, аргумент), ...] из текста файла команд."""
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        when, target, command, argument = line.rstrip(";").split(" ", 3)
        assert (target, command) == ("crop", "x"), line
        out.append((float(when), argument))
    return out


def _position(text, t):
    """Где стоит рамка в секунду t: последняя поданная команда, вычисленная
    так же, как её вычислит crop — выражение зависит только от t."""
    current = None
    for when, argument in _commands(text):
        if when <= t + 1e-9:
            current = argument
    if current is None:
        return None
    return float(eval(current, {"__builtins__": {}}, {"t": t}))


def _trajectory(text, t_end, fps=60):
    """Положения на каждом кадре источника с частотой `fps` до секунды t_end."""
    return [_position(text, k / fps) for k in range(int(t_end * fps) + 1)]


path = [(0, 100), (1, 100), (2, 300), (3, 300), (4, 520)]
text = v.build_sendcmd(path, c, fps=4)
lines = [l for l in text.splitlines() if l.strip()]
check_true("первая команда стоит в нуле", lines[0].startswith("0.000 crop x "),
           f"(получено {lines[0]!r})")
check_true("переезд начинается на четверти секунды (сэмпл 1 при 4 fps)",
           lines[1].startswith("0.250 crop x "), f"(получено {lines[1]!r})")
check_true("каждая команда закрыта точкой с запятой",
           all(l.rstrip().endswith(";") for l in lines), f"(получено {lines})")
# Аргумент sendcmd разбирается до первого пробела или запятой: выражение с
# ними ffmpeg молча обрежет, и рамка встанет в непонятном месте.
check_true("в аргументах нет пробелов и запятых",
           all(" " not in a and "," not in a for _, a in _commands(text)),
           f"(получено {lines})")
# Там, где рамка стоит, число, а не выражение: в файле это видно глазами,
# а ffmpeg не считает кубику ради константы.
check("стоянки записаны числом", [a for _, a in _commands(text) if a.isdigit()],
      ["100", "300", "520"])
check("и в ключевые моменты рамка стоит ровно там, где измерено",
      [round(_position(text, i / 4)) for i, _ in path], [100, 100, 300, 300, 520])

# Нечётное или вылезшее за кадр смещение ffmpeg не сообщит как ошибку: libx264
# с yuv420p отвергнет нечётные размеры, а окно за краем отрисуется чёрной
# полосой. Поэтому ключевые положения зажимаются здесь, а не в надежде на
# фильтр; промежуточные между двумя допустимыми монотонный сплайн не выведет.
wild = v.build_sendcmd([(0, -500), (1, 99999), (2, 101)], c, fps=4)
keys = [round(_position(wild, i / 4)) for i in range(3)]
check_true("ключевые положения не выходят за пределы кадра",
           all(0 <= x <= c.x_max for x in keys), f"(получено {keys})")
check_true("и все чётные", all(x % 2 == 0 for x in keys), f"(получено {keys})")
between = _trajectory(wild, 0.5)
check_true("промежуточные тоже внутри кадра",
           all(0 <= x <= c.x_max for x in between),
           f"(диапазон {min(between):.0f}..{max(between):.0f})")
check("пустая траектория даёт пустой файл", v.build_sendcmd([], c), "")

# Граф ступени 2a обязан требовать файл команд: без него sendcmd молча
# отсутствует, и рамка стоит на месте, притворяясь динамической.
try:
    v.build_vertical_graph(c, "smart", x=0)
    check_true("smart без файла команд отвергается", False, "(исключения не было)")
except ValueError:
    check_true("smart без файла команд отвергается", True)
graph = v.build_vertical_graph(c, "smart", x=0, commands_file="cmds.txt")
check_true("имя файла подаётся голым, без пути",
           "sendcmd=f=cmds.txt" in graph and ":/" not in graph, f"(получено {graph})")


print("плавность там, где движение, и мгновенность там, где склейка")
# Жалоба: «движение камеры очень рваное». Причина не в траектории, а в частоте
# её применения: 4 положения в секунду означают, что кадр стоит 250 мс и
# прыгает. Теперь положение — выражение от времени, и crop считает его на
# каждом кадре; здесь оно оценивается той же формулой на 60 fps.


def _steps(xs):
    return max(abs(b - a) for a, b in zip(xs, xs[1:])) if len(xs) > 1 else 0


# Равномерный переезд: 40 px за сэмпл, 160 px/с. На 60 кадрах в секунду это
# 2.7 px на кадр — и ровно столько рамка и должна делать за кадр, без стояния.
ramp = [(i, int(i * 40)) for i in range(8)]
soft = _trajectory(v.build_sendcmd(ramp, c), 7 / 4)
check_true("шаг за кадр — доли ключевого шага, а не весь шаг разом",
           _steps(soft) < 40 / 6, f"(максимальный шаг {_steps(soft):.1f}px из 40)")
check_true("рамка не стоит между сэмплами",
           min(abs(b - a) for a, b in zip(soft[1:-1], soft[2:-1])) > 0.5,
           "(на равномерном движении нет кадра без смещения)")
check("начало траектории не меняется", round(soft[0]), 0)
check("и конец тоже", round(soft[-1]), 280)
check_true("движение монотонно, без осцилляции",
           all(b >= a - 1e-6 for a, b in zip(soft, soft[1:])))
# Скорость не рвётся на ключевых сэмплах: у линейной интерполяции она
# постоянна внутри шага и скачет на границе, и глаз читал это как рывок.
speeds = [b - a for a, b in zip(soft, soft[1:])]
check_true("скорость не скачет на ключевых сэмплах",
           max(abs(b - a) for a, b in zip(speeds, speeds[1:])) < 0.5,
           f"(максимальный скачок скорости {max(abs(b - a) for a, b in zip(speeds, speeds[1:])):.2f}px/кадр)")

# Переезд из покоя в покой: ease-in-out. Скорость ноль на концах и максимум
# посередине — вместо мгновенного старта и мгновенной остановки.
move = [(0, 0), (1, 0), (2, 0), (3, 200), (4, 400), (5, 600), (6, 600), (7, 600)]
xs = _trajectory(v.build_sendcmd(move, c), 7 / 4)
speeds = [b - a for a, b in zip(xs, xs[1:])]
start, end = 2 * 15, 5 * 15          # кадры 60 fps, где движение начинается и кончается
check_true("разгон плавный: первые кадры движения медленнее середины",
           speeds[start] < speeds[(start + end) // 2] / 3,
           f"({speeds[start]:.2f} против {speeds[(start + end) // 2]:.2f}px/кадр)")
check_true("торможение тоже", speeds[end - 1] < speeds[(start + end) // 2] / 3,
           f"({speeds[end - 1]:.2f} против {speeds[(start + end) // 2]:.2f}px/кадр)")
check_true("а в середине переезда скорость равномерная, не пульсирует",
           max(speeds[start + 20:end - 20]) < 1.5 * min(speeds[start + 20:end - 20]),
           f"({min(speeds[start + 20:end - 20]):.2f}..{max(speeds[start + 20:end - 20]):.2f}px/кадр)")
check_true("и рамка не перелетает точку остановки", max(xs) <= 600 + 1e-6,
           f"(максимум {max(xs):.1f})")
check("в момент каждого сэмпла рамка ровно там, где измерено",
      [round(_position(v.build_sendcmd(move, c), i / 4)) for i, _ in move],
      [x for _, x in move])

# А склейку сглаживать нельзя: она обязана остаться мгновенной, иначе
# превращается в ту самую панораму, от которой уходим. Границы задаются
# списком отрезков — теми же, что у detect_shots и speaker_segments.
cuts = [(i, 0 if i < 5 else 900) for i in range(10)]
cut_text = v.build_sendcmd(cuts, c, shots=[(0, 5), (5, 10)])
check("склейка — ровно две команды", len(_commands(cut_text)), 2)
check_true("и переход одним скачком", _steps(_trajectory(cut_text, 9 / 4)) > 800,
           f"(шаг {_steps(_trajectory(cut_text, 9 / 4))}px)")
# Тот же скачок без границы — это движение объекта, и его надо сгладить.
# Именно поэтому монтаж по говорящему обязан передавать свои границы явно.
walked = _trajectory(v.build_sendcmd(cuts, c), 9 / 4)
check_true("без границы тот же скачок разбирается на кадры",
           _steps(walked) < 100, f"(шаг {_steps(walked):.0f}px)")

# Внутри реплики рамка ведёт идущего человека плавно, а на смене реплики —
# режет. Оба поведения из одного файла команд.
follow_then_cut = ([(i, 100 + i * 30) for i in range(6)]
                   + [(i, 1200) for i in range(6, 12)])
both = v.build_sendcmd(follow_then_cut, c, shots=[(0, 6), (6, 12)])
xs = _trajectory(both, 11 / 4)
inside = _steps(xs[:5 * 15 + 1])
check_true("следование за человеком плавное", inside < 30 / 6,
           f"(шаг {inside:.1f}px из 30)")
check_true("а склейка на смене реплики мгновенная",
           abs(xs[6 * 15] - xs[6 * 15 - 1]) > 800,
           f"(шаг {abs(xs[6 * 15] - xs[6 * 15 - 1]):.0f}px)")


print("ступень монтажа по говорящему")
# Из автоматического каскада ступень временно убрана: её сигнал (разность
# пикселей в области рта) не отличает речь от жевания, и на размеченном эталоне
# она то выигрывает у неподвижной рамки (60% против 43%), то проигрывает ей
# (55% против 65%). Подробности и отвергнутые починки — в комментарии у
# AUTO_CASCADE_WITH_FACES.
check_true("speakers убрана из автоматического каскада",
           "speakers" not in v.AUTO_CASCADE_WITH_FACES)
# Но сама ступень жива и доступна явным запросом — иначе это было бы удаление
# функции, а не временная мера.
check_true("но остаётся доступной явным вызовом",
           "speakers" in v._candidates_for("speakers"))
check_true("и требует анализа кадра", "speakers" in v.ANALYSED_MODES)

print("едущая рамка уступает неподвижной, когда в кадре разговор")
# Замерено на 15 размеченных клипах: где ступени расходятся, smart проигрывает
# static 4 раза из 5, и дважды катастрофически (0% и 17% против 100%). Причина
# не в реализации: на разговоре панорама ездит между собеседниками и промахивается
# мимо говорящего. Правило поднимает средний результат каскада с 53% до 61%.
class _Analysis:
    """Ровно те поля разбора кадра, которые смотрит _prepare_candidate."""
    def __init__(self, people, spread):
        self.ok = True
        self.tracks = list(range(people))
        self.spread = spread
        self.path = [(0, 0), (1, 10)]
        self.shots = [(0, 2)]
        self.static_x, self.static_confidence = 100, 9.0
        self.speaker_path, self.speaker_cuts, self.speaker_clarity = [], 0, 0.0

crop_ = v.crop_geometry(v.Geometry(1920, 1080, 30.0, 10.0))
why = v.refusal("smart", _Analysis(people=3, spread=900), crop_)
check_true("при троих в кадре явный smart технически выполним и не отвергается", not why, f"(неожиданный отказ: {why})")

why = v.refusal("static", _Analysis(people=3, spread=900), crop_)
check_true("а неподвижная рамка при этом берётся", not why, f"(отказалась: {why})")

# Игровой клип: лицо одно или его нет — правило не должно мешать.
why = v.refusal("smart", _Analysis(people=1, spread=900), crop_)
check_true("с одним лицом smart работает как раньше", not why, f"(отказалась: {why})")
why = v.refusal("smart", _Analysis(people=0, spread=900), crop_)
check_true("и без лиц тоже", not why, f"(отказалась: {why})")
graph = v.build_vertical_graph(c, "speakers", x=0, commands_file="cmds.txt")
check_true("рендерится тем же sendcmd, что и панорама",
           "sendcmd=f=cmds.txt" in graph, f"(получено {graph})")
try:
    v.build_vertical_graph(c, "speakers", x=0)
    check_true("без файла команд ступень отвергается", False, "(исключения не было)")
except ValueError:
    check_true("без файла команд ступень отвергается", True)


class _Fake:
    """Разбор кадра с заданным исходом — чтобы проверить условия отказа."""
    def __init__(self, tracks, cuts, path, clarity=1.0):
        self.ok = True
        self.tracks, self.speaker_cuts, self.speaker_path = tracks, cuts, path
        self.speaker_shots = [(0, len(path))]
        self.speaker_clarity = clarity


# Отказ — обычный исход ступени, а не ошибка: каскад тогда идёт ниже.
one_person = _Fake([object()], 3, [(0, 0)])
refusal = v.refusal("speakers", one_person, c)
check_true("один человек — переключать не между кем", bool(refusal), f"({refusal})")

silent = _Fake([object(), object()], 0, [(0, 0), (1, 900)])
refusal = v.refusal("speakers", silent, c)
check_true("никто не перехватывает слово — склеек нет", bool(refusal), f"({refusal})")

# Люди, помещающиеся в одно окно, склейки не заслуживают: это движение ради
# движения, а не монтаж.
crowded = _Fake([object(), object()], 3, [(0, 100), (1, 140)])
refusal = v.refusal("speakers", crowded, c)
check_true("тесно сидящие в один кадр — не повод резать", bool(refusal), f"({refusal})")

# Сигнал, не разделяющий людей, — тоже отказ. Размеченный эталон показал, что
# без этой проверки ступень проигрывает неподвижной рамке: 50% против 65%.
murky = _Fake([object(), object()], 3, [(0, 0), (1, 900)], clarity=0.2)
refusal = v.refusal("speakers", murky, c)
check_true("по мутному сигналу говорящего не угадывают", bool(refusal), f"({refusal})")


print("mode dispatch")
try:
    v.render_mode("x.mp4", "y.mp4", c, "nonsense")
    check_true("unknown mode is rejected", False, "(no exception raised)")
except ValueError:
    check_true("unknown mode is rejected", True)
# Раньше здесь стоял список известных имён, и добавление ступени роняло тест,
# ничего не проверив по существу. Спрашиваем настоящее свойство: каждая ступень
# из набора сравнения обязана собираться в граф фильтров.
for mode in v.BENCH_MODES:
    try:
        v.build_vertical_graph(c, mode, x=0, commands_file="cmds.txt")
        check_true(f"{mode} собирается в граф", True)
    except ValueError as e:
        check_true(f"{mode} собирается в граф", False, f"({e})")


check_true("ступени, которым нужен анализ, названы явно",
           set(v.ANALYSED_MODES) <= set(v.BENCH_MODES),
           f"(получено {v.ANALYSED_MODES})")

print()
print("режимы, которые можно заказать, одни и те же везде")
# Списки уже расходились: в run.py не было static и smart, а asd нельзя было
# заказать нигде. CLI берут список из vertical.REQUEST_MODES, а API обязан
# повторить его в Literal — это и проверяется. api/schemas.py читается как текст,
# а не импортируется: тянуть ради одной строки весь веб-сервер незачем.
import re
check_true("каждая ступень набора сравнения заказывается",
           set(v.BENCH_MODES) <= set(v.REQUEST_MODES), f"({v.REQUEST_MODES})")
app_source = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "api", "schemas.py"), encoding="utf-8").read()
literal = re.search(r"vertical: Literal\[([^\]]*)\]", app_source)
check("API принимает те же режимы",
      tuple(re.findall(r'"([^"]+)"', literal.group(1))) if literal else None,
      v.REQUEST_MODES)

import ui_sources
main_src = ui_sources.page_source("main")
# Умолчание формы — formModel.ts (React-форма с 5.3).
check_true("форма содержит auto режим каскада", "vertical: 'auto'" in main_src and "'auto'] as const" in main_src)
check_true("layout есть в VERT_KEY", "layout:'js_rung_layout'" in main_src or 'layout: "js_rung_layout"' in main_src or "layout: 'js_rung_layout'" in main_src)
check_true("карточка результата показывает внутренний шаблон",
           "vertical_template" in main_src and "TEMPLATE_KEY" in main_src)

i18n_candidates = [
    os.path.join(os.path.dirname(ui_sources.FRONTEND_SRC), "public", "i18n.js"),
    os.path.join(os.path.dirname(ui_sources.FRONTEND_SRC), "dist", "i18n.js"),
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dist", "i18n.js"),
]
i18n_path = next((p for p in i18n_candidates if os.path.isfile(p)), None)
check_true("файл i18n.js найден", i18n_path is not None)
i18n_text = open(i18n_path, encoding="utf-8").read() if i18n_path else ""
check("opt_layout_n переведена на 7 языков", i18n_text.count('"opt_layout_n"'), 7)
check("opt_layout_h переведена на 7 языков", i18n_text.count('"opt_layout_h"'), 7)
check("js_rung_layout переведена на 7 языков", i18n_text.count('"js_rung_layout"'), 7)
check("название поля шаблона переведено на 7 языков", i18n_text.count('"js_template"'), 7)

print()
print("ступень раскладки «вебка + экран» (layout)")
check("layout первая в каскаде при наличии лиц", v.AUTO_CASCADE_WITH_FACES[0], "layout")
check("каскад с лицами содержит все ступени в нужном порядке",
      v.AUTO_CASCADE_WITH_FACES, ("layout", "asd", "smart", "static", "blur"))
check_true("layout присутствует в ANALYSED_MODES", "layout" in v.ANALYSED_MODES)
check_true("layout присутствует в BENCH_MODES", "layout" in v.BENCH_MODES)
check_true("layout присутствует в REQUEST_MODES", "layout" in v.REQUEST_MODES)

lg_test = v.layout_geometry(crop_1080, wb_ref, geom_1080)
g_layout = v.build_layout_filter(lg_test, x=100, out_label="v")
check_true("граф layout содержит split=2", "[0:v]split=2[pane][game]" in g_layout)
check_true("граф layout вписывает вебку без растяжения",
           f"crop={lg_test.pane_crop[2]}:{lg_test.pane_crop[3]}:{lg_test.pane_crop[0]}:{lg_test.pane_crop[1]}" in g_layout and
           f"scale={lg_test.target_w}:{lg_test.top_h}:flags=lanczos[top]" in g_layout and
           "pad=" not in g_layout)
check_true("граф layout кропает и скейлит экран геймплея",
           f"scale={lg_test.target_w}:{lg_test.bottom_h}:force_original_aspect_ratio=decrease" in g_layout)
check_true("нижний экран вписывается поверх размытого заполнения, а не режется",
           "[gamefill][gamefit]overlay=(W-w)/2:0" in g_layout and
           f"[gamebg]{v.blur_fill(lg_test.target_w, lg_test.bottom_h, cover=True)}[gamefill]"
           in g_layout)
check_true("граф layout склеивает через vstack и format=yuv420p[v]",
           "[top][bot]vstack=inputs=2,format=yuv420p[v]" in g_layout)

g_layout_subs = v.build_vertical_graph(crop_1080, "layout", layout_geom=lg_test,
                                       sub_filter="subtitles=sub.ass")
check_true("субтитры цепочкой цепляются после vstack",
           ";[vraw]subtitles=sub.ass[v]" in g_layout_subs, f"({g_layout_subs})")


class _LayoutAnalysis:
    def __init__(self, webcam_obj, refusal_str=None, geom_obj=None):
        self.ok = True
        self.webcam = webcam_obj
        self.webcam_refusal = refusal_str
        self.layout_geom = geom_obj
        self.layout_x = 0
        self.tracks = [0]


mock_ok = _LayoutAnalysis(wb_ref, geom_obj=lg_test)
check("когда вебка найдена и геометрия есть — отказа нет", v.refusal("layout", mock_ok, crop_1080), None)
check("confidence для layout равен уверенности детекции", v._confidence_for("layout", mock_ok), 0.99)

mock_declined = _LayoutAnalysis(None, refusal_str="layout: лиц в кадре нет — вебку не по чему искать")
check("отказ не выдаёт эвристику за факт", v.refusal("layout", mock_declined, crop_1080),
      "layout: " + webcam.PANE_NOT_CONFIRMED)
check("техническая причина сохранена в анализе", mock_declined.webcam_refusal,
      "layout: лиц в кадре нет — вебку не по чему искать")

mock_no_wb = _LayoutAnalysis(None, None, None)
check("без вебки сообщаем о неуверенной детекции", v.refusal("layout", mock_no_wb, crop_1080),
      "layout: " + webcam.PANE_NOT_CONFIRMED)

print()
print("умный роутер: один шаблон и дешёвые гейты")


class _AutoAnalysis:
    def __init__(self, participants=0, webcam_obj=None, layout_geom_obj=None,
                 conference=False, spread=200, asd_conf=0.0, face_span=0):
        self.ok = True
        self.logical_tracks = list(range(participants))
        self.webcam = webcam_obj
        self.layout_geom = layout_geom_obj
        self.conference_grid = conference
        self.spread = spread
        self.static_x = 400
        self.path = [(0, 0)]
        self.shots = [(0, 1)]
        self.asd_path = [(0, 0)] if asd_conf else []
        self.asd_confidence = asd_conf
        self.asd_timeline = None
        self.face_span = face_span
        self.focus_centres = [(200.0, 300.0), (1500.0, 300.0)][:participants]
        self.geom = geom_1080


layout_scene = _AutoAnalysis(3, wb_ref, lg_test)
decision = v.choose_auto_template(layout_scene, crop_1080)
check("вебка + экран выбираются до speaker analysis", decision.template, "webcam_screen")
check_true("layout не запускает дорогую ветку ASD", not decision.needs_speaker)

large_wb = webcam.Webcam(
    box=(0, 432, 960, 648), corner="bottom-left", confidence=1.0)
large_layout = v.layout_geometry(crop_1080, large_wb, geom_1080)
large_camera_scene = _AutoAnalysis(3, large_wb, large_layout)
decision = v.choose_auto_template(large_camera_scene, crop_1080)
check("крупная панель в разговорной сцене не выдаётся за обычную вебку",
      decision.template, "speaker_probe")
check_true("для крупной разговорной панели проверяется говорящий",
           decision.needs_speaker)
large_camera_scene.asd_path = [(0, 0), (1, 800)]
large_camera_scene.asd_confidence = 0.91
decision = v.choose_auto_template(
    large_camera_scene, crop_1080, after_speaker=True)
check("уверенный говорящий побеждает крупную ложную вебку",
      decision.template, "speaker_focus")

crowd = _AutoAnalysis(5, face_span=1200)
decision = v.choose_auto_template(crowd, crop_1080)
check("для группы из 5 лиц проверяется говорящий", decision.template, "speaker_probe")
check_true("для группы исследуется речь", decision.needs_speaker)
crowd_after = v.choose_auto_template(crowd, crop_1080, after_speaker=True)
check("без уверенного говорящего широкая группа остаётся общим планом", crowd_after.template, "group_overview")

dialogue = _AutoAnalysis(2)
probe = v.choose_auto_template(dialogue, crop_1080)
check_true("для двух участников сначала нужен speaker probe", probe.needs_speaker)
dialogue.asd_path = [(0, 0), (1, 800)]
dialogue.asd_confidence = 0.91
speaker = v.choose_auto_template(dialogue, crop_1080, after_speaker=True)
check("уверенный ASD переключает внимание", speaker.template, "speaker_focus")

dialogue.asd_path = []
dialogue.asd_confidence = 0.1
dialogue.face_span = 1300
dual = v.choose_auto_template(dialogue, crop_1080, after_speaker=True)
check("редкий fallback для двух далёких лиц", dual.template, "dual_people")

unknown = _AutoAnalysis(0)
decision = v.choose_auto_template(unknown, crop_1080)
check("неизвестная сцена не падает сразу в blur", decision.template, "smart_crop")
flat_unknown = _AutoAnalysis(0, spread=20)
flat_decision = v.choose_auto_template(flat_unknown, crop_1080)
check("плоская неизвестная сцена не получает бессмысленную панораму",
      flat_decision.render_mode, "static")
prepared = v._prepare_auto_decision(flat_decision, flat_unknown, crop_1080, None)
check("router не отдаёт выбранный static обратно старому каскадному guard",
      prepared[:3], (400, None, None))

dg = v.dual_geometry(crop_1080, geom_1080, [(300, 400), (1600, 400)])
g_dual = v.build_vertical_graph(crop_1080, "dual", dual_geom=dg)
check_true("dual склеивает ровно две зоны", "split=2[first][second]" in g_dual and
           "vstack=inputs=2" in g_dual)

cg = v.conference_geometry(crop_1080, geom_1080)
g_conference = v.build_vertical_graph(
    crop_1080, "conference", x=100, commands_file="cmds.txt",
    conference_geom=cg)
check_true("conference оставляет полную сетку под говорящим",
           "split=2[speaker][grid]" in g_conference and
           "force_original_aspect_ratio=decrease" in g_conference)
check_true("conference именует только динамический crop говорящего",
           "crop@speaker_crop=" in g_conference and
           g_conference.count("crop@speaker_crop=") == 1)
conference_commands = v.build_sendcmd(
    [(0, 0), (1, 100)], crop_1080, target="speaker_crop")
check_true("conference-команды адресованы только crop говорящего",
           " speaker_crop x " in conference_commands and
           " crop x " not in conference_commands)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
