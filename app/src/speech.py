"""Optional local ASR (faster-whisper) used to cut on phrase boundaries.

Everything here degrades gracefully: if faster-whisper isn't installed or the
transcription fails, callers get an empty list and fall back to silence-based
cutting. Nothing in the pipeline hard-depends on this module.
"""
import argparse
import csv
import glob
import os
import re
import subprocess
import textwrap
import threading

import progress
from config import FFMPEG


class ASRInferenceError(RuntimeError):
    """The ASR runtime failed; callers that require media features can reject it."""

    def __init__(self, error):
        self.original_error_type = type(error).__name__
        super().__init__(f"ASR inference failed ({self.original_error_type})")

_model_cache = {}
_model_lock = threading.Lock()

# Cached result of the CUDA probe below — None means "not checked yet",
# True/False is the answer for the rest of this process. A process only has
# one GPU situation for its whole lifetime, so there is nothing to re-probe.
_gpu_status = None


def is_available():
    """True if faster-whisper can be imported."""
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


_dll_dirs_added = False


def _add_nvidia_dll_dirs():
    """Puts pip-installed nvidia-cublas-cu12/nvidia-cudnn-cu12 (see
    requirements-asr-gpu.txt) where the Windows loader will actually find
    them — having the wheels on disk is not enough by itself.

    Measured on this machine (RTX 3050 Ti, no system-wide CUDA Toolkit):
    `os.add_dll_directory()` alone did NOT make GPU transcription work —
    that call only affects explicit LoadLibraryEx calls, and CTranslate2's
    own dependency on these DLLs resolves through implicit load-time
    linking at process start, which only ever consults PATH. Prepending
    each package's bin/ directory to PATH, in addition to
    add_dll_directory (harmless, and covers callers that do use explicit
    loading), is what actually worked.

    A no-op — not an error — if the packages aren't installed: a full
    system-wide CUDA Toolkit install (or no GPU at all) is equally valid,
    and this only exists to cover the pip-only path.
    """
    global _dll_dirs_added
    if _dll_dirs_added:
        return
    _dll_dirs_added = True
    try:
        import nvidia
        # `nvidia` is a namespace package (PEP 420, no __init__.py) — each
        # nvidia-*-cuXX wheel (cublas, cudnn, ...) contributes its own
        # subdirectory under it with no single file to anchor on. __file__
        # is None for exactly this reason; __path__ is the one attribute
        # namespace packages still expose, and lists every contributing
        # directory (normally just one: site-packages/nvidia itself).
        for site_dir in nvidia.__path__:
            for bin_dir in glob.glob(os.path.join(site_dir, "*", "bin")):
                if bin_dir not in os.environ.get("PATH", ""):
                    os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
                try:
                    os.add_dll_directory(bin_dir)
                except (AttributeError, OSError):
                    pass  # add_dll_directory is Windows/Python 3.8+ only; PATH alone still helps
    except Exception:
        pass


def _gpu_available():
    """True if CTranslate2 (the engine under faster-whisper) has a CUDA
    runtime it can actually use — not just "an NVIDIA GPU is present".

    `WhisperModel(..., device="auto")` used to be the obvious way to ask for
    this, but it throws (a missing cublas DLL) on a machine that has an
    NVIDIA GPU but no full CUDA runtime installed, instead of falling back —
    that crash is exactly why device was hardcoded to "cpu" before this.
    `ctranslate2.get_cuda_device_count()` asks the same underlying runtime
    without loading a model, so the same failure mode surfaces here too;
    the try/except is what actually makes this call safe to make, not the
    specific function chosen.
    """
    global _gpu_status
    if _gpu_status is None:
        # Escape hatch: force CPU without touching code, e.g. while
        # diagnosing whether the GPU path is the cause of a slowdown.
        if os.environ.get("PEAKCLIP_ASR_DEVICE", "").lower() == "cpu":
            _gpu_status = False
            return _gpu_status
        _add_nvidia_dll_dirs()
        try:
            import ctranslate2
            _gpu_status = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            _gpu_status = False
    return _gpu_status


def _get_model(model_size="base", compute_type=None, device=None):
    """Load (once per process) and cache the Whisper model.

    `device` defaults to CUDA when a working runtime was detected (see
    _gpu_available), CPU otherwise; `compute_type` defaults to float16 on
    GPU (fast, and accurate enough — Whisper's own paper uses fp16) and
    int8 on CPU (needed there for speed, per the original comment this
    replaces). Passing either explicitly always wins over the default.

    Loading itself is wrapped in a fallback: a working CUDA runtime doesn't
    guarantee the load succeeds (e.g. too little VRAM for this model size on
    a small GPU) — same principle as the module-level docstring: nothing
    here should be able to take the whole pipeline down over a GPU problem.
    """
    if device is None:
        device = "cuda" if _gpu_available() else "cpu"
    elif device == "cuda":
        # _gpu_available() is what normally triggers this, but an explicit
        # device="cuda" bypasses that call entirely — without this, a caller
        # that passes device explicitly would hit the missing-cuBLAS-DLL
        # failure this same file works around elsewhere, for no reason.
        _add_nvidia_dll_dirs()
    if compute_type is None:
        compute_type = "float16" if device == "cuda" else "int8"

    key = (model_size, device, compute_type)
    if key in _model_cache:
        return _model_cache[key]
    # Модель может грузиться фоном (preload), пока первый клип уже просит её:
    # второй вызов ждёт первый, а не грузит вторую копию в ту же видеопамять.
    with _model_lock:
        if key in _model_cache:
            return _model_cache[key]
        return _load_model(key, model_size, device, compute_type)


def preload(model_size):
    """Загрузить модель фоном, пока качается первый буфер.

    Модель живёт в памяти процесса, а воркер запускает каждую задачу в новом
    процессе, поэтому загрузка — 33 с на RTX 3050 Ti — доставалась каждому
    прогону и стояла на критическом пути первого клипа. Сбой здесь молчаливый:
    настоящий вызов повторит загрузку и сам покажет ошибку там, где она важна.
    """
    try:
        _get_model(model_size)
    except Exception as e:
        print(f"  (ASR model preload failed: {e})")


def _load_model(key, model_size, device, compute_type):
    from faster_whisper import WhisperModel
    print(f"Loading ASR model '{model_size}' on {device} ({compute_type}, "
          f"first run downloads it)...")
    try:
        model = WhisperModel(model_size, device=device, compute_type=compute_type)
        if device == "cuda":
            _smoke_test(model)
    except Exception as e:
        if device != "cuda":
            raise
        # Measured on real hardware, not assumed: creating WhisperModel(device="cuda")
        # succeeds even when cuBLAS is missing — the "cublas64_12.dll is not
        # found" error only surfaces on the FIRST real transcribe() call. Left
        # uncaught here, that exception would reach get_speech_segments' own
        # try/except and read as "no ASR at all for this clip" (silence-based
        # cutting instead), not "retried on CPU" — a functionality regression,
        # not just a missed speedup. _smoke_test forces that failure to show up
        # here, at load time, where it can still be recovered from.
        print(f"  GPU unusable ({e}); falling back to CPU for the rest of this run.")
        global _gpu_status
        _gpu_status = False   # stop retrying the GPU on every later clip/model size
        cpu_key = (model_size, "cpu", "int8")
        model = _model_cache.get(cpu_key) or WhisperModel(model_size, device="cpu", compute_type="int8")
        _model_cache[cpu_key] = model
    _model_cache[key] = model
    return model


