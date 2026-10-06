"""Язык речи, галлюцинации Whisper и провалы кусков (план 2026-10-04).

Прогон af7dc2b3 (английское интервью) показал все три беды сразу: язык был
жёстко "ru", поэтому субтитры шли то по-английски, то переводом на русский;
в субтитры и названия попало «Субтитры сделал DimaTorzok»; и целые куски по
~30 с речи пропадали, а субтитры обрывались посреди клипа.

Модель и звук заменены фейками: ни GPU, ни файлов тест не трогает.

    py tests/test_asr_language.py
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import numpy as np  # noqa: E402

import config  # noqa: F401,E402 - UTF-8 stdout
import speech  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def words(text, start=0.0, step=0.5):
    out = []
    for i, w in enumerate(text.split()):
        out.append({"word": w, "start": start + i * step, "end": start + i * step + 0.4,
                    "probability": 0.9})
    return out


def seg(text, start=0.0, **extra):
    ws = words(text, start)
    return {"start": ws[0]["start"], "end": ws[-1]["end"], "text": text, "words": ws, **extra}


def texts(segments):
    return [s["text"] for s in segments]


print("подписи-галлюцинации вырезаются где угодно")
check("DimaTorzok посреди настоящей речи",
      texts(speech.drop_hallucinations([seg("we went home Субтитры сделал DimaTorzok")])),
      ["we went home"])
check("сегмент только из подписи выкидывается целиком",
      speech.drop_hallucinations([seg("Субтитры делал DimaTorzok")]), [])
check("«Добавил субтитры Алексею Дубровскому»",
      speech.drop_hallucinations([seg("Добавил субтитры Алексею Дубровскому")]), [])
check("«Редактор субтитров А.Синецкая Корректор А.Егорова»",
      speech.drop_hallucinations([seg("Редактор субтитров А.Синецкая Корректор А.Егорова")]), [])
check("эхо подсказки последовательного режима (ravshan 1-48-15)",
      speech.drop_hallucinations([seg("Продолжай на русском языке. Продолжай на русском языке.")]), [])
check("«Редактор субтитров А.Семкин» — новое имя, та же подпись",
      speech.drop_hallucinations([seg("Редактор субтитров А.Семкин")]), [])
check("Amara.org",
      speech.drop_hallucinations([seg("Subtitles by the Amara.org community")]), [])
cut = speech.drop_hallucinations([seg("ok Субтитры сделал DimaTorzok", start=10.0)])
check("границы сегмента сжимаются до оставшихся слов", (cut[0]["start"], cut[0]["end"]),
      (10.0, 10.4))

print()
print("общие фразы — только когда кроме них ничего нет")
check("«Продолжение следует...» одной строкой — галлюцинация",
      speech.drop_hallucinations([seg("Продолжение следует...")]), [])
check("«Thanks for watching!» одной строкой — галлюцинация",
      speech.drop_hallucinations([seg("Thanks for watching!")]), [])
check("стример сам зовёт подписаться — это речь, она остаётся",
      texts(speech.drop_hallucinations([seg("ребята подписывайтесь на канал, завтра стрим")])),
      ["ребята подписывайтесь на канал, завтра стрим"])
check("слово «субтитры» в обычной речи не трогается",
      texts(speech.drop_hallucinations([seg("включи субтитры пожалуйста")])),
      ["включи субтитры пожалуйста"])

print()
print("зацикливание схлопывается, живой повтор — нет")
check("«снова» восемь раз подряд -> одно",
      texts(speech.drop_hallucinations([seg("и снова, снова, снова, снова, снова, снова, снова, снова.")])),
      ["и снова,"])
check("«нет, нет, нет» остаётся как сказано",
      texts(speech.drop_hallucinations([seg("нет, нет, нет")])), ["нет, нет, нет"])

print()
print("сегмент, в котором Whisper сам не уверен, выкидывается")
check("no_speech высокий и logprob низкий",
      speech.drop_hallucinations([seg("какой-то текст", no_speech_prob=0.9, avg_logprob=-1.5)]), [])
check("уверенный сегмент остаётся",
      len(speech.drop_hallucinations([seg("какой-то текст", no_speech_prob=0.9, avg_logprob=-0.3)])), 1)

print()
print("провалы: речь есть, слов нет")
spoken = [seg("one two three", start=0.0), seg("four five", start=40.0)]
check("дыра внутри речи находится", speech.speech_holes([(0.0, 42.0)], spoken), [(2.0, 39.4)])
check("короткие паузы между словами — не провал",
      speech.speech_holes([(0.0, 2.0)], spoken), [])
check("тишина без речи — не провал (эталон 7520d387)",
      speech.speech_holes([], spoken), [])
check("сегмент без слов покрывает своё время",
      speech.speech_holes([(0.0, 10.0)], [{"start": 0.0, "end": 10.0, "text": "x", "words": []}]), [])

print()
print("язык: голосование по кускам речи")


class VoteModel:
    """Первый кусок «неуверенно en», остальные — уверенно ru."""

    def __init__(self):
        self.calls = 0

    def detect_language(self, audio):
        self.calls += 1
        probs = [("en", 0.55), ("ru", 0.45)] if self.calls == 1 else [("ru", 0.95), ("en", 0.05)]
        return probs[0][0], probs[0][1], probs


saved_spans = speech._speech_spans
try:
    speech._speech_spans = lambda audio: [(0.0, 100.0)]
    model = VoteModel()
    lang, conf = speech._vote_language(model, np.zeros(100 * 16000, dtype=np.float32))
    check("решает большинство кусков, а не первый", lang, "ru")
    check("кусков не больше LANGUAGE_VOTE_PIECES", model.calls, speech.LANGUAGE_VOTE_PIECES)
    check("уверенность — средняя по кускам", round(conf, 3), round((0.45 + 0.95 * 2) / 3, 3))
    speech._speech_spans = lambda audio: []
    check("без речи — языка нет", speech._vote_language(VoteModel(), np.zeros(16000)), (None, 0.0))

    class SureModel:
        calls = 0

        def detect_language(self, audio):
            SureModel.calls += 1
            return "en", 0.99, [("en", 0.99), ("ru", 0.01)]

    speech._speech_spans = lambda audio: [(0.0, 100.0)]
    lang, conf = speech._vote_language(SureModel(), np.zeros(100 * 16000, dtype=np.float32))
    check("два уверенных согласных куска — третий не нужен (кусок ~0.55 с)",
          (lang, SureModel.calls), ("en", 2))
finally:
    speech._speech_spans = saved_spans

print()
print("get_speech_segments: язык не задан -> голосование, и он же уходит в Whisper")


class _Word(SimpleNamespace):
    pass


def raw_segment(text, start, no_speech=0.0, logprob=-0.2):
    ws = [_Word(word=" " + w, start=start + i * 0.5, end=start + i * 0.5 + 0.4, probability=0.9)
          for i, w in enumerate(text.split())]
    return SimpleNamespace(start=ws[0].start, end=ws[-1].end, text=" " + text, words=ws,
                           no_speech_prob=no_speech, avg_logprob=logprob)


class FakeWhisper:
    def __init__(self, main, repair):
        self.main, self.repair = main, repair
        self.calls = []

    def detect_language(self, audio):
        return "en", 0.99, [("en", 0.99), ("ru", 0.01)]

    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        if isinstance(audio, str):
            return iter(self.main), SimpleNamespace(language=kw.get("language"))
        return iter(self.repair), SimpleNamespace(language=kw.get("language"))


def run_asr(model, spans, language=None):
    saved = (speech.is_available, speech._get_model, speech._extract_audio,
             speech._get_batched, speech._load_audio, speech._speech_spans)
    speech.is_available = lambda: True
    speech._get_model = lambda *a, **kw: model
    speech._extract_audio = lambda *a, **kw: "x.wav"
    speech._get_batched = lambda m: None
    speech._load_audio = lambda path: np.zeros(60 * 16000, dtype=np.float32)
    speech._speech_spans = lambda audio: spans
    try:
        return speech.get_speech_segments("buffer.mp4", "small", language, None,
                                          window=(10.0, 70.0), with_confidence=True)
    finally:
        (speech.is_available, speech._get_model, speech._extract_audio,
         speech._get_batched, speech._load_audio, speech._speech_spans) = saved


main = [raw_segment("sort of you know straw on the seat", 0.0),
        raw_segment("Субтитры сделал DimaTorzok", 13.0)]
repair = [raw_segment("which means they take me to the river", 1.0)]  # время — от начала куска
model = FakeWhisper(main, repair)
segments, lang, conf = run_asr(model, spans=[(0.0, 30.0)])
check("язык определён голосованием", (lang, conf), ("en", 0.99))
check("Whisper получил этот язык, а не None", model.calls[0].get("language"), "en")
check("русской подсказки для английского нет", model.calls[0].get("initial_prompt"), None)
check("галлюцинация вырезана", any("DimaTorzok" in s["text"] for s in segments), False)
check("провал переразобран отдельно, последовательно", len(model.calls), 2)
check("повтор — с тем же языком и нулевой температурой",
      (model.calls[1]["language"], model.calls[1]["temperature"]), ("en", speech.ASR_TEMPERATURE))
check("повтор — без подсказки (с ней модель повторяет подсказку вместо речи)",
      model.calls[1].get("initial_prompt"), None)
check("найденное в провале вставлено", any("river" in s["text"] for s in segments), True)
starts = [s["start"] for s in segments]
check("сегменты по порядку и в координатах буфера (сдвиг окна 10 с)",
      (starts == sorted(starts), segments[0]["start"]), (True, 10.0))
check("служебные оценки Whisper наружу не уходят",
      sorted(segments[0].keys()), ["end", "start", "text", "words"])

model = FakeWhisper(main[:1], [])
segments, lang, conf = run_asr(model, spans=[(0.0, 3.0)], language="ru")
check("явный язык не переопределяется и уверенность 1.0", (lang, conf), ("ru", 1.0))
check("при явном ru подсказка последовательного режима на месте",
      model.calls[0].get("initial_prompt") is not None, True)
check("без провалов повторного разбора нет", len(model.calls), 1)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
