"""Vertical (9:16) rendering of finished clips.

Everything about turning a finished 16:9 clip into a 1080x1920 file lives
here; cutter.py stays out of it. See the ladder of rungs in
docs/superpowers/specs/2026-08-30-vertical-format-design.md — this file
currently implements the geometry those rungs share.

src/ is not a package (no __init__.py — modules import each other as
top-level), so run it as a path, never with -m:

    py src/vertical.py --probe <clip>
"""
import argparse
import json
import os
import shutil
import subprocess
import time
from collections import namedtuple

from config import FFMPEG, FFPROBE

# The output frame will be determined by the resolution parameter.

# A source only a hair wider than 9:16 would yield a two-pixel crop — a full
# re-encode that changes nothing. Treat anything this close as already vertical.
RATIO_TOLERANCE = 0.01

# Strong enough that the side panels read as texture rather than as a second,
# competing picture.
BLUR_SIGMA = 30

# Same encoder settings the cutter already uses for clips, so a vertical file
# is not mysteriously heavier or lighter than its horizontal twin.
# +faststart matters here specifically: these play inline on the web page.
_VIDEO_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-movflags", "+faststart"]
_AUDIO_ARGS = ["-c:a", "aac", "-b:a", "160k"]

Geometry = namedtuple("Geometry", "src_w src_h fps duration")

CropGeometry = namedtuple(
    "CropGeometry",
    "crop_w crop_h x_max target_w target_h needed",
)


def _even(value):
    """Round to the nearest even integer.

    Odd dimensions are not merely untidy: libx264 with yuv420p rejects them,
    and the failure surfaces deep inside ffmpeg rather than here.
    """
    return int(round(value / 2.0)) * 2


def _parse_fraction(text):
    """Parse ffprobe's 'r_frame_rate' ("60/1", "30000/1001") into fps.

    Returns 0.0 for anything unusable — ffprobe reports "0/0" for streams it
    cannot judge, and a missing frame rate must not crash a render.
    """
    if not text:
        return 0.0
    try:
        if "/" in str(text):
            num, _, den = str(text).partition("/")
            den = float(den)
            return float(num) / den if den else 0.0
        return float(text)
    except (TypeError, ValueError):
        return 0.0


def crop_geometry(geom, resolution="1080p"):
    """Work out the 9:16 crop window for a source frame.

    The window is full source height and as wide as 9:16 allows, so there is
    exactly one degree of freedom left — its horizontal position. Every rung
    above rung 0 is ultimately just a different way of choosing that x.
    """
    res_map = {"1080p": (1080, 1920), "720p": (720, 1280), "480p": (480, 854)}
    target_w, target_h = res_map.get(resolution, (1080, 1920))
    target_ratio = target_w / target_h

    src_ratio = geom.src_w / geom.src_h if geom.src_h else 0.0
    needed = src_ratio > target_ratio + RATIO_TOLERANCE

    crop_w = min(_even(geom.src_h * target_ratio), _even(geom.src_w))
    crop_h = geom.src_h
    x_max = max(0, geom.src_w - crop_w)

    return CropGeometry(
        crop_w=crop_w,
        crop_h=crop_h,
        x_max=x_max,
        target_w=target_w,
        target_h=target_h,
        needed=needed,
    )


def clamp_x(x, crop):
    """Snap a proposed crop position to an even pixel inside the frame.

    Evening-out happens before clamping: rounding afterwards could push the
    window one pixel past x_max, which ffmpeg renders as a black edge instead
    of reporting as an error.
    """
    return max(0, min(_even(x), crop.x_max))


