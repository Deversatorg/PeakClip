"""Поиск клипов с разговором — тех, где вообще есть что размечать.

Ступень кадрирования по говорящему имеет смысл там, где людей в кадре
несколько. В эталоне таких клипов ровно два, остальные — геймплей и дорога, и
на вопрос «кто говорит» там нет ответа: лиц либо нет, либо одно.

Настоящий материал лежит в папках прогонов. Этот скрипт проходит по ним и
отбирает клипы, где детектор устойчиво видит двоих и больше.

    py bench/find_dialogue.py output/Название_стрима
    py bench/find_dialogue.py output                  # по всем прогонам сразу

Результат складывается в <папка>/dialogue_clips.json, чтобы разметка
(bench/label_ui.py) могла показать сразу отобранное, а не всё подряд.

Проба редкая — восемь кадров на клип, а не весь клип: нужно понять, есть ли
разговор в принципе, а не измерить его точно. Полный разбор идёт потом, уже при
изготовлении заготовки.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.stdout.reconfigure(encoding="utf-8")

import config  # noqa: F401 - UTF-8 вывод
import framing as F
import vertical as V

PROBE_FRAMES = 8
MIN_PEOPLE = 2
CACHE_NAME = "dialogue_clips.json"


def probe(clip_path, frames=PROBE_FRAMES):
    """Сколько людей видно в клипе. Возвращает (людей, причина-если-ноль)."""
    try:
        geom = V.probe_geometry(clip_path)
    except RuntimeError as e:
        return 0, f"не читается ({e})"
    if geom.duration < 3:
        return 0, "короче трёх секунд"

    height = F.sample_height(geom.src_w, geom.src_h)
    # Кадры берутся редко и по всей длине: fps подбирается так, чтобы на клип
    # пришлось около PROBE_FRAMES кадров независимо от его длины.
    fps = max(0.2, frames / geom.duration)
    sampled = F.sample_frames(clip_path, fps=fps, height=height, colour=True)
    if len(sampled) < 2:
        return 0, "кадры не читаются"

    faces = F.detect_faces(sampled)
    per_frame = [len(f) for f in faces]
    if not per_frame:
        return 0, "лиц не найдено"
    # Медиана, а не максимум: одиночный ложный отклик детектора не должен
    # превращать геймплей в «разговор».
    per_frame.sort()
    median = per_frame[len(per_frame) // 2]
    return median, "" if median >= MIN_PEOPLE else f"людей в кадре {median}"


def scan(folder):
    clips = []
    for root, _dirs, files in os.walk(folder):
        for n in sorted(files):
            if n.endswith(".mp4") and "_vertical" not in n and not n.startswith("buffer_"):
                clips.append(os.path.join(root, n))
    if not clips:
        print(f"{folder}: клипов не найдено")
        return []

    print(f"{folder}: клипов {len(clips)}, проверяю по {PROBE_FRAMES} кадров на каждый\n")
    found = []
    for i, path in enumerate(clips, 1):
        people, why = probe(path)
        mark = "разговор" if people >= MIN_PEOPLE else why
        print(f"  [{i:3d}/{len(clips)}] людей {people}  {os.path.basename(path)[:64]:<64} {mark}")
        if people >= MIN_PEOPLE:
            found.append({"clip": path, "people": people})
    return found


def event_key(clip_path):
    """Что считать одним и тем же моментом: clip_<номер>_<время> без заголовка.

    Один момент нарезается заново на каждом прогоне, и в папке лежит десяток
    файлов с одинаковой картинкой и разными названиями. Размечать их все —
    это десять раз одна и та же работа и перекос эталона в сторону одного
    стрима.
    """
    # Расширение снимается ДО разбора: без этого "clip_2_0-59-00.mp4" и
    # "clip_2_0-59-00_Далее двигаем.mp4" давали разные ключи и оба оставались,
    # хотя это один и тот же момент.
    name = os.path.splitext(os.path.basename(clip_path))[0]
    parts = name.split("_")
    return "_".join(parts[:3]) if len(parts) >= 3 else name


def dedupe(found):
    """По одному клипу на момент: где видно больше людей, а при равенстве — свежий."""
    best = {}
    for row in found:
        key = event_key(row["clip"])
        prev = best.get(key)
        if prev is None:
            best[key] = row
            continue
        better = (row["people"], os.path.getmtime(row["clip"])) > \
                 (prev["people"], os.path.getmtime(prev["clip"]))
        if better:
            best[key] = row
    dropped = len(found) - len(best)
    if dropped:
        print(f"\nОтброшено повторов одного и того же момента: {dropped}")
    return list(best.values())


def main():
    targets = sys.argv[1:] or [os.path.join(ROOT, "output")]
    all_found = []
    for t in targets:
        if not os.path.isdir(t):
            print(f"не папка: {t}")
            continue
        all_found.extend(scan(t))

    if not all_found:
        print("\nКлипов с разговором не нашлось.")
        return 1

    all_found = dedupe(all_found)
    all_found.sort(key=lambda r: -r["people"])
    out = os.path.join(targets[0] if os.path.isdir(targets[0]) else ROOT, CACHE_NAME)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(all_found, f, ensure_ascii=False, indent=2)

    print(f"\nНашлось клипов с разговором: {len(all_found)}")
    for r in all_found[:15]:
        print(f"  людей {r['people']}  {os.path.basename(r['clip'])}")
    if len(all_found) > 15:
        print(f"  ... и ещё {len(all_found) - 15}")
    print(f"\nСписок сохранён: {out}")
    print(f"Размечать: py bench/label_ui.py --dialogue {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
