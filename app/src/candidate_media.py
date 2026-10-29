"""Per-candidate audio/transcript cache and transparent acoustic features."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import wave
from contextlib import contextmanager

import numpy as np
import progress
import speech
from config import CACHE_DIR, FFMPEG
from candidate_cache_store import vod_lease
from media_timing import download_exact_media, timing_record, save_timing, verified_timing

MEDIA_CACHE_VERSION = "candidate-media-v3-exact"
# Old transcript files could contain false silence after an ASR runtime error.
# Invalidate only transcripts so verified audio stays reusable.
TRANSCRIPT_CACHE_SCHEMA = 3
DEFAULT_MAX_DURATION = 40
BOUNDARY_VERSION = "context-boundaries-v1"

# Extraction errors from media_timing deliberately contain no resolved media
# URL. Other downloader exceptions can contain temporary signed URLs, so they
# must remain type-only in the job log.
_SAFE_MEDIA_ERRORS = (
    r"Media URL resolution failed \(exit \d+\)",
    r"FFmpeg extraction failed \(exit \d+\)",
    r"Media duration mismatch: requested \d+\.\d+s, got \d+\.\d+s",
    r"Expected one HTTP media stream; refusing ambiguous extraction",
    r"Expected mono PCM16 WAV at 16000 Hz",
)


def _safe_media_error(exc):
    detail = str(exc)
    if isinstance(exc, ValueError) and any(
            re.fullmatch(pattern, detail) for pattern in _SAFE_MEDIA_ERRORS):
        return detail
    return type(exc).__name__


def _cache_component(value, name):
    """IDs become directory names; reject separators and traversal on every OS."""
    value = str(value)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError(f"Invalid {name} for candidate cache")
    return value


def bounded_transcript(segments, duration):
    """Keep ASR-relative timestamps inside the measured media, including words."""
    bounded = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        try:
            start, end = float(segment.get("start", 0)), float(segment.get("end", 0))
        except (ValueError, TypeError):
            continue
        if not (math.isfinite(start) and math.isfinite(end)):
            continue
        start, end = max(0.0, start), min(duration, end)
        if end <= start:
            continue
        item = dict(segment, start=start, end=end)
        if "words" in item:
            item["words"] = bounded_transcript(item["words"], duration)
        bounded.append(item)
    return sorted(bounded, key=lambda item: item["start"])


def analysis_bounds(candidate, max_duration=DEFAULT_MAX_DURATION):
    """Return the exact 12-40 second window that a reviewer can inspect."""
    event = float(candidate.get("event_seconds", 0.0))
    window = candidate.get("analysis_window") or {}
    start = window.get("start", candidate.get("preview_start", candidate.get("clip_start")))
    end = window.get("end", candidate.get("preview_end", candidate.get("clip_end")))
    start = max(0.0, float(start) - 8.0) if start is not None else max(0.0, event - 12.0)
    end = float(end) + 3.0 if end is not None else event + 20.0
    if window or candidate.get("preview_start") is not None:
        # Explicit preview bounds already contain the lead/tail padding.
        start = max(0.0, float(window.get("start", candidate.get("preview_start", start))))
        end = float(window.get("end", candidate.get("preview_end", end)))

    max_duration = min(DEFAULT_MAX_DURATION, max(12.0, float(max_duration)))
    if end - start > max_duration:
        start = max(0.0, event - min(10.0, max_duration / 3.0))
        end = start + max_duration
    if end - start < 12.0:
        missing = 12.0 - (end - start)
        start = max(0.0, start - missing / 2.0)
        end = start + 12.0
    duration = candidate.get("vod_duration")
    if duration:
        end = min(float(duration), end)
        start = max(0.0, min(start, end - min(5.0, end)))
    return round(start, 3), round(end, 3)


def transcript_features(transcript):
    segments = transcript or []
    text = " ".join(str(segment.get("text", "")).strip() for segment in segments).strip()
    words = re.findall(r"[\w'-]+", text.casefold(), flags=re.UNICODE)
    gaps = []
    ordered = sorted(segments, key=lambda segment: float(segment.get("start", 0.0)))
    for left, right in zip(ordered, ordered[1:]):
        gap = float(right.get("start", 0.0)) - float(left.get("end", 0.0))
        if gap >= 0.25:
            gaps.append(gap)
    laughter = sum(bool(re.search(r"(ха){2,}|kekw|omegalul|лол|ору|ржу", word))
                   for word in words)
    return {
        "segment_count": len(segments),
        "word_count": len(words),
        "unique_word_ratio": round(len(set(words)) / len(words), 6) if words else 0.0,
        "question_count": text.count("?"),
        "exclamation_count": text.count("!"),
        "laughter_token_ratio": round(laughter / len(words), 6) if words else 0.0,
        "pause_count": len(gaps),
        "mean_pause_seconds": round(float(np.mean(gaps)), 6) if gaps else 0.0,
        "max_pause_seconds": round(max(gaps), 6) if gaps else 0.0,
    }


def suggest_candidate_bounds(candidate, min_duration=12, max_duration=40):
    """Suggest readable bounds from chat, speech edges and Twitch consensus."""
    event = float(candidate.get("event_seconds", 0.0))
    window = candidate.get("analysis_window") or {}
    window_start = float(window.get("start", max(0.0, event - 12.0)))
    window_end = float(window.get("end", event + 20.0))
    start = float(candidate.get("clip_start", window_start))
    end = float(candidate.get("clip_end", window_end))

    intervals = (candidate.get("twitch") or {}).get("matched_intervals") or []
    if intervals:
        start = min(start, min(float(item["start"]) for item in intervals))
        end = max(end, max(float(item["end"]) for item in intervals))

    absolute_segments = [
        {
            "start": window_start + float(segment.get("start", 0.0)),
            "end": window_start + float(segment.get("end", 0.0)),
        }
        for segment in candidate.get("transcript") or []
        if float(segment.get("end", 0.0)) > float(segment.get("start", 0.0))
    ]
    relevant = [
        segment for segment in absolute_segments
        if segment["end"] >= start - 1.0 and segment["start"] <= end + 1.0
    ]
    if relevant:
        start = min(start, relevant[0]["start"])
        end = max(end, relevant[-1]["end"])

    # Keep the reaction away from both hard edges and bound expensive previews.
    start = min(start, event - 2.0)
    end = max(end, event + 2.0)
    start = max(window_start, start)
    end = min(window_end, end)
    if end - start > max_duration:
        start = max(window_start, event - min(10.0, max_duration / 3.0))
        end = min(window_end, start + max_duration)
        start = max(window_start, end - max_duration)
    if end - start < min_duration:
        missing = min_duration - (end - start)
        start = max(window_start, start - missing / 2.0)
        end = min(window_end, end + missing / 2.0)
        if end - start < min_duration:
            start = max(window_start, end - min_duration)
            end = min(window_end, start + min_duration)
    vod_duration = candidate.get("vod_duration")
    if vod_duration:
        end = min(float(vod_duration), end)
    return {
        "start": round(max(0.0, start), 3),
        "end": round(max(0.0, end), 3),
        "version": BOUNDARY_VERSION,
        "sources": {
            "chat": True,
            "speech": bool(relevant),
            "twitch": bool(intervals),
        },
    }


def _db(value):
    return 20.0 * math.log10(max(float(value), 1e-9))


def acoustic_features(wav_path, transcript=None, event_offset=None):
    """Calculate deterministic features from a PCM WAV without an ML model."""
    with wave.open(wav_path, "rb") as wav:
        channels = wav.getnchannels()
        sample_width = wav.getsampwidth()
        sample_rate = wav.getframerate()
        raw = wav.readframes(wav.getnframes())

    dtype_map = {1: np.uint8, 2: np.int16, 4: np.int32}
    if sample_width not in dtype_map:
        raise ValueError(f"unsupported WAV sample width: {sample_width}")
    samples = np.frombuffer(raw, dtype=dtype_map[sample_width]).astype(np.float64)
    if sample_width == 1:
        samples = samples - 128.0
        scale = 128.0
    else:
        scale = float(2 ** (8 * sample_width - 1))
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    samples /= scale

    frame_samples = max(1, int(sample_rate * 0.02))
    usable = len(samples) - (len(samples) % frame_samples)
    if usable <= 0:
        raise ValueError("empty WAV")
    frames = samples[:usable].reshape(-1, frame_samples)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    frame_db = 20.0 * np.log10(np.maximum(rms, 1e-9))
    mean_rms = float(np.sqrt(np.mean(samples * samples)))
    peak_rms = float(np.max(np.abs(samples)))
    mean_db = _db(mean_rms)
    peak_db = _db(peak_rms)

    event_frame = len(frame_db) // 2
    if event_offset is not None:
        event_frame = max(0, min(len(frame_db) - 1, int(float(event_offset) / 0.02)))
    radius = int(3.0 / 0.02)
    event_slice = rms[max(0, event_frame - radius):event_frame + radius + 1]
    event_db = _db(np.sqrt(np.mean(event_slice * event_slice))) if len(event_slice) else mean_db

    silence_threshold = max(-45.0, mean_db - 12.0)
    silent = frame_db < silence_threshold
    silence_count = int(np.sum(silent & np.concatenate(([True], ~silent[:-1]))))
    silence_ratio = float(np.mean(silent))

    transcript = transcript or []
    speech_seconds = sum(
        max(0.0, float(segment.get("end", 0)) - float(segment.get("start", 0)))
        for segment in transcript
    )
    duration = len(samples) / sample_rate
    speech_ratio = min(1.0, speech_seconds / duration) if transcript else 1.0 - silence_ratio
    word_count = sum(len(str(segment.get("text", "")).split()) for segment in transcript)
    speech_rate = (word_count / speech_seconds * 60.0) if speech_seconds > 0 else 0.0

    result = {
        "mean_rms_db": round(mean_db, 4),
        "peak_rms_db": round(peak_db, 4),
        "event_loudness_delta": round(event_db - mean_db, 4),
        "energy_variance": round(float(np.var(frame_db)), 4),
        "silence_count": silence_count,
        "silence_ratio": round(silence_ratio, 6),
        "speech_ratio": round(float(speech_ratio), 6),
        "speech_rate": round(float(speech_rate), 4),
    }
    result.update(transcript_features(transcript))
    return result


def attach_timing_diagnostic(candidate, max_duration=DEFAULT_MAX_DURATION):
    """Attach an inert timing proposal when the required local media is loaded.

    Existing preview/clip bounds are deliberately left untouched. Normal short
    preview enrichment records why a proposal could not be made; experiments
    can request the wider local bounds returned by ``timing_context_bounds``.
    """
    if not candidate.get("timing_trace"):
        return candidate

    from timing_refinement import (
        TIMING_PROPOSAL_VERSION,
        refine_timing,
        timing_context_bounds,
    )

    enriched = dict(candidate)
    confidence = "low"
    try:
        required_start, required_end = timing_context_bounds(enriched, max_duration)
        window = enriched.get("analysis_window") or {}
        actual_start = float(window["start"])
        actual_end = float(window["end"])
        if actual_start > required_start + .025 or actual_end < required_end - .025:
            proposal = {
                "version": TIMING_PROPOSAL_VERSION,
                "activated": False,
                "selected": False,
                "start": float(enriched.get("preview_start", enriched.get("clip_start", 0))),
                "end": float(enriched.get("preview_end", enriched.get("clip_end", 0))),
                "max_duration": float(max_duration),
                "timing_confidence": confidence,
                "reason_codes": ["timing_context_not_loaded"],
                "required_context": [required_start, required_end],
                "loaded_context": [actual_start, actual_end],
            }
        else:
            proposal = refine_timing(enriched, enriched, max_duration)
            confidence = proposal["timing_confidence"]
    except (KeyError, TypeError, ValueError) as exc:
        proposal = {
            "version": TIMING_PROPOSAL_VERSION,
            "activated": False,
            "selected": False,
            "timing_confidence": confidence,
            "reason_codes": ["timing_diagnostic_unavailable"],
            "error_type": type(exc).__name__,
        }
    enriched["timing_proposal"] = proposal
    enriched["timing_confidence"] = confidence
    return enriched


class CandidateMediaCache:
    def __init__(self, url, vod_id, model_size="base", language=None,
                 downloader=None, transcriber=None, cache_root=None):
        self.url = url
        self.vod_id = _cache_component(vod_id, "vod_id")
        self.model_size = model_size
        self.language = language
        self.root = cache_root or os.path.join(CACHE_DIR, "candidates", self.vod_id)
        self._lease_state = threading.local()
        self.downloader = downloader or self._download_audio
        self.uses_default_transcriber = transcriber is None
        self.transcriber = transcriber or self._transcribe

    @contextmanager
    def lease(self):
        """Protect this VOD's cache throughout a read/write batch."""
        depth = getattr(self._lease_state, "depth", 0)
        if depth:
            self._lease_state.depth = depth + 1
            try:
                yield
            finally:
                self._lease_state.depth -= 1
            return
        with vod_lease(os.path.dirname(self.root), self.vod_id):
            self._lease_state.depth = 1
            try:
                os.makedirs(self.root, exist_ok=True)
                os.utime(self.root, None)  # cache hits count as recent use
                yield
            finally:
                try:
                    os.utime(self.root, None)  # detect writes after a cleaner scan
                except OSError:
                    pass
                self._lease_state.depth = 0

    def _paths(self, candidate_id, start, end):
        folder = os.path.join(self.root, _cache_component(candidate_id, "candidate_id"))
        root = os.path.realpath(self.root)
        if os.path.commonpath((root, os.path.realpath(folder))) != root:
            raise ValueError("Candidate cache path leaves its root")
        digest = hashlib.sha1(
            f"{MEDIA_CACHE_VERSION}:{start:.3f}:{end:.3f}:{self.model_size}:"
            f"{self.language or 'auto'}".encode()
        ).hexdigest()[:12]
        return (
            folder,
            os.path.join(folder, f"audio_{digest}.wav"),
            os.path.join(folder, f"transcript_{digest}.json"),
        )

    def _download_audio(self, start, end, wav_path):
        return download_exact_media(self.url, start, end, wav_path, kind="audio",
                                    runner=progress.run_cancellable)

    def _transcribe(self, wav_path):
        # Язык один на запись: первый уверенный ответ голосования (~1.6 с на
        # кандидата) закрепляется для остальных — как в cutter. Ключ кэша и
        # проверка сохранённой расшифровки остаются на self.language (выбор
        # пользователя), иначе кэш промахивался бы до и после закрепления.
        language = self.language or getattr(self, "_pinned_language", None)
        segments, detected, confidence = speech.get_speech_segments(
            wav_path, self.model_size, language, with_confidence=True,
            raise_on_error=True)
        if language is None and detected and confidence >= speech.LANGUAGE_PIN_MIN:
            self._pinned_language = detected
        return segments

    @staticmethod
    def _audio_from_media(media_path, wav_path, duration=None):
        duration_args = ["-t", f"{duration:.6f}"] if duration is not None else []
        progress.run_cancellable(
            [FFMPEG, "-y", "-i", media_path, *duration_args, "-vn", "-ac", "1", "-ar", "16000", wav_path],
            check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=180,
        )

    def enrich(self, candidate, media_path=None, bounds=None, max_duration=DEFAULT_MAX_DURATION):
        with self.lease():
            return self._enrich_locked(candidate, media_path, bounds, max_duration)

    def _enrich_locked(self, candidate, media_path, bounds, max_duration):
        enriched = dict(candidate)
        cid = candidate["candidate_id"]
        start, end = bounds or analysis_bounds(candidate, max_duration=max_duration)
        folder, wav_path, transcript_path = self._paths(cid, start, end)
        os.makedirs(folder, exist_ok=True)
        enriched["analysis_window"] = {
            "start": start, "end": end, "version": MEDIA_CACHE_VERSION,
        }

        audio_stage = "cache_verify"
        try:
            media_timing = verified_timing(wav_path, start, end, "audio")
            if media_timing is None:
                audio_stage = "preview_verify" if media_path else "download"
                if media_path and verified_timing(media_path, start, end):
                    audio_stage = "preview_extract"
                    self._audio_from_media(media_path, wav_path, end-start)
                else:
                    audio_stage = "download"
                    self.downloader(start, end, wav_path)
                # Also verify injected downloaders and decoded preview audio.
                audio_stage = "output_verify"
                media_timing = timing_record(wav_path, start, end, "audio")
                audio_stage = "receipt_save"
                save_timing(wav_path, media_timing)
            enriched["audio_cache"] = wav_path
            enriched["media_timing"] = media_timing
        except InterruptedError:
            raise
        except Exception as exc:
            # Downloader exceptions may contain temporary signed media URLs.
            print(f"Audio unavailable for {cid} at {start:.3f}-{end:.3f} "
                  f"({audio_stage}): {_safe_media_error(exc)}")
            enriched.update(transcript=[], transcript_text="", acoustic={}, media_status="audio_error",
                            media_error_type=type(exc).__name__,
                            media_error_stage=audio_stage)
            return attach_timing_diagnostic(enriched, max_duration=max_duration)

        transcript = None
        transcript_error = None
        if os.path.exists(transcript_path):
            try:
                with open(transcript_path, encoding="utf-8") as handle:
                    payload = json.load(handle)
                    if (isinstance(payload, dict)
                            and payload.get("schema_version") == TRANSCRIPT_CACHE_SCHEMA
                            and payload.get("media_cache_version") == MEDIA_CACHE_VERSION
                            and payload.get("audio_sha256") == media_timing["sha256"]
                            and payload.get("analysis_window") == {"start": start, "end": end}
                            and payload.get("model_size") == self.model_size
                            and payload.get("language") == self.language):
                        transcript = payload.get("segments", [])
            except (OSError, ValueError, TypeError):
                transcript = None
        if transcript is None:
            if self.uses_default_transcriber and not speech.is_available():
                transcript = []
            else:
                try:
                    transcript = self.transcriber(wav_path) or []
                    transcript = bounded_transcript(transcript, media_timing["duration"])
                    with open(transcript_path, "w", encoding="utf-8") as handle:
                        json.dump({
                            "schema_version": TRANSCRIPT_CACHE_SCHEMA,
                            "media_cache_version": MEDIA_CACHE_VERSION,
                            "model_size": self.model_size,
                            "language": self.language,
                            "analysis_window": {"start": start, "end": end},
                            "audio_sha256": media_timing["sha256"],
                            "segments": transcript,
                        }, handle, ensure_ascii=False, indent=2)
                except InterruptedError:
                    raise
                except Exception as exc:
                    print(f"Transcript unavailable for {cid}: {exc}")
                    transcript_error = getattr(
                        exc, "original_error_type", type(exc).__name__)
                    transcript = []

        transcript = bounded_transcript(transcript or [], media_timing["duration"])
        enriched["transcript"] = transcript
        enriched["transcript_text"] = " ".join(
            str(segment.get("text", "")).strip() for segment in transcript
            if segment.get("text")
        )
        try:
            enriched["acoustic"] = acoustic_features(
                wav_path, transcript, float(candidate["event_seconds"]) - start
            )
        except InterruptedError:
            raise
        except Exception as exc:
            print(f"Acoustic analysis unavailable for {cid}: {exc}")
            enriched["acoustic"] = {}
        enriched["transcript_features"] = transcript_features(transcript)
        if transcript_error:
            enriched["media_status"] = "asr_error"
            enriched["media_error_type"] = transcript_error
        elif transcript:
            enriched["media_status"] = "ok"
        elif self.uses_default_transcriber and not speech.is_available():
            enriched["media_status"] = "asr_unavailable"
        else:
            enriched["media_status"] = "no_speech"
        enriched["media_feature_version"] = MEDIA_CACHE_VERSION
        enriched["suggested_bounds"] = suggest_candidate_bounds(enriched)
        incoming_baseline = candidate.get("timing_baseline") or {}
        incoming_suggested = candidate.get("suggested_bounds") or {}
        if (incoming_baseline.get("start") is not None
                and incoming_baseline.get("end") is not None):
            timing_baseline = {
                "start": float(incoming_baseline["start"]),
                "end": float(incoming_baseline["end"]),
                "source": str(incoming_baseline.get("source") or "incoming_timing_baseline"),
            }
        elif candidate.get("preview_start") is not None and candidate.get("preview_end") is not None:
            timing_baseline = {
                "start": float(candidate["preview_start"]),
                "end": float(candidate["preview_end"]),
                "source": "incoming_preview",
            }
        elif incoming_suggested.get("start") is not None and incoming_suggested.get("end") is not None:
            timing_baseline = {
                "start": float(incoming_suggested["start"]),
                "end": float(incoming_suggested["end"]),
                "source": "incoming_suggested_bounds",
            }
        else:
            timing_baseline = {
                "start": float(enriched["suggested_bounds"]["start"]),
                "end": float(enriched["suggested_bounds"]["end"]),
                "source": "current_suggested_bounds",
            }
        enriched["timing_baseline"] = timing_baseline
        return attach_timing_diagnostic(enriched, max_duration=max_duration)

    def enrich_timing(self, candidate, max_duration=DEFAULT_MAX_DURATION):
        """Load only the candidate-local context needed for timing diagnostics."""
        from timing_refinement import timing_context_bounds
        return self.enrich(
            candidate,
            bounds=timing_context_bounds(candidate, max_duration),
            max_duration=max_duration,
        )

    def enrich_all(self, candidates, media_paths=None, max_duration=DEFAULT_MAX_DURATION):
        media_paths = media_paths or {}
        with self.lease():
            enriched = []
            for candidate in candidates:
                progress.check_cancelled()
                enriched.append(self._enrich_locked(
                    candidate,
                    media_path=media_paths.get(candidate["candidate_id"]),
                    bounds=None,
                    max_duration=max_duration,
                ))
                progress.check_cancelled()
            return enriched
