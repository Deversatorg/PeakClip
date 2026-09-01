import argparse
import csv
import glob
import os
import re
import shutil
import subprocess

import progress
import speech

# Aliased: create_clips takes a boolean parameter named `subtitles`, which would
# shadow the module inside the function body and turn every call into
# "'bool' object has no attribute ...". The alias keeps the public signature
# (pipeline.py and app.py pass subtitles=...) while leaving the module reachable.
import subtitles as subs
import vertical
from config import FFMPEG, YT_DLP
from utils import get_output_dir, sanitize_filename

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
            'candidate_id': item.get('candidate_id', ''),
            'label': item.get('time') or format_time_int(event_sec),
            'event_sec': float(event_sec),
            'clip_start': item.get('clip_start'),
            'clip_end': item.get('clip_end'),
        }
    return {'candidate_id': '', 'label': item, 'event_sec': float(parse_time(item)),
            'clip_start': None, 'clip_end': None}


def _safe_sub_name(sub_path):
    """A neutral filename for the subtitle file, used only while burning.

    A filter argument is torn apart by ffmpeg on ',' (filter separator) and ':'
    (option separator), and auto-titles routinely contain both — the title
    "Он ему поверил, и там от комментарии..." turned everything after the first
    comma into a filter name and failed with "Filter not found". Escaping this
    correctly needs two levels of ffmpeg quoting; copying the file to a name
    with nothing to escape does not.
    """
    return "_burn_subs" + os.path.splitext(sub_path)[1].lower()


_BURN_FONT_NAME = "_burn_font.ttf"


