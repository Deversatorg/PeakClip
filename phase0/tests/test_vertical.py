"""Regression tests for vertical (9:16) frame geometry.

Pure-function tests only — no video files, no ffprobe, no network. Geometry is
exactly the part that fails silently and expensively: an odd crop width makes
libx264 refuse the stream, and an off-by-one puts the crop window outside the
frame, so ffmpeg renders a black bar instead of erroring.

    py tests/test_vertical.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import vertical as v

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


print("crop geometry: 1920x1080 (every clip currently in output/)")
c = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 45.0))
check("crop width", c.crop_w, 608)
check("crop height", c.crop_h, 1080)
check("x_max", c.x_max, 1312)
check("target size", (c.target_w, c.target_h), (1080, 1920))
check_true("needs vertical", c.needed)

print("crop geometry: 720p source")
c = v.crop_geometry(v.Geometry(1280, 720, 30.0, 20.0))
check_true("width is even", c.crop_w % 2 == 0, f"(got {c.crop_w})")
check_true("window fits in frame", c.crop_w <= 1280, f"(got {c.crop_w})")
check_true("x_max non-negative", c.x_max >= 0, f"(got {c.x_max})")
check_true("needs vertical", c.needed)

print("crop geometry: sources that must be left alone")
check_true("exact 9:16 is skipped",
           not v.crop_geometry(v.Geometry(1080, 1920, 30.0, 20.0)).needed)
check_true("near-9:16 is skipped",
           not v.crop_geometry(v.Geometry(608, 1080, 30.0, 20.0)).needed,
           "(cropping 2px is not worth a re-encode)")
check_true("taller than 9:16 is skipped",
           not v.crop_geometry(v.Geometry(600, 1600, 30.0, 20.0)).needed)

print("crop geometry: square source")
c = v.crop_geometry(v.Geometry(1000, 1000, 30.0, 20.0))
check("square crop width", c.crop_w, 562)
check_true("width is even", c.crop_w % 2 == 0)
check_true("needs vertical", c.needed)

print("x clamping keeps the crop window inside the frame")
c = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 45.0))
check("negative x", v.clamp_x(-500, c), 0)
check("x past the right edge", v.clamp_x(99999, c), 1312)
check("x_max itself survives", v.clamp_x(1312, c), 1312)
check_true("odd x is made even", v.clamp_x(101, c) % 2 == 0,
           f"(got {v.clamp_x(101, c)})")
check("float x", v.clamp_x(655.7, c), 656)

print("frame-rate parsing")
check("normal fraction", v._parse_fraction("60/1"), 60.0)
check("ntsc fraction", round(v._parse_fraction("30000/1001"), 2), 29.97)
check("degenerate fraction", v._parse_fraction("0/0"), 0.0)
check("missing value", v._parse_fraction(None), 0.0)

print("rung 0: blur letterbox filter graph")
c = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 45.0))
f = v.build_blur_filter(c)
check_true("keeps yuv420p", "format=yuv420p" in f,
           "(without it players and social platforms reject the file)")
check_true("background is the 9:16 centre crop", f"crop={c.crop_w}:{c.crop_h}" in f)
check_true("background fills the target", f"scale={c.target_w}:{c.target_h}" in f)
check_true("foreground keeps its aspect", f"scale={c.target_w}:-2" in f)
check_true("foreground is centred", "overlay=(W-w)/2:(H-h)/2" in f)
check_true("background is blurred", "gblur=sigma=" in f)

c720 = v.crop_geometry(v.Geometry(1280, 720, 30.0, 20.0))
f720 = v.build_blur_filter(c720)
check_true("geometry is not hardcoded to 1080p",
           f"crop={c720.crop_w}:" in f720 and "crop=608:" not in f720,
           f"(got {f720})")

print("rung 1a: static centre crop")
c = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 45.0))
check("centre of the frame", v.centre_x(c), 656)
f = v.build_crop_filter(c, 656)
check_true("crops at the requested x", f"crop={c.crop_w}:{c.crop_h}:656:0" in f,
           f"(got {f})")
check_true("scales up to the target", f"scale={c.target_w}:{c.target_h}" in f)
check_true("keeps yuv420p", "format=yuv420p" in f)
check_true("x past the right edge is clamped, not passed through",
           f"crop={c.crop_w}:{c.crop_h}:{c.x_max}:0" in v.build_crop_filter(c, 99999),
           f"(got {v.build_crop_filter(c, 99999)})")
check_true("negative x is clamped to 0",
           f"crop={c.crop_w}:{c.crop_h}:0:0" in v.build_crop_filter(c, -10))

c720 = v.crop_geometry(v.Geometry(1280, 720, 30.0, 20.0))
check_true("centre stays inside a 720p frame",
           0 <= v.centre_x(c720) <= c720.x_max,
           f"(got {v.centre_x(c720)}, x_max {c720.x_max})")

print("output naming")
check("vertical file sits next to the clip",
      os.path.basename(v.vertical_path("a/b/clip_1_0-09-45.mp4")),
      "clip_1_0-09-45_vertical.mp4")
check("extension is preserved",
      os.path.basename(v.vertical_path("clip.mkv")), "clip_vertical.mkv")
# Without a per-mode suffix a bench run would silently overwrite each variant
# with the next one, and the comparison would be of one mode against itself.
check("bench variants do not collide",
      os.path.basename(v.vertical_path("clip.mp4", mode="blur")),
      "clip_vertical_blur.mp4")

print("rung -1: bench comparison strip")
f = v.build_bench_filter(["blur", "crop"], 480, font_file="_bench_font.ttf")
check_true("stacks every panel", "hstack=inputs=2" in f, f"(got {f})")
check_true("scales panels down", "scale=480:-2" in f)
check_true("labels each panel", "text='blur'" in f and "text='crop'" in f)
check_true("font path stays relative", "fontfile=_bench_font.ttf" in f,
           "(absolute Windows paths break ffmpeg's filter parser)")

f_nofont = v.build_bench_filter(["blur", "crop"], 480, font_file=None)
check_true("still works with no font available",
           "drawtext" not in f_nofont and "hstack=inputs=2" in f_nofont,
           f"(got {f_nofont})")

check_true("handles three panels",
           "hstack=inputs=3" in v.build_bench_filter(["a", "b", "c"], 320))
single = v.build_bench_filter(["only"], 480)
check_true("a single panel needs no stacking",
           "hstack" not in single and single.endswith("[v]"), f"(got {single})")

print("cascade: what auto is allowed to pick")
check("auto falls back to blur last", v._candidates_for("auto")[-1], "blur")
check_true("centre crop is never picked automatically",
           "crop" not in v.AUTO_CASCADE,
           "(the bench showed it cuts people out of frame — it is a measurement "
           "baseline, not a default)")
check("an explicit rung still degrades to blur",
      v._candidates_for("crop"), ["crop", "blur"])
check("blur is not chained after itself", v._candidates_for("blur"), ["blur"])
check("off renders nothing", v._candidates_for("off"), [])

print("mode dispatch")
try:
    v.render_mode("x.mp4", "y.mp4", c, "nonsense")
    check_true("unknown mode is rejected", False, "(no exception raised)")
except ValueError:
    check_true("unknown mode is rejected", True)
check_true("every bench mode is dispatchable",
           all(m in ("blur", "crop") for m in v.BENCH_MODES),
           f"(got {v.BENCH_MODES})")

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
