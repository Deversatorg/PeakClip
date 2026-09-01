"""Contextual title generation engine for Peakclip clips.

Combines transcript, Twitch chat reaction signals, and stream metadata to
generate catchy, meaningful, and distinct content-aware clip titles for EACH moment
(e.g. "БУСТЕР: УБРАЛ РУКИ С РУЛЯ", "ДИКИЙ БИТБОКС РАЗНОС", "МЕЛЛСТРОЙ В ШОКЕ ОТ ДОНАТА").
"""
import os
import re
import json
import urllib.request
import urllib.error

_TITLE_TRIM = re.compile(r'^[\s\-–—,.!?:;"\']+|[\s\-–—,.:;"\']+$')

# Comprehensive Russian streamer & creator directory
KNOWN_STREAMERS = {
    "бустер": "Бустер",
    "booster": "Бустер",
    "buster": "Бустер",
    "меллстрой": "Меллстрой",
    "мелстрой": "Меллстрой",
    "mellstroy": "Меллстрой",
    "эвелон": "Эвелон",
    "evelone": "Эвелон",
    "братишкин": "Братишкин",
    "bratishkinoff": "Братишкин",
    "зубарев": "Зубарев",
    "zubarefff": "Зубарев",
    "каша": "Каша",
    "kasha": "Каша",
    "папич": "Папич",
    "papich": "Папич",
    "акул": "Акул",
    "akul": "Акул",
    "фреймтеймер": "Фреймтеймер",
    "frametamer": "Фреймтеймер",
    "frametamer666": "Фреймтеймер",
    "некоглай": "Некоглай",
    "неколай": "Некоглай",
    "nekoglai": "Некоглай",
    "строго": "Строго",
    "strogo": "Строго",
    "парадеевич": "Парадеевич",
    "paradeevich": "Парадеевич",
    "paradeev1ch": "Парадеевич",
    "куертов": "Куертов",
    "kuertov": "Куертов",
    "кореш": "Кореш",
    "koreshzy": "Кореш",
    "пчелкин": "Пчелкин",
    "pchelkin": "Пчелкин",
    "десаут": "Десаут",
    "глад валакас": "Валакас",
    "дред": "Дред",
    "дипинс": "Дипинс",
    "газан": "Газан",
    "булкин": "Булкин",
    "куруч": "Куруч",
    "лимба": "Лимба",
    "равшан": "Равшан",
    "ravshann": "Равшан",
}

# Specific moment & action keywords
SPECIFIC_MOMENT_ACTIONS = [
    (r'(битбокс|бит\b|трек|песн|зачитал|микрофон|звук|дроп)', ["Битбокс баттл", "Дикий битбокс разнос", "Мощный битбокс трек"]),
    (r'(рул|руки на|держи руль|отпустил)', ["Убрал руки с руля", "Опасный момент за рулем", "Стрим за рулем"]),
    (r'(налево|направо|повернул|въехал|застрял|грязь|яма|кювет|застряли)', ["Повернули не туда", "Застряли в яме", "Жесткий офф-роуд"]),
    (r'(гонк|заезд|тачк|машин|дрифт|обогнал|трасс)', ["Бешеный заезд", "Дрифт на скорости", "Финал заезда"]),
    (r'(донат|бабк|миллион|лям|рубл|деньг|задонат)', ["Реакция на донат", "Шок от суммы доната", "Бешеный донат"]),
    (r'(клатч|эйс|флик|раунд|авп|awp|хэдшот|кс|cs)', ["Эпичный клатч", "Бешеный флик на AWP", "Один против всех"]),
    (r'(дуэл|пвп|батл|баттл|спор|турнир|пари)', ["Жесткая дуэль", "Битва на стриме", "Разборка стримеров"]),
    (r'(фейл|упал|слил|сдох|проиграл|кринж|разбил)', ["Эпичный фейл", "Слил в самый ответственный момент", "Дикий фейл года"]),
    (r'(тимспик|дискорд|teamspeak|discord|микро|спросил|позвонил)', ["Угар в тимспике", "Неожиданный вопрос на стриме", "Разговор в войсе"]),
    (r'(драка|удар|напал|толкнул|заруба)', ["Дикая заруба", "Драка на стриме", "Эпичная потасовка"]),
    (r'(шок|жесть|капец|пипец|офигеть|глазам не верю)', ["Полный шок", "Не поверил своим глазам", "Жесть на стриме"]),
    (r'(ахах|ору|ржу|лол|кекв|смех|угара)', ["Дикий угар", "Разрыв от смеха", "Смешной момент"]),
]


