"""Contextual title generation engine for Peakclip clips.

Combines transcript, Twitch chat reaction signals, and stream metadata to
generate catchy, content-aware clip titles (e.g. "Заезд Бустера и Эвелона").
Supports LLM APIs (Gemini/OpenAI) with seamless fallback to offline Chat NLP.
"""
import os
import re
import json
import urllib.request
import urllib.error

_TITLE_TRIM = re.compile(r'^[\s\-–—,.!?:;"\']+|[\s\-–—,.:;"\']+$')

# Common Russian streamer / personality names commonly found in chat
KNOWN_STREAMERS = {
    "бустер", "booster", "эвелон", "evelone", "братишкин", "bratishkinoff",
    "зубарев", "zubarefff", "каша", "kasha", "акул", "akul", "фреймтеймер",
    "frametamer", "неколай", "nekoglai", "строго", "strogo", "парадеевич",
    "paradeevich", "кореш", "koreshzy", "пчелкин", "pchelkin", "десаут",
    "глад валакас", "папич", "papich", "дред", "dread", "пёпич"
}

# Keywords indicating specific actions / events in clip
ACTION_KEYWORDS = {
    "гонка": "Заезд",
    "заезд": "Заезд",
    "дрифт": "Дрифт",
    "клатч": "Клатч",
    "дуэль": "Дуэль",
    "драка": "Драка",
    "авария": "Авария",
    "байк": "Гонка на байках",
    "машина": "Заезд на машинах",
    "тачка": "Заезд на тачках",
    "фейл": "Эпичный фейл",
    "сейв": "Бешеный сейв",
    "финал": "Финал заезда",
    "реакция": "Реакция",
}


def _extract_chat_context(chat_messages, punchline_time, window_before=15.0, window_after=5.0):
    """Extract and aggregate chat keywords & mentioned streamers near punchline."""
    if not chat_messages:
        return {"streamers": [], "actions": [], "raw_sample": []}

    start_t = punchline_time - window_before
    end_t = punchline_time + window_after

    recent_text = []
    streamer_counts = {}
    action_counts = {}

    for msg in chat_messages:
        t = msg.get("time", 0) if isinstance(msg, dict) else getattr(msg, "time", 0)
        text = msg.get("text", "") if isinstance(msg, dict) else getattr(msg, "text", "")
        if not text or t < start_t or t > end_t:
            continue

        recent_text.append(text)
        lower_text = text.lower()

        # Check streamer mentions
        for st in KNOWN_STREAMERS:
            if st in lower_text:
                streamer_counts[st] = streamer_counts.get(st, 0) + 1

        # Check action keywords
        for kw, action_title in ACTION_KEYWORDS.items():
            if kw in lower_text:
                action_counts[action_title] = action_counts.get(action_title, 0) + 1

    top_streamers = [s.capitalize() for s, _ in sorted(streamer_counts.items(), key=lambda x: x[1], reverse=True)[:2]]
    top_actions = [a for a, _ in sorted(action_counts.items(), key=lambda x: x[1], reverse=True)]

    return {
        "streamers": top_streamers,
        "actions": top_actions,
        "raw_sample": recent_text[:15]
    }


def generate_offline_title(segments, punchline_time, chat_context=None, max_len=65):
    """Generate title using offline transcript & chat NLP heuristics."""
    chat = chat_context or {}
    streamers = chat.get("streamers", [])
    actions = chat.get("actions", [])

    # If chat identifies both action and streamers: e.g. "Заезд Бустера и Эвелона"
    if actions and streamers:
        action_name = actions[0]
        if len(streamers) >= 2:
            title = f"{action_name} {streamers[0]} и {streamers[1]}"
        else:
            title = f"{action_name} {streamers[0]}"
        return title[:max_len]

    if actions:
        title = f"{actions[0]} в кадре" if len(actions[0]) < 10 else actions[0]
        if streamers:
            title = f"{actions[0]} ({streamers[0]})"
        return title[:max_len]

    # Fallback to punchline phrase from Whisper transcript
    if not segments:
        return None

    window_start = punchline_time - 10.0
    window_end = punchline_time + 3.0
    candidates = [
        (s["start"], s["end"], s["text"]) for s in segments
        if s.get("text") and s["text"].strip() and s["start"] < window_end and s["end"] > window_start
    ]
    if not candidates:
        candidates = [(s["start"], s["end"], s["text"]) for s in segments if s.get("text") and s["text"].strip()]

    if not candidates:
        return None

    best = max(candidates, key=lambda c: (len(c[2].split()), c[0]))
    raw_title = _TITLE_TRIM.sub("", " ".join(best[2].split()))
    if not raw_title:
        return None

    if len(raw_title) > max_len:
        cut = raw_title[:max_len].rsplit(" ", 1)[0]
        raw_title = (cut or raw_title[:max_len]).rstrip(" ,.-") + "..."

    return raw_title[0].upper() + raw_title[1:] if raw_title else None


