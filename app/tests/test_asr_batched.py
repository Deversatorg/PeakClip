"""Батчевый режим распознавания и подсказка, которая ему противопоказана.

Здесь ровно один инвариант, и он несимметричный — потому его и легко сломать:

  * батчу подсказку давать НЕЛЬЗЯ — она съедает речь, на размеченном эталоне
    15 слов из 23 (WER 0.65 против 0.04);
  * последовательному режиму подсказку убирать НЕЛЬЗЯ — без неё он выдумывает,
    на игровом клипе WER 7.09 против 1.27, 67 вставленных слов.

То есть «убрать подсказку везде» и «оставить её везде» — оба варианта хуже
нынешнего, и оба выглядят как безобидная уборка. Этот тест ловит именно их.

Модель и конвейер заменены фейками: ни GPU, ни звука тест не трогает.

    py tests/test_asr_batched.py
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


class _Recorder:
    def __init__(self):
        self.kwargs = None

    def transcribe(self, wav_path, **kwargs):
        self.kwargs = kwargs
        return iter([]), _Info()


def transcribe_with(gpu, batched_ok=True):
    """Прогоняет get_speech_segments и возвращает (kwargs модели, kwargs батча)."""
    model, batched = _Recorder(), _Recorder()
    saved = (speech.is_available, speech._get_model, speech._extract_audio,
             speech._gpu_available, speech._get_batched,
             dict(speech._batched_cache), speech._batched_available)

    speech.is_available = lambda: True
    speech._get_model = lambda *a, **kw: model
    speech._extract_audio = lambda *a, **kw: "x.wav"
    speech._gpu_available = lambda: gpu
    speech._batched_cache.clear()
    speech._batched_available = None
    if not batched_ok:
        # Так выглядит старая faster-whisper без батчевого конвейера.
        speech._get_batched = lambda model: None
    try:
        speech._batched_cache[id(model)] = batched
        speech.get_speech_segments("buffer.mp4", "small", "ru", None)
    finally:
        (speech.is_available, speech._get_model, speech._extract_audio,
         speech._gpu_available, speech._get_batched, cache, avail) = saved
        speech._batched_cache.clear()
        speech._batched_cache.update(cache)
        speech._batched_available = avail
    return model.kwargs, batched.kwargs


print("на GPU распознаёт батч — и БЕЗ подсказки")
model_kw, batch_kw = transcribe_with(gpu=True)
check_true("последовательный режим не вызывался", model_kw is None)
check_true("батч вызывался", batch_kw is not None)
check("размер пачки передан", batch_kw.get("batch_size"), speech.ASR_BATCH_SIZE)
check("подсказки нет", batch_kw.get("initial_prompt"), None)
check("температура нулевая", batch_kw.get("temperature"), speech.ASR_TEMPERATURE)
check("штраф за повтор на месте", batch_kw.get("repetition_penalty"),
      speech.ASR_REPETITION_PENALTY)
check("отметки слов нужны субтитрам", batch_kw.get("word_timestamps"), True)

print()
print("без GPU — прежний последовательный режим, и подсказка ОБЯЗАТЕЛЬНА")
model_kw, batch_kw = transcribe_with(gpu=False)
check_true("батч не вызывался", batch_kw is None)
check_true("последовательный режим вызывался", model_kw is not None)
check_true("подсказка на месте для русского",
           "русск" in (model_kw.get("initial_prompt") or "").lower(),
           f"(подсказка: {model_kw.get('initial_prompt')!r})")
check("контекст предыдущего текста выключен",
      model_kw.get("condition_on_previous_text"), False)
check("температура нулевая и здесь", model_kw.get("temperature"), speech.ASR_TEMPERATURE)
check("размер пачки сюда не просочился", "batch_size" in model_kw, False)

print()
print("батча нет (старая faster-whisper) — откат на последовательный, не падение")
model_kw, batch_kw = transcribe_with(gpu=True, batched_ok=False)
check_true("батч не вызывался", batch_kw is None)
check_true("последовательный отработал", model_kw is not None)
check_true("и подсказка при этом вернулась",
           bool(model_kw.get("initial_prompt")))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