def _smoke_test(model):
    """Actually runs a short clip through the model — the only way to catch a
    missing cuBLAS runtime (see the comment in _get_model above). Creating the
    WhisperModel object succeeds regardless; the failure only surfaces on the
    first real encode, which happens inside transcribe(), not __init__.

    1 second of silence is enough to exercise the encoder and negligible next
    to model load time, so this only costs anything once per process, on the
    one path (CUDA) that actually needs the check.
    """
    import numpy as np
    silence = np.zeros(16000, dtype=np.float32)  # 1s @ 16kHz, what Whisper expects
    segments, _ = model.transcribe(silence, vad_filter=False, condition_on_previous_text=False)
    list(segments)  # transcribe() is lazy — force the encode to actually run


# --- Step 1: audio preprocessing before ASR -----------------------------------
#
# Presets, not raw ffmpeg strings on a call site: the whole point of Step 1 is
# to A/B these against the bench, and a preset name is one thing to compare,
# not a filter graph someone has to eyeball for differences.
#
# "raw" (None) is what the production pipeline still uses — nothing here is
# wired into cutter.py yet. Preprocessing only stops being a guess once it is
# measured against reviewed bench/asr/*.txt references (see bench() below);
# until then it lives here as something to test, not something that's live.
AUDIO_FILTER_PRESETS = {
    # Cut sub-speech rumble, microphone handling noise, street traffic, and wind
    # (up to 120 Hz, safe for voice fundamentals), then even out loudness so
    # quiet dialogue under a louder background isn't sitting near the noise floor.
    "clean": "highpass=f=120,dynaudnorm",
    # Adds spectral denoising ahead of normalization. Kept separate from
    # "clean" on purpose: aggressive denoising is a known way to smear
    # consonants and HURT recognition rather than help it, so it needs its
    # own bench comparison rather than riding along with the safer levers.
    "clean+denoise": "highpass=f=120,afftdn,dynaudnorm",
}


def build_audio_filter(preset):
    """ffmpeg -af string for a named preprocessing preset, or None for "raw"
    (no filter — today's production behaviour). Raises ValueError on a name
    that isn't one of AUDIO_FILTER_PRESETS or "raw"/None.
    """
    if preset in (None, "raw"):
        return None
    if preset not in AUDIO_FILTER_PRESETS:
        raise ValueError(f"Unknown audio filter preset: {preset!r} "
                         f"(choices: raw, {', '.join(AUDIO_FILTER_PRESETS)})")
    return AUDIO_FILTER_PRESETS[preset]


def _extract_audio(video_path, wav_path, audio_filter=None, start=None, duration=None):
    """16kHz mono wav — what Whisper wants, and fast to decode.

    `audio_filter` is an ffmpeg -af string (see build_audio_filter) applied
    before Whisper ever sees the audio, e.g. loudness normalization or a
    high-pass to strip non-speech rumble.

    `start`/`duration` cut a window out of a longer file. The seek is an INPUT
    option (-ss before -i, length via -t), the same convention the rest of the
    project uses: that rebases the extracted audio to zero, so the caller adds
    `start` back to every timestamp instead of Whisper's numbers silently
    meaning two different things depending on whether a window was asked for.
    """
    cmd = [FFMPEG, "-y"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", video_path]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000"]
    if audio_filter:
        cmd += ["-af", audio_filter]
    cmd.append(wav_path)
    progress.run_cancellable(cmd, capture_output=True, check=True)
    return wav_path


# --- Повторяемость распознавания ----------------------------------------------
#
# По умолчанию faster-whisper декодирует лестницей температур 0.0…1.0: если
# отрезок не проходит по порогам logprob и compression_ratio, он переразбирается
# заново с температурой выше нуля. Температура выше нуля — это СЭМПЛИРОВАНИЕ,
# то есть бросок костей, а значит один и тот же VOD с одними параметрами даёт
# разные клипы. Замерено на буфере 130 с: границы одного и того же клипа
# разъезжались между прогонами на 300 мс в медиане и до 3.4 с в худшем случае.
#
# Это не косметика. Вся приёмка проекта построена на сравнении «до и после»; при
# таком разбросе замер по одному прогону показывает улучшение или регресс,
# которых нет. На этом уже споткнулись внутри A5: расхождение границ списали на
# новое окно ASR, а оно оказалось собственным шумом старого кода.
#
# Зерно ctranslate2 не помогает — проверено, разброс остался (3.3 с против
# 2.0 с). Помогает отказ от лестницы, но у неё есть работа: вытаскивать модель
# из зацикливания на трудном звуке. Поэтому вместо неё поставлен ДЕТЕРМИНИРОВАННЫЙ
# способ разорвать цикл — штраф за повтор правит логиты внутри жадного поиска и
# костей не бросает.
#
# Замер на четырёх клипах эталона, расхождение с моделью medium как независимым
# мнением (не истина, но и не наша же собственная ошибка):
#
#   клип           было   t=0    rp=1.05
#   talkshow       0.67   0.67   0.25
#   talk_guests    0.28   0.28   0.28
#   talk_closeup   0.33   0.33   0.33
#   gaming*        2.00   3.25   1.88
#
#   * на этом клипе medium сама выдала обратно текст подсказки, так что её
#     мнение там ничего не стоит; строка оставлена ради полноты.
#
# 1.05 — единственное значение, которое не хуже прежнего НИ НА ОДНОМ клипе
# (правило приёмки эталона). Более крупные штрафы 1.1…1.2 выигрывают на одних
# клипах и проигрывают на других.
#
# Побочный выигрыш, ради которого это не делалось: прогон буфера 130 с ускорился
# с 12–17 с до 5.2 с. Лестница дорога сама по себе — она переразбирает отрезок
# до шести раз.
ASR_TEMPERATURE = 0
ASR_REPETITION_PENALTY = 1.05

# --- Батчевый режим -----------------------------------------------------------
#
# Обычный transcribe отдаёт модели куски речи ПО ОЧЕРЕДИ: закончил тридцать
# секунд — взял следующие. Видеокарта при этом почти простаивает. Батчевый
# конвейер складывает куски в пачку и считает их одним заходом — та же модель,
# те же веса, меняется только то, что железо занято делом. Замерено на буфере
# 130 с: 5.89 с против 1.77 с, то есть 3.3x, повторяемость сохраняется.
#
# ГЛАВНОЕ, что нельзя потерять при правках: в батчевом режиме НЕЛЬЗЯ подавать
# initial_prompt. Подсказка прилипает к каждому куску отдельно и съедает речь —
# на размеченном человеком эталоне модель выдала один сегмент 9.9..13.4 вместо
# всей записи, потеряв 15 слов из 23 (WER 0.65 против 0.04 без подсказки).
#
# И симметрично: из ПОСЛЕДОВАТЕЛЬНОГО режима подсказку убирать нельзя. Там она
# держит модель от выдумок на трудном звуке, и без неё WER на игровом клипе
# 7.09 против 1.27 — 67 вставленных слов, которых никто не говорил.
#
# Точность против размеченного человеком черновика:
#
#   клип         посл.+подсказка   посл. без подсказки   батч без подсказки
#   talkshow           0.30               0.04                 0.04
#   gaming             1.27               7.09                 1.45
#
# На talkshow батч лучше в семь раз. На gaming обе цифры больше единицы, то
# есть текст неверен в любом случае — там метрика уже ничего не различает, и
# разница 1.27 против 1.45 не значит ничего. Доля латиницы, ради которой
# подсказка изначально и появилась, на всех шести клипах нулевая в любом
# варианте: язык и так задан явно через language="ru".
ASR_BATCH_SIZE = 8

_batched_cache = {}
_batched_available = None    # None — ещё не пробовали, False — не вышло


