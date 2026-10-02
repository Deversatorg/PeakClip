"""Как быстрее достать буферы «подряд»: кусками или файлом целиком.

Проблема 4 плана оптимизации загрузки. Кусок через --download-sections качает
ffmpeg, и одно такое соединение с YouTube идёт примерно в 1.5 раза быстрее
реального времени. Обычный загрузчик yt-dlp (файл целиком) качает на полной
скорости канала. Решение принимается по цифрам этого замера:

    (а) те же пять буферов кусками в 1, 3 и 5 потоков;
    (б) файл целиком, тот же формат.

Запуск в контейнере воркера (там yt-dlp и ffmpeg прогона):

    docker exec -w /app app-worker-1 python bench/download_strategies.py \
        "https://www.youtube.com/watch?v=_65J9Lr9TbU" --start 868 --clips 5 --dur 90

Страница видео разбирается один раз (--load-info-json, как в пайплайне), чтобы
в замер не попадало время разбора.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import cutter  # noqa: E402
import youtube_captions  # noqa: E402
from config import FFMPEG, yt_dlp_cmd  # noqa: E402


def windows(start, clips, dur):
    return [cutter._buffer_window(0, start + k * dur, start + (k + 1) * dur, dur, 'sequential')
            for k in range(clips)]


def sections(info, folder, wins, parallel, resolution):
    def one(k):
        path = os.path.join(folder, f"buffer_{k}.mp4")
        cutter._run_download("", path, *wins[k], resolution, info_json=info)
        return os.path.getsize(path)

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        sizes = list(pool.map(one, range(len(wins))))
    return time.monotonic() - started, sum(sizes)


def whole(info, folder, resolution):
    max_h = {"720p": 720, "480p": 480}.get(resolution, 1080)
    fmt = (f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/"
           f"bestvideo[height<={max_h}]+bestaudio/best[height<={max_h}]/best")
    path = os.path.join(folder, "whole.mp4")
    cmd = yt_dlp_cmd("--ffmpeg-location", FFMPEG, "-f", fmt, "--merge-output-format", "mp4",
                     "--concurrent-fragments", "4", "--no-warnings", "--no-progress",
                     "-o", path, "--load-info-json", info)
    started = time.monotonic()
    subprocess.run(cmd, check=True)
    return time.monotonic() - started, os.path.getsize(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--start", type=float, default=868)
    ap.add_argument("--clips", type=int, default=5)
    ap.add_argument("--dur", type=float, default=90)
    ap.add_argument("--resolution", default="720p")
    ap.add_argument("--parallel", default="1,3,5")
    ap.add_argument("--skip-whole", action="store_true")
    args = ap.parse_args()

    folder = tempfile.mkdtemp(prefix="dlbench_")
    try:
        info = os.path.join(folder, "_ytinfo.json")
        data = youtube_captions.fetch_info(args.url, save_to=info)
        if data is None:
            sys.exit("не удалось получить JSON видео")
        wins = windows(args.start, args.clips, args.dur)
        video_seconds = sum(end - start for start, end in wins)
        print(f"видео {data.get('duration')} с; буферы {args.clips} x ~{wins[0][1] - wins[0][0]} с "
              f"= {video_seconds} с видео")

        rows = []
        for parallel in [int(p) for p in args.parallel.split(",") if p]:
            seconds, size = sections(info, folder, wins, parallel, args.resolution)
            rows.append((f"куски, {parallel} поток(а)", seconds, size, video_seconds))
            for name in os.listdir(folder):
                if name.startswith("buffer_"):
                    os.remove(os.path.join(folder, name))
        if not args.skip_whole:
            seconds, size = whole(info, folder, args.resolution)
            rows.append(("файл целиком", seconds, size, data.get("duration") or 0))

        print()
        print(f"{'стратегия':<22} {'время':>8} {'МБ':>8} {'видео, с':>9} {'x реального':>12}")
        for name, seconds, size, covered in rows:
            print(f"{name:<22} {seconds:7.1f}с {size / 1e6:8.1f} {covered:9.0f} "
                  f"{covered / seconds if seconds else 0:11.1f}x")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()
