"""Contextual title generation engine for Peakclip clips.

Combines transcript, Twitch chat reaction signals, and stream metadata to
generate catchy, meaningful, and content-aware clip titles (e.g. "БУСТЕР: БЕШЕНЫЙ ЗАЕЗД",
"МЕЛЛСТРОЙ В ШОКЕ ОТ ДОНАТА", "ЭПИЧНЫЙ БИТБОКС ФЕЙЛ").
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

# Core action / event topic detectors
ACTION_MAP = [
    (r'(битбокс|рэп|трек|песн|музык|микро|звук)', "Битбокс баттл"),
    (r'(гонк|заезд|машин|тачк|нив|дрифт|офф-?роуд|мото|байк|рул)', "Бешеный заезд"),
    (r'(донат|бабк|миллион|лям|рубл|деньг|задонат)', "Реакция на донат"),
    (r'(клатч|эйс|флик|раунд|авп|awp|хэдшот|кс|cs)', "Эпичный клатч"),
    (r'(дуэл|пвп|батл|баттл|спор|турнир)', "Жесткая дуэль"),
    (r'(фейл|упал|слил|сдох|проиграл|кринж|разбил)', "Эпичный фейл"),
    (r'(драка|удар|напал|толкнул|заруба)', "Дикая заруба"),
    (r'(шок|жесть|капец|пипец|офигеть|глазам не верю)', "Полный шок"),
    (r'(ахах|ору|ржу|лол|кекв|смех|угара)', "Дикий угар"),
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
    action_counts = {}

    all_text = " ".join([m.get("text", "") for m in chat_messages or [] if isinstance(m, dict)]).lower()
    if vod_title:
        all_text += " " + str(vod_title).lower()

    # Detect streamers
    for pattern, name in KNOWN_STREAMERS.items():
        if re.search(r'\b' + re.escape(pattern) + r'\b', all_text, re.I):
            streamer_counts[name] = streamer_counts.get(name, 0) + 1

    # Detect actions
    for regex, action_name in ACTION_MAP:
        if re.search(regex, all_text, re.I):
            action_counts[action_name] = action_counts.get(action_name, 0) + 1

    top_streamers = [s for s, _ in sorted(streamer_counts.items(), key=lambda x: x[1], reverse=True)[:2]]
    top_actions = [a for a, _ in sorted(action_counts.items(), key=lambda x: x[1], reverse=True)]

    clean_msgs = _clean_chat_messages(chat_messages)
    return {
        "streamers": top_streamers,
        "actions": top_actions,
        "raw_sample": clean_msgs[:20]
    }


def generate_offline_title(segments, punchline_time, chat_context=None, vod_title=None, max_len=65):
    """Smart offline NLP title synthesizer that generates meaningful, event-based titles."""
    chat = chat_context or {}
    streamers = chat.get("streamers", [])
    actions = chat.get("actions", [])

    # Priority 1: Streamer + Action (e.g. "БУСТЕР: БЕШЕНЫЙ ЗАЕЗД")
    if streamers and actions:
        if len(streamers) >= 2:
            return f"{streamers[0]} и {streamers[1]}: {actions[0]}"[:max_len]
        return f"{streamers[0]}: {actions[0]}"[:max_len]

    # Priority 2: Streamer + VOD title context
    if streamers and vod_title:
        clean_vod = re.sub(r'[^\w\sа-яА-ЯёЁ–-]', '', str(vod_title)).strip()
        vod_words = [w for w in clean_vod.split() if len(w) > 3][:3]
        if vod_words:
            return f"{streamers[0]}: {' '.join(vod_words)}"[:max_len]
        return f"{streamers[0]}: Дикий угар"

    # Priority 3: Action + VOD Context
    if actions:
        if vod_title:
            short_vod = " ".join(str(vod_title).split()[:2])
            return f"{actions[0]} на стриме"[:max_len]
        return f"{actions[0]}"

    # Priority 4: Meaningful phrase extracted from Whisper transcript (clean, without chopped words)
    if segments:
        meaningful_phrases = []
        for s in segments:
            t = s.get("text", "").strip()
            # Must be a substantial complete clause (at least 3 words, not cut off)
            if len(t.split()) >= 3 and not t.endswith("...") and not re.search(r'\b(что-то|как-то|мне не|я одну)\b', t, re.I):
                meaningful_phrases.append(t)
        if meaningful_phrases:
            best_phrase = _TITLE_TRIM.sub("", max(meaningful_phrases, key=len))
            return best_phrase[:max_len]

    # Final guaranteed fallback
    return "Эпичный момент на стриме"


def call_llm_title_api(prompt_data, api_key=None, provider="hybrid", timeout=4):
    """Call LLM API (Ollama / Qwen2.5, DeepSeek, Gemini, OpenAI) for viral clip titles."""
    sys_instruction = (
        "Ты — топовый редактор клипов для Twitch, Shorts и TikTok. "
        "Придумай ВИРУСНОЕ, СМЫСЛОВОЕ и ЦЕПЛЯЮЩЕЕ название для клипа на русском языке (от 3 до 5 слов).\n\n"
        "ПРАВИЛА:\n"
        "1. Название ОБЯЗАНО описывать СОБЫТИЕ (что произошло: фейл, победа, реакция, спор, донат, заезд, клатч, угарный момент).\n"
        "2. Если в контексте упоминаются стримеры (Бустер, Меллстрой, Эвелон, Зубарев, Братишкин, Папич и др.), ОБЯЗАТЕЛЬНО назови их имя!\n"
        "3. КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО просто цитировать случайный обрывок фразы стримера.\n"
        "4. Верни ТОЛЬКО текст заголовка, без кавычек, без точки в конце и без пояснений."
    )

    user_prompt = (
        f"Название стрима: {prompt_data.get('vod_title', '')}\n"
        f"Реакции и комментарии зрителей в чате: {', '.join(prompt_data.get('chat_sample', []))}\n"
        f"Расшифровка речи в клипе: {prompt_data.get('transcript_text', '')}\n\n"
        "Сформулируй цепляющее название клипа (3-5 слов):"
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
                "options": {"num_predict": 30, "temperature": 0.6}
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data.get("response", "").strip().strip('"\'')
                if title and len(title.split()) >= 2:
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
                "temperature": 0.6
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["choices"][0]["message"]["content"].strip().strip('"\'')
                if title and len(title.split()) >= 2:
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
                "temperature": 0.6
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["choices"][0]["message"]["content"].strip().strip('"\'')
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
                    "temperature": 0.6
                }
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["candidates"][0]["content"]["parts"][0]["text"].strip().strip('"\'')
                return title

    except Exception:
        return None


def generate_clip_title(segments, punchline_time, chat_messages=None, vod_title=None,
                        provider="hybrid", api_key=None, max_len=60):
    """Main entrypoint for contextual title generation."""
    chat_ctx = _extract_chat_context(chat_messages, punchline_time, vod_title=vod_title)

    # Extract clean transcript text across the clip
    transcript_text = ""
    if segments:
        snippet_segs = [s.get("text", "") for s in segments if s.get("text")]
        transcript_text = " ".join(snippet_segs)

    # Try LLM / Open Source Model if available
    if provider in ("hybrid", "llm", "ollama", "qwen", "deepseek"):
        prompt_data = {
            "vod_title": vod_title or "",
            "chat_sample": chat_ctx.get("raw_sample", []),
            "transcript_text": transcript_text
        }
        ai_title = call_llm_title_api(prompt_data, api_key=api_key, provider=provider)
        if ai_title and len(ai_title.strip()) > 3:
            return _TITLE_TRIM.sub("", ai_title)[:max_len]

    # Offline Smart Semantic NLP Engine
    offline_title = generate_offline_title(segments, punchline_time, chat_context=chat_ctx,
                                           vod_title=vod_title, max_len=max_len)
    return offline_title