def _get_batched(model):
    """Батчевый конвейер поверх уже загруженной модели, или None.

    Только на GPU: ускорение мерялось там, и весь смысл батча — занять
    параллельное железо. На CPU выигрыш не проверялся, а включать непроверенное
    в путь, который решает границы клипов, — ровно тот способ получить регрессию,
    из-за которого в этом файле уже есть post-mortem.

    Недоступность батча (старая faster-whisper, нехватка памяти) — не ошибка:
    распознавание продолжается последовательно, как раньше.
    """
    global _batched_available
    if _batched_available is False or not _gpu_available():
        return None
    key = id(model)
    if key not in _batched_cache:
        try:
            from faster_whisper import BatchedInferencePipeline
            _batched_cache[key] = BatchedInferencePipeline(model=model)
            _batched_available = True
        except Exception as e:
            print(f"  Batched ASR unavailable ({e}); transcribing sequentially.")
            _batched_available = False
            return None
    return _batched_cache[key]


# --- Язык речи ------------------------------------------------------------------
#
# До 2026-10-04 язык по умолчанию был жёстко "ru" (умолчание API), и английское
# интервью распознавалось как русское: Whisper то писал по-английски, то
# переводил на русский посреди клипа, то выдавал «Субтитры сделал DimaTorzok»
# и терял целые 30-секундные куски. Теперь язык определяется сам.
#
# Встроенное определение faster-whisper не годится как есть: оно смотрит на
# первые 30 с и останавливается на первом куске, где уверено больше 0.5, —
# одна игровая заставка в начале решает за весь прогон. Здесь голосуют до трёх
# кусков РЕЧИ (после VAD), вероятности усредняются по всем языкам.
#
# Замер на 60 готовых клипах (EN-интервью, RU YouTube, RU Twitch с игрой и IRL):
# язык верный на всех. Самый слабый случай — клип в 5 с речи (ru, 0.31), отсюда
# порог закрепления: ниже него язык берётся только для этого клипа, а на весь
# прогон закрепляется по следующему, где речи больше (см. cutter).
LANGUAGE_VOTE_PIECES = 3
LANGUAGE_PIN_MIN = 0.6
_SAMPLE_RATE = 16000


def _load_audio(wav_path):
    """16 кГц моно как numpy, или None — голосование и починка тогда молча
    пропускаются, а распознавание идёт как раньше."""
    try:
        from faster_whisper.audio import decode_audio
        return decode_audio(wav_path, sampling_rate=_SAMPLE_RATE)
    except Exception:
        return None


