"""Распознавание должно быть повторяемым (см. speech.ASR_TEMPERATURE).

По умолчанию faster-whisper на трудном отрезке переразбирает его с температурой
выше нуля — то есть сэмплированием. Из-за этого один и тот же VOD давал разные
границы клипов: 300 мс в медиане и до 3.4 с в худшем случае. Лечится парой
«нулевая температура + штраф за повтор», и именно парой: по отдельности первая
зацикливает модель, а вторая не убирает случайность.

Проверить сам разброс здесь нельзя — для этого нужны GPU и минуты. Что можно и
нужно — не дать паре тихо исчезнуть из вызова: она выглядит как необязательная
настройка, и удалить её ничего не сломает заметно, кроме повторяемости.

    py tests/test_asr_determinism.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import speech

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


class _Info:
    language = "ru"


class _Model:
    def __init__(self):
        self.kwargs = None

    def transcribe(self, wav_path, **kwargs):
        self.kwargs = kwargs
        return iter([]), _Info()


model = _Model()
saved = (speech.is_available, speech._get_model, speech._extract_audio,
         speech._get_batched)
speech.is_available = lambda: True
speech._get_model = lambda *a, **kw: model
speech._extract_audio = lambda *a, **kw: kw.get("wav_path") or a[1]
# Проверяется последовательный путь; те же два параметра в батчевом проверяет
# test_asr_batched.py. Без этой строки на машине с GPU вызов ушёл бы в батч, и
# тест смотрел бы на модель, которую никто не звал.
speech._get_batched = lambda model: None
try:
    speech.get_speech_segments("buffer.mp4", "small", "ru", None)
finally:
    (speech.is_available, speech._get_model, speech._extract_audio,
     speech._get_batched) = saved

print("параметры повторяемости доходят до модели")
check("температура нулевая", model.kwargs.get("temperature"), speech.ASR_TEMPERATURE)
check("штраф за повтор передан", model.kwargs.get("repetition_penalty"),
      speech.ASR_REPETITION_PENALTY)

print()
print("и сами значения не уехали")
# Ноль — не «поменьше»: любая ненулевая температура возвращает сэмплирование,
# а с ним и разные клипы на одном и том же VOD.
check("температура ровно 0", speech.ASR_TEMPERATURE, 0)
# 1.05 выбрано замером: единственное значение, не уступившее прежнему поведению
# ни на одном клипе эталона. Более крупные штрафы искажают речь там, где
# повторы настоящие («чё-чё-чё», «стой, стой, стой»).
check_true("штраф в разумных пределах (1.0 — это его отсутствие)",
           1.0 < speech.ASR_REPETITION_PENALTY <= 1.1,
           f"(сейчас {speech.ASR_REPETITION_PENALTY})")

print()
print("настройки не мешают остальному вызову")
check("VAD на месте", model.kwargs.get("vad_filter"), True)
check("отметки слов на месте", model.kwargs.get("word_timestamps"), True)
check("контекст предыдущего текста выключен",
      model.kwargs.get("condition_on_previous_text"), False)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