def _clean_chat_messages(chat_messages):
    """Filter out pure emote noise and extract meaningful reaction comments."""
    if not chat_messages:
        return []

    meaningful = []
    for msg in chat_messages:
        txt = msg.get("text", "") if isinstance(msg, dict) else getattr(msg, "text", "")
        txt = txt.strip()
        if not txt:
            continue
        # Skip pure single repeated punctuation or pure emote spam
        if re.match(r'^[1!?.)(]+$', txt) or re.match(r'^(ахах|хаха|лол|kekw|lul|omegalul|xdd)+\.?$', txt, re.I):
            continue
        if len(txt) >= 4:
            meaningful.append(txt)

    return meaningful


def _extract_chat_context(chat_messages, punchline_time, vod_title=None):
    """Extract streamer names and dominant action keywords from chat and VOD title."""
    streamer_counts = {}
    action_candidates = []

    all_text = " ".join([m.get("text", "") for m in chat_messages or [] if isinstance(m, dict)]).lower()

    # Detect streamers in chat
    for pattern, name in KNOWN_STREAMERS.items():
        if re.search(r'\b' + re.escape(pattern) + r'\b', all_text, re.I):
            streamer_counts[name] = streamer_counts.get(name, 0) + 1

    # Detect actions from chat text
    for regex, action_variants in SPECIFIC_MOMENT_ACTIONS:
        if re.search(regex, all_text, re.I):
            action_candidates.extend(action_variants)

    top_streamers = [s for s, _ in sorted(streamer_counts.items(), key=lambda x: x[1], reverse=True)[:2]]

    clean_msgs = _clean_chat_messages(chat_messages)
    return {
        "streamers": top_streamers,
        "actions": action_candidates,
        "raw_sample": clean_msgs[:20]
    }


def _is_too_similar(candidate, used_titles):
    """Check if candidate title is too similar to any already used title in this batch."""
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


def _get_punchline_phrase(segments, punchline_time):
    """Extract the most impactful spoken punchline clause right at the reaction point."""
    if not segments:
        return ""
    candidates = []
    for s in segments:
        t = s.get("text", "").strip()
        start = s.get("start", 0)
        end = s.get("end", 0)
        # Look for dialogue within 8 seconds before punchline or 2 seconds after
        if abs(start - punchline_time) <= 8.0 or abs(end - punchline_time) <= 4.0:
            if len(t.split()) >= 2 and not t.endswith("...") and not re.search(r'\b(что-то|как-то|мне не|я одну)\b', t, re.I):
                candidates.append((abs(start - punchline_time), t))
    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]
    return ""


