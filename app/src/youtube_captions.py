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
import re
import subprocess
import urllib.request

from config import YT_DLP


def _dump_json(url):
    cmd = [YT_DLP, "--no-playlist", "--skip-download", "--dump-single-json", url]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", check=True, timeout=60)
    return json.loads(result.stdout)


def _track_url(tracks, language):
    """First format's URL for `language` in a subtitles/automatic_captions
    dict, or for whatever language happens to be first if `language` isn't
    listed. Any listed format is an equally good starting point — see
    _json3_url, which turns it into the one we actually want."""
    if not tracks:
        return None
    langs = list(tracks.keys())
    lang = language if language in tracks else (langs[0] if langs else None)
    if lang is None:
        return None
    formats = tracks.get(lang) or []
    return formats[0]["url"] if formats else None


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


def fetch_captions(url, language=None):
    """(segments, used_language) for the WHOLE video, in absolute seconds —
    slice_to_window() carves out one clip's buffer-relative window from it.
    Prefers a creator-uploaded track over auto-generated captions in
    `language`; ([], None) on anything short of a clean parse.
    """
    try:
        info = _dump_json(url)
    except Exception as e:
        print(f"Could not list YouTube captions ({e}); falling back to ASR.")
        return [], None

    subs = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    track_url = _track_url(subs, language) or _track_url(auto, language)
    if not track_url:
        return [], None

    try:
        segments = _parse_json3(_fetch_json3(_json3_url(track_url)))
    except Exception as e:
        print(f"Could not read YouTube captions ({e}); falling back to ASR.")
        return [], None

    if not segments:
        return [], None

    print(f"Using YouTube's own captions ({len(segments)} cues) instead of local ASR.")
    used_lang = language if (language in subs or language in auto) else None
    return segments, used_lang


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
