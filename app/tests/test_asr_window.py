"""Whisper слушает окно вокруг цели, а не весь буфер (см. cutter.ASR_WINDOW_MARGIN).

Опасность у этой правки ровно одна и она тихая: вырезанное окно начинается с
нуля, и если не вернуть отметкам смещение, клип уедет ровно на длину отрезанного
куска, а субтитры встанут не на те слова. Ошибка не падает и не пишет в лог —
её видно только на готовом клипе. Поэтому смещение проверяется отдельно, на
обоих уровнях: и у фраз, и у слов внутри них.

Модель и ffmpeg заменены фейками: тест не трогает ни звук, ни GPU.

    py tests/test_asr_window.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import cutter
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


class _Word:
    def __init__(self, word, start, end):
        self.word, self.start, self.end = word, start, end
        self.probability = 0.9


class _Segment:
    def __init__(self, start, end, text, words):
        self.start, self.end, self.text = start, end, text
        self.words = words


class _Info:
    language = "ru"


class _Model:
    """Отдаёт всегда одно и то же — время от начала поданного отрезка."""

    def transcribe(self, wav_path, **kwargs):
        return iter([
            _Segment(1.0, 3.5, " первая фраза ",
                     [_Word(" первая", 1.0, 2.0), _Word(" фраза", 2.0, 3.5)]),
            _Segment(4.0, 6.0, " вторая фраза ", []),
        ]), _Info()


extract_calls = []


def fake_extract(video_path, wav_path, audio_filter=None, start=None, duration=None):
    extract_calls.append({"start": start, "duration": duration})
    return wav_path


saved = (speech.is_available, speech._get_model, speech._extract_audio,
         speech._get_batched)
speech.is_available = lambda: True
speech._get_model = lambda *a, **kw: _Model()
speech._extract_audio = fake_extract
# Батч выключен намеренно: этот тест про окно, а не про то, каким конвейером
# оно распознаётся. Окно считается ДО выбора конвейера и сдвигается ПОСЛЕ, то
# есть проверяется одинаково в обоих режимах. Без этой строки на машине с GPU
# фейковая модель уходила бы в настоящий BatchedInferencePipeline.
speech._get_batched = lambda model: None

try:
    print("без окна — прежнее поведение, отметки не трогаются")
    extract_calls.clear()
    segs, lang = speech.get_speech_segments("buffer.mp4")
    check("весь файл: ffmpeg без -ss", extract_calls[0], {"start": None, "duration": None})
    check("время фразы как отдала модель", (segs[0]["start"], segs[0]["end"]), (1.0, 3.5))
    check("время слова как отдала модель",
          (segs[0]["words"][0]["start"], segs[0]["words"][0]["end"]), (1.0, 2.0))
    check("язык прокинут", lang, "ru")

    print()
    print("с окном — всё смещено на его начало, и фразы, и слова")
    extract_calls.clear()
    segs, _ = speech.get_speech_segments("buffer.mp4", window=(20.0, 60.0))
    check("ffmpeg получил начало и длину окна", extract_calls[0],
          {"start": 20.0, "duration": 40.0})
    check("первая фраза сдвинута", (segs[0]["start"], segs[0]["end"]), (21.0, 23.5))
    check("вторая фраза сдвинута", (segs[1]["start"], segs[1]["end"]), (24.0, 26.0))
    check("слова внутри фразы сдвинуты тоже",
          [(w["start"], w["end"]) for w in segs[0]["words"]], [(21.0, 22.0), (22.0, 23.5)])
    check("текст не тронут", segs[0]["text"], "первая фраза")

    print()
    print("окно, начинающееся до нуля, обрезается по началу файла")
    extract_calls.clear()
    segs, _ = speech.get_speech_segments("buffer.mp4", window=(-10.0, 30.0))
    check("отрицательного -ss не бывает", extract_calls[0]["start"], 0.0)
    check("и смещения тоже нет", segs[0]["start"], 1.0)

    print()
    print("испорченное окно не превращается в пустой транскрипт")
    for bad in ((60.0, 20.0), (30.0, 30.0), (10.0, None)):
        extract_calls.clear()
        segs, _ = speech.get_speech_segments("buffer.mp4", window=bad)
        check_true(f"окно {bad} — разбирается весь буфер",
                   extract_calls[0] == {"start": None, "duration": None} and segs[0]["start"] == 1.0,
                   f"(ffmpeg получил {extract_calls[0]}, начало фразы {segs[0]['start']})")
finally:
    (speech.is_available, speech._get_model, speech._extract_audio,
     speech._get_batched) = saved

print()
print("сама команда ffmpeg: -ss до входа, -t после")
seen = []


class _Result:
    returncode = 0


saved_run = speech.subprocess.run
try:
    speech.subprocess.run = lambda cmd, *a, **kw: (seen.append(list(cmd)), _Result())[1]
    speech._extract_audio("buffer.mp4", "out.wav", "highpass=f=80", start=12.5, duration=40.0)
finally:
    speech.subprocess.run = saved_run

cmd = seen[0]
check_true("-ss стоит до -i (иначе окно резалось бы после декода всего буфера)",
           cmd.index("-ss") < cmd.index("-i"), f"\n{cmd}")
check_true("-t стоит после -i", cmd.index("-t") > cmd.index("-i"), f"\n{cmd}")
check("начало окна в команде", cmd[cmd.index("-ss") + 1], "12.500")
check("длина окна в команде", cmd[cmd.index("-t") + 1], "40.000")
check_true("аудиофильтр на месте", "highpass=f=80" in cmd, f"\n{cmd}")

print()
print("поле допуска покрывает всё, на что могут уехать границы")
# Граница отодвигается максимум на max_extend, плюс PADDING с каждой стороны;
# страховка коротких клипов может дотянуть конец до начала + 15 с. Если поле
# станет уже этого, фраза придёт обрезанной, и клип начнётся с её середины.
import inspect
max_extend = inspect.signature(speech.snap_to_phrases).parameters["max_extend"].default
check_true(f"поле {cutter.ASR_WINDOW_MARGIN} с шире max_extend + PADDING "
           f"({max_extend} + {cutter.PADDING})",
           cutter.ASR_WINDOW_MARGIN >= max_extend + cutter.PADDING)
check_true("и покрывает страховку «клип короче пяти секунд»",
           cutter.ASR_WINDOW_MARGIN >= 15.0)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