def _speech_spans(audio):
    """Участки речи по Silero VAD (тот же, что внутри faster-whisper), в секундах."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    return [(t["start"] / _SAMPLE_RATE, t["end"] / _SAMPLE_RATE)
            for t in get_speech_timestamps(audio, VadOptions())]


def _vote_language(model, audio):
    """(язык, уверенность) по нескольким кускам речи или (None, 0.0)."""
    import numpy as np
    spans = _speech_spans(audio)
    if not spans:
        return None, 0.0
    speech_audio = np.concatenate([audio[int(s * _SAMPLE_RATE):int(e * _SAMPLE_RATE)]
                                   for s, e in spans])
    piece = 30 * _SAMPLE_RATE
    pieces = [speech_audio[i:i + piece] for i in range(0, len(speech_audio), piece)]
    pieces = pieces[:LANGUAGE_VOTE_PIECES]
    # Огрызок в секунду-две голосует наравне с полным куском и тянет вниз —
    # его не считаем, если есть из чего выбрать.
    pieces = [p for p in pieces if len(p) >= 3 * _SAMPLE_RATE] or pieces[:1]
    # Кусок стоит ~0.55 с (энкодер large-v3-turbo на RTX 3050 Ti). Если первые
    # два уверенно согласны, третий уже ничего не решит.
    sums, tops = {}, []
    for p in pieces:
        lang, prob, all_probs = model.detect_language(audio=p)
        tops.append((lang, prob))
        for code, pr in all_probs:
            sums[code] = sums.get(code, 0.0) + pr
        if len(tops) == 2 and tops[0][0] == tops[1][0] and min(tops[0][1], tops[1][1]) >= 0.9:
            break
    if not sums:
        return None, 0.0
    best = max(sums, key=sums.get)
    return best, sums[best] / len(tops)


# --- Галлюцинации Whisper -------------------------------------------------------
#
# Whisper учили в том числе на русских видео YouTube с любительскими субтитрами,
# и подпись из их конца («Субтитры сделал DimaTorzok», «Редактор субтитров
# А.Синецкая») модель выдаёт там, где не понимает звук. Прогон af7dc2b3: такая
# строка стала и субтитрами, и названием двух клипов.
#
# Два списка, потому что цена ошибки разная:
#   * ПОДПИСИ — никто их вслух не произносит, вырезаются где угодно в тексте
#     (в пакетном режиме сегмент длиной ~30 с, рядом бывает настоящая речь);
#   * ОБЩИЕ ФРАЗЫ («спасибо за просмотр», «подписывайтесь на канал») стример
#     может сказать и сам, поэтому сегмент выкидывается, только если кроме них
#     в нём ничего нет.
# Сравнение — после нормализации (нижний регистр, ё→е, без знаков).
_HALLUCINATION_SIGNATURES = [re.compile(p) for p in (
    r"dima ?torzok",
    # Эхо собственной подсказки последовательного режима (initial_prompt ниже):
    # на трудном звуке модель повторяет её вместо речи.
    r"продолжай на русском языке",
    r"это запись трансляции,? ?стрим",
    r"субтитр\w* (?:сделал|делал|создал|создавал|подготовил|добавил|"
    r"предоставил|выполнил|редактировал)\w*(?: \w+){0,2}",
    r"(?:добавил|сделал|создал|подготовил)\w* субтитр\w*(?: \w+){0,2}",
    r"(?:редактор|корректор|автор)\w* субтитр\w*(?: \w+){0,2}",
    r"\bкорректор (?:\w )?\w+",
    r"subtitles by (?:the )?amara ?org(?: community)?",
    r"amara ?org",
)]
_HALLUCINATION_PHRASES = [re.compile(p) for p in (
    r"продолжение следует",
    r"спасибо за просмотр\w*",
    r"подписывайтесь на (?:мой |наш )?канал\w*",
    r"подписывайся на (?:мой |наш )?канал\w*",
    r"ставьте лайки?",
    r"до новых встреч",
    r"thanks? (?:you )?for watching",
    r"please subscribe",
    r"like and subscribe",
    r"subscribe to (?:my|the|our) channel",
)]
# Стандартный порог самого Whisper: «тишина, и текст ей не верен».
_NO_SPEECH_MAX = 0.6
_LOGPROB_MIN = -1.0
# Пять одинаковых слов подряд — зацикливание («снова, снова, снова…» в клипе 8
# прогона af7dc2b3), а не речь: живое «нет, нет, нет» короче.
_LOOP_RUN = 5
_NORM_SPLIT = re.compile(r"[^\w]+", re.UNICODE)


def _norm_word(word):
    return _NORM_SPLIT.sub(" ", word.lower().replace("ё", "е")).strip()


def _is_unsure(seg):
    return (seg.get("no_speech_prob", 0.0) > _NO_SPEECH_MAX
            and seg.get("avg_logprob", 0.0) < _LOGPROB_MIN)


def _clean_words(words):
    """Слова без подписей-галлюцинаций и без зацикливаний."""
    normed = [_norm_word(w["word"]) for w in words]
    joined, spans, pos = [], [], 0
    for n in normed:
        spans.append((pos, pos + len(n)))
        joined.append(n)
        pos += len(n) + 1
    text = " ".join(joined)
    drop = set()
    for pattern in _HALLUCINATION_SIGNATURES:
        for m in pattern.finditer(text):
            drop.update(i for i, (a, b) in enumerate(spans)
                        if a < m.end() and b > m.start())
    kept = [(w, n) for i, (w, n) in enumerate(zip(words, normed)) if i not in drop]

    out, i = [], 0
    while i < len(kept):
        j = i
        while j + 1 < len(kept) and kept[j + 1][1] and kept[j + 1][1] == kept[i][1]:
            j += 1
        out.extend([kept[i][0]] if j - i + 1 >= _LOOP_RUN else [w for w, _n in kept[i:j + 1]])
        i = j + 1
    return out


def drop_hallucinations(segments):
    """Сегменты без известных галлюцинаций Whisper (см. списки выше).

    Сегменты — словари get_speech_segments; служебные `no_speech_prob` и
    `avg_logprob`, если есть, учитываются. Сегмент без слов проверяется по
    тексту целиком.
    """
    clean = []
    for seg in segments:
        if _is_unsure(seg):
            continue
        words = seg.get("words") or []
        if words:
            kept = _clean_words(words)
            if not any(_norm_word(w["word"]) for w in kept):
                continue
            if len(kept) != len(words):
                seg = {**seg, "words": kept,
                       "text": " ".join(w["word"] for w in kept),
                       "start": kept[0]["start"], "end": kept[-1]["end"]}
        rest = _norm_word(seg.get("text", ""))
        if any(p.search(rest) for p in _HALLUCINATION_SIGNATURES):
            continue
        for p in _HALLUCINATION_PHRASES:
            rest = p.sub(" ", rest)
        if not rest.strip():
            continue
        clean.append(seg)
    return clean


# --- Страховка от провала куска --------------------------------------------------
#
# Пакетный режим режет звук на куски ~30 с и разбирает каждый отдельно. Если
# кусок «провалился» (галлюцинация, зацикливание, пустой ответ), теряется весь
# кусок — в субтитрах это дыра, после которой текста больше нет. Где это
# случится, зависит от того, как легли границы кусков, и чаще всего — от
# неверного языка (af7dc2b3, клип 7: 27.8 с речи из 36 с без единого слова).
#
# Проверка: участки, где VAD слышит речь, а слов нет дольше GAP_REPAIR_MIN,
# переразбираются отдельно последовательным режимом с тем же языком и той же
# нулевой температурой — повторяемость прогона не страдает. Лестница
# температур сюда не взята сознательно (см. ASR_TEMPERATURE).
#
# БЕЗ initial_prompt — замер, а не вкус. Игровой клип ravshan 1-48-15, провал
# 0-19 с при верном языке ru:
#   последовательный + подсказка   «Продолжай на русском языке.» ×9 — эхо подсказки
#   последовательный без подсказки «Танцуй, Пантера! Всё, всё, всё, Пантера!» — речь
#   пакетный на том же куске       «Субтитры делал DimaTorzok»
# Лестница температур дала тот же текст, что и без неё. На соседнем провале
# 26-33 с все варианты выдали подпись-галлюцинацию — она отфильтровывается, и
# дыра честно остаётся дырой.
#
# Настоящие паузы не трогаются: на эталоне 7520d387 в дырах по 12-28 с VAD
# слышит 0-4 с речи — там шум мотора, и субтитров там быть не должно.
GAP_REPAIR_MIN = 4.0
GAP_REPAIR_MAX_HOLES = 5
_WORD_PAD = 0.6


def _covered(segments):
    spans = []
    for seg in segments:
        words = seg.get("words") or []
        if words:
            spans += [(w["start"] - _WORD_PAD, w["end"] + _WORD_PAD) for w in words]
        else:
            spans.append((seg["start"], seg["end"]))
    spans.sort()
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def speech_holes(speech_spans, segments, min_len=GAP_REPAIR_MIN):
    """Участки речи по VAD, не покрытые ни одним словом, длиной от `min_len` с."""
    covered = _covered(segments)
    holes = []
    for a, b in speech_spans:
        cursor = a
        for c0, c1 in covered:
            if c1 <= cursor or c0 >= b:
                continue
            if c0 > cursor:
                holes.append((cursor, c0))
            cursor = max(cursor, c1)
        if cursor < b:
            holes.append((cursor, b))
    merged = []
    for a, b in holes:
        if merged and a - merged[-1][1] < 1.0:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return [(a, b) for a, b in merged if b - a >= min_len]


def _segment_dicts(raw_segments, offset=0.0):
    # Whisper отдаёт фразы генератором и считает их по мере выдачи. Между
    # фразами — проверка отмены: на процессоре распознавание клипа идёт
    # минутами, и раньше «Остановить» ждало его конца (ffmpeg наблюдатель
    # прогона гасит сам, а распознавание идёт внутри процесса).
    import progress
    out = []
    for s in raw_segments:
        progress.check_cancelled()
        out.append({
            "start": s.start + offset,
            "end": s.end + offset,
            "text": s.text.strip(),
            "words": [{"word": w.word.strip(), "start": w.start + offset,
                       "end": w.end + offset, "probability": w.probability}
                      for w in (getattr(s, "words", None) or [])],
            "no_speech_prob": getattr(s, "no_speech_prob", 0.0),
            "avg_logprob": getattr(s, "avg_logprob", 0.0),
        })
    progress.check_cancelled()
    return out


def _repair_holes(model, audio, segments, language):
    """Переразбирает провалы (см. speech_holes) и вставляет найденные слова."""
    holes = speech_holes(_speech_spans(audio), segments)[:GAP_REPAIR_MAX_HOLES]
    if not holes:
        return segments
    duration = len(audio) / _SAMPLE_RATE
    added = []
    for h0, h1 in holes:
        progress.check_cancelled()
        a, b = max(0.0, h0 - 0.5), min(duration, h1 + 0.5)
        raw, _info = model.transcribe(
            audio[int(a * _SAMPLE_RATE):int(b * _SAMPLE_RATE)],
            language=language, vad_filter=False, word_timestamps=True,
            temperature=ASR_TEMPERATURE, repetition_penalty=ASR_REPETITION_PENALTY,
            condition_on_previous_text=False, initial_prompt=None)
        found = []
        for seg in drop_hallucinations(_segment_dicts(raw, offset=a)):
            words = [w for w in seg["words"] if h0 - 0.3 <= w["start"] and w["end"] <= h1 + 0.3]
            if words:
                found.append({**seg, "words": words,
                              "text": " ".join(w["word"] for w in words),
                              "start": words[0]["start"], "end": words[-1]["end"]})
        n = sum(len(s["words"]) for s in found)
        print(f"  ASR: провал {h0:.1f}-{h1:.1f} с (речь есть, слов нет) — "
              + (f"восстановлено слов: {n}." if n else "распознать не удалось."))
        added += found
    return sorted(segments + added, key=lambda s: s["start"])


def get_speech_segments(video_path, model_size="large-v3-turbo", language=None, audio_filter=None,
                        window=None, with_confidence=False, raise_on_error=False):
    """Transcribe a buffer. Returns (segments, detected_language), or
    (segments, detected_language, confidence) with `with_confidence=True`.

    `segments` is a list of dicts with start, end, text, and words in
    buffer-relative seconds. `detected_language` is what Whisper actually used
    for this call — either `language` echoed back (confidence 1.0), or the
    vote of _vote_language when `language` was None. Callers doing several
    clips from the same VOD should pin the first confident detection (see
    LANGUAGE_PIN_MIN) and pass it in for the rest.

    Known Whisper hallucinations are dropped (drop_hallucinations), and speech
    the batch lost is re-recognised (_repair_holes) before anything returns.

    `window` is an optional (start, end) pair in those SAME buffer-relative
    seconds, limiting what Whisper actually listens to. The buffer is
    deliberately wider than the clip — it carries pre-roll and post-roll so the
    boundaries have room to move — and transcribing all of it produces words
    nobody reads: boundaries move outward by at most snap_to_phrases'
    max_extend, and subtitles only ever cover the clip itself. Timestamps come
    back buffer-relative either way, so a caller cannot tell the difference
    except in how long it took.

    By default, returns ([], None) on failure so cutting can fall back. Set
    `raise_on_error` when an empty transcript must mean actual silence, not a
    failed model invocation.
    """
    def result(segments, lang, confidence):
        return (segments, lang, confidence) if with_confidence else (segments, lang)

    progress.check_cancelled()
    if not is_available():
        return result([], None, 0.0)

    # Окно, у которого конец не позже начала, — это не «пустой запрос», а
    # испорченный: отдать по нему пустой транскрипт значило бы превратить
    # ошибку вызывающего в тихую нарезку по паузам. Разбирается весь буфер,
    # как раньше: медленно, зато предсказуемо.
    offset, duration = 0.0, None
    if window is not None:
        start, end = window
        if end is not None and float(end) > max(0.0, float(start)):
            offset = max(0.0, float(start))
            duration = float(end) - offset

    wav_path = f"{os.path.splitext(video_path)[0]}_asr.wav"
    try:
        _extract_audio(video_path, wav_path, audio_filter,
                       start=offset if duration is not None else None,
                       duration=duration)
        progress.check_cancelled()
        model = _get_model(model_size)
        progress.check_cancelled()
        audio = _load_audio(wav_path)
        progress.check_cancelled()

        confidence = 1.0 if language else 0.0
        if language is None and audio is not None:
            try:
                language, confidence = _vote_language(model, audio)
            except InterruptedError:
                raise
            except Exception as e:
                # Не вышло — Whisper определит сам, как раньше.
                print(f"  Language vote failed ({e}); letting Whisper detect it.")
                language, confidence = None, 0.0

        # Prevent hallucinations (Latin gibberish for Russian speech) by providing
        # a strong prior for conversational Russian.
        initial_prompt = "Продолжай на русском языке. Это запись трансляции, стрим." if language == "ru" else None

        common = dict(
            language=language,
            vad_filter=True,           # skip non-speech, keeps timings tight
            word_timestamps=True,
            # Повторяемость прогона: см. ASR_TEMPERATURE выше. Оба параметра
            # работают только вместе — без штрафа нулевая температура зацикливает
            # модель на трудном звуке, без нулевой температуры штраф ничего не
            # чинит, потому что случайность приходит из лестницы.
            temperature=ASR_TEMPERATURE,
            repetition_penalty=ASR_REPETITION_PENALTY,
        )

        batched = _get_batched(model)
        if batched is not None:
            # Без initial_prompt — и это не забывчивость, а измеренное условие:
            # в батчевом режиме подсказка съедает речь (см. ASR_BATCH_SIZE).
            raw, info = batched.transcribe(
                wav_path, batch_size=ASR_BATCH_SIZE, **common)
        else:
            raw, info = model.transcribe(
                wav_path,
                condition_on_previous_text=False,
                initial_prompt=initial_prompt,
                **common)
        progress.check_cancelled()
        segments = drop_hallucinations(_segment_dicts(raw))
        if language is None:
            language = info.language
            confidence = getattr(info, "language_probability", 0.0) or 0.0

        if audio is not None:
            try:
                segments = _repair_holes(model, audio, segments, language)
            except InterruptedError:
                raise
            except Exception as e:
                # Страховка, не основной путь: её сбой не стоит распознанного.
                print(f"  ASR gap repair skipped ({e}).")

        # Whisper видел вырезанное окно и считает время от его начала. Сдвиг
        # возвращает все отметки в координаты буфера — те же, в которых их
        # ждут границы клипа и субтитры. Пропущенный сдвиг ничего не ломает
        # заметно: клип просто уезжает ровно на `offset` секунд, а субтитры
        # встают не на те слова. Поэтому сдвигаются ОБА уровня — и фразы, и
        # слова внутри них. Служебные оценки Whisper наружу не уходят.
        segments_with_words = [{
            "start": s["start"] + offset,
            "end": s["end"] + offset,
            "text": s["text"],
            "words": [{**w, "start": w["start"] + offset, "end": w["end"] + offset}
                      for w in s["words"]],
        } for s in segments]
        progress.check_cancelled()
        return result(segments_with_words, language, confidence)
    except InterruptedError:
        # Отмена — не «распознавание недоступно»: иначе клип продолжил бы
        # резаться по паузам уже после нажатия «Остановить».
        raise
    except Exception as e:
        print(f"ASR unavailable for this clip ({e}); falling back to silence detection.")
        if raise_on_error:
            raise ASRInferenceError(e) from e
        return result([], None, 0.0)
    finally:
        if os.path.exists(wav_path):
            try:
                os.remove(wav_path)
            except OSError:
                pass


def snap_to_phrases(segments, target_start, target_end, max_extend=8.0):
    """Move clip boundaries outward to the nearest phrase edges.

    Never cut mid-word: if a boundary lands inside a spoken phrase, extend out
    to that phrase's own start/end (bounded by max_extend so one long monologue
    can't blow up the clip).
    """
    if not segments:
        return target_start, target_end

    start, end = target_start, target_end

    for seg in segments:
        # Boundary falls inside this phrase -> back up to where the phrase began.
        if seg["start"] < target_start < seg["end"] and (target_start - seg["start"]) <= max_extend:
            start = seg["start"]
            break

    for seg in segments:
        # Boundary falls inside this phrase -> run on until the phrase finishes.
        if seg["start"] < target_end < seg["end"] and (seg["end"] - target_end) <= max_extend:
            end = seg["end"]
            break

    return start, end


# --- D1: subtitles ------------------------------------------------------------

def _srt_timestamp(seconds):
    """Format seconds as SRT time: HH:MM:SS,mmm."""
    total_ms = max(0, int(round(seconds * 1000)))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    return f"{total_s // 3600:02d}:{total_s % 3600 // 60:02d}:{total_s % 60:02d},{ms:03d}"


def write_srt(segments, clip_start, clip_end, srt_path, line_width=42):
    """Write clip-relative subtitles for the segments inside [clip_start, clip_end].

    Returns the number of subtitle entries written (0 = nothing to write).
    """
    entries = []
    for seg in segments:
        seg_start = seg["start"]
        seg_end = seg["end"]
        text = seg["text"]
        if not text or seg_end <= clip_start or seg_start >= clip_end:
            continue
        start = max(seg_start, clip_start) - clip_start
        end = min(seg_end, clip_end) - clip_start
        if end - start < 0.15:
            continue
        # Keep lines short and at most two of them, so they read on a phone.
        wrapped = textwrap.wrap(text, width=line_width)[:2]
        if wrapped:
            entries.append((start, end, "\n".join(wrapped)))

    if not entries:
        return 0

    with open(srt_path, "w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(entries, 1):
            f.write(f"{i}\n{_srt_timestamp(start)} --> {_srt_timestamp(end)}\n{text}\n\n")
    return len(entries)


# --- D3: auto title -----------------------------------------------------------

_TITLE_TRIM = re.compile(r'^[\s\-–—,.!?:;"\']+|[\s\-–—,.:;"\']+$')

_LEADING_FILLERS = re.compile(
    r'^(?:ну(?:\s+и|\s+да)?|да\s+не|да|нет|и|а|но|так(?:\s+что)?|вот|короче|типа|'
    r'в\s+общем|в\s+принципе|слушай|смотри|прикинь|кстати|потому\s+что|'
    r'если|что|когда|как|то\s+есть|я\s+говорю|он\s+говорит|знаешь|'
    r'просто|ладно)\b[\s,.:;!?-]*', re.IGNORECASE)

_TRAILING_CONNECTORS = re.compile(
    r'[\s,.-]+(?:и|а|но|что|чтобы|если|как|или|даже|потому(?:\s+что)?|когда|'
    r'хотя|хоть|да|не|без|в|на|с|по|к|из|о|об)\b[\s.!?…]*$', re.IGNORECASE)

_TRAILING_CONNECTORS_EN = re.compile(
    r'[\s,.-]+(?:and|or|but|the|a|an|of|to|in|on|at|for|with|from|by|'
    r'if|because|that)\b[\s.!?…]*$', re.IGNORECASE)

_CHAT_STOPWORDS = {
    "ахаха", "ахах", "лол", "kekw", "lul", "xd", "xdd", "omegalul", "rofl", "omg",
    "да", "нет", "не", "же", "он", "она", "они", "мы", "вы", "это", "тут", "там",
    "как", "что", "все", "всё", "еще", "ещё", "уже", "был", "была", "были", "быть",
    "мне", "его", "ее", "её", "их", "на", "в", "с", "по", "за", "к", "из", "до",
    "от", "у", "о", "об", "ну", "и", "а", "но", "так", "вот", "просто"
}


def _clean_fallback_phrase(text):
    """Strip leading filler words, conjunctions, and trailing hanging prepositions."""
    if not text:
        return ""
    text = text.strip()
    for _ in range(4):
        cleaned = _LEADING_FILLERS.sub("", text).strip()
        if cleaned == text:
            break
        text = cleaned

    for _ in range(3):
        cleaned = _TRAILING_CONNECTORS.sub("", text).strip()
        cleaned = _TRAILING_CONNECTORS_EN.sub("", cleaned).strip()
        if cleaned == text:
            break
        text = cleaned

    text = re.sub(r'[\s.,!?:;…\-–—]+$', '', text)
    return text.strip()


def _extract_chat_keywords(chat_messages):
    """Extract top consensus keywords and phrases from chat messages."""
    if not chat_messages:
        return [], []
    words_count = {}
    phrases_count = {}
    for msg in chat_messages:
        txt = msg.get("text", "") if isinstance(msg, dict) else getattr(msg, "text", "")
        txt = txt.strip().lower()
        if not txt:
            continue
        cleaned = re.sub(r'[^\w\s]', ' ', txt)
        tokens = [w for w in cleaned.split() if len(w) >= 3 and w not in _CHAT_STOPWORDS]
        for w in tokens:
            words_count[w] = words_count.get(w, 0) + 1
        for i in range(len(tokens) - 1):
            pair = f"{tokens[i]} {tokens[i+1]}"
            phrases_count[pair] = phrases_count.get(pair, 0) + 1

    top_words = [w for w, c in sorted(words_count.items(), key=lambda x: x[1], reverse=True) if c >= 2]
    top_phrases = [p for p, c in sorted(phrases_count.items(), key=lambda x: x[1], reverse=True) if c >= 2]
    return top_words[:8], top_phrases[:3]


def _pick_fallback_title(segments, punchline_time, max_len=60, chat_messages=None,
                         vod_title=None, used_titles=None):
    """Intelligent fallback title generator when LLM is unavailable.

    Extracts complete, punchy phrases without rambling filler words or hanging
    conjunctions, leveraging chat consensus when speech is sparse or fragmented.
    """
    used = set((t.lower().strip() for t in (used_titles or [])))
    top_chat_words, top_chat_phrases = _extract_chat_keywords(chat_messages)

    # 1. Filter and clean speech segments
    raw_candidates = [
        s for s in (segments or [])
        if s.get("text") and s["text"].strip()
    ]

    scored_candidates = []
    for s in raw_candidates:
        orig = s["text"].strip()
        # ASR can put ~30 seconds of speech in one segment. Score its sentences
        # separately instead of cutting the full segment at max_len mid-thought.
        spans = []
        start = 0
        for boundary in re.finditer(r'[.!?]+(?=\s|$)', orig):
            spans.append((start, boundary.end()))
            start = boundary.end()
        if start < len(orig):
            spans.append((start, len(orig)))
        spans = [(begin, end) for begin, end in spans if orig[begin:end].strip()]
        has_complete_sentence = any(orig[begin:end].rstrip().endswith((".", "!", "?"))
                                    for begin, end in spans)

        for begin, end in spans:
            phrase = orig[begin:end].strip()
            cleaned = _clean_fallback_phrase(phrase)
            if not cleaned:
                continue
            words = cleaned.split()
            if len(words) < 2:
                continue

            title = cleaned
            if len(title) > max_len:
                title = title[:max_len].rsplit(" ", 1)[0].rstrip(" ,.-")
                title = _clean_fallback_phrase(title)
            if len(title.split()) < 2 or title.lower() in used:
                continue

            score = 0.0
            if 3 <= len(words) <= 6:
                score += 6.0
            elif len(words) == 2 or len(words) == 7:
                score += 3.5
            elif len(words) <= 9:
                score += 2.0
            else:
                score += 0.5
            if len(cleaned) > max_len:
                score -= 4.0

            # A multi-sentence ASR segment has only outer timestamps; estimate
            # each phrase's position from its character offset within it.
            phrase_time = s.get("start", punchline_time)
            if len(spans) > 1:
                segment_end = s.get("end")
                duration = max(0.0, segment_end - phrase_time) if segment_end is not None else 0.0
                phrase_time += duration * ((begin + end) / 2) / len(orig)
            dist = abs(phrase_time - punchline_time)
            if dist <= 5.0:
                score += 4.0
            elif dist <= 10.0:
                score += 2.5
            elif dist <= 18.0:
                score += 1.0

            if phrase.endswith(("!", "?")):
                score += 2.5
            elif phrase.endswith("."):
                score += 1.0
            elif has_complete_sentence:
                score -= 2.0  # dangling final ASR fragment

            lower_cleaned = cleaned.lower()
            if any(cw in lower_cleaned for cw in top_chat_words):
                score += 3.0
            scored_candidates.append((score, title))

    if scored_candidates:
        scored_candidates.sort(key=lambda x: x[0], reverse=True)
        best_title = scored_candidates[0][1]
        if best_title:
            return best_title[0].upper() + best_title[1:]

    # 2. If no speech phrase survived, but chat had strong consensus
    if top_chat_phrases:
        candidate = top_chat_phrases[0].capitalize()
        if candidate.lower() not in used:
            return candidate
    if top_chat_words:
        candidate = top_chat_words[0].capitalize()
        if candidate.lower() not in used:
            return candidate

    # 3. Last resort from raw segments
    for s in raw_candidates:
        cleaned = s.get("text", "").strip().strip(" .,!?:;…")
        if cleaned and len(cleaned.split()) >= 2:
            if len(cleaned) > max_len:
                cleaned = cleaned[:max_len].rsplit(" ", 1)[0].rstrip(" ,.-")
            cleaned = _clean_fallback_phrase(cleaned)
            if len(cleaned.split()) >= 2 and cleaned.lower() not in used:
                return cleaned[0].upper() + cleaned[1:]

    return None


def check_llm_backend():
    """One-time (per run) check for whether title generation has an LLM to
    call — see title_engine.check_llm_backend for what it actually checks
    and why doing this once instead of per-clip matters. Callers compute
    this ONCE before their clip loop and pass the result into pick_title,
    the same way effective_language is pinned after the first clip.
    """
    try:
        import title_engine
        return title_engine.check_llm_backend()
    except Exception as e:
        print(f"Title engine unavailable ({e}); titles will use the fallback phrase picker.")
        return False


def pick_title(segments, punchline_time, max_len=60, chat_messages=None, vod_title=None,
               used_titles=None, llm_available=False, language=None):
    """Pick or generate a clip title. Tries the LLM title engine first (only
    if llm_available — see check_llm_backend), falls back to the intelligent
    phrase and chat analyzer if it's unavailable or returns nothing.

    `language` — язык речи клипа: название пишется на нём (решение
    пользователя 2026-10-04). Запасной путь берёт фразу из транскрипта, так
    что он на языке речи и без этого параметра."""
    if llm_available:
        try:
            import title_engine
            title = title_engine.generate_clip_title(segments, punchline_time,
                                                      chat_messages=chat_messages,
                                                      vod_title=vod_title,
                                                      used_titles=used_titles,
                                                      max_len=max_len,
                                                      llm_available=True,
                                                      language=language)
            if title:
                return title
        except Exception as e:
            print(f"Title engine warning: {e}")

    return _pick_fallback_title(segments, punchline_time, max_len=max_len,
                                chat_messages=chat_messages, vod_title=vod_title,
                                used_titles=used_titles)


# --- Step 0.5: accuracy bench ---------------------------------------------
#
# The ladder from the ASR-quality plan is unfalsifiable without this: every
# later rung (audio preprocessing, VAD tuning, vocabulary biasing, a bigger
# model) has to be judged against something, or "sounds better" is the only
# available yardstick. This gives it a number.
#
# WER math is testable without a microphone (tests/test_asr_eval.py). Whether
# a bench/asr/*.txt reference is actually what was said is NOT something this
# code can verify — that needs a person listening to the clip. Files staged
# as *.txt.draft (pre-filled from the model's own output, so there's less to
# type) are skipped by bench() until a human reviews and renames them: an ASR
# reference written by grading itself against itself would be circular.

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")


def _normalize_for_wer(text):
    """Lowercase, drop punctuation, collapse whitespace.

    WER should reflect words actually gotten wrong, not formatting habits —
    Whisper's own comma placement is not the thing being measured here.
    """
    text = _PUNCT_RE.sub(" ", text.lower())
    return _SPACE_RE.sub(" ", text).strip()


def word_error_rate(reference, hypothesis):
    """Word-level WER between two strings, both normalized first.

    Returns {wer, substitutions, deletions, insertions, ref_words, distance}.

    wer is edit_distance / len(reference_words) — it can exceed 1.0, and that
    is a real result, not a bug: a hallucinated sentence dropped over a silent
    passage that had no reference speech at all must score as very bad, not
    be clamped into a tidy 0-1 range.
    """
    ref = _normalize_for_wer(reference).split()
    hyp = _normalize_for_wer(hypothesis).split()
    n, m = len(ref), len(hyp)

    # Classic Levenshtein over words instead of characters.
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            if ref[i - 1] == hyp[j - 1]:
                dp[i][j] = dp[i - 1][j - 1]
            else:
                dp[i][j] = 1 + min(dp[i - 1][j], dp[i][j - 1], dp[i - 1][j - 1])

    # Backtrack once to split the single distance number into sub/del/ins —
    # a bench report that only says "27% wrong" is much less actionable than
    # one that says whether Whisper is inventing words or missing them.
    i, j = n, m
    subs = dels = ins = 0
    while i > 0 or j > 0:
        if i > 0 and j > 0 and ref[i - 1] == hyp[j - 1]:
            i, j = i - 1, j - 1
        elif i > 0 and j > 0 and dp[i][j] == dp[i - 1][j - 1] + 1:
            subs += 1
            i, j = i - 1, j - 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            dels += 1
            i -= 1
        elif j > 0 and dp[i][j] == dp[i][j - 1] + 1:
            ins += 1
            j -= 1
        else:
            break  # dp/backtrack disagreement should be impossible; don't loop forever

    distance = dp[n][m]
    wer = (distance / n) if n else (1.0 if m else 0.0)
    return {"wer": wer, "substitutions": subs, "deletions": dels,
            "insertions": ins, "ref_words": n, "distance": distance}


# --- Reference-free signals ----------------------------------------------
#
# WER needs a human-verified transcript — there's no way around that, it's
# what "accuracy" means. But some failure modes are wrong regardless of what
# was actually said, and catching those doesn't need anyone to have listened
# to the clip first. Both were found for real on bench/asr/02_gaming_reaction:
# "clean" produced a stray Chinese character, "raw" produced a stutter-loop.
# These are a cheap first pass, not a replacement for the bench.

# Cyrillic (Russian etc.) and Latin (brand names, English loanwords like
# "PogChamp") are both expected in this project's transcripts. Anything
# outside those scripts showing up in a transcript is essentially always a
# hallucination artifact, not real content.
_CYRILLIC_OR_LATIN = re.compile(r"[a-zA-Zа-яА-ЯёЁ]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def foreign_script_ratio(text):
    """Share of letters that are in neither Cyrillic nor Latin script.

    0.0 for clean text (including plain Latin loanwords); rises sharply the
    moment the model outputs something like CJK, which no amount of "maybe
    that's just an unusual but real word" can explain away.
    """
    letters = _LETTER.findall(text)
    if not letters:
        return 0.0
    foreign = sum(1 for ch in letters if not _CYRILLIC_OR_LATIN.match(ch))
    return foreign / len(letters)


def repetition_ratio(text):
    """How much of the text is the single most-repeated word.

    Whisper's well-known stutter-loop failure ("Бля-ля-ля-ля! Бля-ля-ля-ля-
    ля!") shows up as one token dominating the word count; ordinary speech
    doesn't repeat any single word anywhere near that much.
    """
    words = _normalize_for_wer(text).split()
    if not words:
        return 0.0
    counts = {}
    for w in words:
        counts[w] = counts.get(w, 0) + 1
    return max(counts.values()) / len(words)


def _avg_confidence(segments):
    """Mean per-word probability Whisper itself reported, or None if no words.

    A weak signal on its own — a model can be confidently wrong — but useful
    alongside the two ratios above: a hallucinated run tends to also show
    lower confidence, so agreement between the three is worth more than any
    one of them read alone.
    """
    probs = [w["probability"] for s in segments for w in s.get("words", [])]
    return sum(probs) / len(probs) if probs else None


def compare_presets(clip_path, presets=("raw", "clean", "clean+denoise"),
                    model_size="large-v3-turbo", reference_model=None, language=None):
    """Compare audio-preprocessing presets on ONE clip without a human reference.

    This is not the bench. It cannot tell you true accuracy — that requires a
    person who has listened to the clip (see bench() and bench/asr/README.md).
    What it CAN do without anyone's ears:

    - flag hallucination patterns that are wrong regardless of what was
      actually said (foreign_script_ratio, repetition_ratio);
    - report Whisper's own confidence in what it produced;
    - if `reference_model` is given (e.g. "medium"), transcribe the RAW audio
      once with that stronger model and score each preset's agreement with
      it. This is a proxy, not ground truth: a bigger model is usually more
      accurate, but it is still a model making its own mistakes, not a
      verified transcript. Reported as `agreement_vs_<model>`, deliberately
      not `wer`, so it can't be mistaken for the real thing.

    Returns a list of per-preset result dicts (also printed as a table).
    """
    pseudo_ref = None
    if reference_model:
        ref_segments, _lang = get_speech_segments(clip_path, reference_model,
                                                   language, audio_filter=None)
        pseudo_ref = " ".join(s["text"] for s in ref_segments).strip()

    rows = []
    header = f"{'preset':<15} {'words':>6} {'conf':>6} {'foreign':>8} {'repeat':>7}"
    if reference_model:
        header += f"  vs_{reference_model}"
    print(header)

    for preset in presets:
        af = build_audio_filter(preset)
        segments, _lang = get_speech_segments(clip_path, model_size, language, af)
        text = " ".join(s["text"] for s in segments).strip()
        conf = _avg_confidence(segments)
        row = {
            "preset": preset,
            "words": len(text.split()),
            "confidence": round(conf, 3) if conf is not None else None,
            "foreign_script_ratio": round(foreign_script_ratio(text), 3),
            "repetition_ratio": round(repetition_ratio(text), 3),
            "text": text,
        }
        line = (f"{preset:<15} {row['words']:>6} "
               f"{conf if conf is not None else float('nan'):>6.2f} "
               f"{row['foreign_script_ratio']:>8.2f} {row['repetition_ratio']:>7.2f}")
        if reference_model:
            agreement = word_error_rate(pseudo_ref, text)["wer"] if pseudo_ref else None
            row[f"agreement_vs_{reference_model}"] = (
                round(agreement, 3) if agreement is not None else None)
            line += f"  {agreement:>8.2f}" if agreement is not None else "  n/a"
        print(line)
        print(f"  -> {text}")
        rows.append(row)

    return rows


def _find_bench_pairs(bench_dir):
    """(audio_path, ref_path, status) for every clip in a bench folder.

    status is 'ready' for a plain .txt reference, 'draft' for .txt.draft
    (needs a human before it counts), or 'missing' if neither exists yet.
    """
    pairs = []
    audio_exts = (".mp4", ".wav", ".m4a", ".mkv", ".webm")
    seen_stems = set()
    for path in sorted(glob.glob(os.path.join(bench_dir, "*"))):
        base, ext = os.path.splitext(path)
        if ext.lower() not in audio_exts or base in seen_stems:
            continue
        seen_stems.add(base)
        if os.path.exists(base + ".txt"):
            pairs.append((path, base + ".txt", "ready"))
        elif os.path.exists(base + ".txt.draft"):
            pairs.append((path, base + ".txt.draft", "draft"))
        else:
            pairs.append((path, None, "missing"))
    return pairs


_BENCH_FIELDS = ["run_at", "clip", "wer", "substitutions", "deletions",
                 "insertions", "ref_words", "model", "language", "audio_filter"]


def bench(bench_dir, model_size="small", language=None, audio_filter=None):
    """Score current ASR settings against a folder of reference clips.

    Unlike analyzer.py's moments.csv (overwritten every run — one snapshot of
    the latest state), results.csv here is APPENDED to: the entire point of
    Step 1 is comparing presets against each other (raw vs clean vs
    clean+denoise), which needs every run's numbers sitting side by side, not
    just the most recent one overwriting the last.

    Returns the aggregate WER for THIS run, or None if nothing scorable
    was found.
    """
    from datetime import datetime, timezone

    pairs = _find_bench_pairs(bench_dir)
    if not pairs:
        print(f"No audio files in {bench_dir} — nothing to score.")
        return None

    run_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    filter_label = audio_filter or "raw"
    rows = []
    for audio_path, ref_path, status in pairs:
        name = os.path.basename(audio_path)
        if status == "missing":
            draft_path = os.path.splitext(audio_path)[0] + ".txt.draft"
            segments, _lang = get_speech_segments(audio_path, model_size, language,
                                                   audio_filter)
            hyp = " ".join(s["text"] for s in segments).strip()
            with open(draft_path, "w", encoding="utf-8") as f:
                f.write(hyp + "\n")
            print(f"  {name}: no reference yet -> wrote a draft to "
                  f"{os.path.basename(draft_path)}. Listen to the clip, fix the "
                  f"text, then rename it to .txt to include it in scoring.")
            continue
        if status == "draft":
            print(f"  {name}: reference is still a .txt.draft -> skipped "
                  f"(needs a human to review it before it counts)")
            continue

        reference = open(ref_path, encoding="utf-8").read().strip()
        segments, _lang = get_speech_segments(audio_path, model_size, language,
                                               audio_filter)
        hypothesis = " ".join(s["text"] for s in segments).strip()
        score = word_error_rate(reference, hypothesis)
        rows.append({"run_at": run_at, "clip": name, "wer": round(score["wer"], 3),
                     "substitutions": score["substitutions"],
                     "deletions": score["deletions"],
                     "insertions": score["insertions"],
                     "ref_words": score["ref_words"],
                     "model": model_size, "language": language or "auto",
                     "audio_filter": filter_label})
        print(f"  {name}: WER {score['wer']:.1%}  "
              f"(sub {score['substitutions']}, del {score['deletions']}, "
              f"ins {score['insertions']}, ref {score['ref_words']} words)")

    if not rows:
        print("\nNothing scored yet — every clip needs a reviewed .txt reference.")
        return None

    csv_path = os.path.join(bench_dir, "results.csv")
    existing = []
    if os.path.exists(csv_path):
        with open(csv_path, encoding="utf-8-sig", newline="") as f:
            existing = list(csv.DictReader(f))
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_BENCH_FIELDS)
        writer.writeheader()
        writer.writerows(existing + rows)

    aggregate = sum(r["wer"] * r["ref_words"] for r in rows) / sum(r["ref_words"] for r in rows)
    print(f"\nAggregate WER: {aggregate:.1%} across {len(rows)} clip(s) "
          f"[model={model_size}, language={language or 'auto'}, filter={filter_label}]")
    print(f"Results appended to {csv_path}")
    return aggregate


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Score current ASR settings against bench/asr/ reference clips"
    )
    parser.add_argument("bench_dir", nargs="?", default="bench/asr",
                        help="Folder of <name>.<ext> + <name>.txt pairs (default: bench/asr)")
    parser.add_argument("--asr-model", default="small",
                        help="Whisper model size to score (default: small)")
    parser.add_argument("--language", default=None,
                        help="Force ASR language, e.g. 'ru' (default: auto-detect)")
    parser.add_argument("--audio-filter", default="raw",
                        choices=["raw", *AUDIO_FILTER_PRESETS],
                        help="Preprocess audio before ASR (default: raw = "
                             "today's production behaviour, no filter). "
                             "Run once per preset to compare them in results.csv")
    parser.add_argument("--compare",
                        help="Compare all audio-filter presets on ONE clip "
                             "without a human reference (hallucination "
                             "signals + confidence). Ignores bench_dir")
    parser.add_argument("--reference-model", default=None,
                        help="With --compare: also score agreement against "
                             "this (presumably stronger) model's raw-audio "
                             "transcript, e.g. 'medium'. A proxy, not real WER")
    args = parser.parse_args()

    if not is_available():
        raise SystemExit("faster-whisper not installed — install it with "
                         "'py -m pip install faster-whisper' to run the bench.")

    if args.compare:
        compare_presets(args.compare, model_size=args.asr_model,
                        reference_model=args.reference_model, language=args.language)
    else:
        bench(args.bench_dir, args.asr_model, args.language, args.audio_filter)
