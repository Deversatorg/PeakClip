"""Нарезка фраз для разметки «кто говорит» (bench/label_speakers.py).

Зачем отдельный тест: эта штука уже ломалась тихо и из чужой правки. Батчевый
режим распознавания (A6) стал отдавать сегменты по 25-35 секунд, и заготовка
разметки на двадцатисекундном клипе превратилась в ОДНУ фразу. Ошибки не было,
всё «работало» — просто размечать стало нечего: внутри одного куска говорят
трое, и приписать его одному человеку значит соврать в эталоне, по которому
потом принимаются ступени кадрирования.

Поэтому нарезка больше не полагается на границы сегментов ASR: она режет по
паузам между СЛОВАМИ, а размер сегмента её не касается.

    py tests/test_label_turns.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bench"))

import config  # noqa: F401 - UTF-8 stdout
from label_speakers import TURN_MAX_SECONDS, TURN_PAUSE, split_into_turns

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


def words(*spec):
    return [{"word": w, "start": s, "end": e} for w, s, e in spec]


print("длинный сегмент режется по паузам между словами")
# Ровно тот случай, ради которого всё это: один сегмент ASR на весь клип.
seg = {"start": 0.0, "end": 12.0, "text": "всё подряд",
       "words": words(("Привет", 0.0, 0.4), ("брат", 0.4, 0.8),
                      ("да", 5.0, 5.3), ("конечно", 5.3, 5.9),
                      ("а", 9.0, 9.1), ("что", 9.1, 9.4))}
turns = split_into_turns([seg])
check("три реплики вместо одной фразы", len(turns), 3)
check("первая начинается со своего слова", turns[0]["start"], 0.0)
check("и кончается на своём", turns[0]["end"], 0.8)
check("текст собран из слов", turns[0]["text"], "Привет брат")
check("вторая реплика", turns[1]["text"], "да конечно")

print()
print("пауза короче порога реплику не рвёт")
seg = {"start": 0.0, "end": 3.0, "text": "",
       "words": words(("раз", 0.0, 0.5), ("два", 0.5 + TURN_PAUSE / 2, 1.2))}
check("слитная речь остаётся одной репликой", len(split_into_turns([seg])), 1)

print()
print("длинная речь без пауз всё равно режется")
# Иначе монолог на полминуты остался бы одним куском, а внутри него собеседник
# успевает вставить слово — и разметка сломается уже незаметно.
long_words = [("сл", t, t + 0.4) for t in [i * 0.45 for i in range(40)]]
turns = split_into_turns([{"start": 0.0, "end": 18.0, "text": "",
                           "words": words(*long_words)}])
check_true("кусков больше одного", len(turns) > 1, f"(получено {len(turns)})")
longest = max(t["end"] - t["start"] for t in turns)
check_true(f"и ни один не длиннее {TURN_MAX_SECONDS} с",
           longest <= TURN_MAX_SECONDS + 0.5, f"(самый длинный {longest:.1f} с)")

print()
print("сегмент без слов не теряется")
# word_timestamps может не прийти — тогда сегмент берётся целиком, это хуже,
# но не пусто.
turns = split_into_turns([{"start": 1.0, "end": 4.0, "text": "  без слов  "}])
check("сегмент сохранён", len(turns), 1)
check("текст обрезан", turns[0]["text"], "без слов")

print()
print("пустое не попадает в разметку")
check("сегмент без текста и слов отброшен",
      split_into_turns([{"start": 0.0, "end": 1.0, "text": "   "}]), [])
check("пустой список", split_into_turns([]), [])

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
