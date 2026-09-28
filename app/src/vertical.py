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
import copy
import json
import os
import shutil
import subprocess
import threading
import time
from collections import OrderedDict, namedtuple
from dataclasses import dataclass

import asd
import encoder
import framing
import numpy as np
import timings
import webcam
from config import FFMPEG, FFPROBE

# The output frame will be determined by the resolution parameter.

# A source only a hair wider than 9:16 would yield a two-pixel crop — a full
# re-encode that changes nothing. Treat anything this close as already vertical.
RATIO_TOLERANCE = 0.01

# Размытый фон считается на уменьшенной вчетверо копии и растягивается обратно.
# Прежде было gblur=sigma=30 в полном размере, и на клипе 90 с 720p60 фон стоил
# больше, чем всё остальное в вертикали: граф без кодирования шёл 35.6 с. Замер
# вариантов на том же клипе (4 потока фильтров):
#
#   gblur sigma=30, полный размер          35.6 с   (было)
#   gblur sigma=7.5 на копии /4            25.0 с   SSIM 0.9984 к прежнему
#   boxblur 7:3 на копии /4                18.3 с   SSIM 0.9943, на глаз то же
#
# gblur дорог сам по себе, даже на кадре 180x320, а три прохода boxblur — это
# почти гауссиана: сигма 7.5 на копии, то есть те же ~30 в полном размере.
# Растягивается билинейно: в размытом фоне нет деталей, которые стоило бы
# беречь дорогим масштабированием. Сила размытия прежняя: боковые поля читаются
# как фактура, а не как вторая картинка, спорящая с основной.
BLUR_DOWNSCALE = 4
BLUR_BOX_RADIUS = 7
BLUR_BOX_POWER = 3

_AUDIO_ARGS = ["-c:a", "aac", "-b:a", "160k"]


def _video_args():
    """Те же настройки кодирования, что у горизонтального клипа.

    Раньше это была вторая копия одной и той же строки, и вертикальный файл мог
    незаметно оказаться тяжелее или легче своего горизонтального близнеца, если
    правили только одну. Теперь источник один — encoder.video_args, — а выбор
    кодировщика делается один раз за прогон.

    +faststart нужен именно здесь: эти файлы проигрываются прямо на странице.
    """
    return [*encoder.video_args(), "-movflags", "+faststart"]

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


LayoutGeometry = namedtuple(
    "LayoutGeometry",
    "top_h bottom_h pane_crop game_w game_h target_w target_h game_x_max game_roi",
)


ConferenceGeometry = namedtuple(
    "ConferenceGeometry",
    "top_h bottom_h speaker_w speaker_h target_w target_h grid_roi speaker_x_max",
)


DualGeometry = namedtuple(
    "DualGeometry",
    "top_crop bottom_crop top_h bottom_h target_w target_h",
)


def layout_geometry(crop, webcam_info, geom, face_centre=None, content_roi=None):
    """Геометрия зон раскладки «вебка сверху, экран снизу».

    Верхняя зона повторяет пропорции панели вебки, но ограничена 29-45% высоты кадра
    (560-864 px при 1080p). Если сработало ограничение, панель подрезается до
    пропорции зоны с центрированием по лицу.

    Нижняя зона занимает остаток высоты и содержит экран целиком. Это важное
    отличие от старой раскладки: раньше низ подрезался до пропорций зоны и в
    игровых/Discord-клипах пропадал контекст. Если уверенно найдено полное
    окно приложения, `content_roi` может сузить источник; сомнительная область
    никогда не используется.
    """
    if not webcam_info or not geom or not crop:
        return None

    target_w, target_h = crop.target_w, crop.target_h
    src_w, src_h = geom.src_w, geom.src_h
    px, py, pw, ph = webcam_info.box
    if pw <= 0 or ph <= 0 or target_h <= 0 or target_w <= 0:
        return None

    # Идеальная высота верхней зоны по формату вебки
    h_ideal = target_w * ph / float(pw)

    # Ограничения: 29% - 45% от target_h (560 - 864 px при 1080p)
    min_top = _even(target_h * (560.0 / 1920.0))
    max_top = _even(target_h * 0.45)
    top_h = _even(min(max_top, max(min_top, h_ideal)))

    bottom_h = target_h - top_h
    if bottom_h <= 0:
        return None

    if content_roi:
        rx, ry, rw, rh = (int(v) for v in content_roi[:4])
        if rw <= 0 or rh <= 0 or rx < 0 or ry < 0 or rx + rw > src_w or ry + rh > src_h:
            content_roi = None
    if not content_roi:
        content_roi = (0, 0, src_w, src_h)
    rx, ry, game_w, game_h = content_roi
    game_w, game_h = _even(game_w), _even(game_h)

    # Подрезка панели в исходнике, если пропорция зоны отличается от пропорции вебки
    target_top_ratio = target_w / float(top_h)
    pane_ratio = pw / float(ph)

    crop_px, crop_py, crop_pw, crop_ph = px, py, pw, ph
    if abs(pane_ratio - target_top_ratio) > 1e-4:
        if face_centre is None:
            face_centre = (px + pw / 2.0, py + ph / 2.0)
        fc_x, fc_y = face_centre

        if pane_ratio > target_top_ratio:
            # Панель шире зоны -> подрезаем по ширине с центрированием по fc_x
            crop_pw = _even(ph * target_top_ratio)
            crop_pw = min(pw, crop_pw)
            crop_px = int(round(fc_x - crop_pw / 2.0))
            crop_px = max(px, min(px + pw - crop_pw, crop_px))
            crop_px = _even(crop_px)
        else:
            # Панель выше зоны -> подрезаем по высоте с центрированием по fc_y
            crop_ph = _even(pw / target_top_ratio)
            crop_ph = min(ph, crop_ph)
            crop_py = int(round(fc_y - crop_ph / 2.0))
            crop_py = max(py, min(py + ph - crop_ph, crop_py))
            crop_py = _even(crop_py)

    return LayoutGeometry(
        top_h=top_h,
        bottom_h=bottom_h,
        pane_crop=(crop_px, crop_py, crop_pw, crop_ph),
        game_w=game_w,
        game_h=game_h,
        target_w=target_w,
        target_h=target_h,
        game_x_max=0,
        game_roi=(_even(rx), _even(ry), game_w, game_h),
    )


def conference_geometry(crop, geom):
    """Large active tile above a compact, complete conference grid."""
    top_h = _even(crop.target_h * 0.62)
    bottom_h = crop.target_h - top_h
    speaker_h = geom.src_h
    speaker_w = min(_even(speaker_h * crop.target_w / float(top_h)), geom.src_w)
    return ConferenceGeometry(
        top_h=top_h, bottom_h=bottom_h,
        speaker_w=speaker_w, speaker_h=speaker_h,
        target_w=crop.target_w, target_h=crop.target_h,
        grid_roi=(0, 0, geom.src_w, geom.src_h),
        speaker_x_max=max(0, geom.src_w - speaker_w),
    )


def _crop_around(centre, src_w, src_h, width, height):
    """Even, in-bounds crop centred on a face or other point of interest."""
    width = min(_even(width), _even(src_w))
    height = min(_even(height), _even(src_h))
    cx, cy = centre
    x = _even(max(0, min(src_w - width, cx - width / 2.0)))
    y = _even(max(0, min(src_h - height, cy - height / 2.0)))
    return (x, y, width, height)


def dual_geometry(crop, geom, centres):
    """Two stable people, one landscape crop per half of the phone frame."""
    if len(centres) < 2:
        return None
    top_h = _even(crop.target_h / 2.0)
    bottom_h = crop.target_h - top_h
    zone_ratio = crop.target_w / float(top_h)
    pane_w = min(_even(geom.src_w * 0.56), _even(geom.src_h * zone_ratio))
    pane_h = _even(pane_w / zone_ratio)
    ordered = sorted(centres[:2], key=lambda p: p[0])
    return DualGeometry(
        top_crop=_crop_around(ordered[0], geom.src_w, geom.src_h, pane_w, pane_h),
        bottom_crop=_crop_around(ordered[1], geom.src_w, geom.src_h, pane_w, pane_h),
        top_h=top_h, bottom_h=bottom_h,
        target_w=crop.target_w, target_h=crop.target_h,
    )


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
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                              encoding="utf-8", errors="replace")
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
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                              encoding="utf-8", errors="replace")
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