def _burn_subtitles(clip_path, sub_path, output_dir, style_id=None):
    """Hardcode subtitles into the clip (re-encode). Returns True on success.

    Run from output_dir with bare filenames: libass' filter syntax chokes on
    Windows drive letters and backslashes in absolute paths.

    The style's font file is copied in alongside and handed to libass via
    `fontsdir`. Family-name lookup goes through fontconfig, which has no config
    file on Windows and no fonts at all in the container — so without this the
    carefully chosen face is silently replaced by whatever libass falls back to.
    """
    tmp_name = "subbed_" + os.path.basename(clip_path)
    safe_sub = _safe_sub_name(sub_path)
    safe_sub_path = os.path.join(output_dir, safe_sub)
    tmp_path = os.path.join(output_dir, tmp_name)

    style = subs.STYLES.get(style_id or subs.DEFAULT_STYLE_ID,
                            subs.STYLES[subs.DEFAULT_STYLE_ID])
    font_src, _family = subs.resolve_font(style)
    font_path = os.path.join(output_dir, _BURN_FONT_NAME) if font_src else None

    # If the file is .ass, we use the ass filter directly. Otherwise subtitles filter.
    is_ass = safe_sub.endswith(".ass")
    filter_expr = f"ass={safe_sub}" if is_ass else f"subtitles={safe_sub}"
    if font_path:
        filter_expr += ":fontsdir=."

    cmd = [
        FFMPEG, "-y",
        "-i", os.path.basename(clip_path),
        "-vf", filter_expr,
        "-c:a", "copy",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        tmp_name,
    ]
    try:
        shutil.copyfile(sub_path, safe_sub_path)
        if font_path:
            shutil.copyfile(font_src, font_path)
        else:
            print("  No suitable font found; libass will substitute one.")
        # Explicit UTF-8: ffmpeg echoes the clip path back, and titles carry
        # Cyrillic and emoji. Windows would otherwise decode that output as
        # cp1252, blow up in subprocess' reader thread and leave us with no
        # stderr to report when a burn actually fails.
        result = subprocess.run(cmd, cwd=output_dir, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
        if result.returncode != 0 or not os.path.exists(tmp_path):
            print(f"  Subtitle burn-in failed: {(result.stderr or '').strip().splitlines()[-1:]}")
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            return False
        os.replace(tmp_path, clip_path)
        return True
    except OSError as e:
        print(f"  Subtitle burn-in failed: {e}")
        return False
    finally:
        for leftover in (safe_sub_path, font_path):
            if leftover and os.path.exists(leftover):
                try:
                    os.remove(leftover)
                except OSError:
                    pass


def create_clips(url, timestamps, max_duration=45, output_dir=None, re_encode=True,
                 use_asr=True, asr_model="base", language=None,
                 subtitles=True, burn_subs=False, auto_title=True,
                 vertical_mode="off", subtitle_style=None,
                 neutral_filenames=False):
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
        file_token = str(i + 1)
        if neutral_filenames and m['candidate_id']:
            file_token = sanitize_filename(m['candidate_id'])[:20]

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

        buffer_file = os.path.join(output_dir, f"buffer_{file_token}_{t.replace(':', '-')}.mp4")
        base_name = f"clip_{file_token}_{t.replace(':', '-')}"  # title may be appended later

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
                # Долгий всплеск чата растягивает окно на минуту и больше.
                # Раньше хвост просто отрубался по max_duration, а событие часто
                # лежит во второй половине окна — клип уезжал в раскачку, сам
                # момент и вся речь вокруг него в кадр не попадали (у клипа с
                # окном 10-91 с и событием на 61 с оставалось 10-45 с, то есть
                # без события вовсе). Держим событие в кадре с небольшой
                # раскачкой перед ним.
                lead = min(SETUP_LEAD, max_duration / 3.0)
                latest_start = clip_end - max_duration
                clip_start = min(max(relative_event - lead, clip_start), latest_start)
                clip_end = clip_start + max_duration
            if clip_end - clip_start < 5:
                clip_end = clip_start + min(15, max_duration)

            # --- D3: title from the punchline line of the transcript ---
            title = None
            if auto_title and segments:
                # Punchline ~ where the chat reaction began (before the lead-in),
                # but never outside the window we actually kept: on long spans
                # that point can land far from the clip and title it by a phrase
                # the viewer never hears.
                punchline = min(max(target_start + SETUP_LEAD, clip_start), clip_end)
                title = speech.pick_title(segments, punchline)
                if title:
                    print(f"Auto title: {title}")

            safe_title = sanitize_filename(title)[:50].rstrip(" .") if title else ""
            if safe_title:
                base_name = f"{base_name}_{safe_title}"
            output_file = os.path.join(output_dir, f"{base_name}.mp4")

            # --- D1: subtitles for the trimmed clip (clip-relative timing) ---
            sub_path = os.path.join(output_dir, f"{base_name}.ass")
            sub_count = 0
            if subtitles and segments:
                sub_count = subs.write_ass(segments, clip_start, clip_end, sub_path,
                                           style_id=subtitle_style)
                if sub_count:
                    print(f"Subtitles: {sub_count} lines -> {os.path.basename(sub_path)}")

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

            # --- Vertical 9:16 twin, rendered from the CLEAN clip ---
            # Deliberately before any subtitle burn-in: burning first would bake
            # captions into the frame that is about to be cropped or letterboxed.
            # A failure here must never cost us the horizontal clip, so it is
            # caught rather than allowed to abort the moment.
            vertical_file, vertical_used, vertical_conf = "", "", 0.0
            if vertical_mode != "off":
                progress.set_cut_step("собираю вертикаль")
                print(f"Rendering vertical 9:16 version [{vertical_mode}]...")
                try:
                    report = vertical.render_vertical(
                        output_file,
                        vertical.vertical_path(output_file),
                        mode=vertical_mode,
                    )
                    for note in report["fallback_from"]:
                        print(f"  declined -> {note}")
                    if report["out_path"]:
                        vertical_file = os.path.basename(report["out_path"])
                        vertical_used = report["mode_used"]
                        vertical_conf = report["confidence"]
                        print(f"  Vertical [{vertical_used}] -> {vertical_file} "
                              f"({report['analysis_seconds']}s)")
                    else:
                        print("  No vertical version produced; horizontal clip is unaffected.")
                except RuntimeError as e:
                    print(f"  Vertical rendering failed: {e}")

            if burn_subs and sub_count:
                # The .ass canvas is 1080x1920, so it lands correctly on the
                # vertical file; burn there first, while it is still clean.
                if vertical_file:
                    print("Burning subtitles into the vertical clip...")
                    if _burn_subtitles(os.path.join(output_dir, vertical_file),
                                       sub_path, output_dir, subtitle_style):
                        print("  Subtitles burned into the vertical clip.")

                # The horizontal clip is a different canvas: libass would scale
                # the vertical script down to the 16:9 frame and the caption
                # would come out about half the intended size. Re-render the
                # same lines against the clip's real geometry just for the burn.
                wide_sub, wide_tmp = sub_path, None
                try:
                    geom = vertical.probe_geometry(output_file)
                    if (geom.src_w, geom.src_h) != (subs.CANVAS_W, subs.CANVAS_H):
                        wide_tmp = os.path.join(output_dir, f"_wide_{base_name}.ass")
                        if subs.write_ass(segments, clip_start, clip_end, wide_tmp,
                                          style_id=subtitle_style,
                                          canvas=(geom.src_w, geom.src_h)):
                            wide_sub = wide_tmp
                except Exception as e:
                    # Cosmetic step: the clip itself is already on disk, so a
                    # failure here falls back to the vertical-canvas subtitles
                    # instead of costing the whole run.
                    print(f"  Could not size subtitles for this frame ({e}); "
                          f"burning the vertical-canvas subtitles as-is.")

                print("Burning subtitles into the clip...")
                if _burn_subtitles(output_file, wide_sub, output_dir, subtitle_style):
                    print("  Subtitles burned in.")
                if wide_tmp and os.path.exists(wide_tmp):
                    os.remove(wide_tmp)

            clip_records.append({
                'candidate_id': m['candidate_id'],
                'clip': os.path.basename(output_file),
                'event_time': t,
                'duration_s': round(clip_end - clip_start, 1),
                'title': title or "",
                'subtitle_lines': sub_count,
                'boundary_source': source,
                'vertical_file': vertical_file,
                'vertical_mode': vertical_used,
                'vertical_confidence': vertical_conf,
                'subtitle_style': (subtitle_style or subs.DEFAULT_STYLE_ID) if sub_count else "",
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
    parser.add_argument("--vertical", choices=["off", "blur", "crop", "auto"],
                        default="off",
                        help="Also render a 9:16 version of each clip (default: off)")
    parser.add_argument("--subtitle-style", choices=list(subs.STYLE_IDS),
                        default=subs.DEFAULT_STYLE_ID,
                        help="Caption look for burned-in subtitles")

    args = parser.parse_args()
    create_clips(args.url, args.times, args.max_duration, re_encode=not args.copy,
                 use_asr=not args.no_asr, asr_model=args.asr_model, language=args.language,
                 subtitles=not args.no_subs, burn_subs=args.burn_subs,
                 auto_title=not args.no_title, vertical_mode=args.vertical,
                 subtitle_style=args.subtitle_style)