def generate_offline_title(segments, punchline_time, chat_context=None, vod_title=None,
                           used_titles=None, max_len=65):
    """Smart offline NLP title synthesizer guaranteeing distinct, moment-specific titles."""
    used = used_titles or []
    chat = chat_context or {}
    streamers = chat.get("streamers", [])
    actions = chat.get("actions", [])

    # Also extract speech keywords from this exact moment
    punchline_phrase = _get_punchline_phrase(segments, punchline_time)
    speech_text = " ".join([s.get("text", "") for s in segments or []]).lower()

    # Discover moment-specific actions from speech if chat didn't catch it
    for regex, action_variants in SPECIFIC_MOMENT_ACTIONS:
        if re.search(regex, speech_text, re.I):
            for var in action_variants:
                if var not in actions:
                    actions.append(var)

    # Priority 1: Pick an unused Action variant combined with Streamer
    if streamers:
        st_name = streamers[0]
        for act in actions:
            title_candidate = f"{st_name}: {act}"
            if not _is_too_similar(title_candidate, used):
                return title_candidate[:max_len]

    # Priority 2: Unused Action variant alone
    for act in actions:
        if not _is_too_similar(act, used):
            return act[:max_len]

    # Priority 3: Meaningful punchline clause from Whisper transcript
    if punchline_phrase:
        clean_punch = _TITLE_TRIM.sub("", punchline_phrase)
        if len(clean_punch.split()) >= 2 and not _is_too_similar(clean_punch, used):
            return clean_punch[:max_len]

    # Priority 4: Dialogue fallback from segments
    if segments:
        for s in segments:
            t = s.get("text", "").strip()
            if len(t.split()) >= 3 and not _is_too_similar(t, used):
                return _TITLE_TRIM.sub("", t)[:max_len]

    # Guaranteed distinct fallback
    clip_num = len(used) + 1
    fallback_opts = [
        "Неожиданный момент на стриме",
        "Дикий разгон на стриме",
        "Случайный фейл в прямом эфире",
        "Эпичный момент с трансляции",
        f"Хайповый момент #{clip_num}"
    ]
    for opt in fallback_opts:
        if not _is_too_similar(opt, used):
            return opt[:max_len]

    return f"Хайповый клип #{clip_num}"


