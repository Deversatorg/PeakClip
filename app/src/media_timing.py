"""Precisely decoded media windows with measured, content-bound cache receipts.

Do not stream-copy a requested section and assume its first packet is the
requested VOD timestamp. Resolve the stream, accurately seek while decoding,
bound output duration, then measure it before publishing the cache entry.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time
import wave

from config import FFMPEG, FFPROBE, yt_dlp_cmd
import progress

TIMING_VERSION = "accurate-window-v1"
AUDIO_TOLERANCE = 0.025
VIDEO_TOLERANCE = 0.150
EXACT_MEDIA_TIMEOUT = 180


class _MediaBudget:
    """One deadline shared by resolution, fallback, decoding and probing."""
    # Metadata is small. Checking each received byte prevents a slow HTTP
    # trickle from holding a large iter_content chunk beyond this deadline.
    response_chunk_size = 1
    def __init__(self, timeout):
        timeout = float(timeout)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Media timeout must be finite and positive")
        self.deadline = time.monotonic() + timeout

    def check_time(self):
        progress.check_cancelled()
        if time.monotonic() >= self.deadline:
            raise TimeoutError("Exact media operation timed out")

    def add_bytes(self, count):
        self.check_time()

    def wrap(self, runner):
        def run(command, **kwargs):
            self.check_time()
            remaining = self.deadline - time.monotonic()
            kwargs["timeout"] = min(kwargs.get("timeout", remaining), remaining)
            try:
                result = runner(command, **kwargs)
            except subprocess.TimeoutExpired:
                # TimeoutExpired includes the command, often a signed media URL.
                raise TimeoutError("Exact media operation timed out") from None
            self.check_time()
            return result
        return run


def checked_bounds(start, end):
    start, end = float(start), float(end)
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
        raise ValueError("Media bounds must be finite and 0 <= start < end")
    return start, end


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def measure_media(path, kind, runner=None):
    if kind == "audio":
        with wave.open(str(path), "rb") as handle:
            if (handle.getnchannels(), handle.getsampwidth(), handle.getframerate()) != (1, 2, 16000):
                raise ValueError("Expected mono PCM16 WAV at 16000 Hz")
            return {"duration": handle.getnframes() / 16000, "kind": kind}
    if kind != "video":
        raise ValueError("Unknown media kind")
    result = (runner or progress.run_cancellable)(
        [FFPROBE, "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,width,height", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    payload = json.loads(result.stdout)
    streams = payload.get("streams", [])
    if not {"audio", "video"}.issubset({s.get("codec_type") for s in streams}):
        raise ValueError("Preview requires both audio and video streams")
    return {"duration": float(payload["format"]["duration"]), "kind": kind,
            "height": max(s.get("height", 0) for s in streams)}


def timing_record(path, start, end, kind, runner=None):
    start, end = checked_bounds(start, end)
    measured = measure_media(path, kind, runner)
    duration = measured["duration"]
    tolerance = AUDIO_TOLERANCE if kind == "audio" else VIDEO_TOLERANCE
    if not math.isfinite(duration) or abs(duration - (end - start)) > tolerance:
        raise ValueError(f"Media duration mismatch: requested {end-start:.3f}s, got {duration:.3f}s")
    return {"version": TIMING_VERSION, "requested_start": start, "requested_end": end,
            **measured, "size": os.path.getsize(path), "sha256": file_sha256(path),
            "method": "accurate-seek-transcode-measured"}


def save_timing(path, record):
    """Atomic receipt; a crash between media and receipt publication fails closed."""
    folder = os.path.dirname(os.path.abspath(path))
    with tempfile.TemporaryDirectory(prefix="timing-receipt-", dir=folder) as tmp:
        receipt = Path(tmp) / "receipt.json"
        receipt.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(receipt, str(path) + ".timing.json")


def verified_timing(path, start, end, kind=None):
    """Legacy, corrupted or differently bounded files are never cache hits."""
    start, end = checked_bounds(start, end)
    try:
        with open(str(path) + ".timing.json", encoding="utf-8") as handle:
            record = json.load(handle)
        if not isinstance(record, dict) or record.get("kind") not in {"audio", "video"}:
            return None
        if (record.get("version") != TIMING_VERSION
                or record.get("requested_start") != start
                or record.get("requested_end") != end
                or (kind is not None and record.get("kind") != kind)
                or record.get("size") != os.path.getsize(path)
                or record.get("sha256") != file_sha256(path)):
            return None
        duration = float(record["duration"])
        tolerance = AUDIO_TOLERANCE if record.get("kind") == "audio" else VIDEO_TOLERANCE
        if not math.isfinite(duration) or abs(duration - (end - start)) > tolerance:
            return None
        return record
    except (OSError, ValueError, TypeError, KeyError):
        return None


def cut_exact_media(source, start, end, destination, *, kind="audio", source_start=0,
                    height=720, runner=None, timeout=EXACT_MEDIA_TIMEOUT, _budget=None):
    """Transcode a local file or resolved VOD URL; source_start locates a saved context."""
    start, end = checked_bounds(start, end)
    source_start = float(source_start)
    if not math.isfinite(source_start) or start < source_start:
        raise ValueError("Requested window precedes source context")
    if kind not in {"audio", "video"}:
        raise ValueError("Unknown media kind")
    budget = _budget or _MediaBudget(timeout)
    runner = budget.wrap(runner or progress.run_cancellable)
    destination = os.path.abspath(destination)
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="exact-media-", dir=os.path.dirname(destination)) as tmp:
        staged = os.path.join(tmp, "window.wav" if kind == "audio" else "window.mp4")
        # -ss input + transcoding retains FFmpeg's default accurate_seek. -t is
        # an OUTPUT duration. Do not use -c copy or truncate to integer seconds.
        command = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                   "-ss", f"{start-source_start:.6f}", "-i", str(source),
                   "-t", f"{end-start:.6f}"]
        if kind == "audio":
            command += ["-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
                        "-af", "asetpts=PTS-STARTPTS", "-c:a", "pcm_s16le"]
        else:
            command += ["-map", "0:v:0", "-map", "0:a:0",
                        "-vf", f"scale=-2:'trunc(min({int(height)},ih)/2)*2',setpts=PTS-STARTPTS",
                        "-af", "asetpts=PTS-STARTPTS", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "23", "-c:a", "aac", "-movflags", "+faststart"]
        try:
            runner(command + [staged], check=True, capture_output=True, text=True,
                   encoding="utf-8", errors="replace")
        except subprocess.CalledProcessError as exc:
            # Never bubble up a command containing a temporary signed URL.
            raise ValueError(f"FFmpeg extraction failed (exit {exc.returncode})") from None
        record = timing_record(staged, start, end, kind, runner)
        budget.check_time()
        os.replace(staged, destination)
        save_timing(destination, record)
        return record


def download_exact_media(url, start, end, destination, *, kind="audio", height=720, runner=None,
                         timeout=EXACT_MEDIA_TIMEOUT):
    """Resolve a single playable stream, without downloading or printing signed URLs."""
    checked_bounds(start, end)
    if kind not in {"audio", "video"}:
        raise ValueError("Unknown media kind")
    budget = _MediaBudget(timeout)
    runner = budget.wrap(runner or progress.run_cancellable)
    selection = "bestaudio/best" if kind == "audio" else f"best[height<={int(height)}]/best"
    try:
        resolved = runner(yt_dlp_cmd("--no-playlist", "--get-url", "-f", selection, "--", url),
                          check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except subprocess.CalledProcessError as exc:
        from utils import source_platform
        if source_platform(url) != "kick":
            raise ValueError(f"Media URL resolution failed (exit {exc.returncode})") from None
        from kick_vod import KickSourceError, metadata
        source = metadata(url, use_cache=False, budget=budget).get("source")
        if not source:
            raise KickSourceError("Kick не отдал видеопоток для анализа моментов") from None
        return cut_exact_media(source, start, end, destination,
                               kind=kind, height=height, runner=runner, _budget=budget)
    streams = [line.strip() for line in resolved.stdout.splitlines() if line.strip()]
    if len(streams) != 1 or not streams[0].startswith(("https://", "http://")):
        raise ValueError("Expected one HTTP media stream; refusing ambiguous extraction")
    return cut_exact_media(streams[0], start, end, destination,
                           kind=kind, height=height, runner=runner, _budget=budget)
