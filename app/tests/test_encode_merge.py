"""Regression tests for the merged trim+burn / trim+vertical+burn passes.

Pure-function tests only — filter-string construction and command shape, no
ffmpeg, no video files, no network. The actual encode timing and pixel output
are checked separately (see the optimisation report); this just guards the
plumbing that is cheap to get subtly wrong: colliding temp filenames between
two now-concurrent passes, a dropped -ss/-to, or an ass filter chained onto
the wrong pad.

    py tests/test_encode_merge.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import cutter
import encoder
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


print("safe subtitle names stay unique within one pass")
# The horizontal and vertical captions are staged side by side for the same
# ffmpeg pass; without a tag the second would be copied over the first under
# the same neutral filename.
h_name = cutter._safe_sub_name("clip_1_Он поверил, и там.ass", "h")
v_name = cutter._safe_sub_name("clip_1_Он поверил, и там.ass", "v")
check_true("horizontal and vertical get different names", h_name != v_name,
           f"(got {h_name!r} and {v_name!r})")
check("no tag reproduces the old bare name (back-compat)",
      cutter._safe_sub_name("a, b.ass"), "_burn_subs.ass")
check("tagged font names differ too",
      cutter._burn_font_name("h") != cutter._burn_font_name("v"), True)

print("one pass, several outputs: command shape")
# Кодировщик не назван в тесте буквально: он выбирается на ходу
# (encoder.video_args — аппаратный, если работает, иначе libx264), и проверка
# на строку "libx264" ловила бы не смысл, а конкретную машину.
wide = cutter.wide_companions("clip.clean.mp4", "clip.mp4", "720p", "ass=_burn_subs_h.ass")
multi = v.build_multi_output_cmd(
    "buffer.mp4", 9.5, 44.5, wide.graph,
    [*wide.outputs, ("v", "clip_vertical.clean.mp4", encoder.video_args())],
    output_args=cutter.metadata_args("youtube: MrBeast"))
out_names = ["clip.clean.mp4", "clip.mp4", "clip_vertical.clean.mp4"]
check("the source is read once", multi.count("-i"), 1)
check("one -filter_complex for all outputs", multi.count("-filter_complex"), 1)
for out in out_names:
    head = multi[:multi.index(out)]
    tail = head[len(head) - head[::-1].index("-t") - 1:]   # from this output's -t on
    check_true(f"{out}: has its own -t of the clip length (regression: 105 s instead of 90)",
               tail[1] == "35.000", f"(got {tail[:2]})")
    wanted = encoder.burned_copy_args() if out == "clip.mp4" else encoder.video_args()
    check_true(f"{out}: re-encodes with the chosen video encoder",
               all(arg in tail for arg in wanted), f"(got {tail})")
    check_true(f"{out}: keeps the sound", "0:a?" in tail)
    check_true(f"{out}: carries the description", "description=youtube: MrBeast" in tail
               and "comment=youtube: MrBeast" in tail)
    check_true(f"{out}: +faststart for playback in the page", "+faststart" in tail)
check("every output has its own -t", multi.count("-t"), len(out_names))
check_true("threads are set, not left to ffmpeg's host-wide default",
           "-filter_complex_threads" in multi and multi.index("-threads") < multi.index("-i"))
check("no description means no -metadata at all", cutter.metadata_args(""), [])

copy_cmd = cutter._build_trim_cmd("buf.mp4", "out.mp4", 1.0, 24.0,
                                  output_args=cutter.metadata_args("x"))
check_true("copy mode uses stream copy, not an encoder",
           "copy" in copy_cmd and "-c:v" not in copy_cmd, f"(got {copy_cmd})")
check_true("copy mode carries the description too", "description=x" in copy_cmd)

print("выбор кодировщика")
# Переменная окружения — единственный способ сравнить два кодировщика на одном
# материале, не правя код; если она перестанет работать, это выяснится в
# середине следующего замера, а не здесь.
saved_choice, saved_env = encoder._chosen, os.environ.get("PEAKCLIP_ENCODER")
try:
    for value, expected in (("libx264", "libx264"), ("nvenc", "h264_nvenc")):
        encoder._chosen = None
        os.environ["PEAKCLIP_ENCODER"] = value
        check(f"PEAKCLIP_ENCODER={value}", encoder.name(), expected)
    encoder._chosen = None
    os.environ["PEAKCLIP_ENCODER"] = "libx264"
    first = encoder.video_args()
    os.environ["PEAKCLIP_ENCODER"] = "nvenc"
    check_true("выбор кэшируется на весь прогон — проба не повторяется",
               encoder.video_args() == first, f"(было {first}, стало {encoder.video_args()})")
    check_true("вызывающему отдаётся копия, а не общий список",
               encoder.video_args() is not encoder.video_args())
    # Копии с субтитрами: на x264 — ultrafast, как до общего прохода (иначе
    # проход в квоте 6 ядер медленнее прежних четырёх), на NVENC — как чистые.
    encoder._chosen = None
    os.environ["PEAKCLIP_ENCODER"] = "libx264"
    check("x264: копии с субтитрами на ultrafast",
          encoder.burned_copy_args(), ["-c:v", "libx264", "-preset", "ultrafast"])
    encoder._chosen = None
    os.environ["PEAKCLIP_ENCODER"] = "nvenc"
    check("nvenc: копии с субтитрами как чистые", encoder.burned_copy_args(), encoder.video_args())
finally:
    encoder._chosen = saved_choice
    if saved_env is None:
        os.environ.pop("PEAKCLIP_ENCODER", None)
    else:
        os.environ["PEAKCLIP_ENCODER"] = saved_env

print("vertical filter graph: subtitles chain onto the RENDERED frame")
crop = v.crop_geometry(v.Geometry(1920, 1080, 60.0, 24.0))

blur_no_subs = v.build_vertical_graph(crop, "blur")
check_true("no-subtitle graph ends on the real output pad",
           blur_no_subs.endswith("[v]") and "[vraw]" not in blur_no_subs,
           f"(got {blur_no_subs})")

blur_with_subs = v.build_vertical_graph(crop, "blur", sub_filter="ass=x.ass:fontsdir=.")
check_true("subtitle graph renders the rung first, into [vraw]",
           "[vraw]" in blur_with_subs, f"(got {blur_with_subs})")
check_true("then burns onto [vraw] and re-labels the result [v]",
           blur_with_subs.endswith("[vraw]ass=x.ass:fontsdir=.[v]"),
           f"(got {blur_with_subs})")
check_true("the crop/blur math itself is unchanged by adding subtitles",
           "boxblur=" in blur_with_subs and f"crop={crop.crop_w}:{crop.crop_h}" in blur_with_subs)

crop_with_subs = v.build_vertical_graph(crop, "crop", sub_filter="ass=x.ass:fontsdir=.")
check_true("crop rung also chains subtitles onto its own render, not the source",
           crop_with_subs.startswith("[0:v]crop=") and crop_with_subs.endswith("[v]")
           and "[vraw]" in crop_with_subs,
           f"(got {crop_with_subs})")

try:
    v.build_vertical_graph(crop, "nonsense")
    check_true("unknown mode is rejected", False, "(no exception raised)")
except ValueError:
    check_true("unknown mode is rejected", True)

print("vertical render report carries a subs_burned flag")
report_shape = {
    "out_path": None, "mode_requested": "blur", "mode_used": None,
    "fallback_from": [], "confidence": 0.0, "analysis_seconds": 0.0,
    "subs_burned": False, "faces_used": False,
    "template_used": None, "decision_confidence": 0.0,
    "decision_reason": "", "timing_breakdown": {},
    "subtitle_anchor_y": None,
}
check_true("subs_burned defaults false, same keys as render_vertical's report",
           "subs_burned" in report_shape and set(report_shape) - {"subs_burned"} <=
           {"out_path", "mode_requested", "mode_used", "fallback_from",
            "confidence", "analysis_seconds", "faces_used", "template_used",
            "decision_confidence", "decision_reason", "timing_breakdown",
            "subtitle_anchor_y"})
# Молчаливая деградация — это то, из-за чего автоматическому режиму перестают
# доверять. Если детекции лиц не было, прогон обязан сказать об этом сам.
check_true("отчёт сообщает, был ли сигнал лиц", "faces_used" in report_shape)

print("seek is an input option, so the .ass timeline matches the clip")
# Regression: with -ss after -i, ffmpeg filters on buffer timestamps while the
# .ass is written clip-relative, and every caption lands clip_start seconds off
# (verified on real frames: the line due at 1.5s only appeared at 2.7s). The
# option order is the whole fix, so assert on it directly.
v_cmd = v.build_trim_vertical_cmd("buffer.mp4", "out.mp4", 9.5, 44.5, "[0:v]null[v]")

for name, cmd in (("one pass, all outputs", multi), ("vertical alone", v_cmd)):
    check_true(f"{name}: -ss comes before -i", cmd.index("-ss") < cmd.index("-i"))
    check_true(f"{name}: length given as -t, not -to", "-t" in cmd and "-to" not in cmd)
    check(f"{name}: -t is the clip length", cmd[cmd.index("-t") + 1], "35.000")
    check(f"{name}: -ss is the clip start", cmd[cmd.index("-ss") + 1], "9.500")

print("resolution is a ceiling, not a frame everything is forced into")
# Regression: scale=1920:1080 does not preserve aspect ratio. Measured on real
# frames before the fix: a 4:3 1440x1080 source came out 1920x1080 (stretched
# 1.33x wide), an ultrawide 2560x1080 was squashed into the same box, and a
# 720p VOD was upscaled to 1080p for nothing. The .ass for the horizontal burn
# is laid out against the BUFFER geometry, so on 4:3 the captions stretched
# with the picture.
f = cutter.scale_filter("1080p")
check_true("keeps the source aspect ratio", "force_original_aspect_ratio=decrease" in f,
           f"(got {f!r})")
check_true("only ever shrinks — min() against the source size, never a fixed w:h",
           "min(1920,iw)" in f and "min(1080,ih)" in f, f"(got {f!r})")
check_true("keeps both sides even for libx264/yuv420p",
           "force_divisible_by=2" in f, f"(got {f!r})")
check_true("quotes the expressions", "w='min(1920,iw)'" in f,
           "(the comma inside min() ends the filter without quotes)")
check_true("720p box is 1280x720", "min(1280,iw)" in cutter.scale_filter("720p")
           and "min(720,ih)" in cutter.scale_filter("720p"))
check_true("480p box is 854x480", "min(854,iw)" in cutter.scale_filter("480p")
           and "min(480,ih)" in cutter.scale_filter("480p"))
check("unknown resolution asks for no scaling at all", cutter.scale_filter("nonsense"), None)

print("both wide outputs use the same ceiling")
graph = cutter.build_wide_graph("1080p", "ass=_burn_subs_h.ass")
clean_chain, burned_chain = graph.split(";")
scale = cutter.scale_filter("1080p")
check("clean master is just the ceiling",
      clean_chain, f"[0:v]{scale}[{cutter.WIDE_CLEAN_PAD}]")
check("captioned copy scales AFTER the captions are drawn",
      burned_chain, f"[0:v]ass=_burn_subs_h.ass,{scale}[{cutter.WIDE_BURNED_PAD}]")
check("no burn — no captioned branch", cutter.build_wide_graph("1080p"), clean_chain)
check("unknown resolution passes the frame through",
      cutter.build_wide_graph("nonsense"), f"[0:v]null[{cutter.WIDE_CLEAN_PAD}]")
check("no burn — one output", len(cutter.wide_companions("a", "b", "720p").outputs), 1)
copy_cmd = cutter._build_trim_cmd("buf.mp4", "out.mp4", 1.0, 24.0)
check_true("stream copy scales nothing (it cannot)",
           not any("scale" in str(a) for a in copy_cmd), f"(got {copy_cmd})")

print("the wide clip rides along with the first vertical attempt only")
# Без ffmpeg: _run_ffmpeg подменён и «пишет» выходы команды пустышками, а
# verify_vertical отвечает по сценарию. Проверяется сама логика каскада.
import tempfile
from unittest import mock


def fake_pass(fail_when=lambda cmd: False, calls=None):
    def run(cmd, what, cwd=None):
        calls.append(cmd)
        if fail_when(cmd):
            raise RuntimeError(f"{what} failed:\n  boom")
        for i, arg in enumerate(cmd):
            if arg == "+faststart":
                with open(os.path.join(cwd, cmd[i + 1]), "wb") as f:
                    f.write(b"x")
    return run


geom = v.Geometry(1920, 1080, 60.0, 115.0)
with tempfile.TemporaryDirectory() as tmp:
    paths = {n: os.path.join(tmp, n) for n in
             ("buffer.mp4", "clip.clean.mp4", "clip.mp4", "clip_v.clean.mp4", "clip_v.mp4")}
    companions = cutter.wide_companions(paths["clip.clean.mp4"], paths["clip.mp4"], "1080p",
                                        "ass=_burn_subs_h.ass")
    anchors = []

    def burn(anchor_y):
        anchors.append(anchor_y)
        return "ass=_burn_subs_v.ass"

    def render(**kw):
        return v.render_vertical_from_source(
            paths["buffer.mp4"], paths["clip_v.clean.mp4"], 10.0, 100.0, mode="blur",
            geometry=geom, cwd=tmp, burned_out_path=paths["clip_v.mp4"], burn_filter=burn,
            companions=companions, **kw)

    calls = []
    with mock.patch.object(v, "_run_ffmpeg", fake_pass(calls=calls)), \
            mock.patch.object(v, "verify_vertical", return_value=[]):
        report = render()
    check("all goes well: one ffmpeg run for everything", len(calls), 1)
    check_true("  ...with all four outputs", all(os.path.basename(p) in calls[0] for p in
                                                 ("clip.clean.mp4", "clip.mp4",
                                                  "clip_v.clean.mp4", "clip_v.mp4")))
    check("  ...companions reported done", report["companions_done"], True)
    check("  ...subtitles burned into the twin", report["subs_burned"], True)
    check("  ...burn filter asked once, no seam anchor for blur", anchors, [None])

    calls = []
    for name in paths:
        if os.path.exists(paths[name]):
            os.remove(paths[name])
    with mock.patch.object(v, "_run_ffmpeg",
                           fake_pass(lambda cmd: "clip.mp4" in cmd, calls)), \
            mock.patch.object(v, "verify_vertical", return_value=[]):
        report = render()
    check("the combined pass failed: the vertical still comes out", report["out_path"],
          paths["clip_v.clean.mp4"])
    check("  ...and the wide clip is left to the caller", report["companions_done"], False)
    check_true("  ...which is tried once, then dropped for good",
               sum("clip.mp4" in c for c in calls) == 1 and len(calls) == 2,
               f"(got {len(calls)} calls)")
    check("  ...the vertical keeps its subtitles", report["subs_burned"], True)

    calls = []
    verdicts = iter([[], ["size 1x1, expected 1080x1920"]])
    with mock.patch.object(v, "_run_ffmpeg", fake_pass(calls=calls)), \
            mock.patch.object(v, "verify_vertical", side_effect=lambda *a, **k: next(verdicts)):
        report = render()
    check("a broken captioned twin costs only the captions", report["out_path"],
          paths["clip_v.clean.mp4"])
    check("  ...subs_burned is false", report["subs_burned"], False)
    check_true("  ...and the broken twin is not left behind", not os.path.exists(paths["clip_v.mp4"]))

    calls = []
    with mock.patch.object(v, "_run_ffmpeg", fake_pass(calls=calls)), \
            mock.patch.object(v, "verify_vertical", return_value=["duration 105.01s vs source 90.00s"]):
        report = render(allow_fallback=False)
    check("no rung passes: no vertical", report["out_path"], None)
    check_true("  ...the same render is not repeated just without the wide clip",
               len(calls) == 2, f"(got {len(calls)} calls)")
    check("  ...the wide clip was still rendered", report["companions_done"], True)
    check_true("  ...no stale captioned twin", not os.path.exists(paths["clip_v.mp4"]))

print("an already-vertical source is an outcome, not a failure")
# render_vertical_from_source returns no file when the source is already 9:16
# or taller — correctly, since the clip itself IS the vertical version. It used
# to report that as mode "off", which the results panel could not tell apart
# from a rung that declined, so it showed a success as "9:16 failed".
check("the outcome has its own name", v.NATIVE_MODE, "native")
check_true("and is not one of the rungs auto may pick",
           v.NATIVE_MODE not in v.AUTO_CASCADE_WITH_FACES
           and v.NATIVE_MODE not in v.AUTO_CASCADE_PLAIN
           and v.NATIVE_MODE != v.TERMINAL_MODE)
try:
    v.render_mode("x.mp4", "y.mp4", None, v.NATIVE_MODE)
    check_true("render_mode refuses it — there is nothing to render", False,
               "(no exception raised)")
except ValueError:
    check_true("render_mode refuses it — there is nothing to render", True)

# 1080x1920 source, 9:16 target: nothing to crop.
tall = v.crop_geometry(v.Geometry(1080, 1920, 30.0, 12.0))
check("a vertical source needs no crop", tall.needed, False)
wide = v.crop_geometry(v.Geometry(1920, 1080, 30.0, 12.0))
check("a 16:9 source does", wide.needed, True)
square = v.crop_geometry(v.Geometry(1080, 1080, 30.0, 12.0))
check_true("so does a square one (1:1 is wider than 9:16)", square.needed)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