def call_llm_title_api(prompt_data, api_key=None, provider="hybrid", timeout=4):
    """Call LLM API (Ollama / Qwen2.5, DeepSeek, Gemini, OpenAI) for distinct viral titles."""
    used_titles = prompt_data.get("used_titles", [])
    used_str = f"\nВНИМАНИЕ: Уже использованные названия для других клипов этого же стрима (НЕ ПОВТОРЯЙ ИХ И НЕ ДЕЛАЙ ПОХОЖИМИ!):\n- " + "\n- ".join(used_titles) if used_titles else ""

    sys_instruction = (
        "Ты — топовый редактор клипов для Twitch, YouTube Shorts и TikTok. "
        "Твоя задача — придумать УНИКАЛЬНОЕ, СМЫСЛОВОЕ и ВИРУСНОЕ название ДЛЯ ЭТОГО КОНКРЕТНОГО МОМЕНТА (3-5 слов).\n\n"
        "ПРАВИЛА:\n"
        "1. Заголовок ОБЯЗАН отражать суть ИМЕННО ЭТОЙ конкретной ситуации/шутки/действия из реплик или реакций чата.\n"
        "2. КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО давать общее название стрима или повторять названия других клипов.\n"
        "3. Если стример упомянут (Бустер, Меллстрой, Эвелон, Зубарев, Братишкин, Папич и др.), укажи его имя.\n"
        "4. КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО просто цитировать случайный обрывок фразы.\n"
        "5. Формат: ТОЛЬКО 3-5 слов на русском языке, без кавычек и без точки в конце."
    )

    user_prompt = (
        f"Общее название стрима: {prompt_data.get('vod_title', '')}\n"
        f"Главная фраза / панчлайн в момент хайпа: {prompt_data.get('punchline_phrase', '')}\n"
        f"Расшифровка всей речи в клипе: {prompt_data.get('transcript_text', '')}\n"
        f"Реакции и шутки зрителей в чате на этот момент: {', '.join(prompt_data.get('chat_sample', []))}"
        f"{used_str}\n\n"
        "Сформулируй уникальное название клипа (3-5 слов):"
    )

    # 1. Try local Ollama first (qwen2.5:3b)
    ollama_host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    ollama_model = os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")
    if provider in ("ollama", "qwen", "deepseek", "hybrid") or "OLLAMA_HOST" in os.environ:
        try:
            url = f"{ollama_host}/api/generate"
            payload = {
                "model": ollama_model,
                "system": sys_instruction,
                "prompt": user_prompt,
                "stream": False,
                "options": {"num_predict": 30, "temperature": 0.7}
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data.get("response", "").strip().strip('"\'')
                if title and len(title.split()) >= 2 and not _is_too_similar(title, used_titles):
                    return title
        except Exception:
            pass

    # 2. Try custom Local LLM (LM Studio / vLLM / LocalAI)
    local_base = os.environ.get("LOCAL_LLM_URL") or os.environ.get("OPENAI_BASE_URL")
    if local_base:
        try:
            url = f"{local_base.rstrip('/')}/chat/completions"
            model_name = os.environ.get("LOCAL_LLM_MODEL", "qwen2.5")
            payload = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": sys_instruction},
                    {"role": "user", "content": user_prompt}
                ],
                "max_tokens": 30,
                "temperature": 0.7
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["choices"][0]["message"]["content"].strip().strip('"\'')
                if title and len(title.split()) >= 2 and not _is_too_similar(title, used_titles):
                    return title
        except Exception:
            pass

    # 3. Try Cloud API Keys (Gemini / OpenAI / DeepSeek API)
    key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        return None

    try:
        if "openai" in provider.lower() or key.startswith("sk-"):
            url = "https://api.openai.com/v1/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}"
            }
            payload = {
                "model": "gpt-4o-mini",
                "messages": [
                    {"role": "system", "content": sys_instruction},
                    {"role": "user", "content": user_prompt}
                ],
                "max_tokens": 30,
                "temperature": 0.7
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["choices"][0]["message"]["content"].strip().strip('"\'')
                if not _is_too_similar(title, used_titles):
                    return title

        else:  # Gemini API
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}"
            headers = {"Content-Type": "application/json"}
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": f"{sys_instruction}\n\n{user_prompt}"}
                        ]
                    }
                ],
                "generationConfig": {
                    "maxOutputTokens": 30,
                    "temperature": 0.7
                }
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["candidates"][0]["content"]["parts"][0]["text"].strip().strip('"\'')
                if not _is_too_similar(title, used_titles):
                    return title

    except Exception:
        return None


def generate_clip_title(segments, punchline_time, chat_messages=None, vod_title=None,
                        used_titles=None, provider="hybrid", api_key=None, max_len=60):
    """Main entrypoint for contextual title generation guaranteeing uniqueness across clips."""
    chat_ctx = _extract_chat_context(chat_messages, punchline_time, vod_title=vod_title)
    used = list(used_titles or [])

    # Extract clean transcript text and specific punchline phrase
    transcript_text = ""
    punchline_phrase = _get_punchline_phrase(segments, punchline_time)
    if segments:
        snippet_segs = [s.get("text", "") for s in segments if s.get("text")]
        transcript_text = " ".join(snippet_segs)

    # Try LLM / Open Source Model if available
    if provider in ("hybrid", "llm", "ollama", "qwen", "deepseek"):
        prompt_data = {
            "vod_title": vod_title or "",
            "punchline_phrase": punchline_phrase,
            "chat_sample": chat_ctx.get("raw_sample", []),
            "transcript_text": transcript_text,
            "used_titles": used
        }
        ai_title = call_llm_title_api(prompt_data, api_key=api_key, provider=provider)
        if ai_title and len(ai_title.strip()) > 3:
            clean_ai = _TITLE_TRIM.sub("", ai_title)[:max_len]
            if not _is_too_similar(clean_ai, used):
                return clean_ai

    # Offline Smart Semantic NLP Engine with anti-duplicate selection
    offline_title = generate_offline_title(segments, punchline_time, chat_context=chat_ctx,
                                           vod_title=vod_title, used_titles=used, max_len=max_len)
    return offline_title
