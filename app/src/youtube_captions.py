"""Pull a YouTube video's own captions (creator-uploaded or auto-generated)
as an ASR-shaped segment list, so 'Sequential' mode can snap clip boundaries
to real transcript timing without running faster-whisper on every buffer it
downloads.

Boundary-snapping there only needs to know where phrases start and end (see
cutter.py's use of speech.snap_to_phrases) — never a fresh transcription. And
YouTube already ran one for almost every public video with speech: fetching
it is one HTTP request for the WHOLE video, against a full Whisper pass PER
CLIP. When captions aren't available (privated video, no speech, captions
disabled) or fail to parse, callers get ([], None) and fall back to ASR
exactly as before — nothing here can fail a run, only miss a speedup.
"""
import json
import os
import re
import subprocess
import tempfile
import urllib.request

import progress
from config import yt_dlp_cmd


def _dump_json(url, save_to=None):
    cmd = yt_dlp_cmd("--no-playlist", "--skip-download", "--dump-single-json", url)
    result = progress.run_cancellable(cmd, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", check=True, timeout=60)
    info = json.loads(result.stdout)
    if save_to:
        # Тот же ответ целиком — загрузчик буферов берёт его через
        # --load-info-json и не разбирает страницу видео заново на каждый клип.
        with open(save_to, "w", encoding="utf-8") as f:
            f.write(result.stdout)
    return info


def fetch_info(url, save_to=None):
    """Полный JSON видео от yt-dlp (и копия в `save_to`) или None при сбое."""
    try:
        return _dump_json(url, save_to)
    except InterruptedError:
        raise
    except Exception as e:
        print(f"Could not read YouTube video info ({e}).")
        return None


def _base_language(key):
    """'en-orig' / 'en-US' / 'EN' -> 'en'."""
    return (key or "").split("-")[0].lower() or None


def original_language(info):
    """Язык, на котором ГОВОРЯТ в видео, или None, если понять нельзя.

    У видео с автосубтитрами YouTube в `automatic_captions` лежат не только
    они, но и их машинные переводы на ~150 языков, и ключ `ru` у английского
    видео — это перевод (проверено 2026-10-04 на QMzxNfX-uAg: 157 дорожек,
    оригинал помечен `en-orig`). Поэтому язык речи берётся из пометки
    `-orig`, затем из поля `language` самого видео, затем — если дорожка одна,
    переводам взяться неоткуда — из неё.
    """
    auto = info.get("automatic_captions") or {}
    orig = [k for k in auto if k.endswith("-orig")]
    if orig:
        return _base_language(orig[0][:-len("-orig")])
    if info.get("language"):
        return _base_language(info["language"])
    if len(auto) == 1:
        return _base_language(next(iter(auto)))
    return None


def _first_url(tracks, key):
    formats = tracks.get(key) or []
    return formats[0]["url"] if formats else None


def _pick_track(subs, auto, target, original):
    """(ключ дорожки, URL, автоматическая ли) на языке `target`, или (None, None, False).

    Авторская дорожка — если она на нужном языке. Автоматическая — только
    оригинал: `<язык>-orig`, а без пометки — ключ языка, и то лишь когда это
    язык речи видео, а не перевод на него.
    """
    for key in sorted(subs, key=lambda k: (k != target, k)):
        if _base_language(key) == target and _first_url(subs, key):
            return key, _first_url(subs, key), False
    for key in (f"{target}-orig", target):
        if key == target and target != original:
            continue
        if _first_url(auto, key):
            return key, _first_url(auto, key), True
    return None, None, False


def _json3_url(url):
    # YouTube's timedtext endpoint accepts fmt=json3 regardless of which
    # format yt-dlp originally listed the track under — a documented quirk,
    # not something yt-dlp exposes as a format choice of its own. json3 is
    # used deliberately over vtt: YouTube's auto-caption vtt is a "roll-up"
    # transcript where consecutive cues repeat overlapping words for a live
    # display effect, which turns a naive parse into massive duplication.
    # json3 gives the same words as flat, non-overlapping events instead.
    base = re.sub(r"[?&]fmt=[^&]*", "", url)
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}fmt=json3"


