"""Тесты детекции веб-камеры: чистая геометрия, градиенты и проверки движения.

    py tests/test_webcam.py
"""
import os
import sys
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import framing
import vertical
import webcam
from vertical import Geometry

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def make_synthetic_clip(n=10, h=270, w=480, corner="top-left",
                        panel_w=133, panel_h=88,
                        face_size=24, face_jitter=0,
                        equal_motion=False, no_panel=False):
    """Синтетические кадры и разметка лиц для проверки find_pane."""
    frames = np.zeros((n, h, w), dtype=np.uint8)
    rng = np.random.default_rng(42)

    # Определяем координаты панели в зависимости от угла
    if corner == "top-left":
        px, py = 0, 0
    elif corner == "top-right":
        px, py = w - panel_w, 0
    elif corner == "bottom-left":
        px, py = 0, h - panel_h
    else:  # bottom-right
        px, py = w - panel_w, h - panel_h

    # Координаты лица внутри панели
    fx0 = px + (panel_w - face_size) // 2
    fy0 = py + (panel_h - face_size) // 2

    faces = []
    for i in range(n):
        # Движение игрового фона
        frames[i] = rng.integers(60, 180, (h, w), dtype=np.uint8)

        if not no_panel:
            if equal_motion:
                # Внутри панели такое же шумное движение
                frames[i, py:py + panel_h, px:px + panel_w] = rng.integers(60, 180, (panel_h, panel_w), dtype=np.uint8)
            else:
                # Внутри панели спокойная картинка
                frames[i, py:py + panel_h, px:px + panel_w] = 80 + rng.integers(0, 4, (panel_h, panel_w), dtype=np.uint8)

            # Чёткие границы панели (градиент)
            if corner in ("top-left", "bottom-left"):
                frames[i, py:py + panel_h, px + panel_w - 1] = 240
            else:
                frames[i, py:py + panel_h, px] = 240

            if corner in ("top-left", "top-right"):
                frames[i, py + panel_h - 1, px:px + panel_w] = 240
            else:
                frames[i, py, px:px + panel_w] = 240

        # Положение лица со смещением
        jitter = int(round(i * face_jitter))
        fx = fx0 + jitter
        fy = fy0
        faces.append([(float(fx), float(fy), float(face_size), float(face_size), 0.95)])

    return frames, faces


geom_1080p = Geometry(1920, 1080, 60.0, 40.0)

print("детекция панели в каждом из четырёх углов")
for corner in ("top-left", "top-right", "bottom-left", "bottom-right"):
    frames, faces = make_synthetic_clip(corner=corner)
    found = webcam.find_pane(frames, faces, geom_1080p)
    check_true(f"панель в углу {corner} найдена", found is not None)
    if found:
        check(f"угол {corner} определён верно", found.corner, corner)
        # В 1080p (масштаб 4x): панель 133x88 -> 532x352
        check_true(f"размеры панели близки к эталону ({corner})",
                   abs(found.box[2] - 532) <= 8 and abs(found.box[3] - 352) <= 8,
                   f"(получено {found.box})")
        check_true(f"уверенность высокая ({corner})", found.confidence >= 0.9)

print("\nотказы детекции при несоответствии критериям")

# 1. Сцена без панели
frames_nopanel, faces_nopanel = make_synthetic_clip(no_panel=True)
found = webcam.find_pane(frames_nopanel, faces_nopanel, geom_1080p)
check("сцена без панели даёт None", found, None)

# 2. Крупное лицо по центру
frames_center = np.zeros((10, 270, 480), dtype=np.uint8)
faces_large_center = [[(160.0, 60.0, 140.0, 140.0, 0.95)] for _ in range(10)]
found = webcam.find_pane(frames_center, faces_large_center, geom_1080p)
check("крупное лицо по центру даёт None", found, None)

