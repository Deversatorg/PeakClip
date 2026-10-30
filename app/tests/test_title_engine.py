"""Regression tests for LLM-based title generation.

Pure functions only — no Ollama, no network. The functions that talk to an
LLM (call_llm_title_api, check_llm_backend) are exercised manually against a
real backend, the same way vertical.py's render_* and speech.py's bench()
are: this file covers everything that doesn't need one.

    py tests/test_title_engine.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - forces UTF-8 stdout, so Cyrillic in a failure message prints
import title_engine as te

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


print("generate_clip_title: llm_available=False never attempts a call")
# The whole point of the health-check-once design (see check_llm_backend):
# when it says no, generate_clip_title must not even try — no timeout cost.
result = te.generate_clip_title(
    [{"start": 0, "end": 2, "text": "тест", "words": []}], 1.0,
    llm_available=False)
check("returns None without touching the network", result, None)

print("chat cleaning: emote spam is noise, real reactions are not")
check("pure laughter is dropped", te._clean_chat_messages([{"text": "ахахаха"}]), [])
check("pure punctuation is dropped", te._clean_chat_messages([{"text": "!!!"}]), [])
check("short fragments are dropped", te._clean_chat_messages([{"text": "ога"}]), [])
kept = te._clean_chat_messages([{"text": "он серьёзно так думает?"}])
check("a real reaction survives", kept, ["он серьёзно так думает?"])

print("punchline extraction: the line spoken AT the reaction point wins")
segs = [
    {"start": 0.0, "end": 3.0, "text": "было тихо"},
    {"start": 9.0, "end": 12.0, "text": "а вот тут понеслась жара"},
    {"start": 40.0, "end": 43.0, "text": "это было давно и неправда"},
]
check("picks the segment nearest the punchline",
      te._get_punchline_phrase(segs, 10.0), "а вот тут понеслась жара")
check("no segments -> nothing to extract", te._get_punchline_phrase([], 10.0), "")
check("nothing close enough -> empty",
      te._get_punchline_phrase([{"start": 0, "end": 1, "text": "далеко от момента"}], 500.0), "")

print("anti-duplicate: titles must not repeat across clips in one run")
check_true("identical title is a duplicate",
           te._is_too_similar("Спалился на комментах", ["Спалился на комментах"]))
check_true("heavy word overlap counts as a duplicate",
           te._is_too_similar("Спалился на комментах чата", ["Спалился на комментах"]))
check_true("unrelated title is not a duplicate",
           not te._is_too_similar("Забыл текст песни", ["Спалился на комментах"]))
check_true("empty used list never blocks anything",
           not te._is_too_similar("Что угодно", []))
check_true("empty candidate is never a match", not te._is_too_similar("", ["Что-то"]))

print("prompt assembly: the LLM sees the fields it needs, nothing more")
prompt = te._build_user_prompt({
    "vod_title": "Стрим по CS2",
    "punchline_phrase": "Вот это попадание",
    "transcript_text": "Куда он делся вот это попадание",
    "chat_sample": ["ХАХАХА", "красава"],
    "used_titles": ["Уже было такое"],
})
check_true("carries the punchline", "Вот это попадание" in prompt)
check_true("carries the chat sample", "ХАХАХА" in prompt and "красава" in prompt)
check_true("warns off already-used titles", "Уже было такое" in prompt)
no_history = te._build_user_prompt({"vod_title": "", "punchline_phrase": "", "chat_sample": []})
check_true("no used_titles -> no dangling section header",
           "Уже использованные" not in no_history)

print("mixed-language ratio: a lone loanword is fine, several bare words are not")
check("no latin at all", te._latin_word_ratio("он ему поверил и там зацепил"), 0.0)
check_true("one loanword among many is a low ratio",
           te._latin_word_ratio("это же PogChamp момент чистый") <= 0.3,
           f"(got {te._latin_word_ratio('это же PogChamp момент чистый')})")
check_true("half-latin word salad is a high ratio",
           te._latin_word_ratio("Что hago, что hago, что happen") > 0.3,
           f"(got {te._latin_word_ratio('Что hago, что hago, что happen')})")
check("empty text", te._latin_word_ratio(""), 0.0)

print("transcript cleaning: an ASR hallucination must not reach the prompt")
# Real failure: a clip's transcript came back as "Что hago, что hago, что
# happen" — Whisper garbling a noisy passage into mixed-language nonsense.
segs = [
    {"text": "он ему поверил и там зацепил"},
    {"text": "Что hago, что hago, что happen"},
    {"text": "ну что, дальше двигаем"},
]
cleaned = te._clean_transcript_segments(segs)
check("keeps the two real segments", cleaned,
      ["он ему поверил и там зацепил", "ну что, дальше двигаем"])
check("empty segment list -> nothing", te._clean_transcript_segments([]), [])
check("blank text is dropped", te._clean_transcript_segments([{"text": "   "}]), [])
loop = te._clean_transcript_segments([{"text": "бля ля ля ля ля ля ля ля"}])
check_true("a stutter-loop segment is dropped", loop == [], f"(got {loop})")

print("punchline extraction skips a garbled candidate segment")
mixed = [
    {"start": 9.0, "end": 12.0, "text": "Что hago, что happen сейчас"},
    {"start": 40.0, "end": 43.0, "text": "это было очень давно"},
]
check_true("does not hand back the garbled segment even though it's closer",
           "hago" not in te._get_punchline_phrase(mixed, 10.0))

print("title quality: hard problems block a candidate, soft ones don't")
check("clean title has no problems", te._title_problems("Спалился на комментах"), ([], []))
h, s = te._title_problems("Скромники")
check_true("a single word is a hard problem", h == ["меньше 2 слов"], f"(got {h})")
h, s = te._title_problems("Скромный領袖")
check_true("foreign script is a hard problem", any("алфавит" in x for x in h), f"(got {h})")
h, s = te._title_problems("бля ля ля ля ля ля ля")
check_true("a stutter-loop is a hard problem", any("зацикливание" in x for x in h), f"(got {h})")
h, s = te._title_problems("Полная ржомба на стриме")
check_true("a banned word is only a SOFT problem", h == [] and any("штамп" in x for x in s),
           f"(got hard={h}, soft={s})")
h, s = te._title_problems("")
check("empty title", h, ["пусто"])

print("prompt-echo stripping: the model sometimes answers its own cue back")
# Real, shipped-before-this-existed failure: a clip's title was literally
# "Название: Что это блин!" — the model echoed the prompt's trailing cue.
check("strips the leaked cue", te._strip_prompt_echo("Название: Что это блин!"),
      "Что это блин!")
check("case/dash insensitive", te._strip_prompt_echo("название - Стена и враг"),
      "Стена и враг")
check("leaves a normal answer alone", te._strip_prompt_echo("Сомнительный харизматик"),
      "Сомнительный харизматик")
best, notes = te._best_of(["Название: Что это блин!"], [])
check("best_of returns the cleaned title, not the raw echo", best, "Что это блин!")

print("best-of selection: picks the cleanest candidate, never a duplicate")
best, notes = te._best_of(["Скромники", "Сомнительный харизматик"], [])
check("prefers the grammatical phrase over the single word", best, "Сомнительный харизматик")

best, notes = te._best_of(["Полная ржомба момент", "Спалился на деталях"], [])
check("prefers zero soft problems over one", best, "Спалился на деталях")

best, notes = te._best_of(["Спалился на комментах"], ["Спалился на комментах"])
check_true("a duplicate of an already-used title is rejected", best is None)
check_true("explains why", any("повтор" in n for n in notes), f"(got {notes})")

best, notes = te._best_of(["Скромники", "領袖 текст"], [])
check_true("all-hard-reject list returns nothing usable", best is None)
check("two candidates, two explanations", len(notes), 2)

long_title = "The streamer unexpectedly revealed the entire mystery behind the missing treasure"
short_title = "The mystery is solved"
best, notes = te._best_of([long_title, short_title], [], language="en", max_len=27)
check("choose a complete short answer over a title that would be cut", best, short_title)
saved_gen = te._ollama_generate_one
try:
    answers = iter([long_title, short_title])
    te._ollama_generate_one = lambda *_args, **_kwargs: next(answers)
    title = te.call_llm_title_api({"language": "en", "used_titles": []}, max_len=27)
    check("provider selection respects the caller's title limit", title, short_title)
finally:
    te._ollama_generate_one = saved_gen
saved_call = te.call_llm_title_api
try:
    te.call_llm_title_api = lambda *_args, **_kwargs: long_title
    title = te.generate_clip_title(
        [{"start": 0, "end": 2, "text": "I found the missing key!"}],
        punchline_time=1.0, max_len=27, llm_available=True, language="en")
    check("never ship an overlong model answer cut in the middle", title, None)
    import speech
    title = speech.pick_title(
        [{"start": 0, "end": 2, "text": "I found the missing key!"}],
        punchline_time=1.0, max_len=27, llm_available=True, language="en")
    check("an overlong model answer uses a complete fallback phrase", title,
          "I found the missing key")
finally:
    te.call_llm_title_api = saved_call

print()
print("таймаут генерации выводится из замера, а не назначен")
# Прежде здесь стояло жёсткое «6 секунд», и на живом прогоне заголовки начинали
# отваливаться с четвёртого клипа: Ollama в контейнере считает на процессоре, а
# рядом кодируется клип. Замерено — генерация замедляется с 0.9 с до 11.8 с
# (максимум 18.2), то есть шесть секунд не переживает ни одна попытка.
saved_timeout, saved_gen = te._generate_timeout, te._ollama_generate_one
try:
    for measured, expected in ((0.2, te._TIMEOUT_FLOOR),      # быстрая машина — пол
                               (2.0, 30),                      # 2.0 * 15
                               (9.0, te._TIMEOUT_CEILING)):    # медленная — потолок
        te._generate_timeout = te._TIMEOUT_FLOOR
        holder = {"t": measured}

        def fake_gen(host, model, prompt, timeout, _h=holder):
            import time as _t
            _t.sleep(_h["t"])
            return "Заголовок"

        te._ollama_generate_one = fake_gen
        te._measure_generate_timeout("http://x", "m")
        check(f"замер {measured} с -> таймаут", te._generate_timeout, expected)
finally:
    te._generate_timeout, te._ollama_generate_one = saved_timeout, saved_gen

print()
print("после сбоя остальные попытки не тратятся")
# Вторая попытка существует, чтобы выбрать лучший из двух вариантов — это имеет
# смысл, только если первая ОТВЕТИЛА. При таймауте вторая отвалится так же и
# удвоит простой: при таймауте 20-60 с это минута мёртвого времени на клип.
saved_gen = te._ollama_generate_one
calls = {"n": 0}
try:
    def failing(host, model, prompt, timeout, system=None):
        calls["n"] += 1
        raise TimeoutError("timed out")

    te._ollama_generate_one = failing
    te.call_llm_title_api({"punchline": "фраза", "transcript": "текст",
                           "chat": [], "vod_title": "стрим", "used_titles": []},
                          timeout=1)
finally:
    te._ollama_generate_one = saved_gen
check("к Ollama обратились ровно один раз", calls["n"], 1)

print()
print("title quality: rejects subordinate clause starters and trailing ellipses")
h, s = te._title_problems("Потому что мы не успеем")
check_true("subordinate starter 'потому что' is a hard reject", any("придаточного" in x for x in h))
h, s = te._title_problems("Когда он упал со сцены")
check_true("subordinate starter 'когда' is a hard reject", any("придаточного" in x for x in h))
h, s = te._title_problems("Я всё равно дотяну...")
check_true("trailing ellipsis is a hard reject", any("многоточием" in x for x in h))

print()
print("chat cleaning: deduplicates and sorts by popularity")
dup_chat = [
    {"text": "он упал"},
    {"text": "он упал"},
    {"text": "он упал"},
    {"text": "минус машина"},
]
cleaned_chat = te._clean_chat_messages(dup_chat)
check("most frequent reaction comes first", cleaned_chat[0], "он упал")
check("unique count matches", len(cleaned_chat), 2)

print()
print("offline fallback title generator in speech.py")
import speech

# 1. Strips leading filler words ("ну короче я упал" -> "Я упал")
segs = [{"start": 10.0, "end": 13.0, "text": "ну короче я упал в яму!"}]
fb_title = speech.pick_title(segs, punchline_time=11.0, llm_available=False)
check("strips leading fillers cleanly", fb_title, "Я упал в яму")

# 2. Strips trailing hanging words ("Я все равно дотинуть, да, не без" -> "Я все равно дотинуть")
segs = [{"start": 10.0, "end": 13.0, "text": "Я все равно дотинуть, да, не без"}]
fb_title = speech.pick_title(segs, punchline_time=11.0, llm_available=False)
check("strips trailing hanging connectors", fb_title, "Я все равно дотинуть")

# 3. Uses chat reaction when speech is absent
chat_msgs = [
    {"text": "АХАХАХ МИНУС КЛАВИАТУРА"},
    {"text": "минус клавиатура"},
    {"text": "минус клавиатура"},
]
fb_title = speech.pick_title([], punchline_time=11.0, chat_messages=chat_msgs, llm_available=False)
check("derives title from chat consensus when speech is empty", fb_title, "Минус клавиатура")

# 4. Respects used_titles to prevent duplicates
segs = [
    {"start": 5.0, "end": 8.0, "text": "Сломал стол"},
    {"start": 10.0, "end": 13.0, "text": "Уронил микрофон на пол"},
]
fb_title = speech.pick_title(segs, punchline_time=6.0, used_titles=["Сломал стол"], llm_available=False)
check("picks next best candidate when primary is in used_titles", fb_title, "Уронил микрофон на пол")

# 5. Batch ASR often puts several sentences in one long segment. The old
# fallback cut the full segment at 60 characters, leaving a dangling title.
segs = [{"start": 0.0, "end": 30.0,
         "text": "I come back that night. We eat. I get on the roof of the"}]
fb_title = speech.pick_title(segs, punchline_time=10.0, llm_available=False)
check("long ASR segment yields a complete sentence", fb_title, "I come back that night")

# 6. A real punchline within a batch segment should beat earlier narration.
segs = [{"start": 0.0, "end": 30.0,
         "text": "I kept talking for ten minutes. The roof collapsed! Then I ran away"}]
fb_title = speech.pick_title(segs, punchline_time=16.0, llm_available=False)
check("sentence near punchline wins", fb_title, "The roof collapsed")

# 7. When the ASR has no sentence punctuation, truncation still must not end
# on a dangling English connector.
segs = [{"start": 0.0, "end": 30.0,
         "text": "I get on the roof of the building and then something happens"}]
fb_title = speech.pick_title(segs, punchline_time=10.0, max_len=27,
                             llm_available=False)
check("English truncation drops hanging connector", fb_title, "I get on the roof")
fb_title = speech.pick_title(segs, punchline_time=10.0, max_len=27,
                             used_titles=["I get on the roof"], llm_available=False)
check("truncated title does not repeat a used title", fb_title, None)

print()
print("название на языке видео (2026-10-04)")
# Прогон af7dc2b3: английское интервью. Проверки «чужого алфавита» писались под
# русские клипы и выкинули бы весь английский транскрипт из подсказки, а модель
# получила бы русскую инструкцию. Для языка видео всё должно быть зеркально.
en_segs = [{"start": 9.0, "end": 12.0, "text": "She was a great ear for broken hearts"},
           {"start": 13.0, "end": 15.0, "text": "Get out of bed, quit moping"}]
check("английский транскрипт не выкидывается при language=en",
      te._clean_transcript_segments(en_segs, "en"),
      ["She was a great ear for broken hearts", "Get out of bed, quit moping"])
check("...а при неизвестном языке (прежнее поведение) — выкидывается",
      te._clean_transcript_segments(en_segs), [])
check("русская вставка в английском тексте — признак сбитого языка",
      te._clean_transcript_segments([{"text": "Я пишу первые поэмы в них"}], "en"), [])
check("фраза-кульминация берётся и из английского",
      te._get_punchline_phrase(en_segs, 10.0, "en"), "She was a great ear for broken hearts")
check("чистое английское название без проблем",
      te._title_problems("Mom's breakup rule", "en"), ([], []))
h, _s = te._title_problems("Mom's правило", "en")
check_true("кириллица в английском названии — брак", any("кириллица" in x for x in h), str(h))
h, _s = te._title_problems("Because she said so", "en")
check_true("английское придаточное — брак", any("придаточного" in x for x in h), str(h))
check("латиница в русском названии по-прежнему допустима (бренды)",
      te._title_problems("Купил новый Dodge", "ru"), ([], []))
check("японский транскрипт не режется проверкой алфавита",
      te._clean_transcript_segments([{"text": "これはテストです 本当に"}], "ja"), ["これはテストです 本当に"])
check("эхо английской подсказки снимается", te._strip_prompt_echo("Title: Mom saves the day"),
      "Mom saves the day")
check_true("русская инструкция для ru — прежняя", te._system_instruction("ru") is te._SYS_INSTRUCTION)
check_true("для en — инструкция с требованием английского",
           "ONLY in English" in te._system_instruction("en"))
prompt = te._build_user_prompt({"language": "en", "transcript_text": "hello there",
                                "punchline_phrase": "", "chat_sample": [], "used_titles": []})
check_true("пользовательская подсказка для en — по-английски",
           "in English" in prompt and "hello there" in prompt and "Название" not in prompt, prompt)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
