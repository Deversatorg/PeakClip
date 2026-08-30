"""Optional local ASR (faster-whisper) used to cut on phrase boundaries.

Everything here degrades gracefully: if faster-whisper isn't installed or the
transcription fails, callers get an empty list and fall back to silence-based
cutting. Nothing in the pipeline hard-depends on this module.
"""
import os
import re
import subprocess
import textwrap

from config import FFMPEG

_model_cache = {}


def is_available():
    """True if faster-whisper can be imported."""
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def _get_model(model_size="base", compute_type="int8"):
    """Load (once per process) and cache the Whisper model."""
    key = (model_size, compute_type)
    if key not in _model_cache:
        from faster_whisper import WhisperModel
        print(f"Loading ASR model '{model_size}' (first run downloads it)...")
        # "auto" probes for CUDA and throws (cublas DLL not found) on machines
        # without a full CUDA runtime installed, even with an NVIDIA GPU present.
        # CPU is the reliable default here; int8 keeps it fast enough.
        _model_cache[key] = WhisperModel(model_size, device="cpu", compute_type=compute_type)
    return _model_cache[key]


def _extract_audio(video_path, wav_path):
    """16kHz mono wav — what Whisper wants, and fast to decode."""
    cmd = [FFMPEG, "-y", "-i", video_path, "-vn", "-ac", "1", "-ar", "16000", wav_path]
    subprocess.run(cmd, capture_output=True, check=True)
    return wav_path


def get_speech_segments(video_path, model_size="base", language=None):
    """Transcribe a buffer; return list of dicts with start, end, text, and words in buffer-relative seconds.

    Returns [] on any failure so the caller can fall back.
    """
    if not is_available():
        return []

    wav_path = f"{os.path.splitext(video_path)[0]}_asr.wav"
    try:
        _extract_audio(video_path, wav_path)
        model = _get_model(model_size)
        segments, _info = model.transcribe(
            wav_path,
            language=language,
            vad_filter=True,           # skip non-speech, keeps timings tight
            condition_on_previous_text=False,
            word_timestamps=True,
        )
        segments_with_words = []
        for s in segments:
            # s.words is a list of Word objects if word_timestamps=True
            word_list = []
            if getattr(s, "words", None):
                for w in s.words:
                    word_list.append({
                        "word": w.word.strip(),
                        "start": w.start,
                        "end": w.end,
                        "probability": w.probability
                    })
            segments_with_words.append({
                "start": s.start,
                "end": s.end,
                "text": s.text.strip(),
                "words": word_list
            })
        return segments_with_words
    except Exception as e:
        print(f"ASR unavailable for this clip ({e}); falling back to silence detection.")
        return []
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


def pick_title(segments, punchline_time, max_len=60):
    """Pick a clip title from the transcript, favouring the punchline line.

    The funniest line is usually the one spoken right before the chat erupted,
    so we look in a window ending just after the punchline and take the most
    substantial phrase there.
    """
    if not segments:
        return None

    window_start = punchline_time - 10.0
    window_end = punchline_time + 3.0
    candidates = [
        (s["start"], s["end"], s["text"]) for s in segments
        if s["text"] and s["text"].strip() and s["start"] < window_end and s["end"] > window_start
    ]
    if not candidates:
        candidates = [(s["start"], s["end"], s["text"]) for s in segments if s["text"] and s["text"].strip()]
    if not candidates:
        return None

    # Most substantial phrase in the window (word count), ties -> latest.
    best = max(candidates, key=lambda c: (len(c[2].split()), c[0]))
    title = _TITLE_TRIM.sub("", " ".join(best[2].split()))
    if not title:
        return None

    if len(title) > max_len:
        cut = title[:max_len].rsplit(" ", 1)[0]
        title = (cut or title[:max_len]).rstrip(" ,.-") + "..."

    return title[0].upper() + title[1:] if title else None
