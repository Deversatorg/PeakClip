"""Отмена во время распознавания речи останавливает его, а не ждёт конца.

На процессоре распознавание одного клипа идёт минутами. Раньше отмену внутри
него никто не проверял, а общий обработчик ошибок превращал бы её в «ASR
недоступен» — и клип дальше резался по паузам уже после «Остановить».

    py tests/test_asr_cancel.py
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import progress
import speech

failures = []


def check(name, condition, detail=""):
    print(f"  {'ok  ' if condition else 'FAIL'} {name} {'' if condition else detail}")
    if not condition:
        failures.append(name)


seen = []


def segments():
    """Генератор фраз, как у faster-whisper: на второй фразе жмут «Остановить»."""
    for i in range(5):
        seen.append(i)
        if i == 1:
            progress.request_cancel()
        yield SimpleNamespace(start=float(i), end=i + 0.9, text=f"фраза {i}", words=[])


progress.reset()
try:
    speech._segment_dicts(segments())
    check("отмена между фразами прерывает распознавание", False, "исключения нет")
except InterruptedError:
    check("отмена между фразами прерывает распознавание", True)
check("после отмены фразы больше не считаются", len(seen) <= 3, f"посчитано: {len(seen)}")

# Отмена проходит сквозь общий обработчик get_speech_segments, а не
# превращается в «распознавание недоступно».
progress.reset()
saved = (speech._extract_audio, speech._get_model)
speech._extract_audio = lambda *a, **k: None
speech._get_model = lambda *a, **k: (_ for _ in ()).throw(InterruptedError("Cancelled by user"))
try:
    speech.get_speech_segments("nothing.mp4", language="ru")
    check("отмена уходит из get_speech_segments наружу", False, "вернулся пустой результат")
except InterruptedError:
    check("отмена уходит из get_speech_segments наружу", True)
finally:
    speech._extract_audio, speech._get_model = saved
    progress.reset()

if failures:
    print(f"\nПРОВАЛЫ: {failures}")
    sys.exit(1)
print("\nотмена во время распознавания речи работает")


# Кадрирование: отмена между кадрами поиска лиц и не превращается в
# «анализ не удался — размытые поля».
import numpy as np  # noqa: E402
import framing  # noqa: E402

if framing.faces_available():
    progress.reset()
    progress.request_cancel()
    try:
        framing.detect_faces(np.zeros((4, 32, 32, 3), dtype=np.uint8))
        failures.append("поиск лиц не слышит отмену")
        print("  FAIL поиск лиц не слышит отмену")
    except InterruptedError:
        print("  ok   поиск лиц прерывается отменой")
    finally:
        progress.reset()
if failures:
    sys.exit(1)