def _fetch_json3(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _fetch_json3_ytdlp(url, lang, automatic, info_path=None):
    """Тот же трек, скачанный самим yt-dlp — когда прямой запрос отбит.

    Прямой запрос к timedtext YouTube всё чаще получает 429 (2026-09-27 —
    на каждом прогоне подряд, и прогон уходил в распознавание речи: 13 с на
    клип). yt-dlp тот же трек отдаёт за секунду: у него свои заголовки и
    cookies. С `info_path` страница видео заново не разбирается.
    """
    with tempfile.TemporaryDirectory() as tmp:
        cmd = yt_dlp_cmd("--no-playlist", "--no-warnings", "--skip-download",
                         "--write-auto-subs" if automatic else "--write-subs",
                         "--sub-langs", lang, "--sub-format", "json3",
                         "-o", os.path.join(tmp, "captions"),
                         *(["--load-info-json", info_path] if info_path else [url]))
        progress.run_cancellable(cmd, capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", check=True, timeout=60)
        path = os.path.join(tmp, f"captions.{lang}.json3")
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.load(f)


def _parse_json3(data):
    """json3 timedtext -> [{start, end, text, words}], ABSOLUTE video seconds
    (this is the whole video's transcript, not one clip's) — same shape
    speech.get_speech_segments returns for a buffer, so every downstream
    consumer (snap_to_phrases, subs.write_ass) needs no changes at all.

    A word's end is the next word's start (or the cue's own end for the
    last word) — json3 doesn't carry per-word duration, only start offsets.
    """
    segments = []
    for ev in data.get("events", []):
        segs = ev.get("segs")
        t0 = ev.get("tStartMs")
        if not segs or t0 is None:
            continue
        words = []
        for seg in segs:
            text = (seg.get("utf8") or "").strip()
            if not text:
                continue
            start = (t0 + seg.get("tOffsetMs", 0)) / 1000.0
            words.append({"word": text, "start": start, "end": None, "probability": 1.0})
        if not words:
            continue
        cue_end = (t0 + ev["dDurationMs"]) / 1000.0 if ev.get("dDurationMs") else words[-1]["start"] + 1.0
        cue_end = max(cue_end, words[-1]["start"] + 0.2)
        for i, w in enumerate(words):
            w["end"] = words[i + 1]["start"] if i + 1 < len(words) else cue_end
        segments.append({
            "start": words[0]["start"],
            "end": cue_end,
            "text": " ".join(w["word"] for w in words),
            "words": words,
        })
    return segments


def fetch_captions(url, language=None, info=None, info_path=None):
    """(segments, used_language) for the WHOLE video, in absolute seconds —
    slice_to_window() carves out one clip's buffer-relative window from it.
    Prefers a creator-uploaded track over auto-generated captions, and only
    ever in the language actually spoken (see original_language) — never a
    machine translation. `language` forces that language; None means "find
    out". ([], None) on anything short of a clean parse, or when there is no
    track in the spoken language: the caller then runs ASR. `info` — уже
    полученный JSON видео (fetch_info), чтобы не спрашивать YouTube дважды;
    `info_path` — его копия на диске для запасного пути через yt-dlp.
    """
    if info is None:
        try:
            info = _dump_json(url)
        except InterruptedError:
            raise
        except Exception as e:
            print(f"Could not list YouTube captions ({e}); falling back to ASR.")
            return [], None

    subs = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    original = original_language(info)
    target = _base_language(language) or original
    if target is None:
        print("YouTube captions: spoken language unknown; using local ASR instead.")
        return [], None
    lang, track_url, automatic = _pick_track(subs, auto, target, original)
    if not track_url:
        print(f"YouTube captions: no track in the spoken language ({target}); "
              f"using local ASR instead.")
        return [], None

    try:
        segments = _parse_json3(_fetch_json3(_json3_url(track_url)))
    except InterruptedError:
        raise
    except Exception as e:
        print(f"Could not read YouTube captions directly ({e}); retrying through yt-dlp.")
        try:
            segments = _parse_json3(_fetch_json3_ytdlp(url, lang, automatic, info_path))
        except InterruptedError:
            raise
        except Exception as e2:
            print(f"Could not read YouTube captions ({e2}); falling back to ASR.")
            return [], None

    if not segments:
        return [], None

    print(f"Using YouTube's own captions ({len(segments)} cues, {lang}) instead of local ASR.")
    return segments, target


def slice_to_window(segments, window_start, window_end):
    """Segments overlapping [window_start, window_end) in the whole-video
    list from fetch_captions, rebased to start at 0 — the exact
    buffer-relative shape speech.get_speech_segments returns for one
    downloaded buffer.
    """
    sliced = []
    for seg in segments:
        if seg["end"] <= window_start or seg["start"] >= window_end:
            continue
        words = [
            {**w, "start": w["start"] - window_start, "end": w["end"] - window_start}
            for w in seg.get("words", [])
        ]
        sliced.append({
            "start": seg["start"] - window_start,
            "end": seg["end"] - window_start,
            "text": seg["text"],
            "words": words,
        })
    return sliced