def call_llm_title_api(prompt_data, api_key=None, provider="hybrid", timeout=4):
    """Call LLM API (Ollama / Local Open-Source Models, Gemini, or OpenAI) for titles.

    Supports:
    - Ollama (Local Open Source: Qwen 2.5, DeepSeek, Llama 3) via http://localhost:11434
    - Local OpenAI-compatible endpoints (vLLM, LM Studio, Jan) via LOCAL_LLM_URL / OPENAI_BASE_URL
    - Cloud APIs (Gemini / OpenAI / DeepSeek / OpenRouter) via API keys
    """
    sys_instruction = (
        "Ты — топовый редактор клипов для Twitch/YouTube Shorts. "
        "Придумай яркий, виральный заголовок для клипа на русском языке (от 3 до 6 слов). "
        "Верни ТОЛЬКО текст заголовка, без кавычек, без точки в конце и без пояснений."
    )

    user_prompt = (
        f"Название VOD: {prompt_data.get('vod_title', '')}\n"
        f"Реакции чата: {', '.join(prompt_data.get('chat_sample', []))}\n"
        f"Расшифровка речи: {prompt_data.get('transcript_text', '')}\n"
        "Сгенерируй название клипа:"
    )

    # 1. Try local Ollama first if running or explicitly requested
    ollama_host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    ollama_model = os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")
    if provider in ("ollama", "qwen", "deepseek") or "OLLAMA_HOST" in os.environ:
        try:
            url = f"{ollama_host}/api/generate"
            payload = {
                "model": ollama_model,
                "system": sys_instruction,
                "prompt": user_prompt,
                "stream": False,
                "options": {"num_predict": 40, "temperature": 0.7}
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data.get("response", "").strip().strip('"\'')
                if title:
                    return title
        except Exception:
            pass

    # 2. Try custom Local LLM (LM Studio / vLLM / LocalAI) if base URL specified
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
                "max_tokens": 40,
                "temperature": 0.7
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["choices"][0]["message"]["content"].strip().strip('"\'')
                if title:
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
                "max_tokens": 40,
                "temperature": 0.7
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["choices"][0]["message"]["content"].strip().strip('"\'')
                return title

        else:  # Default to Gemini API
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
                    "maxOutputTokens": 40,
                    "temperature": 0.7
                }
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                title = res_data["candidates"][0]["content"]["parts"][0]["text"].strip().strip('"\'')
                return title

    except Exception:
        # LLM failure or timeout -> silent fallback to offline NLP
        return None


def generate_clip_title(segments, punchline_time, chat_messages=None, vod_title=None,
                        provider="hybrid", api_key=None, max_len=60):
    """Main entrypoint for contextual title generation."""
    chat_ctx = _extract_chat_context(chat_messages, punchline_time) if chat_messages else {}

    # Extract transcript text snippet around punchline for context
    transcript_text = ""
    if segments:
        snippet_segs = [s.get("text", "") for s in segments if abs(s.get("start", 0) - punchline_time) < 10]
        transcript_text = " ".join(snippet_segs)

    # Try LLM / Open Source Model if requested or available
    if provider in ("hybrid", "llm", "ollama", "qwen", "deepseek"):
        prompt_data = {
            "vod_title": vod_title or "",
            "chat_sample": chat_ctx.get("raw_sample", []),
            "transcript_text": transcript_text
        }
        ai_title = call_llm_title_api(prompt_data, api_key=api_key, provider=provider)
        if ai_title:
            return _TITLE_TRIM.sub("", ai_title)[:max_len]

    # Offline Chat & Speech NLP fallback (100% free, 0MB RAM, zero API)
    offline_title = generate_offline_title(segments, punchline_time, chat_context=chat_ctx, max_len=max_len)
    return offline_title
