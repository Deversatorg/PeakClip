"""Заготовка разметки «кто говорит» для эталонных клипов (задача G1).

Размечать вручную по секундам долго и незачем: границы фраз даёт распознавание
речи, а от человека нужно одно — приписать каждой фразе номер человека. На
двадцатисекундном клипе это две записи, на всём наборе — полтора десятка.

Разметка не круговая: границы фраз приходят из звука, номер человека — от
человека, а алгоритм работает по движению губ. Три независимых источника, и
поэтому метрике можно верить.

    py bench/label_speakers.py                 # заготовки для всех клипов
    py bench/label_speakers.py talk_table      # для одного

Дальше открываете <клип>.speakers.json, смотрите на <клип>.people.png с
пронумерованными людьми и проставляете "person" вместо null. Считает результат
bench/score_speakers.py.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.stdout.reconfigure(encoding="utf-8")

import config
import framing as F
import speech
import vertical as V

CLIPS = os.path.join(HERE, "vertical")

# Язык задаётся явно, а не определяется автоматически. Проверено на эталоне:
# с автоопределением whisper выдумал фразу «да я только вот это видел...» на
# 0.0–13.4 с, то есть ровно поверх тишины, в которой никто не говорил.
LANGUAGE = "ru"


def people_sheet(clip_path, tracks, geom, sample_w, out_path):
    """Миниатюры найденных людей слева направо — чтобы было что проставлять.

    Номера не вжигаются в картинку: drawtext требует путь к шрифту, а
    абсолютный путь на Windows ломает разбор фильтра на двоеточии после буквы
    диска — та же ловушка, что уже была у субтитров и sendcmd. Номер и так
    однозначен: треки отсортированы слева направо, и JSON перечисляет их с
    координатами.

    Высота у всех одна, ширина разная: hstack склеивает только равные по
    высоте, а вырезы вокруг людей получаются разной ширины.
    """
    scale = geom.src_w / float(sample_w)
    crops = []
    for track in tracks:
        centre = track.centre * scale
        width = max(200, track.width * scale * 4)
        x0 = int(max(0, min(centre - width / 2, geom.src_w - width)))
        thumb = os.path.join(os.path.dirname(out_path),
                             f"_person{track.index}.png")
        subprocess.run(
            [config.FFMPEG, "-v", "error", "-y", "-ss", f"{geom.duration / 2:.2f}",
             "-i", clip_path, "-frames:v", "1",
             "-vf", f"crop={int(width)}:{geom.src_h}:{x0}:0,scale=-2:300",
             thumb], check=False)
        if os.path.exists(thumb):
            crops.append(thumb)

    if not crops:
        return None
    cmd = [config.FFMPEG, "-v", "error", "-y"]
    for c in crops:
        cmd += ["-i", c]
    cmd += (["-filter_complex", f"hstack=inputs={len(crops)}"] if len(crops) > 1 else [])
    cmd += [out_path]
    subprocess.run(cmd, check=False)
    for c in crops:
        os.remove(c)
    return out_path if os.path.exists(out_path) else None


def worksheet(name):
    clip_path = os.path.join(CLIPS, f"{name}.mp4")
    geom = V.probe_geometry(clip_path)
    height = F.sample_height(geom.src_w, geom.src_h)
    frames = F.sample_frames(clip_path, height=height, colour=True)
    tracks = F.track_faces(F.detect_faces(frames))
    if len(tracks) < 2:
        print(f"{name}: людей {len(tracks)} — размечать нечего, монтаж тут не нужен")
        return

    segments, _ = speech.get_speech_segments(clip_path, language=LANGUAGE)
    if not segments:
        print(f"{name}: речи не найдено — размечать нечего")
        return
    scale = geom.src_w / float(frames.shape[2])
    out = os.path.join(CLIPS, f"{name}.speakers.json")
    sheet = people_sheet(clip_path, tracks, geom, frames.shape[2],
                         os.path.join(CLIPS, f"{name}.people.png"))

    data = {
        "clip": f"{name}.mp4",
        "как_заполнять": ("В каждой фразе замените person: null на номер человека. "
                          "На картинке people.png люди идут слева направо в том же "
                          "порядке, что и в списке «люди» ниже: самый левый — 0. "
                          "Если говорят несколько или непонятно — оставьте null, "
                          "такая фраза не считается."),
        "люди": [{"номер": t.index, "x_в_кадре": int(t.centre * scale)}
                 for t in tracks],
        "фразы": [{"start": round(s["start"], 2), "end": round(s["end"], 2),
                   "текст": s.get("text", "").strip(), "person": None}
                  for s in segments],
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"{name}: людей {len(tracks)}, фраз {len(segments)} -> "
          f"{os.path.basename(out)}" + (f" + {os.path.basename(sheet)}" if sheet else ""))


names = sys.argv[1:] or sorted(
    n[:-4] for n in os.listdir(CLIPS) if n.endswith(".mp4"))
for name in names:
    worksheet(name)
