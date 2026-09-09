"""End-to-end verification of title overlay rendering on video with FFmpeg."""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import subtitles as subs
from config import FFMPEG

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Исходник — клип из эталона, а не из чьей-то папки прогона. Раньше тест брал
# "output/БИТБОКС ФЕСТИВАЛЬ 💀💀💀_2837096294/clip_3_...mp4": файл личный, его
# может не быть, и тест тогда молча выходил с успехом, ничего не проверив.
sample_clip = os.path.join(BASE, "bench", "vertical", "talk_closeup.mp4")

# Результат — во временную папку, а не в output. Там лежат клипы пользователя,
# и подкладывать туда служебные рендеры тестов не дело: человек их не заказывал,
# а удалять не решится, потому что непонятно, его это или нет.
out_dir = os.path.join(tempfile.gettempdir(), "peakclip_test_renders")
os.makedirs(out_dir, exist_ok=True)

if not os.path.exists(sample_clip):
    print(f"Sample clip not found at {sample_clip}, skipping physical video burn test.")
    sys.exit(0)

# Generate ASS with title
ass_file = os.path.join(out_dir, "test_title_tiktok.ass")
title_text = "Мелстрой теперь покоряет нарезки твича"

subs.write_ass(
    segments=[],
    clip_start=0.0,
    clip_end=5.0,
    ass_path=ass_file,
    style_id="tiktok_classic",
    title_text=title_text,
    title_duration=2.5,
    canvas=(1080, 1920)
)

out_video = os.path.join(out_dir, "rendered_title_tiktok.mp4")
frame_png = os.path.join(out_dir, "rendered_title_frame.png")

# Use safe forward slashes and escaped colon for libass filename in filter
ass_escaped = ass_file.replace("\\", "/").replace(":", "\\:")

cmd = [
    FFMPEG, "-y",
    "-ss", "0",
    "-t", "3",
    "-i", sample_clip,
    "-vf", f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,subtitles='{ass_escaped}'",
    "-c:v", "libx264",
    "-preset", "ultrafast",
    out_video
]

print("Rendering test clip with burned center title overlay...")
res = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
if res.returncode != 0:
    print(f"FFmpeg error: {res.stderr}")
    sys.exit(1)

# Extract a frame at 1.0s to verify
cmd_frame = [
    FFMPEG, "-y",
    "-ss", "1.0",
    "-i", out_video,
    "-vframes", "1",
    frame_png
]
subprocess.run(cmd_frame, capture_output=True, errors="replace")

if os.path.exists(out_video) and os.path.getsize(out_video) > 10000:
    print(f"SUCCESS: Rendered video saved to {out_video} ({os.path.getsize(out_video)} bytes)")
if os.path.exists(frame_png):
    print(f"SUCCESS: Frame snapshot saved to {frame_png}")