def blur_fill(width, height, cover=False):
    """Цепочка фильтров «кадр -> размытая заливка width x height».

    Общая для всех мест, где кадр подложен размытой копией (блюр, ручная рамка,
    нижняя половина раскладок): один рецепт — один вид фона во всех шаблонах.
    См. BLUR_DOWNSCALE о том, почему размывается уменьшенная копия.

    `cover` — вход другой формы: вписать с запасом и обрезать лишнее, как
    force_original_aspect_ratio=increase + crop. Без него вход уже нужной
    формы (блюр заранее вырезает середину 9:16) и просто масштабируется.

    Радиус boxblur не может превышать половину плоскости, а плоскость цветности
    у yuv420p вдвое меньше яркости, отсюда четверть меньшей стороны копии.
    """
    small_w = max(2, _even(width / BLUR_DOWNSCALE))
    small_h = max(2, _even(height / BLUR_DOWNSCALE))
    radius = max(1, min(BLUR_BOX_RADIUS, min(small_w, small_h) // 4))
    if cover:
        shrink = (f"scale={small_w}:{small_h}:force_original_aspect_ratio=increase"
                  f":force_divisible_by=2:flags=area,crop={small_w}:{small_h}")
    else:
        shrink = f"scale={small_w}:{small_h}:flags=area"
    return (f"{shrink},boxblur={radius}:{BLUR_BOX_POWER},"
            f"scale={width}:{height}:flags=bilinear")


def build_blur_filter(crop, out_label="v"):
    """Filter graph for rung 0: whole frame kept, side panels filled with a
    blurred copy of itself.

    The background is centre-cropped to 9:16 *before* being scaled, rather
    than scaling the full frame and cropping after: same result, fewer pixels
    pushed through the scaler.

    format=yuv420p is not optional — without it the output can carry a pixel
    format browsers and social platforms refuse to decode.

    `out_label` names the output pad. Left at the default "v" for a
    stand-alone render; the merged buffer-to-vertical pass renames it so an
    ass filter can be chained onto the same graph afterwards.
    """
    return (
        "[0:v]split=2[bg][fg];"
        f"[bg]crop={crop.crop_w}:{crop.crop_h},"
        f"{blur_fill(crop.target_w, crop.target_h)}[bgb];"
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
           *_video_args(), *_AUDIO_ARGS, out_path]
    _run_ffmpeg(cmd, "Vertical blur render")
    return out_path


def build_manual_filter(crop, manual_crop=None, out_label="v"):
    """Filter graph for user-selected manual crop window.

    manual_crop can be:
      - dict with keys 'x', 'y', 'width' (or 'w'), 'height' (or 'h')
      - tuple/list (x, y, w, h)
    Values may be normalized [0.0..1.0] or pixel coordinates.
    If the crop aspect ratio matches target 9:16 (within 2%), crops and scales
    directly via lanczos. Otherwise, scales the crop to fit inside 9:16 canvas
    and fills the remainder with blurred background.
    """
    src_w = crop.crop_w + crop.x_max
    src_h = crop.crop_h

    if manual_crop is None:
        px_w = crop.crop_w
        px_h = crop.crop_h
        px_x = centre_x(crop)
        px_y = 0
    else:
        if isinstance(manual_crop, dict):
            mx = manual_crop.get("x", 0.0)
            my = manual_crop.get("y", 0.0)
            mw = manual_crop.get("width", manual_crop.get("w", 1.0))
            mh = manual_crop.get("height", manual_crop.get("h", 1.0))
        elif isinstance(manual_crop, (list, tuple)) and len(manual_crop) >= 4:
            mx, my, mw, mh = manual_crop[:4]
        else:
            mx, my, mw, mh = 0.0, 0.0, 1.0, 1.0

        mx, my, mw, mh = float(mx), float(my), float(mw), float(mh)

        if mw <= 1.0 and mh <= 1.0:
            px_w = int(round(mw * src_w))
            px_h = int(round(mh * src_h))
            px_x = int(round(mx * src_w))
            px_y = int(round(my * src_h))
        else:
            px_w = int(round(mw))
            px_h = int(round(mh))
            px_x = int(round(mx))
            px_y = int(round(my))

        px_w = max(2, min(_even(px_w), src_w))
        px_h = max(2, min(_even(px_h), src_h))
        px_x = max(0, min(_even(px_x), src_w - px_w))
        px_y = max(0, min(_even(px_y), src_h - px_h))

    target_ratio = crop.target_w / float(crop.target_h)
    actual_ratio = px_w / float(px_h) if px_h else target_ratio

    if abs(actual_ratio - target_ratio) <= 0.02:
        return (f"[0:v]crop={px_w}:{px_h}:{px_x}:{px_y},"
                f"scale={crop.target_w}:{crop.target_h}:flags=lanczos,"
                f"format=yuv420p[{out_label}]")
    else:
        return (
            "[0:v]split=2[mbg][mfg];"
            f"[mbg]crop={crop.crop_w}:{crop.crop_h},"
            f"{blur_fill(crop.target_w, crop.target_h)}[mbgb];"
            f"[mfg]crop={px_w}:{px_h}:{px_x}:{px_y},"
            f"scale={crop.target_w}:{crop.target_h}:force_original_aspect_ratio=decrease[mfgfit];"
            f"[mbgb][mfgfit]overlay=(W-w)/2:(H-h)/2,format=yuv420p[{out_label}]"
        )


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
           *_video_args(), *_AUDIO_ARGS, out_path]
    _run_ffmpeg(cmd, "Vertical crop render")
    return out_path


def render_mode(clip_path, out_path, crop, mode, x=None, geom=None):
    """Render one rung by name. The single place that knows the rung -> renderer
    mapping, so the bench, the cascade and the CLI cannot drift apart.

    Ступени, которым нужен анализ, считают его прямо здесь по всему клипу: в
    отличие от каскада, сюда приходит уже обрезанный файл, а не буфер.
    """
    if mode == "blur":
        return render_blur(clip_path, out_path, crop)
    if mode in ("crop", "static"):
        if mode == "static" and x is None:
            geom = geom or probe_geometry(clip_path)
            analysis = _Framing(clip_path, 0.0, geom.duration, crop, geom, modes=(mode,))
            x = analysis.static_x if analysis.ok else centre_x(crop)
        return render_static_crop(clip_path, out_path, crop,
                                  centre_x(crop) if x is None else x)
    if mode in ("smart", "speakers", "asd"):
        geom = geom or probe_geometry(clip_path)
        analysis = _Framing(clip_path, 0.0, geom.duration, crop, geom, modes=(mode,))
        if not analysis.ok:
            raise RuntimeError("нечего анализировать: кадры не прочитались")
        # Все три ступени едут плавно внутри сегмента и прыгают на его границе.
        # Различаются они тем, что считается границей: у панорамы это монтажный
        # стык, у обеих «по говорящему» — смена реплики. Отличаются они между
        # собой только сигналом, которым эта смена определяется.
        if mode == "smart":
            points, shots = analysis.path, analysis.shots
        elif mode == "asd":
            points, shots = analysis.asd_path, analysis.asd_shots
        else:
            points, shots = analysis.speaker_path, analysis.speaker_shots
        if not points:
            raise RuntimeError(f"{mode}: траектории нет "
                               f"(треков {len(analysis.tracks)})")
        return render_dynamic_crop(clip_path, out_path, crop, points, shots=shots, mode=mode)
    if mode == "layout":
        geom = geom or probe_geometry(clip_path)
        analysis = _Framing(clip_path, 0.0, geom.duration, crop, geom, modes=(mode,))
        if not analysis.ok or not analysis.webcam:
            raise RuntimeError("layout: вебка не найдена")
        lg = analysis.layout_geom or layout_geometry(crop, analysis.webcam, geom)
        if not lg:
            raise RuntimeError("layout: не удалось рассчитать геометрию зон")
        gx = analysis.layout_x if analysis.layout_x is not None else (x if x is not None else 0)
        return render_layout(clip_path, out_path, lg, x=gx)
    raise ValueError(f"Unknown vertical mode: {mode!r}")


def build_layout_filter(layout_geom, x=0, out_label="v"):
    """Webcam on top, the complete streamer screen contained below."""
    px, py, pw, ph = layout_geom.pane_crop
    gx, gy, gw, gh = layout_geom.game_roi
    return (
        f"[0:v]split=2[pane][game];"
        f"[pane]crop={pw}:{ph}:{px}:{py},scale={layout_geom.target_w}:{layout_geom.top_h}:flags=lanczos[top];"
        f"[game]crop={gw}:{gh}:{gx}:{gy},split=2[gamebg][gamefg];"
        f"[gamebg]{blur_fill(layout_geom.target_w, layout_geom.bottom_h, cover=True)}[gamefill];"
        f"[gamefg]scale={layout_geom.target_w}:{layout_geom.bottom_h}:force_original_aspect_ratio=decrease:flags=lanczos[gamefit];"
        f"[gamefill][gamefit]overlay=(W-w)/2:0[bot];"
        f"[top][bot]vstack=inputs=2,format=yuv420p[{out_label}]"
    )


def layout_subtitle_anchor_y(layout_geom):
    """Seam-relative subtitle anchor on the canonical 1080x1920 ASS canvas."""
    canonical_seam = round(
        1920 * layout_geom.top_h / float(layout_geom.target_h))
    return min(1920 - 240, canonical_seam + 36)


def build_conference_filter(conference_geom, commands_file, x=0, out_label="v"):
    """Active participant above a compact copy of the complete call grid."""
    if not commands_file:
        raise ValueError("conference mode needs a sendcmd file")
    rx, ry, rw, rh = conference_geom.grid_roi
    sx = max(0, min(_even(x or 0), conference_geom.speaker_x_max))
    return (
        f"[0:v]split=2[speaker][grid];"
        f"[speaker]sendcmd=f={commands_file},"
        f"crop@speaker_crop={conference_geom.speaker_w}:{conference_geom.speaker_h}:{sx}:0,"
        f"scale={conference_geom.target_w}:{conference_geom.top_h}:flags=lanczos[top];"
        f"[grid]crop={rw}:{rh}:{rx}:{ry},split=2[gridbg][gridfg];"
        f"[gridbg]{blur_fill(conference_geom.target_w, conference_geom.bottom_h, cover=True)}[gridfill];"
        f"[gridfg]scale={conference_geom.target_w}:{conference_geom.bottom_h}:force_original_aspect_ratio=decrease:flags=lanczos[gridfit];"
        f"[gridfill][gridfit]overlay=(W-w)/2:0[bot];"
        f"[top][bot]vstack=inputs=2,format=yuv420p[{out_label}]"
    )


def build_dual_filter(dual_geom, out_label="v"):
    """Two fixed person crops; deliberately used only as a rare fallback."""
    tx, ty, tw, th = dual_geom.top_crop
    bx, by, bw, bh = dual_geom.bottom_crop
    return (
        f"[0:v]split=2[first][second];"
        f"[first]crop={tw}:{th}:{tx}:{ty},"
        f"scale={dual_geom.target_w}:{dual_geom.top_h}:flags=lanczos[top];"
        f"[second]crop={bw}:{bh}:{bx}:{by},"
        f"scale={dual_geom.target_w}:{dual_geom.bottom_h}:flags=lanczos[bot];"
        f"[top][bot]vstack=inputs=2,format=yuv420p[{out_label}]"
    )


def render_layout(clip_path, out_path, layout_geom, x=0):
    """Render a clip in webcam layout mode. Returns out_path."""
    cmd = [FFMPEG, "-y", "-v", "error", "-i", clip_path,
           "-filter_complex", build_layout_filter(layout_geom, x=x),
           "-map", "[v]", "-map", "0:a?",
           *_video_args(), *_AUDIO_ARGS, out_path]
    _run_ffmpeg(cmd, "Vertical layout render")
    return out_path


def _scale_path_for_target(path, crop):
    """Масштабирует траекторию и геометрию кадрирования под target_h (например, 1920).

    Используется для динамического сопровождения говорящего (asd, speakers):
    исходный кадр масштабируется до target_h (например, 3414x1920) ДО crop,
    а crop режет 1080x1920 с точностью до 1 пикселя без повторного апскейла.
    """
    if not path or crop.crop_h >= crop.target_h:
        return path, crop
    scale = float(crop.target_h) / float(crop.crop_h)
    src_w = crop.crop_w + crop.x_max
    scaled_w = _even(src_w * scale)
    scaled_x_max = max(0, scaled_w - crop.target_w)
    scaled_path = [
        (idx, max(0.0, min(float(x) * scale, float(scaled_x_max))))
        for idx, x in path
    ]
    scaled_crop = crop._replace(
        crop_w=crop.target_w,
        crop_h=crop.target_h,
        x_max=scaled_x_max,
    )
    return scaled_path, scaled_crop


def render_dynamic_crop(clip_path, out_path, crop, path_points, shots=None, mode="smart"):
    """Ступень 2a отдельным проходом: рамка едет по готовой траектории.

    `shots` — отрезки, внутри которых движение сглаживается; на их границах
    рамка прыгает. Без них вся траектория считается одним отрезком.

    Файл команд кладётся рядом с выходом и подаётся ffmpeg голым именем при
    cwd=каталог — абсолютный путь ломает разбор фильтра на двоеточии после
    буквы диска.
    """
    work_dir = os.path.dirname(os.path.abspath(out_path))
    name = f"_sendcmd_{os.getpid()}.txt"
    if mode in ("speakers", "asd"):
        path_to_use, crop_to_use = _scale_path_for_target(path_points, crop)
        even_pixel = False
    else:
        path_to_use, crop_to_use = path_points, crop
        even_pixel = None
    with open(os.path.join(work_dir, name), "w", encoding="utf-8") as f:
        f.write(build_sendcmd(path_to_use, crop_to_use, shots=shots, even_pixel=even_pixel))
    try:
        graph = build_vertical_graph(crop, mode, x=path_to_use[0][1],
                                     commands_file=name)
        cmd = [FFMPEG, "-y", "-v", "error", "-i", os.path.abspath(clip_path),
               "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
               *_video_args(), *_AUDIO_ARGS, os.path.basename(out_path)]
        _run_ffmpeg(cmd, "Vertical dynamic render", cwd=work_dir)
    finally:
        _drop_commands_file(name, work_dir)
    return out_path


def build_vertical_graph(crop, mode, x=None, sub_filter=None, commands_file=None,
                         layout_geom=None, conference_geom=None, dual_geom=None,
                         manual_crop=None):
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
    elif mode in ("crop", "static"):
        # 1a и 1b отличаются только тем, откуда взялся x: центр кадра или
        # карта важности. Рендер у них общий, и это не совпадение — 1b
        # обязана побеждать 1a именно выбором положения, а не картинкой.
        cx = centre_x(crop) if x is None else clamp_x(x, crop)
        graph = f"[0:v]{build_crop_filter(crop, cx)}[{label}]"
    elif mode in ("smart", "speakers", "asd"):
        if not commands_file:
            raise ValueError(f"{mode} mode needs a sendcmd file")
        # Имя файла подаётся голым, а ffmpeg запускается с cwd=output_dir.
        # Абсолютный путь здесь ломает разбор фильтра: двоеточие после буквы
        # диска ffmpeg принимает за разделитель опций. Тот же класс бага уже
        # был у subtitles= в прожиге субтитров.
        if mode in ("speakers", "asd") and crop.crop_h < crop.target_h:
            if x is None:
                scale = float(crop.target_h) / float(crop.crop_h)
                scaled_w = _even((crop.crop_w + crop.x_max) * scale)
                sx = max(0, int(round((scaled_w - crop.target_w) / 2.0)))
            else:
                sx = int(round(x))
            graph = (f"[0:v]scale=-2:{crop.target_h}:flags=lanczos,"
                     f"sendcmd=f={commands_file},"
                     f"crop={crop.target_w}:{crop.target_h}:{sx}:0,"
                     f"format=yuv420p[{label}]")
        else:
            graph = (f"[0:v]sendcmd=f={commands_file},"
                     f"{build_crop_filter(crop, centre_x(crop) if x is None else x)}[{label}]")
    elif mode == "layout":
        if layout_geom is None:
            default_wb = webcam.Webcam(box=(0, 0, _even(crop.crop_w / 2), _even(crop.crop_w / 2 * 9 / 16)),
                                       corner="top-left", confidence=1.0)
            default_geom = Geometry(src_w=crop.crop_w * 2, src_h=crop.crop_h, fps=30.0, duration=10.0)
            layout_geom = layout_geometry(crop, default_wb, default_geom)
        graph = build_layout_filter(layout_geom, x=x or 0, out_label=label)
    elif mode == "conference":
        if conference_geom is None:
            raise ValueError("conference mode needs geometry")
        graph = build_conference_filter(conference_geom, commands_file,
                                        x=x or 0, out_label=label)
    elif mode == "dual":
        if dual_geom is None:
            raise ValueError("dual mode needs geometry")
        graph = build_dual_filter(dual_geom, out_label=label)
    elif mode == "manual":
        graph = build_manual_filter(crop, manual_crop=manual_crop, out_label=label)
    else:
        raise ValueError(f"Unknown vertical mode: {mode!r}")
    if sub_filter:
        graph += f";[{label}]{sub_filter}[v]"
    return graph


# --- Ступени, которым нужен анализ кадра --------------------------------------

# Ступень 1b отказывается, если карта важности плоская: выбирать положение по
# шуму хуже, чем честно отдать блюру весь кадр.
# Ступень 2a отказывается, если траектория почти не двигается: ехать некуда,
# а неподвижная рамка того же положения надёжнее и дешевле.
DYNAMIC_MIN_SPREAD = 150     # пикселей источника, p95 - p5

# Начиная со скольких людей в кадре едущая рамка отказывается в пользу
# неподвижной.
#
# Правило звучит не как «static лучше вообще», а как «панорамировать между
# людьми — плохая идея». На разговоре карта важности скачет между лицами,
# размах траектории выходит большим, ступень `smart` принимается — и рамка
# начинает ездить от собеседника к собеседнику, промахиваясь мимо того, кто
# говорит. Неподвижная рамка, поставленная на группу, держит всех в кадре и
# потому попадает чаще.
#
# Замерено на 15 размеченных человеком клипах (доля времени речи с говорящим в
# кадре). Там, где ступени расходятся:
#
#   clip_1_1-51-00   static 100%   smart   0%
#   clip_1_1-50-55   static 100%   smart  17%
#   clip_4_0-56-10   static  69%   smart  43%
#   clip_2_1-06-30   static  71%   smart  63%
#   clip_1_1-12-00   static   0%   smart 100%   <- единственный обратный случай
#
# В среднем по каскаду: 53% было, 61% стало.
#
# На игровых клипах правило не срабатывает: там лиц ноль или одно, и `smart`
# продолжает делать то, ради чего сделана — следить за действием.
DIALOGUE_PEOPLE = 2

ANALYSED_MODES = ("static", "smart", "speakers", "asd", "layout")

# Ниже этой доли ширины окна разброс положений считается незначащим:
# люди умещаются в один кадр, и склейка была бы движением ради движения.
SPEAKERS_MIN_SPAN = 0.5


FOCUS_RADIUS_SECONDS = 3.0
MAX_AUTO_SPEAKERS = 6
AUTO_SCENE_MIN_FACE_SHARE = 0.12
ANALYSIS_VERSION = "smart-vertical-v2"
MAX_UNCONDITIONAL_WEBCAM_AREA = 0.24


@dataclass
class SpeakerAnalysis:
    tracks: list
    mouth_path: list
    mouth_shots: list
    mouth_cuts: int
    mouth_clarity: float
    asd_path: list
    asd_shots: list
    asd_cuts: int
    asd_confidence: float
    asd_timeline: object = None


def _seen_boxes(track, indices=None):
    boxes = track.boxes if indices is None else (track.boxes[i] for i in indices)
    return [box for box in boxes if box is not None]


def _track_motion_signature(track):
    points = []
    for box in track.boxes:
        if box is None:
            points.append((np.nan, np.nan))
        else:
            points.append((box[0] + box[2] / 2.0, box[1] + box[3] / 2.0))
    values = np.asarray(points, dtype=np.float64)
    if len(values) < 3:
        return None
    delta = np.diff(values, axis=0)
    valid = np.isfinite(delta).all(axis=1)
    return delta, valid


def _duplicate_tracks(left, right):
    """Conservative geometry-only dedupe for mirrored/duplicated face feeds."""
    a = _track_motion_signature(left)
    b = _track_motion_signature(right)
    if a is None or b is None:
        return False
    da, va = a
    db, vb = b
    valid = va & vb
    if valid.sum() < max(4, len(valid) * 0.45):
        return False
    widths_a = [box[2] for box in left.boxes if box is not None]
    widths_b = [box[2] for box in right.boxes if box is not None]
    if not widths_a or not widths_b:
        return False
    ratio = np.median(widths_a) / max(1e-6, np.median(widths_b))
    if not 0.72 <= ratio <= 1.38:
        return False
    xa, xb = da[valid, 0], db[valid, 0]
    if np.std(xa) < 0.08 or np.std(xb) < 0.08:
        return False
    corr = np.corrcoef(xa, xb)[0, 1]
    return bool(np.isfinite(corr) and abs(corr) >= 0.96)


class BasicSceneAnalysis:
    """One cheap visual pass shared by every auto-template decision."""

    def __init__(self, source_path, clip_start, clip_end, crop, geom,
                 *, focus_time=None, detect_webcam=True):
        started = time.monotonic()
        self.source_path, self.clip_start, self.clip_end = source_path, clip_start, clip_end
        self.crop, self.geom = crop, geom
        self.focus_time = focus_time
        self.timing_breakdown = {}
        self.faces_used = framing.faces_available()
        self.static_x, self.static_confidence = centre_x(crop), 0.0
        self.path, self.spread, self.shots = [], 0.0, []
        self.face_frames = 0
        self.faces, self.tracks, self.logical_tracks = None, [], []
        self.webcam, self.webcam_refusal = None, None
        self.layout_geom, self.layout_x = None, None
        self.conference_grid = False
        self.speaker_analysis = None
        self.speaker_tracks = []
        self.speaker_path, self.speaker_shots, self.speaker_cuts = [], [], 0
        self.speaker_clarity, self.sound_share, self.sound_mask = 0.0, None, None
        self.asd_path, self.asd_shots, self.asd_cuts = [], [], 0
        self.asd_confidence, self.asd_timeline = 0.0, None

        mark = time.monotonic()
        height = framing.sample_height(geom.src_w, geom.src_h)
        sampled = framing.sample_frames(
            source_path, height=height, start=clip_start,
            duration=clip_end - clip_start, colour=self.faces_used)
        self.timing_breakdown["sample"] = round(time.monotonic() - mark, 3)
        self.ok = len(sampled) > 1
        if not self.ok:
            self.frames = framing.to_gray(sampled)
            self.seconds = round(time.monotonic() - started, 2)
            return

        mark = time.monotonic()
        self.faces = framing.detect_faces(sampled) if self.faces_used else None
        self.face_frames = sum(1 for boxes in (self.faces or []) if boxes)
        self.frames = framing.to_gray(sampled)
        self.tracks = (framing.track_faces(self.faces, min_share=AUTO_SCENE_MIN_FACE_SHARE)
                       if self.faces else [])
        self.logical_tracks = self._logical_focus_tracks()
        self.timing_breakdown["faces"] = round(time.monotonic() - mark, 3)

        mark = time.monotonic()
        importance = framing.importance_map(self.frames, faces=self.faces)
        self.importance = importance
        self.raw_motion = framing.motion_map(self.frames)
        self.shots = framing.detect_shots(self.frames)
        self.static_x, self.static_confidence = framing.best_static_x(
            importance, crop.crop_w, geom.src_w)
        self.path = framing.solve_path(importance, self.shots, crop.crop_w, geom.src_w)
        self.spread = framing.trajectory_spread(self.path)
        self.timing_breakdown["importance"] = round(time.monotonic() - mark, 3)

        mark = time.monotonic()
        if detect_webcam and self.faces:
            self.webcam, self.webcam_refusal = webcam.find_pane_detailed(
                self.frames, self.faces, geom)
            if self.webcam:
                host = self._host_track()
                face_centre = self.track_centre(host) if host else None
                content_roi = webcam.find_content_roi(
                    self.frames, geom, include=self.webcam.box)
                self.layout_geom = layout_geometry(
                    crop, self.webcam, geom, face_centre=face_centre,
                    content_roi=content_roi)
        elif detect_webcam:
            self.webcam_refusal = "layout: лиц в кадре нет — вебку не по чему искать"
        self.layout_x = 0
        self.conference_grid = webcam.looks_like_conference_grid(
            self.frames, self.logical_tracks)
        self.timing_breakdown["scene"] = round(time.monotonic() - mark, 3)
        self.seconds = round(time.monotonic() - started, 2)

    def _focus_indices(self):
        count = len(self.frames)
        if not count:
            return []
        focus = self.focus_time
        if focus is None:
            focus = max(0.0, self.clip_end - self.clip_start) / 2.0
        lo = max(0, int((focus - FOCUS_RADIUS_SECONDS) * framing.SAMPLE_FPS))
        hi = min(count, int((focus + FOCUS_RADIUS_SECONDS) * framing.SAMPLE_FPS) + 1)
        return list(range(lo, max(lo + 1, hi)))

    def _logical_focus_tracks(self):
        indices = self._focus_indices()
        ranked = []
        for track in self.tracks:
            focus_seen = len(_seen_boxes(track, indices)) / max(1, len(indices))
            full_seen = len(_seen_boxes(track)) / max(1, len(self.frames))
            if (focus_seen >= 0.20 and full_seen >= 0.12) or full_seen >= 0.25:
                ranked.append((focus_seen, full_seen, track))
        ranked.sort(key=lambda item: (max(item[0], item[1] * 0.8), item[1]), reverse=True)
        unique = []
        for _focus, _full, track in ranked:
            if any(_duplicate_tracks(track, kept) for kept in unique):
                continue
            unique.append(track)
        unique.sort(key=lambda t: t.centre)
        return [t._replace(index=idx) for idx, t in enumerate(unique)]

    def track_centre(self, track, *, focus=True):
        if track is None:
            return None
        boxes = _seen_boxes(track, self._focus_indices() if focus else None)
        if not boxes:
            boxes = _seen_boxes(track)
        if not boxes:
            return None
        scale_x = self.geom.src_w / float(self.frames.shape[-1])
        scale_y = self.geom.src_h / float(self.frames.shape[-2])
        return (
            float(np.median([b[0] + b[2] / 2.0 for b in boxes])) * scale_x,
            float(np.median([b[1] + b[3] / 2.0 for b in boxes])) * scale_y,
        )

    def _host_track(self):
        if not self.webcam:
            return None
        x, y, w, h = self.webcam.box
        for track in self.logical_tracks or self.tracks:
            centre = self.track_centre(track, focus=False)
            if centre and x <= centre[0] <= x + w and y <= centre[1] <= y + h:
                return track
        return None

    @property
    def focus_centres(self):
        return [centre for centre in (self.track_centre(t) for t in self.logical_tracks)
                if centre is not None]

    @property
    def face_span(self):
        xs = [point[0] for point in self.focus_centres]
        return max(xs) - min(xs) if len(xs) >= 2 else 0.0

    def ensure_speaker(self, *, include_asd=True, speech_intervals=None):
        """Run audio/mouth/ASD only after the scene router asks for it."""
        if self.speaker_analysis is not None:
            return self.speaker_analysis
        started = time.monotonic()
        tracks = list(self.logical_tracks[:MAX_AUTO_SPEAKERS])
        self.speaker_tracks = tracks
        mouth_path, mouth_shots, mouth_cuts, clarity = [], [], 0, 0.0
        asd_path, asd_shots, asd_cuts, asd_conf, asd_timeline = [], [], 0, 0.0, None
        if len(tracks) >= 2:
            activity = framing.mouth_activity(self.frames, tracks)
            envelope = framing.audio_envelope(
                self.source_path, start=self.clip_start,
                duration=self.clip_end - self.clip_start)
            audio_mask = framing.sound_mask(envelope, length=len(self.frames))

            # Фильтрация одиночных импульсных кликов/шумов (< 250 мс: клавиатура, клики мыши, бипы).
            # Когда ASR (Whisper) уже подтвердил речь, одиночные сэмплы внутри
            # речевых интервалов НЕ подавляются — иначе короткие реплики
            # ("Да", "Но", "Что") теряются и смена говорящего запаздывает.
            clean_audio_mask = audio_mask.copy()
            if len(clean_audio_mask) >= 3:
                if speech_intervals is not None:
                    # Построим маску речевых зон с запасом 0.3 с для защиты онсетов
                    _speech_guard = np.zeros(len(clean_audio_mask), dtype=bool)
                    for lo, hi in speech_intervals:
                        a = max(0, int((lo - 0.3) * framing.SAMPLE_FPS))
                        b = min(len(_speech_guard), int(np.ceil((hi + 0.3) * framing.SAMPLE_FPS)))
                        _speech_guard[a:b] = True
                    for i in range(1, len(clean_audio_mask) - 1):
                        if (clean_audio_mask[i] and not clean_audio_mask[i - 1]
                                and not clean_audio_mask[i + 1] and not _speech_guard[i]):
                            clean_audio_mask[i] = False
                else:
                    for i in range(1, len(clean_audio_mask) - 1):
                        if clean_audio_mask[i] and not clean_audio_mask[i - 1] and not clean_audio_mask[i + 1]:
                            clean_audio_mask[i] = False

            # Речевая маска с запасом 0.8 с: гарантирует сохранение всех слов и реакций,
            # но надёжно отсекает участки печати на клавиатуре и звонки телефона вне речи
            if speech_intervals is not None:
                speech_mask = np.zeros(len(self.frames), dtype=bool)
                for lo, hi in speech_intervals:
                    a = max(0, int((lo - 0.8) * framing.SAMPLE_FPS))
                    b = min(len(speech_mask), int(np.ceil((hi + 0.8) * framing.SAMPLE_FPS)))
                    speech_mask[a:b] = True
                # ASD: Whisper УЖЕ подтвердил, что это речь, а не клавиатура.
                # Гейтить ещё и по RMS-энергии вредно: если один собеседник
                # говорит тише, его energy < threshold, leader = None, и камера
                # весь клип стоит на громком. SyncNet сам сопоставляет аудио
                # и визуал — дополнительный энергетический гейт поверх Whisper
                # + ASD не нужен.
                asd_mask = speech_mask
                # Mouth activity — чисто визуальный сигнал (разница пикселей
                # в области рта), поэтому ему энергетический гейт нужен:
                # иначе жевание/кивки в тишине вызовут ложные переключения.
                mouth_mask = clean_audio_mask & speech_mask
            else:
                asd_mask = clean_audio_mask
                mouth_mask = clean_audio_mask

            self.sound_mask = asd_mask
            self.sound_share = float(asd_mask.mean()) if len(asd_mask) else 0.0
            clarity = framing.speaker_clarity(activity)
            timeline = framing.speaker_timeline(activity, sound=mouth_mask)
            mouth_path = framing.framing_from_speakers(
                timeline, tracks, self.crop.crop_w, self.geom.src_w,
                self.frames.shape[-1])
            mouth_cuts = sum(1 for a, b in zip(timeline, timeline[1:]) if a != b)
            mouth_shots = framing.speaker_segments(timeline)

            if include_asd:
                raw = asd.speaking_scores(
                    self.source_path, tracks, self.geom, self.frames.shape[-1],
                    start=self.clip_start, duration=self.clip_end - self.clip_start,
                    speech_intervals=speech_intervals)
                if raw is not None:
                    asd_conf = asd.confidence(raw)
                    sampled = asd.to_samples(raw, len(self.frames))
                    asd_timeline = framing.speaker_timeline(
                        sampled, sound=asd_mask, hold=asd.HOLD_SAMPLES,
                        dwell=asd.DWELL_SAMPLES,
                        activity_min=getattr(asd, "MIN_SPEECH_SCORE", 0.35))
                    asd_path = framing.framing_from_speakers(
                        asd_timeline, tracks, self.crop.crop_w,
                        self.geom.src_w, self.frames.shape[-1])
                    asd_cuts = sum(1 for a, b in zip(asd_timeline, asd_timeline[1:])
                                   if a != b)
                    asd_shots = framing.speaker_segments(asd_timeline)

        result = SpeakerAnalysis(
            tracks, mouth_path, mouth_shots, mouth_cuts, clarity,
            asd_path, asd_shots, asd_cuts, asd_conf, asd_timeline)
        self.speaker_analysis = result
        self.speaker_path, self.speaker_shots = mouth_path, mouth_shots
        self.speaker_cuts, self.speaker_clarity = mouth_cuts, clarity
        self.asd_path, self.asd_shots = asd_path, asd_shots
        self.asd_cuts, self.asd_confidence = asd_cuts, asd_conf
        self.asd_timeline = asd_timeline
        self.timing_breakdown["speaker"] = round(time.monotonic() - started, 3)
        self.seconds = round(sum(self.timing_breakdown.values()), 2)
        return result


class _Framing(BasicSceneAnalysis):
    """Backward-compatible explicit-rung analysis with lazy speaker work."""

    def __init__(self, source_path, clip_start, clip_end, crop, geom,
                 modes=ANALYSED_MODES, speech_intervals=None):
        super().__init__(source_path, clip_start, clip_end, crop, geom,
                         detect_webcam="layout" in modes)
        if "speakers" in modes or "asd" in modes:
            # Explicit legacy rungs keep their historical whole-clip scope;
            # focus-window participant filtering belongs only to auto routing.
            self.logical_tracks = list(self.tracks)
            self.ensure_speaker(include_asd="asd" in modes, speech_intervals=speech_intervals)


@dataclass(frozen=True)
class AutoDecision:
    template: str
    render_mode: str | None
    confidence: float
    reason: str
    needs_speaker: bool = False
    layout_geom: object = None
    conference_geom: object = None
    dual_geom: object = None


def _outside_motion_ratio(raw_motion, path_or_x, crop, geom, shots=None):
    """Доля чистого межкадрового движения, оказавшаяся за пределами окна кадрирования.

    Диагностическая метрика. Не интерполирует через смену говорящего или склейки:
    интервалы скачков исключаются из числителя и знаменателя.
    """
    if raw_motion is None or len(raw_motion) == 0:
        return 0.0
    total_m = float(np.sum(raw_motion))
    if total_m <= 0:
        return 0.0
    sample_w = raw_motion.shape[-1]
    scale_x = geom.src_w / float(sample_w) if sample_w else 1.0
    crop_sample_w = max(1, int(round(crop.crop_w / scale_x)))

    num_intervals = len(raw_motion)

    if isinstance(path_or_x, (list, tuple)) and len(path_or_x) > 0:
        path_dict = {int(idx): float(x) for idx, x in path_or_x}
        shot_boundaries = set()
        if shots:
            for s_start, s_end in shots:
                shot_boundaries.add(s_start)

        cap_m = 0.0
        valid_total_m = 0.0

        for t in range(num_intervals):
            x_curr = path_dict.get(t)
            x_next = path_dict.get(t + 1)
            interval_m = float(raw_motion[t].sum())

            if x_curr is None or x_next is None:
                continue

            # Проверка склейки / смены говорящего:
            # граница шота или резкий скачок рамки
            is_cut = ((t + 1) in shot_boundaries) or (abs(x_next - x_curr) > crop.crop_w * 0.35)
            if is_cut:
                # Камера мгновенно переключается: исключаем интервал из расчёта
                continue

            valid_total_m += interval_m
            mid_x = (x_curr + x_next) / 2.0
            sm_x = min(sample_w - crop_sample_w, max(0, int(round(mid_x / scale_x))))
            cap_m += float(raw_motion[t, sm_x:sm_x + crop_sample_w].sum())

        if valid_total_m <= 1e-5:
            return 0.0
        captured_ratio = cap_m / valid_total_m
    else:
        static_x = path_or_x if path_or_x is not None else (geom.src_w - crop.crop_w) / 2.0
        sm_x = min(sample_w - crop_sample_w, max(0, int(round(static_x / scale_x))))
        cap_m = float(raw_motion[:, sm_x:sm_x + crop_sample_w].sum())
        captured_ratio = cap_m / max(1e-5, total_m)

    return max(0.0, min(1.0, 1.0 - captured_ratio))


def evaluate_crop_fitness(analysis, crop) -> tuple[bool, str, float, str]:
    """Оценка пригодности одиночного окна 9:16 для удержания главного человека и действия.

    Возвращает (fit: bool, mode: str, coverage: float, reason_detail: str).
    - fit: пригоден ли одиночный кроп для сцены
    - mode: 'smart' (динамический) или 'static' (неподвижный)
    - coverage: доля важности/движения, захватываемая окном
    - reason_detail: диагностическое описание для отчёта
    """
    if analysis is None or not analysis.ok:
        return False, "static", 0.0, "кадры анализа не прочитались"

    imp = getattr(analysis, "importance", None)
    col_prof = framing.column_profile(imp) if imp is not None else np.zeros(0)
    total_imp = float(col_prof.sum())
    sample_w = len(col_prof)
    scale_x = analysis.geom.src_w / float(sample_w) if sample_w else 1.0
    crop_sample_w = max(1, int(round(crop.crop_w / scale_x)))

    is_dynamic = analysis.spread >= DYNAMIC_MIN_SPREAD
    mode = "smart" if is_dynamic else "static"

    if total_imp <= 0:
        coverage = 1.0
    elif is_dynamic and len(analysis.path) > 0 and imp is not None:
        cap_imp = 0.0
        for idx, src_x in analysis.path:
            if idx < len(imp):
                sm_x = min(sample_w - crop_sample_w, max(0, int(round(src_x / scale_x))))
                cap_imp += float(imp[idx, sm_x:sm_x + crop_sample_w].sum())
        coverage = cap_imp / total_imp
    else:
        sm_x = min(sample_w - crop_sample_w, max(0, int(round(analysis.static_x / scale_x))))
        coverage = float(col_prof[sm_x:sm_x + crop_sample_w].sum()) / total_imp

    participants = len(analysis.logical_tracks)
    faces_fit = analysis.face_span <= crop.crop_w * 0.90
    action_captured = total_imp > 0 and coverage >= 0.35

    # Оцениваем движение вне лиц отдельно для диагностики
    raw_m = getattr(analysis, "raw_motion", None)
    if raw_m is None and getattr(analysis, "frames", None) is not None:
        raw_m = framing.motion_map(analysis.frames)

    target_path = analysis.path if is_dynamic else analysis.static_x
    target_shots = analysis.shots if is_dynamic else None
    outside_motion = _outside_motion_ratio(raw_m, target_path, crop, analysis.geom, shots=target_shots)

    if action_captured and faces_fit:
        fit = True
        detail = f"участники ({participants}) и действие удерживаются в 9:16 (покрытие {coverage:.0%}, вне кропа {outside_motion:.0%})"
    elif action_captured and participants <= 1:
        fit = True
        detail = f"главный участник и действие удерживаются в 9:16 (покрытие {coverage:.0%}, вне кропа {outside_motion:.0%})"
    elif action_captured:
        fit = True
        detail = f"главное действие и участник удерживаются в 9:16 (покрытие {coverage:.0%}, вне кропа {outside_motion:.0%})"
    else:
        fit = False
        detail = f"действие рассредоточено (покрытие {coverage:.0%}, разброс лиц {analysis.face_span:.0f}px, вне кропа {outside_motion:.0%})"

    return fit, mode, coverage, detail


def choose_auto_template(analysis, crop, *, after_speaker=False):
    """Choose one template for the entire clip, anchored on the peak scene."""
    if analysis is None or not analysis.ok:
        return AutoDecision(
            "smart_crop", "blur", 0.2,
            "кадры анализа не прочитались; безопасный полный кадр")

    participants = len(analysis.logical_tracks)
    webcam_area = 0.0
    if analysis.webcam:
        _x, _y, pane_w, pane_h = analysis.webcam.box
        webcam_area = (pane_w * pane_h /
                       float(analysis.geom.src_w * analysis.geom.src_h))
    large_conversation_pane = bool(
        analysis.webcam and participants >= 2 and
        webcam_area > MAX_UNCONDITIONAL_WEBCAM_AREA)
    if (analysis.webcam and analysis.layout_geom and
            analysis.webcam.confidence >= 0.55 and
            not large_conversation_pane):
        return AutoDecision(
            "webcam_screen", "layout", float(analysis.webcam.confidence),
            "устойчивая вебка стримера и содержимое экрана; контекст важнее крупного кропа",
            layout_geom=analysis.layout_geom)

    if participants >= 2 and not after_speaker:
        prefix = ("найдена слишком крупная панель камеры для обычной вебки; "
                  if large_conversation_pane else "")
        return AutoDecision(
            "speaker_probe", None, 0.0,
            f"{prefix}в сцене {participants} участников; "
            "нужна проверка активного говорящего",
            needs_speaker=True)

    if participants >= 2:
        confident_asd = bool(analysis.asd_path and
                             analysis.asd_confidence >= asd.MIN_CONFIDENCE)
        if analysis.conference_grid:
            if confident_asd and analysis.asd_timeline is not None:
                cg = conference_geometry(crop, analysis.geom)
                path = framing.framing_from_speakers(
                    analysis.asd_timeline, analysis.speaker_tracks,
                    cg.speaker_w, analysis.geom.src_w,
                    analysis.frames.shape[-1])
                analysis.conference_path = path
                analysis.conference_shots = framing.speaker_segments(
                    analysis.asd_timeline)
                return AutoDecision(
                    "conference_speaker", "conference",
                    float(analysis.asd_confidence),
                    "обнаружена сетка видеозвонка; активный участник крупно, полная сетка ниже",
                    conference_geom=cg)
            return AutoDecision(
                "group_overview", "blur", 0.72,
                "сетка видеозвонка найдена, но говорящий не определён уверенно; показана вся сетка")

        if confident_asd:
            prefix = ("крупная панель интерпретирована как разговорная сцена; "
                      if large_conversation_pane else "")
            return AutoDecision(
                "speaker_focus", "asd", float(analysis.asd_confidence),
                f"{prefix}говорящий уверенно определён моделью "
                f"({analysis.asd_confidence:.0%})")

        # Если говорящий не определён уверенно — оцениваем пригодность одиночного крупного кадра
        fit, crop_mode, coverage, detail = evaluate_crop_fitness(analysis, crop)
        if fit:
            conf = min(0.85, max(0.60, coverage))
            return AutoDecision(
                "face_smart_crop", crop_mode, conf,
                f"говорящий не выделен, но кадр 9:16 сохраняет композицию: {detail}")

        # Разделение на две панели (dual) — только как редкое исключение
        if participants == 2 and analysis.face_span >= crop.crop_w * 0.85:
            dg = dual_geometry(crop, analysis.geom, analysis.focus_centres)
            if dg:
                return AutoDecision(
                    "dual_people", "dual", 0.62,
                    "два устойчивых собеседника далеко друг от друга, одиночный кроп не захватывает обоих; "
                    "разделение на две панели",
                    dual_geom=dg)

        return AutoDecision(
            "group_overview", "blur", 0.66,
            f"несколько участников ({participants}), сигнал говорящего слаб, "
            f"а кроп теряет действие ({detail}); сохранён общий план")

    if participants == 1:
        fit, crop_mode, coverage, detail = evaluate_crop_fitness(analysis, crop)
        if fit:
            conf = min(0.85, max(0.65, coverage))
            return AutoDecision(
                "face_smart_crop", crop_mode, conf,
                f"один участник; {detail}; кадрирование по лицам и движению (для неподвижных объектов взаимодействия доступна ручная рамка)")
        return AutoDecision(
            "group_overview", "blur", 0.65,
            f"один участник, но {detail}; сохранён общий план")

    fit, crop_mode, coverage, detail = evaluate_crop_fitness(analysis, crop)
    return AutoDecision(
        "smart_crop", crop_mode, min(0.75, max(0.50, coverage)),
        f"структура сцены не распознана; {detail}")


_BASIC_CACHE = OrderedDict()
_BASIC_CACHE_LOCK = threading.Lock()
_BASIC_CACHE_MAX = 4


def _file_token(path):
    try:
        stat = os.stat(path)
        return (os.path.abspath(path), stat.st_size, stat.st_mtime_ns)
    except OSError:
        return (os.path.abspath(path), 0, 0)


def _basic_cache_key(source_path, clip_start, clip_end, crop, geom,
                     supplied=None, focus_time=None):
    return (
        ANALYSIS_VERSION, supplied, _file_token(source_path),
        round(float(clip_start), 3), round(float(clip_end), 3),
        None if focus_time is None else round(float(focus_time), 3),
        tuple(geom), tuple(crop),
        _file_token(framing.face_model_path() or "missing-yunet"),
        _file_token(asd.model_path() or "missing-asd"),
    )


def _fresh_analysis(base):
    """Cheap shallow clone: cached frame arrays are read-only for this code."""
    result = copy.copy(base)
    result.timing_breakdown = dict(base.timing_breakdown)
    result.speaker_analysis = None
    result.speaker_tracks = []
    result.speaker_path, result.speaker_shots, result.speaker_cuts = [], [], 0
    result.speaker_clarity, result.sound_share, result.sound_mask = 0.0, None, None
    result.asd_path, result.asd_shots, result.asd_cuts = [], [], 0
    result.asd_confidence, result.asd_timeline = 0.0, None
    return result


def basic_scene_analysis(source_path, clip_start, clip_end, crop, geom, *,
                         focus_time=None, analysis_cache_key=None):
    key = _basic_cache_key(source_path, clip_start, clip_end, crop, geom,
                           supplied=analysis_cache_key, focus_time=focus_time)
    with _BASIC_CACHE_LOCK:
        cached = _BASIC_CACHE.get(key)
        if cached is not None:
            _BASIC_CACHE.move_to_end(key)
            result = _fresh_analysis(cached)
            result.timing_breakdown = {"cache": 0.0}
            result.seconds = 0.0
            return result
    built = BasicSceneAnalysis(
        source_path, clip_start, clip_end, crop, geom, focus_time=focus_time)
    with _BASIC_CACHE_LOCK:
        _BASIC_CACHE[key] = built
        _BASIC_CACHE.move_to_end(key)
        while len(_BASIC_CACHE) > _BASIC_CACHE_MAX:
            _BASIC_CACHE.popitem(last=False)
    return _fresh_analysis(built)


def refusal(candidate, analysis, crop):
    """Почему ступень не берётся за этот клип, или None, если берётся.

    Отказ — обычный исход, а не ошибка: ступень имеет право сказать «мне нечем
    это сделать», и тогда каскад спускается ниже. Молчаливая подмена как раз и
    делает автоматический режим недоверенным.

    Только решение, без побочных действий. Замерам и тестам нужен именно
    вердикт, а прежде они получали его через _prepare_candidate, которая
    заодно писала файл команд в текущую папку, — так в app/ накопились
    десятки брошенных _sendcmd_*.txt.
    """
    if candidate not in ANALYSED_MODES:
        return None
    if analysis is None or not analysis.ok:
        return f"{candidate}: не удалось прочитать кадры для анализа"

    if candidate == "layout":
        if getattr(analysis, "webcam_refusal", None):
            return analysis.webcam_refusal
        if not getattr(analysis, "webcam", None):
            return "layout: вебка не найдена"
        if not getattr(analysis, "layout_geom", None):
            return "layout: не удалось рассчитать геометрию зон"
        return None

    if candidate == "asd":
        missing = asd.problems()
        if missing:
            return ("asd: распознавание говорящего недоступно ("
                    + "; ".join(f"{part}: {why}" for part, why in missing.items()) + ")")
        if len(analysis.tracks) < 2:
            return f"asd: людей в кадре {len(analysis.tracks)}, следить не за кем"
        if not analysis.asd_path:
            return "asd: модель не дала результата"
        if analysis.asd_confidence < asd.MIN_CONFIDENCE:
            # Модель редко слышит уверенную речь — значит не знает, за кем
            # следить, и портит кадр, который иначе был бы верным. Замерено:
            # без гейта 64%, с ним 69%, у неподвижной рамки 61%.
            return (f"asd: уверенной речи всего "
                    f"{analysis.asd_confidence * 100:.0f}% времени "
                    f"(порог {asd.MIN_CONFIDENCE * 100:.0f}%)")
        return None

    if candidate == "speakers":
        if len(analysis.tracks) < 2:
            return (f"speakers: людей в кадре {len(analysis.tracks)}, "
                    f"переключать не между кем")
        if analysis.speaker_clarity < framing.SPEAKER_MIN_CLARITY:
            # Движение рта в этом клипе людей не разделяет: лидер редко
            # отрывается от второго. Угадывать говорящего хуже, чем отдать
            # кадр ступени ниже.
            return (f"speakers: сигнал не разделяет людей "
                    f"(явных сэмплов {analysis.speaker_clarity*100:.0f}%, "
                    f"нужно {framing.SPEAKER_MIN_CLARITY*100:.0f}%)")
        if analysis.speaker_cuts < 1:
            return "speakers: никто не перехватывает слово, склеек нет"
        span = (max(x for _, x in analysis.speaker_path)
                - min(x for _, x in analysis.speaker_path))
        if span < crop.crop_w * SPEAKERS_MIN_SPAN:
            # Люди сидят так тесно, что помещаются в одно окно: склейка была бы
            # движением ради движения.
            return f"speakers: люди умещаются в один кадр (разброс {span:.0f}px)"
        return None

    if candidate == "static":
        return None

    if candidate == "smart":
        return None

    return None


def _prepare_candidate(candidate, analysis, crop, cwd):
    """Что нужно ступени для рендера: (x, файл команд, причина отказа, layout_geom).

    Файл команд пишется только для ступени, которая взялась за клип, и только
    для рендера; решение принимает refusal().
    """
    if candidate not in ANALYSED_MODES:
        return None, None, None, None
    why = refusal(candidate, analysis, crop)
    if why:
        return None, None, why, None
    if candidate == "layout":
        return analysis.layout_x, None, None, analysis.layout_geom
    if candidate == "asd":
        path_to_use, crop_to_use = _scale_path_for_target(analysis.asd_path, crop)
        x, f, w = _write_commands(path_to_use, crop_to_use, cwd,
                                  shots=analysis.asd_shots, even_pixel=False)
        return x, f, w, None
    if candidate == "speakers":
        # Границы реплик передаются явно: без них рендер сгладил бы и склейку,
        # превратив её в панораму через весь кадр.
        path_to_use, crop_to_use = _scale_path_for_target(analysis.speaker_path, crop)
        x, f, w = _write_commands(path_to_use, crop_to_use, cwd,
                                  shots=analysis.speaker_shots, even_pixel=False)
        return x, f, w, None
    if candidate == "static":
        return analysis.static_x, None, None, None
    path_to_use = analysis.path if getattr(analysis, "path", None) else [(0, getattr(analysis, "static_x", crop.x_max / 2.0))]
    shots_to_use = getattr(analysis, "shots", None) if getattr(analysis, "path", None) else None
    x, f, w = _write_commands(path_to_use, crop, cwd, shots=shots_to_use)
    return x, f, w, None


def _prepare_auto_decision(decision, analysis, crop, cwd):
    """Renderer inputs for a single, already chosen internal template."""
    mode = decision.render_mode
    if mode == "layout":
        return (analysis.layout_x, None, None, decision.layout_geom,
                None, None)
    if mode == "conference":
        cg = decision.conference_geom
        command_crop = crop._replace(crop_w=cg.speaker_w,
                                     x_max=cg.speaker_x_max)
        x, commands, why = _write_commands(
            analysis.conference_path, command_crop, cwd,
            shots=analysis.conference_shots, target="speaker_crop")
        return x, commands, why, None, cg, None
    if mode == "dual":
        return None, None, None, None, None, decision.dual_geom
    if mode == "asd":
        path_to_use, crop_to_use = _scale_path_for_target(analysis.asd_path, crop)
        x, commands, why = _write_commands(
            path_to_use, crop_to_use, cwd, shots=analysis.asd_shots,
            even_pixel=False)
        return x, commands, why, None, None, None
    if mode == "speakers":
        path_to_use, crop_to_use = _scale_path_for_target(analysis.speaker_path, crop)
        x, commands, why = _write_commands(
            path_to_use, crop_to_use, cwd, shots=analysis.speaker_shots,
            even_pixel=False)
        return x, commands, why, None, None, None
    if mode == "smart":
        x, commands, why = _write_commands(
            analysis.path, crop, cwd, shots=analysis.shots)
        return x, commands, why, None, None, None
    if mode == "static":
        return analysis.static_x, None, None, None, None, None
    # blur is a complete-frame terminal fallback and needs no preparation.
    return None, None, None, None, None, None


def _write_commands(path_points, crop, cwd, shots=None, target="crop",
                    even_pixel=None):
    """Файл команд для sendcmd рядом с клипом: (x, имя файла, отказ).

    Имя подаётся ffmpeg голым, а сам он запускается с cwd=каталог — абсолютный
    путь ломает разбор фильтра на двоеточии после буквы диска.
    """
    commands = build_sendcmd(path_points, crop, shots=shots, target=target,
                             even_pixel=even_pixel)
    if not commands:
        return None, None, "траектория пустая"
    name = f"_sendcmd_{os.getpid()}.txt"
    with open(os.path.join(cwd or ".", name), "w", encoding="utf-8") as f:
        f.write(commands)
    return path_points[0][1], name, None


# --- Плавность движения рамки -------------------------------------------------
# Траектория считается на 4 сэмплах в секунду, а кадров в клипе 30-60 в
# секунду. Первая версия подавала положения как есть: кадр стоял 250 мс и
# прыгал — лестница. Вторая раскладывала переезд на линейные шаги 25 раз в
# секунду: лестница стала мельче, но осталась лестницей (25 < 60, и на 60 fps
# рамка двигалась то через два кадра, то через три), а на каждом ключевом
# сэмпле скорость менялась скачком — излом глаз читает как рывок, даже когда
# положение непрерывно. Монтаж по говорящему не сглаживался вовсе: человек
# в кадре ходит, и рамка за ним прыгала 4 раза в секунду. Это и была жалоба.
#
# Теперь между ключевыми точками рамка едет по кубическому сплайну, и считает
# его сам ffmpeg: фильтр crop принимает x не числом, а выражением от времени
# t и вычисляет его на КАЖДОМ кадре. Проверено на этой сборке: на источнике
# 60 fps — 60 различных положений в секунду, на 30 fps — 30, то есть частота
# движения всегда равна частоте кадров, промежуточных команд больше нет.
# Файл sendcmd отдаёт по одному выражению на интервал между сэмплами.
#
# Сплайн — монотонный кубический Эрмита (Steffen, 1990), а не ease-in-out
# между соседними точками и не Catmull-Rom:
#   - ease-in-out на каждом интервале обнулял бы скорость 4 раза в секунду, и
#     непрерывное движение человека превратилось бы в пульсацию «разогнались —
#     затормозили». У сплайна касательные в точках общие (C1): пока объект
#     едет, рамка едет ровно, а разгон и торможение возникают сами там, где
#     движение начинается и заканчивается, — рядом с покоем касательная ноль.
#     То есть ease-in-out получается на каждом ПЕРЕЕЗДЕ целиком, а не на
#     каждом его четвертьсекундном кусочке;
#   - Catmull-Rom перелетает точку при резкой остановке: рамка проехала бы
#     дальше человека и вернулась. Монотонность запрещает выход за пределы
#     соседних ключевых положений — значит, и за край кадра.
# Сплайн проходит ровно через ключевые точки: в момент каждого сэмпла рамка
# стоит там, где измерено, и отставания от объекта сглаживание не добавляет.


def build_sendcmd(path_points, crop, fps=framing.SAMPLE_FPS, shots=None,
                  target="crop", even_pixel=None):
    """Текст файла команд для sendcmd: `<секунда> target x <значение или выражение>;`.

    Время отсчитывается от начала обрезанного клипа, а не буфера, — ключ -ss
    стоит до -i, и таймлайн для фильтров начинается с нуля.

    Внутри каждого отрезка из `shots` (границы по индексам сэмплов, как у
    detect_shots и speaker_segments) движение сглаживается сплайном; на
    границе отрезка рамка прыгает. Без `shots` вся траектория — один отрезок.
    Различие задаётся списком, а не флагом, потому что монтаж по говорящему
    требует ОБОИХ поведений сразу: плавно вести человека внутри реплики и
    мгновенно резать на её смене.

    Там, где рамка стоит, пишется число, а не выражение, и только если оно
    изменилось: файл короче, а поведение то же. Ключевые положения чётные и
    внутри кадра — нечётное смещение libx264 с yuv420p не примет, а вылезшее
    за край окно ffmpeg отрисует чёрной полосой. Промежуточные значения
    выражения crop сам приводит к сетке цветности и зажимает в кадр, а
    монотонный сплайн между двумя допустимыми точками из них не выходит.
    """
    if even_pixel is None:
        even_pixel = (crop.crop_h != crop.target_h)

    if even_pixel:
        points = [(int(index), clamp_x(x, crop)) for index, x in path_points]
    else:
        points = [(int(index), max(0.0, min(float(x), float(crop.x_max))))
                  for index, x in path_points]

    if not points:
        return ""
    if not shots:
        shots = [(points[0][0], points[-1][0] + 1)]

    lines, previous = [], None

    def emit(time_text, argument):
        nonlocal previous
        if argument == previous:
            return
        lines.append(f"{time_text} {target} x {argument};")
        previous = argument

    for start, end in shots:
        segment = [(i, x) for i, x in points if start <= i < end]
        if not segment:
            continue
        times = [i / fps for i, _ in segment]
        xs = [float(x) for _, x in segment]
        slopes = _monotone_slopes(times, xs)
        for k in range(len(segment) - 1):
            span = times[k + 1] - times[k]
            time_text = f"{times[k]:.3f}"
            coefficients = _hermite_coefficients(
                xs[k], xs[k + 1], slopes[k] * span, slopes[k + 1] * span)
            if all(abs(c) < 1e-6 for c in coefficients[1:]):
                val = _even(xs[k]) if even_pixel else int(round(xs[k]))
                emit(time_text, str(val))
            else:
                emit(time_text, _hermite_expression(time_text, span, coefficients))
        last_val = _even(xs[-1]) if even_pixel else int(round(xs[-1]))
        emit(f"{times[-1]:.3f}", str(last_val))

    text = chr(10).join(lines)
    return text + chr(10) if text else ""


def _monotone_slopes(times, xs):
    """Касательные сплайна в ключевых точках, px/с, по методу Steffen (1990).

    Во внутренней точке касательная — ограниченное среднее соседних наклонов;
    если наклоны разного знака или один из них ноль, она ноль. Из этого и
    получается ease-in-out: рамка стоит — касательная ноль — движение
    начинается с нулевой скорости и заканчивается ею же. Ограничение сверху
    (не больше удвоенного меньшего наклона) и есть гарантия монотонности:
    кривая не перелетает ни одну ключевую точку.

    На концах отрезка берётся наклон соседнего интервала: после склейки объект
    может уже ехать, и рамка обязана ехать вместе с ним, а не разгоняться.
    """
    n = len(xs)
    if n < 2:
        return [0.0] * n
    spans = [times[k + 1] - times[k] for k in range(n - 1)]
    deltas = [(xs[k + 1] - xs[k]) / spans[k] if spans[k] > 0 else 0.0
              for k in range(n - 1)]
    slopes = [0.0] * n
    for k in range(1, n - 1):
        if deltas[k - 1] * deltas[k] <= 0:
            continue
        weighted = ((deltas[k - 1] * spans[k] + deltas[k] * spans[k - 1])
                    / (spans[k - 1] + spans[k]))
        sign = 1.0 if weighted > 0 else -1.0
        slopes[k] = sign * min(2.0 * abs(deltas[k - 1]), 2.0 * abs(deltas[k]),
                               abs(weighted))
    slopes[0] = deltas[0]
    slopes[-1] = deltas[-1]
    return slopes


def _hermite_coefficients(x0, x1, m0, m1):
    """Коэффициенты (a, b, c, e) кубики x(s) = a + b·s + c·s² + e·s³ на s∈[0,1].

    `m0`, `m1` — касательные, уже умноженные на длину интервала, то есть в
    пикселях на интервал. Это разложенная форма базиса Эрмита: так выражение
    для ffmpeg получается короче и считается схемой Горнера.
    """
    return (x0,
            m0,
            3.0 * (x1 - x0) - 2.0 * m0 - m1,
            2.0 * (x0 - x1) + m0 + m1)


def _number(value):
    """Число для выражения ffmpeg: отрицательные в скобках, лишние нули срезаны."""
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    if text in ("", "-0"):
        text = "0"
    return f"({text})" if text.startswith("-") else text


def _hermite_expression(time_text, span, coefficients):
    """Выражение crop x для интервала, начинающегося в `time_text`.

    Без пробелов и запятых: разбор аргумента у sendcmd останавливается на них,
    а кавычки лишь добавили бы способ ошибиться. `t` — время кадра в секундах
    по таймлайну фильтра, тому же, по которому sendcmd подаёт команду, поэтому
    начало интервала записано той же строкой, что и время самой команды.
    """
    a, b, c, e = coefficients
    s = f"(t-{time_text})*{_number(1.0 / span)}"
    return (f"{_number(a)}+{s}*({_number(b)}+{s}*({_number(c)}"
            f"+{s}*{_number(e)}))")


def build_multi_output_cmd(in_name, clip_start, clip_end, graph, outputs, output_args=()):
    """Trim + filter graph + any number of encoded outputs, in ONE ffmpeg pass.

    `outputs` is a list of (pad label, file name, video encoder args). Each
    output gets the source's sound (if any), `output_args` (metadata, say) and
    +faststart — these files are played straight in the page.

    Одним проходом, потому что раньше каждая версия клипа была своим запуском
    ffmpeg: обрезка горизонтали, прожиг поверх неё, вертикаль, прожиг поверх
    неё. Четыре декодирования исходника на клип, из них два — ради того, чтобы
    перекодировать уже закодированное. Здесь буфер декодируется один раз, а
    граф раздаёт кадры на все выходы.

    -ss before -i, length via -t: seeking after the input would leave the
    filter graph on buffer timestamps while the .ass is written relative to
    the clip, shifting every caption by clip_start. Seeking on the input
    rebases timestamps to zero before filtering, and accurate seek is ffmpeg's
    default when re-encoding, so the cut stays frame-accurate.

    -t is repeated for EVERY output: an output option binds to the next output
    file only, and with it written once the other files ran on to the end of
    the buffer (105 s instead of 90 on the bench clip).
    """
    duration = f"{clip_end - clip_start:.3f}"
    cmd = [FFMPEG, "-y", "-v", "error", *encoder.decode_thread_args(),
           "-ss", f"{clip_start:.3f}",
           "-i", in_name,
           *encoder.filter_thread_args(),
           "-filter_complex", graph]
    for label, out_name, video_args in outputs:
        cmd += ["-t", duration, "-map", f"[{label}]", "-map", "0:a?", *video_args,
                *_AUDIO_ARGS, *output_args, "-movflags", "+faststart", out_name]
    return cmd


def build_trim_vertical_cmd(in_name, out_name, clip_start, clip_end, graph):
    """Trim + vertical render (+ optional burned captions): the one-output case
    of build_multi_output_cmd, for a graph ending in a `[v]` pad."""
    return build_multi_output_cmd(in_name, clip_start, clip_end, graph,
                                  [("v", out_name, encoder.video_args())])


# Метки выходов прохода, собранного из нескольких графов. Внутренние метки
# ступеней короткие ([bg], [top], [v]...), эти не должны с ними совпасть.
_CLEAN_PAD = "pc_vclean"
_BURNED_PAD = "pc_vburned"

# Горизонталь, которую вызывающий просит отрендерить тем же проходом, что и
# вертикаль (см. render_vertical_from_source). `graph` строится от [0:v],
# `outputs` — список (метка, путь, аргументы кодировщика).
Companions = namedtuple("Companions", "graph outputs")


def _render_trim_vertical(source_path, out_path, clip_start, clip_end, crop, mode, *,
                          x=None, sub_filter=None, cwd=None, commands_file=None,
                          layout_geom=None, conference_geom=None, dual_geom=None,
                          manual_crop=None, burned_out_path=None, burn_filter=None,
                          companions=None, output_args=()):
    """One ffmpeg pass: trim `source_path` to [clip_start, clip_end] and render
    the vertical rung, optionally with subtitles burned into the same pass.

    Two ways to burn: `sub_filter` burns into `out_path` itself; `burn_filter`
    with `burned_out_path` keeps `out_path` clean and writes a captioned twin
    beside it off the same rendered frame — the rung is computed once for both.
    `companions` (see Companions) ride along in the same command.

    The seek is an INPUT option (-ss before -i, with -t for the length), which
    matters as soon as subtitles are in play: seeking after the input leaves
    the filter graph looking at buffer timestamps while the .ass is written
    relative to the clip, so captions render shifted by exactly clip_start.
    """
    name = (lambda p: os.path.basename(p)) if cwd else (lambda p: p)
    graph = build_vertical_graph(crop, mode, x=x, sub_filter=sub_filter,
                                 commands_file=commands_file, layout_geom=layout_geom,
                                 conference_geom=conference_geom, dual_geom=dual_geom,
                                 manual_crop=manual_crop)
    video = encoder.video_args()
    if burn_filter and burned_out_path:
        graph += (f";[v]split=2[{_CLEAN_PAD}][{_BURNED_PAD}0];"
                  f"[{_BURNED_PAD}0]{burn_filter}[{_BURNED_PAD}]")
        outputs = [(_CLEAN_PAD, name(out_path), video),
                   (_BURNED_PAD, name(burned_out_path), encoder.burned_copy_args())]
    else:
        outputs = [("v", name(out_path), video)]
    if companions:
        graph = f"{companions.graph};{graph}"
        outputs = [(label, name(path), args) for label, path, args in companions.outputs] + outputs

    cmd = build_multi_output_cmd(name(source_path), clip_start, clip_end, graph, outputs,
                                 output_args=output_args)
    what = ("Clip render (wide + vertical)" if companions else "Vertical render") + (
        " + subtitles" if sub_filter or burn_filter else "")
    # Замеряется каждая попытка, включая отклонённые каскадом: время, потраченное
    # на ступень, которая потом не прошла проверку, прогон всё равно заплатил.
    # Проход с горизонталью — своя стадия: в нём кодируются все версии клипа,
    # и записать его целиком в «вертикаль» значило бы соврать о ней.
    with timings.track("render" if companions else "vertical"):
        _run_ffmpeg(cmd, what, cwd=cwd)
    return out_path


def render_vertical_from_source(source_path, out_path, clip_start, clip_end, *,
                                mode="auto", x=None, sub_filter=None,
                                geometry=None, cwd=None, resolution="1080p",
                                focus_time=None, speech_intervals=None,
                                analysis_cache_key=None, manual_crop=None,
                                allow_fallback=True, analysis=None,
                                burned_out_path=None, burn_filter=None,
                                companions=None, output_args=()):
    """Render a clip's vertical twin straight off an un-trimmed source (the
    downloaded buffer), trimming to [clip_start, clip_end] and — if
    `sub_filter` is given — burning subtitles in the SAME ffmpeg pass.

    Straight off the buffer, never off the already-cut horizontal clip:
    deriving the vertical from it would burn the horizontal's subtitles into
    the frame the vertical crop is about to be derived from.

    Otherwise mirrors render_vertical(): same cascade, same verification, same
    report shape, plus a `subs_burned` flag. If the combined render (rung +
    subtitles) fails for a candidate, this retries that candidate WITHOUT
    subtitles before giving up on it — a subtitle-burn glitch must not cost
    the vertical clip, only its captions.

    For the cutter's one-pass render (see build_multi_output_cmd):

    `burned_out_path` + `burn_filter`: `out_path` stays clean and a captioned
    twin goes to `burned_out_path`. `burn_filter(anchor_y)` returns the filter
    fragment and is called only once the rung is chosen, because the caption
    anchor depends on it (the seam of the webcam layout; None for the rest).

    `companions` (Companions) — the horizontal outputs, rendered in the first
    attempt's command so the buffer is decoded once for everything. If that
    attempt fails for any reason, they are dropped for good and the rest of
    the cascade renders the vertical alone: whether the fault was theirs or
    the rung's, the vertical must not pay for it. `report["companions_done"]`
    tells the caller whether it still has to render them itself.

    `output_args` go on every output (the description metadata).
    """
    report = {
        "out_path": None,
        "mode_requested": mode,
        "mode_used": None,
        "fallback_from": [],
        "confidence": 0.0,
        "analysis_seconds": 0.0,
        "subs_burned": False,
        "faces_used": False,
        "template_used": None,
        "decision_confidence": 0.0,
        "decision_reason": "",
        "timing_breakdown": {},
        "subtitle_anchor_y": None,
        "companions_done": False,
    }

    if mode in ("off", None):
        report["mode_used"] = "off"
        return report

    geom = geometry or probe_geometry(source_path)
    crop = crop_geometry(geom, resolution=resolution)
    if not crop.needed:
        # Not a failure, and not "off" either: the source already has the
        # target shape, so the clip itself IS the vertical version. Callers
        # cannot tell that apart from a rung that declined unless it is named,
        # and the results panel reported this success as "9:16 failed".
        report["mode_used"] = NATIVE_MODE
        report["template_used"] = "native"
        report["decision_confidence"] = 1.0
        report["confidence"] = 1.0
        report["decision_reason"] = "исходник уже вертикальный"
        report["fallback_from"].append("source is already vertical; the clip itself is the 9:16 version")
        return report

    # verify_vertical checks rendered duration against this. The buffer runs
    # far longer than the clip; comparing against ITS duration would flag
    # every render as broken, so the window's own length is substituted in.
    clip_geom = geom._replace(duration=clip_end - clip_start)

    # Анализ кадра считается один раз и только если он кому-то понадобится:
    # блюру и центральному кропу он не нужен вовсе.
    commands_file = None
    candidates = _candidates_for(mode, allow_fallback=allow_fallback)
    auto_decisions = []
    if mode == "auto":
        try:
            with timings.track("framing"):
                if analysis is None:
                    analysis = basic_scene_analysis(
                        source_path, clip_start, clip_end, crop, geom,
                        focus_time=focus_time,
                        analysis_cache_key=analysis_cache_key)
                decision = choose_auto_template(analysis, crop)
                if decision.needs_speaker:
                    analysis.ensure_speaker(
                        include_asd=True, speech_intervals=speech_intervals)
                    decision = choose_auto_template(
                        analysis, crop, after_speaker=True)
                auto_decisions.append(decision)
                # A render failure must still yield a clip. Preserve context
                # for composited/group scenes; crop only when crop was the
                # chosen family to begin with.
                if decision.render_mode in ("smart", "static") and allow_fallback:
                    if decision.render_mode != "static":
                        auto_decisions.append(AutoDecision(
                            "smart_crop", "static", 0.40,
                            "динамический кроп не отрендерился; использована неподвижная рамка"))
                if decision.render_mode != "blur" and allow_fallback:
                    auto_decisions.append(AutoDecision(
                        "group_overview", "blur", 0.30,
                        "основной шаблон не отрендерился; сохранён полный кадр"))
            report["analysis_seconds"] = analysis.seconds
            report["timing_breakdown"] = dict(analysis.timing_breakdown)
            report["faces_used"] = analysis.faces_used
            if not analysis.faces_used:
                report["fallback_from"].append(
                    "лиц нет (opencv или модель YuNet отсутствуют) — "
                    "кадрирование только по движению и заметности")
        except Exception as e:
            report["fallback_from"].append(f"анализ кадра не удался: {e}")
            auto_decisions = [AutoDecision(
                "group_overview", "blur", 0.2,
                "анализ сцены завершился ошибкой; сохранён полный кадр")]
    elif any(c in ANALYSED_MODES for c in candidates):
        try:
            with timings.track("framing"):
                if analysis is None:
                    analysis = _Framing(source_path, clip_start, clip_end, crop, geom,
                                        modes=candidates, speech_intervals=speech_intervals)
                elif "speakers" in candidates or "asd" in candidates:
                    analysis.ensure_speaker(include_asd="asd" in candidates,
                                            speech_intervals=speech_intervals)
            report["analysis_seconds"] = analysis.seconds
            report["timing_breakdown"] = dict(analysis.timing_breakdown)
            report["faces_used"] = analysis.faces_used
            if not analysis.faces_used:
                report["fallback_from"].append(
                    "лиц нет (opencv или модель YuNet отсутствуют) — "
                    "кадрирование только по движению и заметности")
        except Exception as e:
            report["fallback_from"].append(f"анализ кадра не удался: {e}")

    companions_pending = bool(companions)
    attempts = auto_decisions if mode == "auto" else candidates
    for attempt in attempts:
        if mode == "auto":
            decision = attempt
            candidate = decision.render_mode
            (candidate_x, commands_file, candidate_refusal, candidate_lg,
             candidate_cg, candidate_dg) = _prepare_auto_decision(
                decision, analysis, crop, cwd)
        else:
            decision = None
            candidate = attempt
            candidate_x, commands_file, candidate_refusal, candidate_lg = _prepare_candidate(
                candidate, analysis, crop, cwd)
            candidate_cg, candidate_dg = None, None
        if candidate_refusal:
            report["fallback_from"].append(candidate_refusal)
            continue

        twin_filter = None
        if burn_filter and burned_out_path:
            anchor_y = None
            if decision and decision.template == "webcam_screen" and candidate_lg:
                anchor_y = layout_subtitle_anchor_y(candidate_lg)
            twin_filter = burn_filter(anchor_y)

        # (с горизонталью, с субтитрами) — в порядке от полного к минимальному.
        subtitle_attempts = (True, False) if (sub_filter or twin_filter) else (False,)
        steps = [(False, with_subs) for with_subs in subtitle_attempts]
        if companions_pending:
            steps.insert(0, (True, subtitle_attempts[0]))
        verified_bad = set()
        for with_companions, with_subs in steps:
            if with_subs in verified_bad:
                # Та же ступень с теми же субтитрами уже отрендерилась и не
                # прошла проверку: без горизонтали результат был бы тем же.
                continue
            tag = candidate if with_subs else f"{candidate} (no subtitles)"
            if with_companions:
                companions_pending = False
            try:
                _render_trim_vertical(source_path, out_path, clip_start, clip_end,
                                      crop, candidate,
                                      x=candidate_x if candidate_x is not None else x,
                                      sub_filter=sub_filter if with_subs else None,
                                      cwd=cwd, commands_file=commands_file,
                                      layout_geom=candidate_lg,
                                      conference_geom=candidate_cg,
                                      dual_geom=candidate_dg,
                                      manual_crop=manual_crop,
                                      burned_out_path=burned_out_path,
                                      burn_filter=twin_filter if with_subs else None,
                                      companions=companions if with_companions else None,
                                      output_args=output_args)
            except (RuntimeError, ValueError) as e:
                if with_companions:
                    tag += " (with the wide clip)"
                report["fallback_from"].append(f"{tag}: {e}")
                continue
            if with_companions:
                report["companions_done"] = all(
                    os.path.isfile(path) and os.path.getsize(path) > 0
                    for _label, path, _args in companions.outputs)
            problems = verify_vertical(out_path, source_path, clip_geom, crop)
            if problems:
                verified_bad.add(with_subs)
                report["fallback_from"].append(f"{tag}: " + "; ".join(problems))
                continue
            if with_subs and twin_filter:
                twin_problems = verify_vertical(burned_out_path, source_path, clip_geom, crop)
                if twin_problems:
                    # Чистая вертикаль в порядке — теряются только субтитры.
                    report["fallback_from"].append(
                        f"{candidate} subtitles: " + "; ".join(twin_problems))
                    with_subs = False
            if twin_filter and not with_subs:
                _remove_quietly(burned_out_path)
            report["out_path"] = out_path
            public_mode = {"conference": "asd", "dual": "static"}.get(
                candidate, candidate)
            report["mode_used"] = public_mode
            if decision:
                report["template_used"] = decision.template
                report["decision_confidence"] = round(decision.confidence, 2)
                report["decision_reason"] = decision.reason
                report["confidence"] = round(decision.confidence, 2)
                if decision.template == "webcam_screen" and candidate_lg:
                    # ASS is authored on the canonical 1080x1920 canvas even
                    # when the requested output is 720p/480p. Store this
                    # coordinate in that same space so libass scales the seam
                    # anchor consistently at every resolution.
                    report["subtitle_anchor_y"] = layout_subtitle_anchor_y(
                        candidate_lg)
            else:
                confidence = _confidence_for(candidate, analysis)
                report["template_used"] = public_mode
                report["decision_confidence"] = confidence
                report["decision_reason"] = (
                    "ручная рамка кадрирования" if candidate == "manual"
                    else "режим выбран вручную")
                report["confidence"] = confidence
            report["subs_burned"] = with_subs
            _drop_commands_file(commands_file, cwd)
            return report

        _drop_commands_file(commands_file, cwd)
        commands_file = None

    _drop_commands_file(commands_file, cwd)
    if burned_out_path:
        # Двойник мог остаться от ступени, которая потом не прошла проверку.
        _remove_quietly(burned_out_path)
    return report


def _remove_quietly(path):
    if path and os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _confidence_for(candidate, analysis):
    """Насколько ступень уверена в том, что выдала.

    У блюра и центрального кропа выбирать нечего, поэтому единица: они не
    могут ошибиться в положении, потому что не выбирают его.
    """
    if analysis is None or candidate not in ANALYSED_MODES:
        return 1.0
    if candidate == "layout":
        return round(float(analysis.webcam.confidence), 2) if getattr(analysis, "webcam", None) else 0.0
    if candidate == "asd":
        return round(float(analysis.asd_confidence), 2)
    if candidate == "speakers":
        return round(float(analysis.speaker_clarity), 2)
    if candidate == "static":
        return round(float(analysis.static_confidence), 2)
    return round(float(analysis.spread), 1)


def _drop_commands_file(name, cwd):
    if not name:
        return
    try:
        os.remove(os.path.join(cwd or ".", name))
    except OSError:
        pass


# --- Rung -1: bench comparison ------------------------------------------------

# Grows as rungs land. Order is left-to-right in the comparison strip, and
# deliberately runs simplest-first so the baseline sits on the left.
BENCH_MODES = ("blur", "crop", "static", "smart", "speakers", "asd", "layout")

BENCH_PANEL_W = 480     # per-panel width; four panels still fit on a laptop

# drawtext needs a real font file. Absolute Windows paths break ffmpeg's filter
# parser (same trap as sendcmd and libass), so the font is copied next to the
# output and referenced by bare name. Missing font simply means no labels.
_FONT_CANDIDATES = (
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "assets", "fonts", "Montserrat-Black.ttf"),   # одинаков везде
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
    successful_modes = []
    for mode in modes:
        path = os.path.join(out_dir, os.path.basename(vertical_path(f"{base}.mp4", mode)))
        print(f"  [{mode}] rendering...")
        try:
            render_mode(clip_path, path, crop, mode)
            variants.append(path)
            successful_modes.append(mode)
        except (RuntimeError, ValueError) as e:
            print(f"  [{mode}] declined: {e}")

    if not variants:
        raise RuntimeError("All rungs declined; cannot build bench comparison.")

    font_src = find_font()
    font_tmp = os.path.join(out_dir, "_bench_font.ttf") if font_src else None
    out_path = os.path.join(out_dir, f"{base}_bench.mp4")

    try:
        if font_tmp:
            shutil.copyfile(font_src, font_tmp)
        else:
            print("  (no system font found — panels will be unlabelled, "
                  f"left to right: {', '.join(successful_modes)})")

        cmd = [FFMPEG, "-y", "-v", "error"]
        for path in variants:
            cmd += ["-i", os.path.basename(path)]
        cmd += [
            "-filter_complex",
            build_bench_filter(successful_modes, panel_w,
                               os.path.basename(font_tmp) if font_tmp else None),
            "-map", "[v]", "-map", "0:a?",
            *_video_args(), *_AUDIO_ARGS,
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
# Ступени, ведомые картой важности, включаются в auto только когда доступна
# детекция лиц. Причина измерена, а не предположена: на эталонном клипе с
# вебкой в левом углу анимированные рекламные баннеры у правого края
# перетягивают карту движения, и 1b/2a уводят рамку от человека на баннеры —
# то есть работают ХУЖЕ простого центрального кропа. Вес лица (ступень 2b)
# это чинит, но opencv и модель YuNet необязательны: в базовом образе их нет.
#
# Поэтому без лиц auto означает блюр — он ничего не отрезает и ошибиться в
# положении не может. Явный выбор --vertical smart по-прежнему работает и без
# лиц: это осознанное решение человека, а не молчаливая подмена.
# Ступени `speakers` в автоматическом каскаде НЕТ, и это временно.
#
# Она делает верную вещь — держит в кадре говорящего, — но опирается на сигнал,
# который этого не умеет: разность пикселей в области рта размером примерно
# десять на десять точек. Такая разность одинаково растёт от речи, жевания,
# смеха и кивка.
#
# Замерено на размеченном эталоне (доля времени речи с говорящим в кадре):
#
#   talk_guests   speakers 55%   static 65%   <- ступень ХУЖЕ простой рамки
#   talk_table    speakers 60%   static 43%   <- и лучше неё
#
# То есть она то выигрывает, то проигрывает, и заранее неизвестно, что будет.
# Хуже: на клипах живого прогона её собственная уверенность была 0.75 при
# пороге 0.6 — то есть она ошибалась именно тогда, когда была уверена. Гейт
# меряет «один человек доминирует», а не «доминирует говорящий», и это не
# чинится порогом.
#
# Проверены и отвергнуты замером: взвешивание общей корреляцией со звуком
# (55% -> 35%), локальной корреляцией (-> 46%), вычитание движения головы
# (+1..3 пункта ценой того, что гейт станет пропускать ступень ЧАЩЕ). Отвергнуты
# и объяснения: частота кадров (4 / 8 / 16 / 25 к/с — корреляция не растёт) и
# разрешение (лицо занимает 19-20 столбцов при ЛЮБОМ разрешении источника, кадр
# всегда масштабируется к SAMPLE_WIDTH).
#
# Пока сигнал не заменён на модель распознавания говорящего, автоматический
# режим отдаёт кадр ступеням ниже. Сама ступень никуда не делась и вызывается
# явно: --vertical speakers.
AUTO_CASCADE_WITH_FACES = ("layout", "asd", "smart", "static", "blur")
AUTO_CASCADE_PLAIN = ("blur",)

# Всё, что можно заказать снаружи: CLI (run.py, cutter.py) берут список
# отсюда, API (app.JobRequest.vertical) повторяет его в Literal — pydantic
# требует литерал. Раньше списки расходились: в run.py не было даже static и
# smart, а asd нельзя было заказать нигде, хотя комментарии обещали обратное.
REQUEST_MODES = ("off", "blur", "crop", "static", "smart", "speakers", "asd", "layout", "auto", "manual")

# Terminal fallback: discards no picture, needs nothing but ffmpeg, always works.
TERMINAL_MODE = "blur"

# Not a rung: the outcome when the source is already the target shape and no
# second file is rendered at all. Reported so callers can tell "already
# vertical" apart from "no vertical was produced".
NATIVE_MODE = "native"


def _candidates_for(mode, allow_fallback=True):
    """Rungs to try, in order, for a requested mode.

    Any explicit request still degrades to blur if it fails — that is the whole
    point of the cascade: a rung may decline, but the user still gets a clip.
    When allow_fallback=False (e.g. manual rerender), fallback to blur is disabled.
    """
    if mode in ("off", None):
        return []
    if mode == "auto":
        candidates = list(AUTO_CASCADE_WITH_FACES if framing.faces_available()
                          else AUTO_CASCADE_PLAIN)
    else:
        candidates = [mode]
    if allow_fallback and TERMINAL_MODE not in candidates:
        candidates.append(TERMINAL_MODE)
    return candidates


def render_vertical(clip_path, out_path, mode="auto", *, geometry=None, x=None, resolution="1080p", manual_crop=None):
    """Finished-file entry point; uses exactly the same router as cutter.py."""
    geom = geometry or probe_geometry(clip_path)
    return render_vertical_from_source(
        clip_path, out_path, 0.0, geom.duration, mode=mode, x=x,
        geometry=geom, resolution=resolution,
        focus_time=geom.duration / 2.0 if geom.duration else None,
        manual_crop=manual_crop)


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
    parser.add_argument("--mode", choices=list(BENCH_MODES), default=None,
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
