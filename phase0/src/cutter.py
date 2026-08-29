import subprocess
import argparse
import os
import re

import csv
import glob

import progress
from config import FFMPEG, YT_DLP
from utils import get_output_dir, sanitize_filename
import speech

# --- Level 1 tuning constants -------------------------------------------------
PRE_ROLL = 25          # seconds downloaded before the event (room for the setup)
POST_ROLL = 15         # seconds downloaded after event+max_duration (room for reaction)
PADDING = 0.3          # seconds of breathing room added to each boundary
SETUP_LEAD = 6         # lead-in before the chat reaction starts (chat reacts AFTER
                       # the punchline, so the setup sits just before the spike)
DEFAULT_NOISE_DB = -30  # fallback silence threshold if loudness can't be measured
MIN_SILENCE = 0.35     # min pause length (s) counted as a cut point


def parse_time(time_str):
    parts = time_str.split(':')
    if len(parts) == 3:
        seconds = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    elif len(parts) == 2:
        seconds = int(parts[0]) * 60 + int(parts[1])
    else:
        seconds = int(parts[0])
    return seconds


def format_time_int(seconds):
    h = int(seconds) // 3600
    m = (int(seconds) % 3600) // 60
    s = int(seconds) % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def get_mean_volume(video_path):
    """Return the mean volume (dB) of the clip, or None. Used to adapt the
    silence threshold so pauses are found even under loud music/background."""
    cmd = [FFMPEG, "-i", video_path, "-af", "volumedetect", "-f", "null", "-"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    match = re.search(r"mean_volume:\s*(-?\d+\.?\d*) dB", result.stderr)
    return float(match.group(1)) if match else None


def get_silences(video_path, noise_db=DEFAULT_NOISE_DB, min_dur=MIN_SILENCE):
    cmd = [
        FFMPEG,
        "-i", video_path,
        "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}",
        "-f", "null", "-"
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)

    silences = []
    start_time = None
    for line in result.stderr.splitlines():
        if "silence_start" in line:
            match = re.search(r"silence_start: (-?\d+\.?\d*)", line)
            if match:
                start_time = float(match.group(1))
        elif "silence_end" in line:
            match = re.search(r"silence_end: (-?\d+\.?\d*)", line)
            if match and start_time is not None:
                end_time = float(match.group(1))
                # Cut at the middle of the silence so we never clip speech.
                silences.append((start_time + end_time) / 2)
                start_time = None

    return silences


def _normalize_moment(item):
    """Accept either a plain "0:09:45" string or an analyzer moment dict."""
    if isinstance(item, dict):
        event_sec = item.get('event_seconds')
        if event_sec is None:
            event_sec = parse_time(item['time'])
        return {
            'label': item.get('time') or format_time_int(event_sec),
            'event_sec': float(event_sec),
            'clip_start': item.get('clip_start'),
            'clip_end': item.get('clip_end'),
        }
    return {'label': item, 'event_sec': float(parse_time(item)), 'clip_start': None, 'clip_end': None}


def _burn_subtitles(clip_path, srt_path, output_dir):
    """Hardcode subtitles into the clip (re-encode). Returns True on success.

    Run from output_dir with bare filenames: libass' filter syntax chokes on
    Windows drive letters and backslashes in absolute paths.
    """
    tmp_name = "subbed_" + os.path.basename(clip_path)
    style = ("FontName=Arial,Fontsize=18,Bold=1,PrimaryColour=&H00FFFFFF,"
             "OutlineColour=&H00000000,Outline=2,Shadow=1,MarginV=40")
    cmd = [
        FFMPEG, "-y",
        "-i", os.path.basename(clip_path),
        "-vf", f"subtitles={os.path.basename(srt_path)}:force_style='{style}'",
        "-c:a", "copy",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        tmp_name,
    ]
    result = subprocess.run(cmd, cwd=output_dir, capture_output=True, text=True)
    tmp_path = os.path.join(output_dir, tmp_name)
    if result.returncode != 0 or not os.path.exists(tmp_path):
        print(f"  Subtitle burn-in failed: {result.stderr.strip().splitlines()[-1:]}")
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        return False
    os.replace(tmp_path, clip_path)
    return True


def create_clips(url, timestamps, max_duration=45, output_dir=None, re_encode=True,
                 use_asr=True, asr_model="base", language=None,
                 subtitles=True, burn_subs=False, auto_title=True):
    yt_dlp = YT_DLP
    if not os.path.exists(yt_dlp):
        print(f"yt-dlp.exe not found at {yt_dlp}")
        return

    if output_dir is None:
        output_dir = get_output_dir(url)

    asr_on = use_asr and speech.is_available()
    if use_asr and not asr_on:
        print("Note: faster-whisper not installed -> silence-based boundaries, "
              "no subtitles, no auto-titles.\n"
              "      Install with:  py -m pip install faster-whisper")

    clip_records = []

    for i, moment in enumerate(timestamps):
        m = _normalize_moment(moment)
        t = m['label']
        event_sec = m['event_sec']

        # --- Level 2: target window = the measured chat reaction span ---
        if m['clip_start'] is not None and m['clip_end'] is not None:
            # Lead-in so the setup that caused the reaction is inside the clip.
            target_start_abs = max(0, m['clip_start'] - SETUP_LEAD)
            target_end_abs = m['clip_end']
        else:
            target_start_abs = event_sec - 12
            target_end_abs = event_sec + 20

        # Buffer must cover the whole target window plus room to extend outward.
        buffer_start_sec = max(0, min(event_sec - PRE_ROLL, target_start_abs - 10))
        buffer_end_sec = max(event_sec + max_duration + POST_ROLL, target_end_abs + POST_ROLL)

        start_str = format_time_int(buffer_start_sec)
        end_str = format_time_int(buffer_end_sec)

        buffer_file = os.path.join(output_dir, f"buffer_{i+1}_{t.replace(':', '-')}.mp4")
        base_name = f"clip_{i+1}_{t.replace(':', '-')}"  # title may be appended later

        progress.set_cutting(i + 1, len(timestamps), t, "скачиваю фрагмент")
        print(f"\n--- Processing Clip {i+1} for event at {t} ---")
        print(f"Downloading buffer {start_str} to {end_str}...")

        cmd_dl = [
            yt_dlp,
            "--ffmpeg-location", FFMPEG,
            "--download-sections", f"*{start_str}-{end_str}",
            "-f", "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "-o", buffer_file,
            url
        ]

        try:
            subprocess.run(cmd_dl, check=True)

            progress.set_cut_step("ищу границы")
            # Adaptive silence threshold based on this clip's own loudness.
            mean_vol = get_mean_volume(buffer_file)
            if mean_vol is not None:
                noise_db = max(-45.0, min(-20.0, mean_vol - 6.0))
            else:
                noise_db = DEFAULT_NOISE_DB
            print(f"Mean volume: {mean_vol} dB -> silence threshold {noise_db:.0f} dB")

            silences = get_silences(buffer_file, noise_db=noise_db)
            print(f"Found {len(silences)} silences: {[round(s, 2) for s in silences]}")

            # Everything below is buffer-relative.
            relative_event = event_sec - buffer_start_sec
            target_start = max(0, target_start_abs - buffer_start_sec)
            target_end = target_end_abs - buffer_start_sec
            print(f"Chat-reaction target: {target_start:.1f}s -> {target_end:.1f}s "
                  f"(event at {relative_event:.1f}s)")

            clip_start, clip_end = target_start, target_end
            source = "chat span"

            # --- Level 3: snap to phrase boundaries so we never cut mid-sentence ---
            segments = speech.get_speech_segments(buffer_file, asr_model, language) if asr_on else []
            if segments:
                clip_start, clip_end = speech.snap_to_phrases(segments, target_start, target_end)
                source = f"chat span + ASR ({len(segments)} phrases)"
            else:
                # Fallback: nearest natural pauses around the target window.
                before = [s for s in silences if s <= target_start]
                if before:
                    clip_start = before[-1]
                after = [s for s in silences if s >= target_end]
                if after:
                    clip_end = after[0]
                if silences:
                    source = "chat span + silence"

            print(f"Boundaries from: {source}")

            # Breathing room so word onsets/tails aren't clipped.
            clip_start = max(0, clip_start - PADDING)
            clip_end = clip_end + PADDING

            # Guard rails: cap length, and avoid absurdly short clips.
            if clip_end - clip_start > max_duration:
                clip_end = clip_start + max_duration
            if clip_end - clip_start < 5:
                clip_end = clip_start + min(15, max_duration)

            # --- D3: title from the punchline line of the transcript ---
            title = None
            if auto_title and segments:
                # Punchline ~ where the chat reaction began (before the lead-in).
                punchline = target_start + SETUP_LEAD
                title = speech.pick_title(segments, punchline)
                if title:
                    print(f"Auto title: {title}")

            safe_title = sanitize_filename(title)[:50].rstrip(" .") if title else ""
            if safe_title:
                base_name = f"{base_name}_{safe_title}"
            output_file = os.path.join(output_dir, f"{base_name}.mp4")

            # --- D1: subtitles for the trimmed clip (clip-relative timing) ---
            srt_path = os.path.join(output_dir, f"{base_name}.srt")
            sub_count = 0
            if subtitles and segments:
                sub_count = speech.write_srt(segments, clip_start, clip_end, srt_path)
                if sub_count:
                    print(f"Subtitles: {sub_count} lines -> {os.path.basename(srt_path)}")

            progress.set_cut_step("режу и кодирую")
            print(f"Trimming: start={clip_start:.2f}s end={clip_end:.2f}s "
                  f"duration={clip_end - clip_start:.2f}s "
                  f"({'re-encode' if re_encode else 'copy'})")

            if re_encode:
                # -ss/-to AFTER -i = frame-accurate; re-encode = cut anywhere, no keyframe snap.
                cmd_trim = [
                    FFMPEG, "-y",
                    "-i", buffer_file,
                    "-ss", f"{clip_start:.3f}",
                    "-to", f"{clip_end:.3f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-c:a", "aac", "-b:a", "160k",
                    "-movflags", "+faststart",
                    output_file
                ]
            else:
                # Fast path: stream copy (instant) but boundaries snap to keyframes.
                cmd_trim = [
                    FFMPEG, "-y",
                    "-ss", f"{clip_start:.3f}",
                    "-to", f"{clip_end:.3f}",
                    "-i", buffer_file,
                    "-c", "copy",
                    output_file
                ]

            subprocess.run(cmd_trim, check=True)
            print(f"Clip successfully saved to {output_file}")

            if burn_subs and sub_count:
                print("Burning subtitles into the clip...")
                if _burn_subtitles(output_file, srt_path, output_dir):
                    print("  Subtitles burned in.")

            clip_records.append({
                'clip': os.path.basename(output_file),
                'event_time': t,
                'duration_s': round(clip_end - clip_start, 1),
                'title': title or "",
                'subtitle_lines': sub_count,
                'boundary_source': source,
            })

        except subprocess.CalledProcessError as e:
            print(f"Failed to create clip: {e}")
        finally:
            # Always clean up, including on failure: yt-dlp also leaves behind
            # .part downloads and per-format fragments next to the buffer.
            for leftover in glob.glob(f"{buffer_file}*"):
                try:
                    os.remove(leftover)
                except OSError:
                    pass

    if clip_records:
        index_path = os.path.join(output_dir, "clips.csv")
        with open(index_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(clip_records[0].keys()))
            writer.writeheader()
            writer.writerows(clip_records)
        print(f"\nClip index saved to {index_path}")

    return clip_records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Peakclip v3.1: Smart Cutter")
    parser.add_argument("url", help="Twitch VOD URL")
    parser.add_argument("--times", nargs="+", required=True, help="List of timestamps e.g. 0:01:35 0:11:20")
    parser.add_argument("--max-duration", type=int, default=45, help="Maximum duration of clip in seconds")
    parser.add_argument("--copy", action="store_true",
                        help="Fast stream-copy trim (instant, but boundaries snap to keyframes)")
    parser.add_argument("--no-asr", action="store_true",
                        help="Disable faster-whisper phrase-boundary snapping")
    parser.add_argument("--asr-model", default="base",
                        help="Whisper model size: tiny/base/small/medium (default: base)")
    parser.add_argument("--language", default=None,
                        help="Force ASR language, e.g. 'ru' or 'en' (default: auto-detect)")
    parser.add_argument("--no-subs", action="store_true", help="Don't write .srt subtitle files")
    parser.add_argument("--burn-subs", action="store_true",
                        help="Hardcode subtitles into the video (extra re-encode)")
    parser.add_argument("--no-title", action="store_true",
                        help="Don't derive clip titles from the transcript")

    args = parser.parse_args()
    create_clips(args.url, args.times, args.max_duration, re_encode=not args.copy,
                 use_asr=not args.no_asr, asr_model=args.asr_model, language=args.language,
                 subtitles=not args.no_subs, burn_subs=args.burn_subs,
                 auto_title=not args.no_title)
