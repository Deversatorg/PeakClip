"""LLM-based clip title generation for Peakclip.

Calls a local or cloud LLM (Ollama by default) to write a short, moment-
specific title from the clip's transcript, punchline, and chat reaction.

No offline heuristic here on purpose (there used to be one: a hardcoded
streamer directory + regex-triggered canned phrases like "Дикий битбокс
разнос"). It LOOKED content-aware but wasn't — it just matched a keyword and
returned a template. Decided against keeping it: when the LLM is
unavailable, speech.pick_title() falls back to its own honest "longest
phrase near the punchline" logic instead of a second engine dressed up as
smarter than it is.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

# Reused, not reimplemented: these were built for scoring ASR transcripts
# against a reference (see tests/test_asr_eval.py) but the failure modes are
# identical here — a title or a transcript segment with a stray CJK
# character, or a word stuck in a loop, is wrong regardless of what it's
# scoring. Safe to import at module level: speech.py only imports this
# module lazily, inside function bodies, never at its own top level, so
# there is no import cycle.
from speech import foreign_script_ratio, repetition_ratio

_TITLE_TRIM = re.compile(r'^[\s\-–—,.!?:;"\']+|[\s\-–—,.:;"\']+$')


# --- Язык названия ------------------------------------------------------------
#
# Название пишется на языке речи клипа (решение пользователя 2026-10-04). Все
# проверки ниже «на чужой алфавит» были написаны под русские клипы: для
# английского видео они выкидывали из подсказки весь транскрипт как «латиницу
# посреди кириллицы». Теперь они смотрят на алфавит языка видео.
#
# None — язык не известен; поведение прежнее, «русское» (так было до того, как
# язык вообще стал определяться).
_CYRILLIC_LANGS = {"ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn", "ba", "tt"}
_LATIN_LANGS = {
    "en", "de", "fr", "es", "it", "pt", "nl", "pl", "cs", "sk", "sl", "hr", "ro", "hu",
    "fi", "sv", "no", "nn", "da", "is", "et", "lv", "lt", "tr", "az", "uz", "id", "ms",
    "vi", "tl", "ca", "eu", "gl", "af", "sw", "sq", "bs", "cy", "ga", "la", "lb", "mt",
}
_LANGUAGE_NAMES = {
    "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian",
    "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "cs": "Czech", "tr": "Turkish",
    "uk": "Ukrainian", "kk": "Kazakh", "be": "Belarusian", "ja": "Japanese",
    "ko": "Korean", "zh": "Chinese", "ar": "Arabic", "hi": "Hindi",
}


def _script(language):
    """'cyrillic', 'latin' или None (алфавит не проверяется вовсе)."""
    if language is None or language in _CYRILLIC_LANGS:
        return "cyrillic"
    if language in _LATIN_LANGS:
        return "latin"
    return None


def _is_russian(language):
    return language in (None, "ru")


def external_llm_allowed():
    """Можно ли отправлять расшифровку в облачную модель (8.6 плана).

    Умолчание — нельзя, и это разворот прежнего поведения. Раньше хватало
    ключа в окружении: есть `OPENAI_API_KEY` — значит, при недоступной Ollama
    куски речи из чужого стрима уезжали в чужой сервис. На своей машине это
    был выбор её владельца; в сервисе тот же код отправляет наружу чужую речь,
    и человек, нажавший кнопку, об этом не знает.

    Поэтому теперь нужно сказать об этом вслух — и, сказав, написать о том же
    в политике обработки данных. Локальные модели (Ollama, LM Studio и прочие
    свои серверы) под запрет не попадают: они никуда не уезжают.
    """
    value = os.environ.get("PEAKCLIP_ALLOW_EXTERNAL_LLM", "").strip().lower()
    return value in ("1", "true", "yes", "on")


# Character-class repetition (`[ахx]{2,}`) rather than whole-syllable-group
# repetition (`(?:ахах)+`): the latter only matches strings that tile evenly
# into 4-character chunks, so "ахахаха" (7 chars) slipped straight through
# and reached the LLM prompt as if it were real reaction content. Caught by
# a test, not by eye.
_PURE_LAUGHTER = re.compile(
    r'^(?:[ахx]{2,}|о+ру\w*|лол\w*|kekw+|lul\w*|omegalul|xdd*)+[!.?]*$', re.I)


def _clean_chat_messages(chat_messages):
    """Filter out pure emote noise, deduplicate and prioritize meaningful reactions by frequency."""
    if not chat_messages:
        return []
    counts = {}
    order = []
    for msg in chat_messages:
        txt = msg.get("text", "") if isinstance(msg, dict) else getattr(msg, "text", "")
        txt = txt.strip()
        if not txt:
            continue
        # Skip pure punctuation spam or pure laughter emotes — noise, not reaction content.
        if re.match(r'^[1!?.)(]+$', txt) or _PURE_LAUGHTER.match(txt):
            continue
        if len(txt) >= 4:
            lower = txt.lower()
            if lower not in counts:
                counts[lower] = 1
                order.append((lower, txt))
            else:
                counts[lower] += 1
    # Sort unique messages by frequency descending
    sorted_unique = sorted(order, key=lambda item: counts[item[0]], reverse=True)
    return [txt for _, txt in sorted_unique]


def _get_punchline_phrase(segments, punchline_time, language=None):
    """The spoken line right at the reaction point — the single strongest
    hint of what actually happened, independent of chat noise."""
    if not segments:
        return ""
    candidates = []
    for s in segments:
        t = s.get("text", "").strip()
        start = s.get("start", 0)
        end = s.get("end", 0)
        if abs(start - punchline_time) <= 8.0 or abs(end - punchline_time) <= 4.0:
            # A garbled segment (see _clean_transcript_segments) is worse
            # than no punchline at all — it would hand the LLM exactly the
            # kind of hallucinated fragment the prompt is meant to summarize,
            # not describe verbatim.
            if (len(t.split()) >= 2 and not t.endswith("...")
                    and not _off_script(t, language)):
                candidates.append((abs(start - punchline_time), t))
    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]
    return ""


_LATIN_WORD = re.compile(r'^[a-zA-Z]+$')


def _latin_word_ratio(text):
    """Share of words that are purely Latin letters, in otherwise-Cyrillic
    text.

    Deliberately not the same check as foreign_script_ratio, which only
    flags scripts that are essentially always wrong (CJK, Arabic, ...) and
    explicitly tolerates Latin — a single English loanword or brand name
    ("PogChamp") is normal chat/stream vocabulary. But a real hallucination
    found on a live run — "Что hago, что hago, что happen" — is entirely
    Latin+Cyrillic and never triggered that check. Several bare Latin words
    packed into one short segment is the shape of Whisper switching
    languages mid-hallucination, not bilingual speech.
    """
    words = re.findall(r"[^\W\d_]+", text, re.UNICODE)
    if not words:
        return 0.0
    latin = sum(1 for w in words if _LATIN_WORD.match(w))
    return latin / len(words)


_CYRILLIC_WORD = re.compile(r'^[а-яА-ЯёЁ]+$')
_CYRILLIC_LETTER = re.compile(r'[а-яА-ЯёЁ]')


def _cyrillic_word_ratio(text):
    """Зеркало _latin_word_ratio для языков на латинице: русские слова в
    английском тексте — тот же признак сбитого языка, что «hago» в русском."""
    words = re.findall(r"[^\W\d_]+", text, re.UNICODE)
    if not words:
        return 0.0
    return sum(1 for w in words if _CYRILLIC_WORD.match(w)) / len(words)


def _off_script(text, language):
    """True, если в тексте чужой для языка видео алфавит (см. _script)."""
    script = _script(language)
    if script is None:
        return False
    if foreign_script_ratio(text) > 0:
        return True
    if script == "cyrillic":
        return _latin_word_ratio(text) > _MAX_SEGMENT_LATIN_RATIO
    return _cyrillic_word_ratio(text) > _MAX_SEGMENT_LATIN_RATIO


# Individual segments, not the whole concatenated transcript: a real clip can
# be legitimately ~30% ASR garbage on noisy audio, diluted into a much longer
# string that a whole-transcript check would wave through. Checking each
# segment on its own catches the bad ones without discarding the good ones
# next to them.
_MAX_SEGMENT_REPETITION = 0.6
_MAX_SEGMENT_LATIN_RATIO = 0.3


def _clean_transcript_segments(segments, language=None):
    """Drop segments that are themselves ASR hallucination artifacts before
    they can pollute the title prompt. Returns a list of clean text strings.

    Real example this exists for: a clip's transcript came back as "Что
    hago, что hago, что happen" — Whisper hallucinating on a noisy passage.
    Feeding that straight into "here is what was said" makes it the LLM's
    problem to somehow write a sensible title around nonsense, instead of
    it never seeing the nonsense at all.
    """
    clean = []
    for s in segments or []:
        text = (s.get("text") or "").strip()
        if not text:
            continue
        if repetition_ratio(text) > _MAX_SEGMENT_REPETITION:
            continue
        if _off_script(text, language):
            continue
        clean.append(text)
    return clean


def _is_too_similar(candidate, used_titles):
    """True if candidate overlaps too much with an already-used title this
    run. The LLM is told not to repeat itself; told and done differ."""
    if not candidate or not used_titles:
        return False
    cand_lower = candidate.lower().strip()
    cand_words = set(re.findall(r'\w+', cand_lower))
    for ut in used_titles:
        ut_lower = ut.lower().strip()
        if cand_lower == ut_lower:
            return True
        ut_words = set(re.findall(r'\w+', ut_lower))
        if cand_words and ut_words:
            overlap = len(cand_words & ut_words) / min(len(cand_words), len(ut_words))
            if overlap >= 0.75:
                return True
    return False


# The prompt already asks the model not to use these — it doesn't always
# listen (see the _SYS_INSTRUCTION comment below: qwen2.5:3b wrote "Шок"
# despite an explicit ban). Catching it here is the backstop, not a
# duplicate instruction — a soft problem, not a hard reject, because a title
# that leans on one lazy word is still miles better than empty or garbled.
_BANNED_WORDS = ("ржомба", "ржака", "смеяка")


_SUBORDINATE_STARTS = (
    "потому что", "так как", "из-за того что", "когда", "если", "хотя", "чтобы", "поскольку"
)
_SUBORDINATE_STARTS_EN = (
    "because", "when", "if", "although", "though", "so that", "since", "while", "unless"
)


def _title_problems(title, language=None):
    """Mechanical defects in a candidate title. Returns (hard, soft) lists
    of human-readable problem descriptions.

    `hard` problems mean the title is broken and must not ship: foreign-
    script contamination, a stutter-loop, or something that isn't a phrase
    at all (empty, one word), starts with subordinate conjunction, or ends with ellipsis.
    `soft` problems are logged but don't block.
    """
    if not title:
        return ["пусто"], []
    hard, soft = [], []
    words = title.split()
    if len(words) < 2:
        hard.append("меньше 2 слов")
    script = _script(language)
    fr = foreign_script_ratio(title) if script else 0.0
    if fr > 0:
        hard.append(f"посторонний алфавит ({fr:.0%})")
    if script == "latin" and _CYRILLIC_LETTER.search(title):
        hard.append(f"кириллица в названии на языке видео ({language})")
    # A single word is trivially "100% repeated" (it IS the whole text) —
    # that's the same defect the word-count check above already reports,
    # not a second, distinct one. Only meaningful with something to repeat.
    if len(words) >= 2:
        rep = repetition_ratio(title)
        if rep > 0.5:
            hard.append(f"зацикливание ({rep:.0%})")
    if len(words) > 5:
        soft.append(f"{len(words)} слов, длинновато")
    hit = [w for w in _BANNED_WORDS if re.search(rf'\b{re.escape(w)}\w*\b', title.lower())]
    if hit:
        soft.append(f"штамп вместо детали: {', '.join(hit)}")

    # Incomplete sentence detection: reject subordinate starters and broken trailing ellipses
    t_lower = title.lower()
    starts = _SUBORDINATE_STARTS_EN if language == "en" else _SUBORDINATE_STARTS
    for bs in starts:
        if t_lower.startswith(bs + " ") or t_lower == bs:
            hard.append(f"обрывок придаточного: начинается с '{bs}'")
            break
    if title.endswith("...") or title.endswith("…"):
        hard.append("обрыв фразы с многоточием")

    return hard, soft


_PROMPT_ECHO = re.compile(
    r'^\s*(?:название(?:\s+клипа)?|заголовок)\s*[:\-–—]?\s*', re.IGNORECASE)
_SURROUNDING_QUOTES = re.compile(r'^[«"\'“](.*)[»"\'”]$')


_PROMPT_ECHO_EN = re.compile(r'^\s*(?:clip\s+)?title\s*[:\-–—]\s*', re.IGNORECASE)


def _strip_prompt_echo(text):
    """Strip leaked echo of prompt cues, numbering, and surrounding quotation marks."""
    text = re.sub(r'^\s*\d+[\.\)]\s*', '', text)
    text = _PROMPT_ECHO.sub("", text).strip()
    text = _PROMPT_ECHO_EN.sub("", text).strip()
    m = _SURROUNDING_QUOTES.match(text)
    if m:
        text = m.group(1).strip()
    return text


def _best_of(candidates, used_titles, language=None, max_len=60):
    """Pick the best usable title out of several raw candidates.

    Prefers one with no problems at all, then one with only soft problems,
    over one that repeats an earlier clip's title in this run — a
    duplicate is worse than a slightly clunky original. Returns
    (title, notes): `title` is None only if every candidate was a hard
    reject or a duplicate; `notes` explains why, for the caller to log.
    """
    candidates = [_strip_prompt_echo(c) for c in candidates if c]
    scored = []
    for t in candidates:
        hard, soft = _title_problems(t, language)
        if len(_TITLE_TRIM.sub("", t)) > max_len:
            hard.append(f"длиннее {max_len} символов")
        dup = _is_too_similar(t, used_titles)
        scored.append((t, hard, soft, dup))

    usable = [(t, soft) for t, hard, soft, dup in scored if not hard and not dup]
    if usable:
        usable.sort(key=lambda ts: len(ts[1]))
        return usable[0][0], []

    notes = [f"{t!r}: " + (", ".join(hard) if hard else "повтор уже использованного")
            for t, hard, soft, dup in scored]
    return None, notes


# Calibrated against real Ollama output (qwen2.5:3b) on real and synthetic
# clip transcripts, not written blind. Two things mattered more than
# anything else at this model size:
#
# - A hard list of banned words ("не используй ЖЕСТЬ/ШОК/ЭПИК...") was
#   ignored outright — the model wrote "Шок" anyway. Telling it what to do
#   instead ("назови конкретное действие или фразу из момента") worked
#   where telling it what not to do didn't.
# - Adding few-shot examples about unrelated topics ("Забыл имя своей
#   девушки") made output WORSE — noun-salad ("Стена Враг", "Стена Игры")
#   instead of grammatical phrases, and it dragged in a stray CJK character
#   at temperature 0.8. A short, direct instruction with no examples,
#   explicitly requiring a real phrase (not one word, not a noun pile),
#   produced consistently grammatical, on-topic, mildly ironic titles.
#
# This is a genuine ceiling of a 3B local model, not just prompt phrasing —
# don't expect wit here, expect "accurate and lightly dry" at best.
_SYS_INSTRUCTION = (
    "Ты — крутой редактор коротких TikTok/Shorts клипов со стримов. Твоя задача — придумать "
    "СУПЕР-КОРОТКОЕ, цепляющее название для этого момента.\n\n"
    "Требования:\n"
    "1. СУТЬ И ДЕЙСТВИЕ: Название должно отражать СУТЬ происходящего (действие, событие, курьёз, победу или фейл). "
    "Если зрители в чате бурно реагируют на конкретное событие (например, 'упал', 'врезался', 'минус стол'), "
    "используй это как главный ключ к теме клипа. Реплика стримера дополняет контекст, но НЕ цитируй незаконченные куски.\n"
    "2. КРАТКОСТЬ: СТРОГО 2-5 слов. Максимум 35 символов. Название должно быстро читаться на превью.\n"
    "3. ФОРМАТ: [Действие] + [Деталь] («Сломал клавиатуру об стол») или [Событие] («Эпичный заезд на Ниве», «Спалился перед чатом»).\n"
    "4. СТИЛЬ: Живой разговорный русский, легкая ирония или динамика. БЕЗ клише вроде 'ШОК' или 'ЖЕСТЬ'.\n"
    "5. СТРОГИЙ ЗАПРЕТ: Запрещено выводить неполные фразы, обрывки с союзов («Потому что...», «Когда мы...») и ставить многоточия.\n\n"
    "Выведи ТОЛЬКО само название. Без кавычек, без пояснений."
)

# Для видео не на русском. Русский текст выше откалиброван на qwen2.5:3b и не
# трогается; этот — его перевод с явным требованием языка: русская инструкция
# с просьбой «пиши по-английски» тянула бы ответ модели этого размера в русский.
_SYS_INSTRUCTION_OTHER = (
    "You are a sharp editor of short TikTok/Shorts clips from streams and videos. Your job is to "
    "write a SUPER-SHORT, catchy title for this moment.\n\n"
    "Requirements:\n"
    "1. ESSENCE AND ACTION: the title must capture what happens (an action, event, fail or win). "
    "If chat reacts strongly to a specific event, use it as the main key. The speaker's line adds "
    "context, but do NOT quote unfinished fragments.\n"
    "2. LENGTH: STRICTLY 2-5 words, at most 35 characters. It must read instantly on a thumbnail.\n"
    "3. FORMAT: [Action] + [Detail] or [Event].\n"
    "4. STYLE: natural spoken {name}, light irony or energy. No clichés like 'SHOCKING' or 'INSANE'.\n"
    "5. FORBIDDEN: incomplete phrases, fragments starting with a conjunction, ellipses.\n"
    "6. LANGUAGE: write the title ONLY in {name}.\n\n"
    "Output ONLY the title itself. No quotes, no explanations."
)


def _language_name(language):
    return _LANGUAGE_NAMES.get(language, language or "English")


def _system_instruction(language):
    if _is_russian(language):
        return _SYS_INSTRUCTION
    return _SYS_INSTRUCTION_OTHER.format(name=_language_name(language))


def _build_user_prompt(prompt_data):
    used_titles = prompt_data.get("used_titles", [])
    language = prompt_data.get("language")
    if not _is_russian(language):
        used_en = ("\n[ALREADY USED TITLES (DO NOT REPEAT)]\n- " + "\n- ".join(used_titles)
                   ) if used_titles else ""
        return (
            f"[STREAM CONTEXT]\nVideo title: {prompt_data.get('vod_title', '')}\n\n"
            f"[CLIP ESSENCE]\n"
            f"Speech (transcript): {prompt_data.get('transcript_text', '')}\n"
            f"Key line (climax): {prompt_data.get('punchline_phrase', '')}\n"
            f"Viewer reaction (chat): {', '.join(prompt_data.get('chat_sample', []))}\n"
            f"{used_en}\n\n"
            f"Write an ultra-short (2-5 words), catchy and accurate clip title in "
            f"{_language_name(language)} (no ellipses, no quotes):"
        )
    used_str = (
        "\n[УЖЕ ИСПОЛЬЗОВАННЫЕ НАЗВАНИЯ (ИЗБЕГАЙ ПОВТОРОВ)]\n- " + "\n- ".join(used_titles)
    ) if used_titles else ""
    return (
        f"[КОНТЕКСТ СТРИМА]\nНазвание трансляции: {prompt_data.get('vod_title', '')}\n\n"
        f"[СУТЬ КЛИПА]\n"
        f"Речь участников (расшифровка): {prompt_data.get('transcript_text', '')}\n"
        f"Главная фраза (кульминация): {prompt_data.get('punchline_phrase', '')}\n"
        f"Реакция зрителей (чат): {', '.join(prompt_data.get('chat_sample', []))}\n"
        f"{used_str}\n\n"
        f"Напиши ультра-короткое (2-5 слов), кликбейтное и точное название клипа (без многоточий и кавычек):"
    )


# A health check only — not a real generation call, so it can afford to be
# strict about time and still finish before anyone notices.
_HEALTH_TIMEOUT = 1.5

# How long Ollama keeps the model loaded in memory between calls. Set
# explicitly on every request (preload and real generation alike) so a gap
# between clips (buffer download, encode) can't let it unload mid-run and
# silently reintroduce the cold-start cost check_llm_backend just paid for.
_KEEP_ALIVE = "10m"

# Measured for real (unload the model, then time a plain load-only call):
# ~4.5s cold. Generous but not open-ended, and paid ONCE per run here, not
# per clip — see the docstring below for why per-clip cost is the thing
# this whole function exists to avoid.
_PRELOAD_TIMEOUT = 20

# Same input produced titles ranging from "Сомнительный харизматик" to
# "Скромники" across repeated real calls — real, measured variance, not a
# hypothetical. Sampling a couple of candidates and keeping the best one
# (see _best_of) costs ~1-3s each on an already-warm model — cheap next to
# the 15-40s a clip's own download+encode already takes. Only the primary
# Ollama path gets multiple attempts; the fallback tiers (local server,
# cloud) stay single-shot — they're already the less-common path, and a
# cloud call multiplied by N is real money and rate-limit budget, not just
# CPU time.
_CANDIDATE_ATTEMPTS = 2

# --- Таймаут генерации: считается от замера, а не назначается ------------------
#
# Был жёстко зашит 6 секунд, и на реальном прогоне заголовки отваливались с
# "TimeoutError: timed out" начиная с четвёртого клипа — то есть не на холодной
# модели, а в середине работы. Причина найдена опытом, а не рассуждением:
#
#   генерация на свободной машине      медиана  0.9 с
#   она же под кодированием libx264    медиана 11.8 с  (7.3 … 18.2)
#
# Замедление в тринадцать раз. Ollama в docker-compose поднята без GPU, то есть
# считает на тех же ядрах, которые в этот момент занимает кодирование клипа и
# докачка следующего буфера. Шесть секунд не переживает ни одна попытка из
# четырёх — что в логе и наблюдалось.
#
# Отсюда таймаут не константа, а замер, умноженный на запас: скорость машины
# меряется один раз при проверке бэкенда, а множитель покрывает ту самую
# конкуренцию за процессор. Пол и потолок — чтобы очень быстрая машина не
# получила таймаут в полсекунды, а очень медленная не ушла в бесконечность.
_LOAD_SLOWDOWN = 15
_TIMEOUT_FLOOR = 20
_TIMEOUT_CEILING = 60

_generate_timeout = _TIMEOUT_FLOOR


def _measure_generate_timeout(host, model):
    """Замеряет одну настоящую генерацию и выводит из неё таймаут на прогон.

    Меряется именно генерация, а не загрузка модели: прогрев выше уже случился,
    и его время о скорости ответа ничего не говорит. Промах замера не страшен —
    остаётся пол `_TIMEOUT_FLOOR`, то есть заведомо больше прежних шести секунд.
    """
    global _generate_timeout
    started = time.monotonic()
    try:
        _ollama_generate_one(host, model, "Придумай короткое название клипа.",
                             timeout=_PRELOAD_TIMEOUT)
    except Exception as e:
        print(f"Заголовки: пробная генерация не удалась ({type(e).__name__}: {e}); "
             f"таймаут остаётся {_generate_timeout} с.")
        return
    measured = time.monotonic() - started
    _generate_timeout = int(min(_TIMEOUT_CEILING,
                                max(_TIMEOUT_FLOOR, measured * _LOAD_SLOWDOWN)))
    print(f"Заголовки: генерация занимает {measured:.1f} с на свободной машине; "
          f"таймаут на клип — {_generate_timeout} с (запас на кодирование).")


def check_llm_backend():
    """One check per run: is there actually an LLM to call, and can it serve
    the configured model right now?

    This used to be re-discovered on every clip instead of once: an
    unreachable Ollama alone cost a silent ~4s timeout PER CLIP (measured:
    40s of dead time on a 10-clip run when the Docker Ollama container
    hadn't finished starting). Every failure was also swallowed by a bare
    `except: pass`, so "AI titles just aren't happening" had no visible
    cause anywhere in the log. Checked once, logged once, reused for the
    whole run by the caller.

    Checks the model is actually PULLED, not just that the Ollama server
    answers: docker-compose's peakclip service only depends_on the ollama
    container starting, not on ollama-pull-model finishing, so on a fresh
    build /api/tags can respond while qwen2.5:3b is still downloading.
    """
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    model = os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")
    try:
        req = urllib.request.Request(f"{host}/api/tags")
        with urllib.request.urlopen(req, timeout=_HEALTH_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = {m.get("name") or m.get("model") for m in data.get("models", [])}
        if model in names:
            # /api/tags answering fast says the SERVER is up; it says nothing
            # about whether the model is actually loaded in memory. Measured
            # directly: a cold model load takes ~4.5s on its own, on top of
            # which real generation adds its own time — together that blew
            # straight through the old flat 4s per-call timeout on clip 1 of
            # every run, right after this same check had just said "ready".
            # Paying the load cost here, once, with room to actually finish,
            # is what makes the per-clip timeout meaningful again.
            print(f"Заголовки: Ollama готов ({host}, модель {model}), прогреваю...")
            try:
                warm_req = urllib.request.Request(
                    f"{host}/api/generate",
                    data=json.dumps({"model": model, "keep_alive": _KEEP_ALIVE}).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(warm_req, timeout=_PRELOAD_TIMEOUT):
                    pass
                print("Заголовки: модель прогрета.")
                _measure_generate_timeout(host, model)
            except Exception as e:
                print(f"Заголовки: прогрев не удался ({type(e).__name__}: {e}) — "
                     f"первый вызов может уйти в резервную логику по таймауту.")
            return True
        print(f"Заголовки: Ollama на {host} отвечает, но модель {model} ещё не "
             f"скачана (доступны: {', '.join(sorted(filter(None, names))) or 'нет ни одной'}) "
             f"— использую резервную логику.")
        return False
    except Exception as e:
        print(f"Заголовки: Ollama на {host} недоступен ({type(e).__name__}: {e}).")

    if os.environ.get("LOCAL_LLM_URL") or os.environ.get("OPENAI_BASE_URL"):
        print("Заголовки: использую локальный LLM-сервер вместо Ollama.")
        return True
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY"):
        if external_llm_allowed():
            print("Заголовки: использую облачный API вместо Ollama.")
            return True
        print("Заголовки: ключ облачной модели задан, но отправка наружу "
              "выключена (PEAKCLIP_ALLOW_EXTERNAL_LLM) — заголовки по "
              "резервной логике.")

    print("Заголовки: ни один LLM-бэкенд не настроен — заголовки будут по "
         "резервной логике (самая длинная реплика у панчлайна).")
    return False


def _ollama_generate_one(host, model, user_prompt, timeout, system=_SYS_INSTRUCTION):
    """One raw call to Ollama's /api/generate. Returns the trimmed response
    text (possibly empty); raises on a transport/HTTP failure. Split out
    from call_llm_title_api so multiple attempts share one implementation
    instead of a copy-pasted request per attempt."""
    payload = {
        "model": model,
        "system": system,
        "prompt": user_prompt,
        "stream": False,
        "keep_alive": _KEEP_ALIVE,
        "options": {"num_predict": 30, "temperature": 0.3},
    }
    req = urllib.request.Request(
        f"{host}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        res_data = json.loads(resp.read().decode("utf-8"))
    return res_data.get("response", "").strip().strip('"\'')


def call_llm_title_api(prompt_data, api_key=None, provider="hybrid", timeout=None,
                       max_len=60):
    """Call whichever LLM backend is configured. Returns a title string or
    None. Every failure prints why instead of failing silently — that used
    to be a bare `except: pass` at each step, so a broken key or a bad
    response left no trace anywhere in the log.
    """
    used_titles = prompt_data.get("used_titles", [])
    language = prompt_data.get("language")
    system = _system_instruction(language)
    user_prompt = _build_user_prompt(prompt_data)
    if timeout is None:
        timeout = _generate_timeout

    # 1. Local Ollama (qwen2.5:3b by default) — several attempts, best wins.
    ollama_host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    ollama_model = os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")
    candidates = []
    for i in range(_CANDIDATE_ATTEMPTS):
        try:
            raw = _ollama_generate_one(ollama_host, ollama_model, user_prompt, timeout,
                                       system=system)
        except Exception as e:
            # Попытки прекращаются на первом же сбое, а не идут до конца.
            # Вторая попытка нужна, чтобы выбрать лучший из двух вариантов, —
            # это имеет смысл, когда первая ОТВЕТИЛА. Если она отвалилась по
            # таймауту, машина занята, и вторая отвалится так же, удвоив
            # простой: при таймауте в 20-60 с это минута мёртвого времени на
            # каждом клипе.
            print(f"Заголовки: попытка {i + 1}/{_CANDIDATE_ATTEMPTS} у Ollama не удалась "
                 f"({type(e).__name__}: {e}); остальные попытки пропускаю.")
            break
        if raw:
            candidates.append(raw)
        else:
            print(f"Заголовки: попытка {i + 1}/{_CANDIDATE_ATTEMPTS} у Ollama вернула пустой ответ.")

    if candidates:
        best, notes = _best_of(candidates, used_titles, language, max_len=max_len)
        if best:
            return best
        print("Заголовки: все варианты от Ollama забракованы — " + "; ".join(notes) + ".")
    else:
        print("Заголовки: Ollama не вернула ни одного варианта — пробую резервный бэкенд.")

    # 2. Custom OpenAI-compatible local server (LM Studio / vLLM / LocalAI).
    local_base = os.environ.get("LOCAL_LLM_URL") or os.environ.get("OPENAI_BASE_URL")
    if local_base:
        try:
            model_name = os.environ.get("LOCAL_LLM_MODEL", "qwen2.5")
            payload = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_prompt},
                ],
                "max_tokens": 30,
                "temperature": 0.3,
            }
            req = urllib.request.Request(
                f"{local_base.rstrip('/')}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
            title = res_data["choices"][0]["message"]["content"].strip().strip('"\'')
            best, notes = (_best_of([title], used_titles, language, max_len=max_len)
                           if title else (None, ["пустой ответ"]))
            if best:
                return best
            print("Заголовки: локальный LLM-сервер дал брак — " + "; ".join(notes) + ".")
        except Exception as e:
            print(f"Заголовки: локальный LLM-сервер не ответил ({type(e).__name__}: {e}).")

    # 3. Cloud: OpenAI or Gemini, whichever key is present.
    key = api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    if not external_llm_allowed():
        # Наружу уезжает не «немного текста», а куски чужой речи из чужого
        # стрима — третьему лицу, о котором человек, нажавший кнопку, ничего
        # не знает (8.6 плана). В сервисе это должно быть решением
        # владельца сервиса, а не следствием того, что где-то остался ключ.
        print("Заголовки: облачная модель отключена "
              "(PEAKCLIP_ALLOW_EXTERNAL_LLM не включён) — резервная логика.")
        return None

    try:
        if "openai" in provider.lower() or key.startswith("sk-"):
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
            payload = {
                "model": "gpt-4o-mini",
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_prompt},
                ],
                "max_tokens": 30,
                "temperature": 0.3,
            }
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
            title = res_data["choices"][0]["message"]["content"].strip().strip('"\'')
        else:
            url = ("https://generativelanguage.googleapis.com/v1beta/models/"
                  f"gemini-2.5-flash:generateContent?key={key}")
            payload = {
                "contents": [{"parts": [{"text": f"{system}\n\n{user_prompt}"}]}],
                "generationConfig": {"maxOutputTokens": 30, "temperature": 0.3},
            }
            req = urllib.request.Request(
                url, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
            title = res_data["candidates"][0]["content"]["parts"][0]["text"].strip().strip('"\'')

        best, notes = (_best_of([title], used_titles, language, max_len=max_len)
                       if title else (None, ["пустой ответ"]))
        if best:
            return best
        print("Заголовки: облачный API дал брак — " + "; ".join(notes) + ".")
    except Exception as e:
        print(f"Заголовки: облачный API не ответил ({type(e).__name__}: {e}).")

    return None


def generate_clip_title(segments, punchline_time, chat_messages=None, vod_title=None,
                        used_titles=None, provider="hybrid", api_key=None, max_len=60,
                        llm_available=True, language=None):
    """Generate a clip title via LLM. Returns None if no backend is
    available (see check_llm_backend, called once per run by the caller) or
    the LLM couldn't produce a usable title — speech.pick_title() has its
    own honest fallback for that case.
    """
    if not llm_available:
        return None

    used = list(used_titles or [])
    punchline_phrase = _get_punchline_phrase(segments, punchline_time, language)
    transcript_text = " ".join(_clean_transcript_segments(segments, language))
    chat_sample = _clean_chat_messages(chat_messages)[:20]

    prompt_data = {
        "vod_title": vod_title or "",
        "punchline_phrase": punchline_phrase,
        "chat_sample": chat_sample,
        "transcript_text": transcript_text,
        "used_titles": used,
        "language": language,
    }
    ai_title = call_llm_title_api(prompt_data, api_key=api_key, provider=provider,
                                  max_len=max_len)
    if not ai_title or len(ai_title.strip()) <= 3:
        return None
    clean = _TITLE_TRIM.sub("", ai_title)
    # The full phrase was validated by the provider selector. A character cut
    # would reintroduce broken words and dangling clauses after that check.
    return clean if clean and len(clean) <= max_len else None
