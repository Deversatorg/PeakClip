"""Ступень кадрирования по обученной модели (src/asd.py).

Здесь проверяется не «модель угадывает» — это меряется на размеченном эталоне
(bench/score_speakers.py), и на пятнадцати клипах дало 69% против 61% у
неподвижной рамки. Здесь проверяется обвязка, которая ломается тихо:

  * формат входа. Модель обучена на кадрах строго определённой компоновки, и
    отклонение не падает, а просто выдаёт мусор — так уже было: подали клип
    одним куском вместо отрезков, и все шестеро в кадре «говорили» разом;
  * гейт по уверенности. Без него точность падает с 69% до 64%, и заметить это
    можно только замером;
  * мягкая деградация. Без модели, без onnxruntime или без MFCC кадрирование
    обязано работать как раньше, а не падать.

    py tests/test_asd.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import numpy as np

import config  # noqa: F401 - UTF-8 stdout
import asd
import vertical as V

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


print("формат входа — тот, на котором модель обучена")
# Числа не «разумные значения», а условия применимости: другой размер выреза
# или другая частота кадров означают другую задачу для модели.
check("кадров в секунду", asd.FPS, 25)
check("отсчётов звука на кадр", asd.MFCC_PER_FRAME, 4)
check("запас вокруг лица", asd.CROP_SCALE, 0.40)
check_true("клип режется на отрезки, а не подаётся целиком",
           len(asd.DURATIONS) >= 1 and max(asd.DURATIONS) <= 6,
           f"(сейчас {asd.DURATIONS})")

print()
print("счёт с частоты модели переводится на сетку кадрирования")
# 25 кадров в секунду у модели против четырёх у кадрирования: без сведения
# траектория строилась бы по чужой оси времени.
scores = np.array([[0.0] * 25 + [1.0] * 25,
                   [1.0] * 25 + [0.0] * 25])
out = asd.to_samples(scores, 4)
check("форма", out.shape, (2, 4))
check_true("первая половина — за вторым треком",
           out[1, 0] > out[0, 0], f"({out[:, 0]})")
check_true("вторая половина — за первым",
           out[0, 3] > out[1, 3], f"({out[:, 3]})")
check("пустой вход не роняет", asd.to_samples(np.zeros((0, 0)), 4).shape[1], 4)

print()
print("уверенность считается из счётов, без разметки")
loud = np.array([[0.9] * 10, [0.1] * 10])
quiet = np.array([[0.2] * 10, [0.1] * 10])
check("уверенно слышно — единица", asd.confidence(loud), 1.0)
check("не слышно — ноль", asd.confidence(quiet), 0.0)
half = np.array([[0.9] * 5 + [0.1] * 5, [0.0] * 10])
check("половина — половина", asd.confidence(half), 0.5)
check("пустое не роняет", asd.confidence(np.zeros((0, 0))), 0.0)

print()
print("гейт: модели верим, только когда она уверена")


class _Analysis:
    """Поля разбора кадра, которые смотрит ступень."""

    def __init__(self, tracks=3, confidence=0.9, path=((0, 10), (1, 20))):
        self.ok = True
        self.tracks = list(range(tracks))
        self.asd_confidence = confidence
        self.asd_path = list(path)
        self.asd_shots = [(0, 2)]
        self.spread, self.path, self.shots = 900.0, [(0, 0), (1, 10)], [(0, 2)]
        self.static_x, self.static_confidence = 100, 9.0
        self.speaker_path, self.speaker_cuts, self.speaker_clarity = [], 0, 0.0


crop = V.crop_geometry(V.Geometry(1920, 1080, 30.0, 10.0))
if asd.available():
    why = V.refusal("asd", _Analysis(confidence=0.9), crop)
    check_true("уверенная модель берётся", not why, f"(отказ: {why})")

    why = V.refusal(
        "asd", _Analysis(confidence=asd.MIN_CONFIDENCE - 0.01), crop)
    check_true("неуверенная отказывается", bool(why))
    check_true("и говорит, почему", "уверенной речи" in (why or ""), f"({why})")

    why = V.refusal("asd", _Analysis(tracks=1), crop)
    check_true("с одним человеком следить не за кем", bool(why), f"({why})")

    why = V.refusal("asd", _Analysis(path=()), crop)
    check_true("пустая траектория — отказ, а не пустой рендер", bool(why), f"({why})")
else:
    print("  (модель не установлена — проверки гейта пропущены)")

print()
print("без модели всё работает как раньше")
# Подставлена ровно та поломка, что случилась в контейнере: пакет MFCC стоит,
# но не импортируется, потому что scipy он не объявляет, а pip его не ставит.
broken = {"mfcc": "ModuleNotFoundError: No module named 'scipy'"}
saved = asd.problems
try:
    asd.problems = lambda: dict(broken)
    check_true("available() честно говорит «нет»", not asd.available())
    why = V.refusal("asd", _Analysis(), crop)
    check_true("ступень отказывается, а не падает", bool(why), f"({why})")
    check_true("и объясняет, чего не хватает",
               "недоступно" in (why or ""), f"({why})")
    # «не хватает: mfcc» при установленном пакете ничего не объясняло — в
    # отчёте обязана быть сама ошибка импорта.
    check_true("называет настоящую причину, а не только часть",
               "scipy" in (why or ""), f"({why})")
    # Ступень стоит первой в каскаде, поэтому её отказ обязан пропускать
    # остальные — иначе без модели не будет вообще никакой вертикали.
    check_true("ниже по каскаду есть чем рендерить",
               V.AUTO_CASCADE_WITH_FACES.index("asd") == 0
               and len(V.AUTO_CASCADE_WITH_FACES) > 1)
finally:
    asd.problems = saved

print()
print("состав установки различает три половины")
st = asd.status()
check("три части", sorted(st), ["mfcc", "model", "onnxruntime"])
check_true("все булевы", all(isinstance(v, bool) for v in st.values()))
check("status и problems согласны", {k for k, ok in st.items() if not ok},
      set(asd.problems()))

print()
print("установленный пакет обязан импортироваться")
# Именно это и сломалось: pip считал python_speech_features установленным,
# а импорт падал. Проверка по метаданным pip ловит разрыв между «стоит» и
# «работает» — на машине, где пакета нет вовсе, ей проверять нечего.
from importlib import metadata
for dist, part in (("python_speech_features", "mfcc"), ("onnxruntime", "onnxruntime")):
    try:
        metadata.version(dist)
    except metadata.PackageNotFoundError:
        print(f"  (пакет {dist} не установлен — проверка пропущена)")
        continue
    check_true(f"{dist} установлен и импортируется",
               part not in asd.problems(), f"({asd.problems().get(part)})")

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
