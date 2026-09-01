"""Per-candidate audio/transcript cache and transparent acoustic features."""
from __future__ import annotations

import glob
import json
import math
import os
import subprocess
import wave

import numpy as np
import speech
from config import CACHE_DIR, FFMPEG, YT_DLP
from cutter import format_time_int

ANALYSIS_RADIUS_SECONDS = 45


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

    return {
        "mean_rms_db": round(mean_db, 4),
        "peak_rms_db": round(peak_db, 4),
        "event_loudness_delta": round(event_db - mean_db, 4),
        "energy_variance": round(float(np.var(frame_db)), 4),
        "silence_count": silence_count,
        "silence_ratio": round(silence_ratio, 6),
        "speech_ratio": round(float(speech_ratio), 6),
        "speech_rate": round(float(speech_rate), 4),
    }


class CandidateMediaCache:
    def __init__(self, url, vod_id, model_size="base", language=None,
                 downloader=None, transcriber=None):
        self.url = url
        self.vod_id = str(vod_id)
        self.model_size = model_size
        self.language = language
        self.root = os.path.join(CACHE_DIR, "candidates", self.vod_id)
        self.downloader = downloader or self._download_audio
        self.transcriber = transcriber or self._transcribe

    def _paths(self, candidate_id):
        folder = os.path.join(self.root, candidate_id)
        return folder, os.path.join(folder, "audio.wav"), os.path.join(folder, "transcript.json")

    def _download_audio(self, start, end, wav_path):
        folder = os.path.dirname(wav_path)
        source_template = os.path.join(folder, "source.%(ext)s")
        command = [
            YT_DLP, "--ffmpeg-location", FFMPEG,
            "--download-sections", f"*{format_time_int(start)}-{format_time_int(end)}",
            "-f", "bestaudio/best", "-o", source_template, self.url,
        ]
        subprocess.run(command, check=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
        sources = [path for path in glob.glob(os.path.join(folder, "source.*"))
                   if not path.endswith((".part", ".ytdl"))]
        if not sources:
            raise RuntimeError("yt-dlp did not create an audio file")
        subprocess.run(
            [FFMPEG, "-y", "-i", sources[0], "-vn", "-ac", "1", "-ar", "16000", wav_path],
            check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        for source in sources:
            if os.path.abspath(source) != os.path.abspath(wav_path):
                try:
                    os.remove(source)
                except OSError:
                    pass

    def _transcribe(self, wav_path):
        return speech.get_speech_segments(wav_path, self.model_size, self.language)

    def enrich(self, candidate):
        enriched = dict(candidate)
        cid = candidate["candidate_id"]
        folder, wav_path, transcript_path = self._paths(cid)
        os.makedirs(folder, exist_ok=True)
        duration = float(candidate.get("vod_duration") or float("inf"))
        start = max(0.0, float(candidate["event_seconds"]) - ANALYSIS_RADIUS_SECONDS)
        end = min(duration, float(candidate["event_seconds"]) + ANALYSIS_RADIUS_SECONDS)
        enriched["analysis_window"] = {"start": start, "end": end}

        try:
            if not os.path.exists(wav_path):
                self.downloader(start, end, wav_path)
            enriched["audio_cache"] = wav_path
        except Exception as exc:
            print(f"Audio unavailable for {cid}: {exc}")
            enriched.update(transcript=[], transcript_text="", acoustic={}, media_status="audio_error")
            return enriched

        transcript = None
        if os.path.exists(transcript_path):
            try:
                with open(transcript_path, encoding="utf-8") as handle:
                    transcript = json.load(handle)
            except (OSError, ValueError, TypeError):
                transcript = None
        if transcript is None:
            try:
                transcript = self.transcriber(wav_path) or []
                with open(transcript_path, "w", encoding="utf-8") as handle:
                    json.dump(transcript, handle, ensure_ascii=False, indent=2)
            except Exception as exc:
                print(f"Transcript unavailable for {cid}: {exc}")
                transcript = []

        enriched["transcript"] = transcript
        enriched["transcript_text"] = " ".join(
            str(segment.get("text", "")).strip() for segment in transcript
            if segment.get("text")
        )
        try:
            enriched["acoustic"] = acoustic_features(
                wav_path, transcript, float(candidate["event_seconds"]) - start
            )
        except Exception as exc:
            print(f"Acoustic analysis unavailable for {cid}: {exc}")
            enriched["acoustic"] = {}
        enriched["media_status"] = "ok" if transcript else "no_transcript"
        return enriched

    def enrich_all(self, candidates):
        return [self.enrich(candidate) for candidate in candidates]