def probe_geometry(path):
    """Read a clip's real dimensions, frame rate and duration via ffprobe.

    Nothing is assumed about the source: clips are 1920x1080 today, but Twitch
    serves 720p VODs too, and hardcoding would silently mis-crop them.
    """
    cmd = [
        FFPROBE, "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate:format=duration",
        "-of", "json",
        path,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        data = json.loads(proc.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        width, height = int(stream["width"]), int(stream["height"])
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"Could not read video geometry from {path}: {e}")

    duration = 0.0
    try:
        duration = float((data.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        pass

    return Geometry(width, height, _parse_fraction(stream.get("r_frame_rate")), duration)


def has_audio(path):
    """True if the file carries an audio stream.

    Checked rather than assumed: mapping a missing audio stream is a hard
    ffmpeg error, and a vertical clip that silently lost its sound is worse
    than one that failed loudly.
    """
    cmd = [FFPROBE, "-v", "error", "-select_streams", "a:0",
           "-show_entries", "stream=codec_type", "-of", "csv=p=0", path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return "audio" in (proc.stdout or "")
    except subprocess.SubprocessError:
        return False


def vertical_path(clip_path, mode=None):
    """Where the vertical twin of a clip goes: alongside it, never replacing it.

    `mode` adds a suffix. A production run renders one rung per clip and wants
    the plain name, but a bench run renders several — without the suffix each
    would overwrite the last and the comparison would be of one mode against
    itself.
    """
    base, ext = os.path.splitext(clip_path)
    suffix = f"_vertical_{mode}" if mode else "_vertical"
    return f"{base}{suffix}{ext or '.mp4'}"


def _run_ffmpeg(cmd, what, cwd=None):
    """Run ffmpeg quietly, and on failure raise with the part of the error
    that actually says what went wrong (ffmpeg's last lines, not its banner)."""
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode != 0:
        tail = (result.stderr or "").strip().splitlines()[-3:]
        raise RuntimeError(f"{what} failed:\n  " + "\n  ".join(tail))
    return result


# --- Rung 0: blur letterbox ---------------------------------------------------

def build_blur_filter(crop, out_label="v"):
    """Filter graph for rung 0: whole frame kept, side panels filled with a
    blurred copy of itself.

    The background is centre-cropped to 9:16 *before* being scaled up, rather
    than upscaling the full frame and cropping after: same result, but it
    avoids a ~1.8x upscale of pixels that are about to be thrown away.

    format=yuv420p is not optional — without it the output can carry a pixel
    format browsers and social platforms refuse to decode.

    `out_label` names the output pad. Left at the default "v" for a
    stand-alone render; the merged buffer-to-vertical pass renames it so an
    ass filter can be chained onto the same graph afterwards.
    """
    return (
        "[0:v]split=2[bg][fg];"
        f"[bg]crop={crop.crop_w}:{crop.crop_h},"
        f"scale={crop.target_w}:{crop.target_h},gblur=sigma={BLUR_SIGMA}[bgb];"
        f"[fg]scale={crop.target_w}:-2[fgs];"
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,format=yuv420p[{out_label}]"
    )


def render_blur(clip_path, out_path, crop):
    """Render the blur-letterbox version of a clip. Returns out_path.

    This rung can always run: it needs nothing but ffmpeg, and it discards no
    picture. That is why it is the terminal fallback of the cascade — every
    smarter rung may decline, this one may not.
    """
    cmd = [FFMPEG, "-y", "-v", "error", "-i", clip_path,
           "-filter_complex", build_blur_filter(crop),
           "-map", "[v]", "-map", "0:a?",   # '?' so a silent clip still renders
           *_VIDEO_ARGS, *_AUDIO_ARGS, out_path]
    _run_ffmpeg(cmd, "Vertical blur render")
    return out_path


# --- Rung 1a: static crop -----------------------------------------------------

def centre_x(crop):
    """Dead-centre crop position. The baseline every smarter rung must beat."""
    return clamp_x(crop.x_max / 2.0, crop)


def build_crop_filter(crop, x):
    """Filter graph for a fixed crop window at horizontal position `x`.

    The cropped window (608x1080 from a 1080p source) is scaled up to the full
    1080x1920 target rather than delivered at its native size. That adds no
    detail, but every rung producing the same resolution is what keeps the
    bench comparison, the web player and the upload path from special-casing
    modes — and platforms handle the canonical size better than an odd one.

    `x` is clamped here rather than trusted: an out-of-frame window makes
    ffmpeg render a black edge instead of failing, which is easy to miss.
    """
    return (f"crop={crop.crop_w}:{crop.crop_h}:{clamp_x(x, crop)}:0,"
            f"scale={crop.target_w}:{crop.target_h},format=yuv420p")


def render_static_crop(clip_path, out_path, crop, x):
    """Render a clip cropped to a fixed vertical window. Returns out_path."""
    cmd = [FFMPEG, "-y", "-v", "error", "-i", clip_path,
           "-vf", build_crop_filter(crop, x),
           "-map", "0:v", "-map", "0:a?",
           *_VIDEO_ARGS, *_AUDIO_ARGS, out_path]
    _run_ffmpeg(cmd, "Vertical crop render")
    return out_path


def render_mode(clip_path, out_path, crop, mode, x=None):
    """Render one rung by name. The single place that knows the rung -> renderer
    mapping, so the bench, the cascade and the CLI cannot drift apart."""
    if mode == "blur":
        return render_blur(clip_path, out_path, crop)
    if mode == "crop":
        return render_static_crop(clip_path, out_path, crop,
                                  centre_x(crop) if x is None else x)
    raise ValueError(f"Unknown vertical mode: {mode!r}")


def build_vertical_graph(crop, mode, x=None, sub_filter=None):
    """filter_complex text for one rung, ending in a `[v]` pad.

    Shares the exact crop/blur math with render_mode's own stand-alone
    renders (via build_blur_filter / build_crop_filter) — this is only about
    wiring, not a second implementation of the geometry.

    `sub_filter` is an optional bare filter fragment (e.g.
    "ass=_burn_subs.ass:fontsdir=.") chained onto the *rendered* vertical
    frame, not the source: the ass canvas is authored for the 1080x1920
    output, and burning it before the crop/blur stage would let it get cropped
    or blurred away like any other pixel.
    """
    label = "vraw" if sub_filter else "v"
    if mode == "blur":
        graph = build_blur_filter(crop, out_label=label)
    elif mode == "crop":
        cx = centre_x(crop) if x is None else clamp_x(x, crop)
        graph = f"[0:v]{build_crop_filter(crop, cx)}[{label}]"
    else:
        raise ValueError(f"Unknown vertical mode: {mode!r}")
    if sub_filter:
        graph += f";[{label}]{sub_filter}[v]"
    return graph


def build_trim_vertical_cmd(in_name, out_name, clip_start, clip_end, graph):
    """Trim + vertical render (+ optional burned captions) in one ffmpeg pass.

    -ss before -i, length via -t: seeking after the input would leave the
    filter graph on buffer timestamps while the .ass is written relative to
    the clip, shifting every caption by clip_start. See the same note on
    cutter.build_cut_and_burn_cmd — the two passes must agree on this.
    """
    return [FFMPEG, "-y", "-v", "error",
            "-ss", f"{clip_start:.3f}",
            "-i", in_name,
            "-t", f"{clip_end - clip_start:.3f}",
            "-filter_complex", graph,
            "-map", "[v]", "-map", "0:a?",
            *_VIDEO_ARGS, *_AUDIO_ARGS, out_name]


def _render_trim_vertical(source_path, out_path, clip_start, clip_end, crop, mode, *,
                          x=None, sub_filter=None, cwd=None):
    """One ffmpeg pass: trim `source_path` to [clip_start, clip_end] and render
    the vertical rung, optionally with subtitles burned into the same pass.

    The seek is an INPUT option (-ss before -i, with -t for the length), which
    matters as soon as `sub_filter` is in play: seeking after the input leaves
    the filter graph looking at buffer timestamps while the .ass is written
    relative to the clip, so captions render shifted by exactly clip_start.
    Seeking on the input rebases timestamps to zero before filtering. Accurate
    seek is the default when re-encoding, so the cut stays frame-accurate.
    """
    in_name = os.path.basename(source_path) if cwd else source_path
    out_name = os.path.basename(out_path) if cwd else out_path
    cmd = build_trim_vertical_cmd(
        in_name, out_name, clip_start, clip_end,
        build_vertical_graph(crop, mode, x=x, sub_filter=sub_filter))
    what = "Vertical render" + (" + subtitles" if sub_filter else "")
    _run_ffmpeg(cmd, what, cwd=cwd)
    return out_path


def render_vertical_from_source(source_path, out_path, clip_start, clip_end, *,
                                mode="auto", x=None, sub_filter=None,
                                geometry=None, cwd=None, resolution="1080p"):
    """Render a clip's vertical twin straight off an un-trimmed source (the
    downloaded buffer), trimming to [clip_start, clip_end] and — if
    `sub_filter` is given — burning subtitles in the SAME ffmpeg pass.

    This exists so cutter.py can run the horizontal and vertical passes as two
    independent commands, both straight off the buffer, instead of chaining
    the vertical render off the already-cut horizontal clip (which serialises
    the two and, worse, would burn subtitles into the frame the vertical crop
    is about to be derived from — see the module-level warning about that).

    Otherwise mirrors render_vertical(): same cascade, same verification, same
    report shape, plus a `subs_burned` flag. If the combined render (rung +
    subtitles) fails for a candidate, this retries that candidate WITHOUT
    subtitles before giving up on it — a subtitle-burn glitch must not cost
    the vertical clip, only its captions.
    """
    started = time.time()
    report = {
        "out_path": None,
        "mode_requested": mode,
        "mode_used": None,
        "fallback_from": [],
        "confidence": 0.0,
        "analysis_seconds": 0.0,
        "subs_burned": False,
    }

    if mode in ("off", None):
        report["mode_used"] = "off"
        return report

    geom = geometry or probe_geometry(source_path)
    crop = crop_geometry(geom, resolution=resolution)
    if not crop.needed:
        report["mode_used"] = "off"
        report["fallback_from"].append("source is already 9:16 or taller")
        return report

    # verify_vertical checks rendered duration against this. The buffer runs
    # far longer than the clip; comparing against ITS duration would flag
    # every render as broken, so the window's own length is substituted in.
    clip_geom = geom._replace(duration=clip_end - clip_start)

    for candidate in _candidates_for(mode):
        attempts = (True, False) if sub_filter else (False,)
        for with_subs in attempts:
            try:
                _render_trim_vertical(source_path, out_path, clip_start, clip_end,
                                      crop, candidate, x=x,
                                      sub_filter=sub_filter if with_subs else None,
                                      cwd=cwd)
                problems = verify_vertical(out_path, source_path, clip_geom, crop)
            except (RuntimeError, ValueError) as e:
                tag = candidate if with_subs else f"{candidate} (no subtitles)"
                report["fallback_from"].append(f"{tag}: {e}")
                continue
            if problems:
                tag = candidate if with_subs else f"{candidate} (no subtitles)"
                report["fallback_from"].append(f"{tag}: " + "; ".join(problems))
                continue
            report["out_path"] = out_path
            report["mode_used"] = candidate
            report["confidence"] = 1.0
            report["subs_burned"] = with_subs
            report["analysis_seconds"] = round(time.time() - started, 2)
            return report

    report["analysis_seconds"] = round(time.time() - started, 2)
    return report


# --- Rung -1: bench comparison ------------------------------------------------

# Grows as rungs land. Order is left-to-right in the comparison strip, and
# deliberately runs simplest-first so the baseline sits on the left.
BENCH_MODES = ("blur", "crop")

BENCH_PANEL_W = 480     # per-panel width; four panels still fit on a laptop

# drawtext needs a real font file. Absolute Windows paths break ffmpeg's filter
# parser (same trap as sendcmd and libass), so the font is copied next to the
# output and referenced by bare name. Missing font simply means no labels.
_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)


def find_font():
    """First usable font file, or None if the system has none we know of."""
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def build_bench_filter(labels, panel_w=BENCH_PANEL_W, font_file=None):
    """Scale each rendered variant down, label it, and stack them side by side.

    `font_file` must be a bare filename resolved against ffmpeg's working
    directory — see the note on _FONT_CANDIDATES.
    """
    parts = []
    for i, label in enumerate(labels):
        chain = f"scale={panel_w}:-2"
        if font_file:
            chain += (f",drawtext=fontfile={font_file}:text='{label}'"
                      f":fontcolor=white:fontsize=28:box=1:boxcolor=black@0.6"
                      f":boxborderw=8:x=14:y=14")
        parts.append(f"[{i}:v]{chain}[p{i}]")

    if len(labels) == 1:
        return parts[0][:-4] + "[v]"

    stack_inputs = "".join(f"[p{i}]" for i in range(len(labels)))
    parts.append(f"{stack_inputs}hstack=inputs={len(labels)}[v]")
    return ";".join(parts)


def bench(clip_path, out_dir=None, modes=BENCH_MODES, panel_w=BENCH_PANEL_W):
    """Render one clip through every rung and stack the results for comparison.

    The whole ladder rests on the claim that rung N+1 beats rung N. Seen
    separately, weeks apart, that claim is unfalsifiable and the decision
    becomes taste; seen on one frame at the same instant, it is obvious.

    Returns (comparison_path, [variant_paths]). The individual variants are
    kept, not cleaned up — they are what you actually watch full-size.
    """
    geom = probe_geometry(clip_path)
    crop = crop_geometry(geom)
    if not crop.needed:
        raise RuntimeError(f"{os.path.basename(clip_path)} is already vertical "
                           f"— there is nothing to compare.")

    out_dir = out_dir or os.path.dirname(os.path.abspath(clip_path))
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(clip_path))[0]

    variants = []
    for mode in modes:
        path = os.path.join(out_dir, os.path.basename(vertical_path(f"{base}.mp4", mode)))
        print(f"  [{mode}] rendering...")
        render_mode(clip_path, path, crop, mode)
        variants.append(path)

    font_src = find_font()
    font_tmp = os.path.join(out_dir, "_bench_font.ttf") if font_src else None
    out_path = os.path.join(out_dir, f"{base}_bench.mp4")

    try:
        if font_tmp:
            shutil.copyfile(font_src, font_tmp)
        else:
            print("  (no system font found — panels will be unlabelled, "
                  f"left to right: {', '.join(modes)})")

        cmd = [FFMPEG, "-y", "-v", "error"]
        for path in variants:
            cmd += ["-i", os.path.basename(path)]
        cmd += [
            "-filter_complex",
            build_bench_filter(list(modes), panel_w,
                               os.path.basename(font_tmp) if font_tmp else None),
            "-map", "[v]", "-map", "0:a?",
            *_VIDEO_ARGS, *_AUDIO_ARGS,
            os.path.basename(out_path),
        ]
        # cwd + bare filenames throughout: absolute Windows paths break the
        # filter parser on the colon after the drive letter.
        _run_ffmpeg(cmd, "Bench comparison", cwd=out_dir)
    finally:
        if font_tmp and os.path.exists(font_tmp):
            try:
                os.remove(font_tmp)
            except OSError:
                pass

    return out_path, variants


# --- The cascade --------------------------------------------------------------

# Rungs `auto` is allowed to choose from, best first.
#
# Rung 1a (centre crop) is deliberately ABSENT. It exists as the measurement
# baseline every smarter rung must beat, and the very first bench run showed why
# it must never be chosen automatically: on a three-person talk show it framed
# the middle person — who was not speaking — and cut the other two out entirely.
# Blur keeps the whole picture and cannot fail, so until a rung with a real
# confidence measure lands (1b, then 2), auto means blur.
AUTO_CASCADE = ("blur",)

# Terminal fallback: discards no picture, needs nothing but ffmpeg, always works.
TERMINAL_MODE = "blur"


def _candidates_for(mode):
    """Rungs to try, in order, for a requested mode.

    Any explicit request still degrades to blur if it fails — that is the whole
    point of the cascade: a rung may decline, but the user still gets a clip.
    """
    if mode in ("off", None):
        return []
    candidates = list(AUTO_CASCADE) if mode == "auto" else [mode]
    if TERMINAL_MODE not in candidates:
        candidates.append(TERMINAL_MODE)
    return candidates


def render_vertical(clip_path, out_path, mode="auto", *, geometry=None, x=None, resolution="1080p"):
    """Render a clip's vertical twin, walking down the cascade until one works.

    Returns a report rather than just a path, so callers can record *which*
    rung actually ran and why the ones above it declined — a silent downgrade
    is the thing that makes automatic behaviour untrustworthy.
    """
    started = time.time()
    report = {
        "out_path": None,
        "mode_requested": mode,
        "mode_used": None,
        "fallback_from": [],
        "confidence": 0.0,
        "analysis_seconds": 0.0,
    }

    if mode in ("off", None):
        report["mode_used"] = "off"
        return report

    geom = geometry or probe_geometry(clip_path)
    crop = crop_geometry(geom, resolution=resolution)
    if not crop.needed:
        report["mode_used"] = "off"
        report["fallback_from"].append("source is already 9:16 or taller")
        return report

    for candidate in _candidates_for(mode):
        try:
            render_mode(clip_path, out_path, crop, candidate, x=x)
            problems = verify_vertical(out_path, clip_path, geom, crop)
        except (RuntimeError, ValueError) as e:
            report["fallback_from"].append(f"{candidate}: {e}")
            continue
        if problems:
            report["fallback_from"].append(f"{candidate}: " + "; ".join(problems))
            continue
        report["out_path"] = out_path
        report["mode_used"] = candidate
        # Placeholder until rungs that can actually be unsure exist (1b, 2):
        # today's rungs either render correctly or raise.
        report["confidence"] = 1.0
        break

    report["analysis_seconds"] = round(time.time() - started, 2)
    return report


def verify_vertical(out_path, source_path, source_geom, crop, tolerance=0.1):
    """Sanity-check a rendered vertical file. Returns a list of problems ([] = ok).

    Cheap insurance: a filter graph that silently produces the wrong size or
    drops the audio track still exits 0, so looking at the result is the only
    way to know. Audio is compared against the source, because a clip that
    genuinely had no sound must not be reported as broken.
    """
    problems = []
    try:
        geom = probe_geometry(out_path)
    except RuntimeError as e:
        return [str(e)]

    if (geom.src_w, geom.src_h) != (crop.target_w, crop.target_h):
        problems.append(f"size {geom.src_w}x{geom.src_h}, "
                        f"expected {crop.target_w}x{crop.target_h}")

    if source_geom.duration and abs(geom.duration - source_geom.duration) > tolerance:
        problems.append(f"duration {geom.duration:.2f}s vs source "
                        f"{source_geom.duration:.2f}s")

    if has_audio(source_path) and not has_audio(out_path):
        problems.append("audio track was lost")

    return problems


def describe(geom, crop):
    """One-line human summary, used by --probe and by the run log."""
    if not crop.needed:
        return (f"{geom.src_w}x{geom.src_h} @{geom.fps:g}fps "
                f"→ already 9:16 or taller, nothing to do")
    return (f"{geom.src_w}x{geom.src_h} @{geom.fps:g}fps "
            f"→ crop {crop.crop_w}, x∈[0,{crop.x_max}] "
            f"→ {crop.target_w}x{crop.target_h}")


def main():
    parser = argparse.ArgumentParser(
        description="Peakclip vertical (9:16) rendering"
    )
    parser.add_argument("clip", help="Path to a finished clip")
    parser.add_argument("--mode", choices=["blur", "crop"], default=None,
                        help="Rendering rung to use. Omit to only probe geometry")
    parser.add_argument("--probe", action="store_true",
                        help="Print the source geometry and the 9:16 crop window")
    parser.add_argument("-o", "--output", default=None,
                        help="Output file for --mode (default: <clip>_vertical.mp4), "
                             "or the output DIRECTORY for --bench (default: "
                             "next to the clip)")
    parser.add_argument("--x", type=int, default=None,
                        help="Crop position for --mode crop (default: centre). "
                             "Handy for eyeballing where the window should sit")
    parser.add_argument("--bench", action="store_true",
                        help="Render every rung and stack them side by side "
                             "for comparison")
    args = parser.parse_args()

    geom = probe_geometry(args.clip)
    crop = crop_geometry(geom)
    print(describe(geom, crop))

    if args.bench:
        out_path, variants = bench(args.clip, out_dir=args.output)
        print(f"\nComparison: {out_path}")
        for path in variants:
            print(f"  variant: {os.path.basename(path)}")
        return

    if args.probe or not args.mode:
        return

    if not crop.needed:
        print("Source is already vertical — nothing to render.")
        return

    out_path = args.output or vertical_path(args.clip)
    if args.mode == "blur":
        print(f"Rendering [blur] → {os.path.basename(out_path)} ...")
        render_blur(args.clip, out_path, crop)
    else:
        x = centre_x(crop) if args.x is None else clamp_x(args.x, crop)
        print(f"Rendering [crop x={x}] → {os.path.basename(out_path)} ...")
        render_static_crop(args.clip, out_path, crop, x)

    problems = verify_vertical(out_path, args.clip, geom, crop)
    if problems:
        print("PROBLEMS: " + "; ".join(problems))
        raise SystemExit(1)

    out_geom = probe_geometry(out_path)
    size_mb = os.path.getsize(out_path) / 1e6
    print(f"OK  {out_geom.src_w}x{out_geom.src_h}  "
          f"{out_geom.duration:.2f}s  {size_mb:.1f} MB")


if __name__ == "__main__":
    main()
