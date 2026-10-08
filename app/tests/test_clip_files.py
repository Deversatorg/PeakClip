"""Файлы одного клипа: что удаляется вместе с клипом и что — нет.

Опора удаления клипа из набора прогона (план управления клипами, этап 0).
Ошибка здесь стоит дорого в обе стороны: забытый файл — место, которое никто
не освободит, а лишний — чужой клип, удалённый молча. Поэтому папка настоящая,
и в ней два клипа, имена которых начинаются одинаково: `clip_1_…` и
`clip_10_…` — поиск по префиксу задел бы второй.

    py tests/test_clip_files.py
"""
import csv
import json
import os
import shutil
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
from jobs import clip_files  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def touch(folder, name, text="x"):
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        f.write(text)


def family(folder, cb, version_id):
    """Всё, что прогон и правки могут оставить у клипа с базой `cb`."""
    names = [f"{cb}{suffix}" for suffix in clip_files.SUFFIXES
             if suffix not in (".versions.json", ".framing_versions.json")]
    names += [f"{cb}.v2.mp4", f"{cb}_vertical.v2.mp4", f"{cb}_vertical.clean.v2.mp4",
              f"{cb}.v2.ass", f"{cb}_vertical.v3.mp4", f"clip-version-{version_id}.json"]
    for name in names:
        touch(folder, name)
    with open(os.path.join(folder, f"{cb}.versions.json"), "w", encoding="utf-8") as f:
        json.dump({"active": "v2", "versions": [
            {"id": "v1", "n": 1, "files": {"horizontal": f"{cb}.mp4"}},
            {"id": "v2", "n": 2, "files": {"horizontal": f"{cb}.v2.mp4",
                                           "vertical": f"{cb}_vertical.v2.mp4",
                                           "vertical_clean": f"{cb}_vertical.clean.v2.mp4",
                                           "ass": f"{cb}.v2.ass"}},
        ]}, f)
    # Версии вкладки «Кадр» до истории версий: v3 есть только в этом манифесте.
    with open(os.path.join(folder, f"{cb}.framing_versions.json"), "w", encoding="utf-8") as f:
        json.dump([{"version": 3, "active": True}], f)
    return set(names) | {f"{cb}.versions.json", f"{cb}.framing_versions.json"}


def record(cb, version_id, uid=None):
    entry = {"clip": f"{cb}.mp4", "vertical_file": f"{cb}_vertical.mp4",
             "candidate_id": cb, "clip_version": {"version_id": version_id}}
    if uid:
        entry["uid"] = uid
    return entry


root = tempfile.mkdtemp(prefix="peakclip_clipfiles_")
try:
    folder = os.path.join(root, "job")
    os.makedirs(folder)
    one, ten = "clip_1_0-01-00_Первый", "clip_10_0-10-00_Десятый"
    one_names = family(folder, one, "aaa111")
    ten_names = family(folder, ten, "bbb222")
    touch(folder, "engagement_plot.png")
    with open(os.path.join(folder, "clips.csv"), "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["clip", "vertical_file", "title"])
        writer.writeheader()
        writer.writerow({"clip": f"{one}.mp4", "vertical_file": f"{one}_vertical.mp4", "title": "1"})
        writer.writerow({"clip": f"{ten}.mp4", "vertical_file": f"{ten}_vertical.mp4", "title": "10"})

    rec_one = record(one, "aaa111")
    print("какие файлы принадлежат клипу")
    found = {os.path.basename(p) for p in clip_files.clip_files(folder, rec_one)}
    check("найдены все файлы клипа, включая версии и точки возврата", found, one_names)
    check("ни одного файла клипа с похожим именем", found & ten_names, set())
    check("рецепт строкой JSON (как в clips.csv) тоже находится",
          f"clip-version-aaa111.json" in {os.path.basename(p) for p in clip_files.clip_files(
              folder, {**rec_one, "clip_version": json.dumps({"version_id": "aaa111"})})}, True)

    print()
    print("имена в хранилище — без каталога версии")
    check("основные файлы, превью и субтитры", clip_files.stored_names(rec_one),
          {f"{one}.mp4", f"{one}_vertical.mp4", f"{one}.ass", f"{one}.srt", f"{one}.jpg", f"{one}.words.json"})

    print()
    print("ключ клипа")
    check("новый прогон — uid", clip_files.clip_key(record(one, "x", uid="u1")), "u1")
    check("старый прогон — имя файла", clip_files.clip_key(rec_one), f"{one}.mp4")
    check("пустая запись — пустой ключ", clip_files.clip_key({}), "")

    print()
    print("имя из манифеста с каталогом не уводит за пределы папки")
    outside = os.path.join(root, "outside.mp4")
    touch(root, "outside.mp4")
    with open(os.path.join(folder, f"{one}.versions.json"), "w", encoding="utf-8") as f:
        json.dump({"versions": [{"id": "v1", "files": {"horizontal": "../outside.mp4"}}]}, f)
    found = clip_files.clip_files(folder, rec_one)
    check("чужой путь из манифеста не попал в список", outside in found, False)

    print()
    print("удаление")
    removed = clip_files.remove_clip_files(folder, rec_one)
    left = set(os.listdir(folder))
    check("удалены ровно файлы клипа", left & one_names, set())
    check("соседний клип цел целиком", ten_names <= left, True)
    check("график прогона цел", "engagement_plot.png" in left, True)
    check("файл за пределами папки цел", os.path.exists(outside), True)
    check("число удалённых", removed, len(one_names))
    with open(os.path.join(folder, "clips.csv"), encoding="utf-8-sig", newline="") as f:
        titles = [row["title"] for row in csv.DictReader(f)]
    check("строка клипа убрана из clips.csv, соседняя осталась", titles, ["10"])
    check("повторное удаление ничего не находит и не падает",
          clip_files.remove_clip_files(folder, rec_one), 0)
finally:
    shutil.rmtree(root, ignore_errors=True)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