# 3. Панель на пол-кадра (слишком широкая > 50%)
frames_huge, faces_huge = make_synthetic_clip(panel_w=280, panel_h=120)
found = webcam.find_pane(frames_huge, faces_huge, geom_1080p)
check("панель на пол-кадра даёт None", found, None)

# 4. Одинаковое движение внутри и снаружи
frames_eq, faces_eq = make_synthetic_clip(equal_motion=True)
found = webcam.find_pane(frames_eq, faces_eq, geom_1080p)
check("одинаковое движение внутри и снаружи даёт None", found, None)

# 5. Лицо гуляет по кадру (jitter > 3% W = 14 px)
frames_jit, faces_jit = make_synthetic_clip(face_jitter=6.0)
found = webcam.find_pane(frames_jit, faces_jit, geom_1080p)
check("гуляющее лицо даёт None", found, None)

# 6. Статичный фон (меню/лобби игры, motion_out < 3.5): вебка не должна отсекаться
frames_menu, faces_menu = make_synthetic_clip()
# Делаем фон почти неподвижным
for i in range(len(frames_menu)):
    frames_menu[i, 100:, :] = 80 + (i % 2)
found = webcam.find_pane(frames_menu, faces_menu, geom_1080p)
check_true("статичное лобби/меню игры не отсекает вебку", found is not None)

# 7. Лицо слегка касается края кадра (face_y < 0 из-за погрешности детектора)
frames_edge, faces_edge = make_synthetic_clip()
faces_edge = [[(f[0][0], -0.8, f[0][2], f[0][3], f[0][4])] for f in faces_edge]
found = webcam.find_pane(frames_edge, faces_edge, geom_1080p)
check_true("лицо с выходом за границу на 1px не отсекает вебку", found is not None)

# 8. Регрессия: пустая область поиска (cand_x_min >= cand_x_max) обязана возвращать кортеж (None, reason)
for c in ("top-left", "top-right", "bottom-left", "bottom-right"):
    frames_oob = np.zeros((10, 180, 320), dtype=np.uint8)
    if c == "top-left":
        face_box = [145, 20, 20, 20, 0.9]
    elif c == "top-right":
        face_box = [165, 20, 20, 20, 0.9]
    elif c == "bottom-left":
        face_box = [145, 140, 20, 20, 0.9]
    else:
        face_box = [165, 140, 20, 20, 0.9]
    wb_obj, reason = webcam.find_pane_detailed(frames_oob, [[face_box]] * 10, geom_1080p)
    check_true(f"регрессия: find_pane_detailed распаковывается без NoneType ошибки ({c})", wb_obj is None and reason is not None)
    wb_found = webcam.find_pane(frames_oob, [[face_box]] * 10, geom_1080p)
    check("регрессия: find_pane возвращает None", wb_found, None)

print("\nпроверка на настоящем материале: эталонный клип с вебкой")
ref_clip = "output/[DELAY] 010 ! !betboom_2849558123/clip_1_0-28-45.mp4"
if os.path.exists(ref_clip):
    geom = vertical.probe_geometry(ref_clip)
    h = framing.sample_height(geom.src_w, geom.src_h)
    frames_col = framing.sample_frames(ref_clip, height=h, colour=True)
    faces = framing.detect_faces(frames_col)
    frames_gray = framing.to_gray(frames_col)
    found = webcam.find_pane(frames_gray, faces, geom)
    check_true("эталонный клип: вебка найдена", found is not None)
    if found:
        check("эталонный клип: угол top-left", found.corner, "top-left")
        check_true("эталонный клип: размер около 532x352 в (0,0)",
                   found.box[0] == 0 and found.box[1] == 0 and
                   abs(found.box[2] - 532) <= 8 and abs(found.box[3] - 352) <= 8,
                   f"(получено {found.box})")
        check_true("эталонный клип: уверенность близка к 1.0", found.confidence >= 0.95)
else:
    print(f"  (клип {ref_clip} не найден, пропускаем реальный прогон)")

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
