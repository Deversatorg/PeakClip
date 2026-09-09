"""Точность выбора говорящего по размеченному эталону (задача G2).

Читает <клип>.speakers.json, заполненный человеком, и считает для каждой
ступени долю времени речи, когда в кадре был именно тот, кто говорит. Это и
есть та величина, ради которой затевался монтаж: держать в кадре одного
человека умеет и неподвижная рамка, а вот держать в кадре ГОВОРЯЩЕГО — нет.

Сравниваются speakers, smart и static на одних и тех же клипах: правило
приёмки из плана требует, чтобы новая ступень была не хуже старых нигде и
строго лучше на разговорных.

    py bench/score_speakers.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
sys.stdout.reconfigure(encoding="utf-8")

import framing as F
import vertical as V

CLIPS = os.path.join(HERE, "vertical")


def remap(labels, tracks, src_w, sample_w):
    """Номер человека из разметки -> текущий трек, по координате.

    Разметка переживает изменения трекера. Без этого она обесценивалась при
    каждой правке: как только трекер нашёл шестого человека вместо пяти, номера
    сдвинулись, метки поехали на чужих людей, и метрика показала 19% вместо
    65% — не регресс алгоритма, а сломанное сопоставление.
    """
    scale = src_w / float(sample_w)
    mapping = {}
    for person in labels["люди"]:
        want = person["x_в_кадре"]
        nearest = min(tracks, key=lambda t: abs(t.centre * scale - want))
        # Слишком далеко — значит того человека трекер больше не находит.
        if abs(nearest.centre * scale - want) <= max(80, nearest.width * scale * 2):
            mapping[person["номер"]] = nearest.index
    return mapping


def accuracy(path_points, tracks, labels, crop_w, src_w, sample_w, fps=F.SAMPLE_FPS,
             mapping=None):
    """Доля размеченных сэмплов, где говорящий попал в окно.

    Считаются только фразы с проставленным человеком: null оставлен для
    случаев, где говорят несколько или неразборчиво, и такие в метрику не
    входят — иначе она наказывала бы за неразрешимое.
    """
    if not path_points or not tracks:
        return None, 0
    positions = {i: x for i, x in path_points}
    by_index = {t.index: t for t in tracks}
    scale = src_w / float(sample_w)

    hits = total = 0
    for phrase in labels["фразы"]:
        person = phrase.get("person")
        if person is not None and mapping is not None:
            person = mapping.get(person)
        if person is None or person not in by_index:
            continue
        centre = by_index[person].centre * scale
        for sample in range(int(phrase["start"] * fps), int(phrase["end"] * fps) + 1):
            if sample not in positions:
                continue
            total += 1
            if positions[sample] <= centre <= positions[sample] + crop_w:
                hits += 1
    return (hits / total if total else None), total


def find_labels(targets):
    """Все файлы разметки в указанных местах.

    Ищется не только в bench/vertical: размечать имеет смысл прежде всего клипы
    настоящих прогонов, где кадрирование ошиблось, а они лежат в output. Пустые
    заготовки пропускаются молча — их в папке прогона десятки.
    """
    found = []
    for target in targets:
        if os.path.isfile(target) and target.endswith(".speakers.json"):
            found.append(target)
            continue
        for root, _dirs, files in os.walk(target):
            found.extend(os.path.join(root, n) for n in sorted(files)
                         if n.endswith(".speakers.json"))
    return sorted(set(found))


TARGETS = sys.argv[1:] or [CLIPS, os.path.join(os.path.dirname(HERE), "output")]

print(f"{'клип':16} {'ступень':9} {'говорящий в кадре':>18} {'сэмплов':>9}")
found_any = False
totals = {"static": [], "smart": [], "speakers": [], "asd": []}
per_clip = []
chosen_per_clip = []
for path in find_labels(TARGETS):
    labels = json.load(open(path, encoding="utf-8"))
    filled = [p for p in labels["фразы"] if p.get("person") is not None]
    if not filled:
        continue                      # пустая заготовка — не о чем говорить
    clip = os.path.join(os.path.dirname(path), labels["clip"])
    short = labels["clip"][:-4][:15]
    if not os.path.exists(clip):
        print(f"{short:16} нет самого клипа рядом с разметкой")
        continue

    found_any = True
    geom = V.probe_geometry(clip)
    crop = V.crop_geometry(geom)
    a = V._Framing(clip, 0.0, geom.duration, crop, geom)
    variants = {
        "static": [(i, a.static_x) for i in range(len(a.path))],
        "smart": a.path,
        "speakers": a.speaker_path,
        "asd": a.asd_path,
    }
    # Какую ступень выберет каскад на самом деле. Без этой строки таблица
    # вводит в заблуждение: она считает все ступени принудительно, а ступень
    # имеет право отказаться, и тогда клип получит не её результат.
    chosen, refusal = None, ""
    for candidate in V.AUTO_CASCADE_WITH_FACES:
        _, _, why = V._prepare_candidate(candidate, a, crop, None)
        if not why:
            chosen = candidate
            break
        if candidate == "speakers":
            refusal = why

    mapping = remap(labels, a.tracks, geom.src_w, F.SAMPLE_WIDTH)
    lost = [p["номер"] for p in labels["люди"] if p["номер"] not in mapping]
    if lost:
        print(f"{short:16} размеченных людей не нашлось у трекера: {lost}")

    shares = {}
    for label, points in variants.items():
        share, total = accuracy(points, a.tracks, labels, crop.crop_w,
                                geom.src_w, F.SAMPLE_WIDTH, mapping=mapping)
        shares[label] = share
        mark = " <- каскад выберет её" if label == chosen else ""
        if share is None:
            print(f"{short:16} {label:9} {'нет траектории':>18}{mark}")
        else:
            print(f"{short:16} {label:9} {share * 100:17.0f}% {total:9d}{mark}")
            totals[label].append(share)
    per_clip.append((short, shares, a.speaker_clarity))
    chosen_per_clip.append(chosen)
    if refusal:
        print(f"{'':16} {refusal}")
    print()

if not found_any:
    print("\nРазмеченных клипов нет. Сначала: py bench/label_ui.py")
else:
    print("=" * 64)
    print(f"СВОДКА по {len(per_clip)} размеченным клипам")
    print(f"{'ступень':10} {'средняя точность':>17} {'клипов':>8}")
    for label in ("static", "smart", "speakers", "asd"):
        vals = totals[label]
        if vals:
            print(f"{label:10} {sum(vals) / len(vals) * 100:16.0f}% {len(vals):8d}")

    # Средняя по всем клипам скрывает главное: ступень speakers имеет смысл
    # ровно тогда, когда она лучше той, что взялась бы вместо неё. Поэтому
    # сравнение поклипное, а не по среднему.
    better = worse = same = 0
    for short, shares, clarity in per_clip:
        sp, st = shares.get("asd"), shares.get("static")
        if sp is None or st is None:
            continue
        if abs(sp - st) < 0.02:
            same += 1
        elif sp > st:
            better += 1
        else:
            worse += 1
    print(f"\nspeakers против static поклипно: лучше {better}, "
          f"хуже {worse}, вровень {same}")

    picked = [shares.get(ch) for ch, shares in
              [(c, sh) for (_, sh, _), c in zip(per_clip, chosen_per_clip)]
              if shares.get(ch) is not None]
    if picked:
        print(f"КАСКАД целиком: {sum(picked) / len(picked) * 100:.0f}% "
              f"— это то, что получится на прогоне")

    # И то же самое отдельно для клипов, где ступень СЕЙЧАС считает себя
    # уверенной: если и там она проигрывает, дело не в пороге.
    conf = [(s, c) for _, s, c in per_clip if c >= F.SPEAKER_MIN_CLARITY]
    if conf:
        b = sum(1 for s, _ in conf
                if s.get("speakers") is not None and s.get("static") is not None
                and s["speakers"] > s["static"] + 0.02)
        print(f"из них уверенных (явность >= {F.SPEAKER_MIN_CLARITY}): "
              f"{len(conf)}, из них speakers лучше в {b}")
