"""Уборка промежуточных файлов из папки прогона (cutter.sweep_work_files).

Опасность здесь двусторонняя, и обе стороны одинаково скверные:

  * не убрать — папка пользователя копит буферы по 90 МБ. Замерено на реальном
    диске: 280 МБ от прошлых прогонов, прерванных с клавиатуры;
  * убрать лишнее — удалить чужой клип. Это невосполнимо: исходный VOD может
    быть уже недоступен, а прогон занимает десятки минут.

Поэтому тест проверяет обе стороны поимённо, а не «функция что-то удалила».

    py tests/test_sweep.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import cutter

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


# Имена взяты из настоящей папки прогона, включая название стрима со скобками:
# именно на нём когда-то сломался glob (см. remove_buffer_leftovers).
WORK = [
    "buffer_1_0-09-45.mp4",
    "buffer_2_1-48-15.mp4.part",
    "buffer_3_2-05-30.mp4.f303.mp4",
    "clip_1_1-46-30_asr.wav",
    "_wide_clip_1_А где бля блютуз.ass",
    "_burn_subs_v.ass",
    "_burn_subs_h.ass",
    "_sendcmd_14884.txt",
    "_burn_font_h.ttf",
]
KEEP = [
    "clip_1_1-25-45_Ну, чуть-чуть, конечно.mp4",
    "clip_1_1-25-45_Ну, чуть-чуть, конечно_vertical.mp4",
    "clip_1_1-25-45_Ну, чуть-чуть, конечно.ass",
    "clips.csv",
    "engagement_plot.png",
    ".peakclip.lock",          # снимается своим механизмом, не уборкой
    "[DELAY] 010 ! !betboom.mp4",
]

with tempfile.TemporaryDirectory() as folder:
    for name in WORK + KEEP:
        with open(os.path.join(folder, name), "wb") as f:
            f.write(b"x" * 1000)

    removed, freed = cutter.sweep_work_files(folder)
    left = set(os.listdir(folder))

    print("промежуточное убрано")
    check("удалено ровно столько файлов, сколько промежуточных", removed, len(WORK))
    check("освобождённый объём посчитан", freed, len(WORK) * 1000)
    for name in WORK:
        check_true(f"убран {name}", name not in left)

    print()
    print("результат прогона не тронут")
    for name in KEEP:
        check_true(f"остался {name}", name in left)

print()
print("уборка не падает на несуществующей папке")
check("нечего убирать — ноль, а не исключение",
      cutter.sweep_work_files(os.path.join(tempfile.gettempdir(), "нет-такой-папки-12345")),
      (0, 0))

print()
print("повторный вызов ничего не находит")
with tempfile.TemporaryDirectory() as folder:
    open(os.path.join(folder, "buffer_1_0-00-10.mp4"), "wb").close()
    first = cutter.sweep_work_files(folder)
    second = cutter.sweep_work_files(folder)
    check("первый вызов убрал", first[0], 1)
    check("второй — нечего", second, (0, 0))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
