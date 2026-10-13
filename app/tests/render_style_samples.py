"""Кадры стилей субтитров для глаз: прожиг настоящим ffmpeg/libass.

Ручной инструмент, не тест: python tests/render_style_samples.py <видео> <папка> [стиль ...]
Для каждого стиля — несколько кадров в характерные моменты (начало слова,
середина, смена экрана) и одна склейка столбиком (полоса вокруг подписи в полном разрешении).
"""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import subtitles as subs  # noqa: E402
from config import FFMPEG, FFPROBE  # noqa: E402

PHRASE = "Ну всё ребята это реально конец игры"
STEP = 0.5          # секунд на слово
MOMENTS = (0.03, 0.30, 0.53, 1.03, 1.53, 1.80)


def geometry(video):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", video],
                         capture_output=True, text=True, check=True).stdout.strip()
    w, h = (int(v) for v in out.split(",")[:2])
    return w, h


def render(video, out_dir, style_id):
    w, h = geometry(video)
    target = "vertical" if h > w else "horizontal"
    words = [{"word": word, "start": i * STEP, "end": i * STEP + STEP - 0.05}
             for i, word in enumerate(PHRASE.split())]
    doc = {"format": subs.WORDS_FORMAT, "duration": len(words) * STEP, "language": "ru",
           "anchor_y": None, "canvas": {target: [w, h]}, "words": words}
    text = subs.subtitles_ass(doc, style_id, target)
    work = tempfile.mkdtemp(prefix="subsample_")
    try:
        for face in subs.font_faces(subs.STYLES[style_id]):
            shutil.copy(face, work)
        with open(os.path.join(work, "s.ass"), "w", encoding="utf-8") as fh:
            fh.write(text)
        frames = []
        for n, t in enumerate(MOMENTS):
            frame = os.path.join(out_dir, f"{style_id}_{n}.png")
            # Крупно — полоса кадра вокруг подписи в полном разрешении: на
            # уменьшенной склейке обводки и тени не разглядеть.
            band = f"crop={w}:{h // 4}:0:{int(h * 0.66)}" if target == "vertical" else f"crop={w}:{h // 4}:0:{int(h * 0.7)}"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-i", video, "-ss", f"{t:.2f}",
                            "-vf", f"ass=s.ass:fontsdir=.,{band}", "-frames:v", "1", frame],
                           cwd=work, check=True)
            frames.append(frame)
        strip = os.path.join(out_dir, f"{style_id}.png")
        inputs = sum((["-i", f] for f in frames), [])
        subprocess.run([FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex",
                        f"vstack=inputs={len(frames)}", strip], check=True)
        for f in frames:
            os.remove(f)
        return strip
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    video, out_dir, *styles = sys.argv[1:]
    os.makedirs(out_dir, exist_ok=True)
    for style_id in styles or subs.STYLE_IDS:
        print(render(video, out_dir, style_id))
