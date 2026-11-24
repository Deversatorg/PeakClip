"""Отчёт о времени по стадиям (см. src/timings.py).

Две вещи, которые тут легко сломать незаметно:

1. Арифметика отчёта. «Прочее» должно быть остатком от общего времени, а не
   выдуманным числом, и при параллельных стадиях сумма честно превышает общее
   время — отчёт обязан сказать об этом, а не подогнать.
2. Проводка. Стадии можно просто забыть обвесить, и отчёт останется пустым,
   ничего не сломав. Последняя часть теста прогоняет create_clips на фейках и
   проверяет, что стадии действительно записались.

    py tests/test_timings.py
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import cutter
import timings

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


print("накопление: повторные вызовы складываются, а не затирают друг друга")

timings.reset()
timings.add("asr", 1.5)
timings.add("asr", 2.5)
timings.add("encode", 4.0)
stages = timings.snapshot()["stages"]
check("две записи в одну стадию сложились", stages["asr"][0], 4.0)
check("и посчитаны как два вызова", stages["asr"][1], 2)
check("вторая стадия отдельно", stages["encode"], (4.0, 1))

timings.reset()
check("reset очищает накопленное", timings.snapshot()["stages"], {})

print()
print("упавшая стадия тоже стоила времени и не должна пропадать")

timings.reset()
try:
    with timings.track("encode"):
        raise RuntimeError("ffmpeg упал")
except RuntimeError:
    pass
check_true("время упавшей стадии записано",
           timings.snapshot()["stages"].get("encode", (0, 0))[1] == 1)

print()
print("отчёт: порядок строк, доли, остаток")

lines = timings.format_report(
    {"encode": (30.0, 5), "scan": (60.0, 1), "asr": (10.0, 5)}, elapsed=120.0)
body = "\n".join(lines)
order = [body.index(timings.LABELS[k]) for k in ("scan", "asr", "encode")]
check_true("строки идут в порядке стадий прогона, а не по убыванию времени",
           order == sorted(order), f"(позиции {order})")
check_true("доля считается от общего времени", "50.0%" in body, f"\n{body}")
check_true("остаток показан как «прочее»", "прочее" in body, f"\n{body}")
check_true("остаток равен неучтённым 20 секундам", "20.0 с" in body, f"\n{body}")
check_true("число вызовов показано только там, где их больше одного",
           "x5" in body and "x1" not in body, f"\n{body}")

print()
print("отчёт: параллельные стадии не подгоняются под общее время")

body = "\n".join(timings.format_report(
    {"download": (50.0, 3), "encode": (40.0, 3)}, elapsed=60.0))
check_true("сказано, что часть шла параллельно", "параллельно" in body, f"\n{body}")
check_true("отрицательного «прочего» нет", "прочее" not in body, f"\n{body}")

check("мерять нечего — отчёта нет", timings.format_report({}, elapsed=10.0), [])

print()
print("все стадии из ORDER подписаны по-русски")
check("подписи есть у всех",
      [k for k in timings.ORDER if k not in timings.LABELS], [])

print()
print("проводка: create_clips действительно пишет стадии")


class _Result:
    returncode = 0
    stdout = ""
    stderr = ""


def fake_speech_segments(path, model, language, audio_filter, **kwargs):
    time.sleep(0.01)   # чтобы стадия получила ненулевое время
    segs = [{'start': 0.0, 'end': 14.0, 'text': 'фраза', 'words': []}]
    return (segs, 'ru', 1.0) if kwargs.get('with_confidence') else (segs, 'ru')


saved = (cutter._run_download, cutter.subprocess.run, cutter._verified_clip_duration,
         cutter.speech.is_available, cutter.speech.get_speech_segments)
cutter._run_download = lambda *a, **kw: None
cutter.subprocess.run = lambda cmd, *a, **kw: _Result()
cutter._verified_clip_duration = lambda path: 10.0
cutter.speech.is_available = lambda: True
cutter.speech.preload = lambda *a, **k: None  # настоящая модель в тестах не грузится
cutter.speech.get_speech_segments = fake_speech_segments

timings.reset()
try:
    with tempfile.TemporaryDirectory() as out_dir:
        cutter.create_clips(
            "https://example.invalid/vod",
            [{'time': '0:00:10', 'event_seconds': 10.0, 'clip_start': 5.0,
              'clip_end': 15.0, 'mode': 'highlights'}],
            max_duration=45, output_dir=out_dir,
            re_encode=False, use_asr=True, subtitles=False,
            burn_subs=False, auto_title=False, vertical_mode="off",
        )
finally:
    (cutter._run_download, cutter.subprocess.run, cutter._verified_clip_duration,
     cutter.speech.is_available, cutter.speech.get_speech_segments) = saved

recorded = timings.snapshot()["stages"]
check_true("загрузка буфера замерена", "download" in recorded, f"(записано {sorted(recorded)})")
check_true("распознавание речи замерено", "asr" in recorded, f"(записано {sorted(recorded)})")
check_true("кодирование замерено", "encode" in recorded, f"(записано {sorted(recorded)})")
check_true("паузы не считались, поэтому и стадии нет", "silences" not in recorded,
           f"(записано {sorted(recorded)})")

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
