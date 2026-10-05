"""Полоса «Версии» под плеером: история клипа доходит до страницы.

Раньше история версий (исходник, прожиги, перекадрирование) жила на диске, но
ответ прогона её не отдавал — открытый заново клип о своих версиях не знал, и
вернуться к исходнику было негде. Теперь GET /api/jobs/{id} дописывает к
клипам versions и active_version (clip_versions.attach).

    py tests/test_version_strip.py
"""
import json
import os
import sys
import tempfile

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

import config  # noqa: E402
from jobs import clip_versions  # noqa: E402

failures = []


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def entry(n, kind, details=None):
    return {"id": f"v{n}", "n": n, "kind": kind, "created_at": "2026-10-04T17:00:00+00:00",
            "files": {}, "row": {"title": f"Клип v{n}"}, "details": details or {}}


with tempfile.TemporaryDirectory() as out:
    job = "befc41d3-0cef-4af2-a2b9-520d6e431352"
    folder = os.path.join(out, job)
    os.makedirs(folder)
    cb = "clip_1_0-39-51_Часть 1"
    manifest = {"active": "v3", "versions": [
        entry(1, "original"),
        entry(2, "burn", {"footage": {"id": "soap"}, "music": None}),
        entry(3, "burn", {"music": {"track_id": 1}, "title_off": True}),
        entry(4, "framing", {"framing": {"mode": "speakers"}}),
    ]}
    with open(os.path.join(folder, f"{cb}.versions.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False)

    real = config.OUTPUT_DIR
    config.OUTPUT_DIR = out
    try:
        clips = clip_versions.attach(
            [{"clip": f"{cb}.mp4", "title": "Клип"}, {"clip": "clip_2_без_истории.mp4"}], job)
    finally:
        config.OUTPUT_DIR = real

    print("история в ответе прогона")
    versions = clips[0].get("versions") or []
    check_true("у клипа с историей — все четыре версии", len(versions) == 4, repr(versions))
    check_true("активная версия на месте", clips[0].get("active_version") == "v3")
    check_true("клип без истории не трогается", "versions" not in clips[1])

    print("что в каждой версии — для подписей полосы")
    by_id = {v["version_id"]: v for v in versions}
    check_true("исходник", by_id["v1"]["kind"] == "original")
    check_true("v2 — вставка, без музыки",
               by_id["v2"]["footage"] and not by_id["v2"]["music"] and not by_id["v2"]["title_off"])
    check_true("v3 — музыка и без заголовка",
               by_id["v3"]["music"] and by_id["v3"]["title_off"] and by_id["v3"]["active"])
    check_true("v4 — кадр с режимом", by_id["v4"]["kind"] == "framing"
               and by_id["v4"]["mode"] == "speakers")
    check_true("имён файлов на диске в ответе нет",
               all("files" not in v for v in versions), repr(versions[0]))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
