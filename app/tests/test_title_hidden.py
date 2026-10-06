"""Заголовок убран из кадра (крестик на вкладке «Заголовок»): режим off.

Название клипа остаётся, но надписи и подложки в .ass нет. Файл при этом
пишется всегда: прожиг «только заголовка» ждёт его даже без слов.

    py tests/test_title_hidden.py
"""
import os
import sys
import tempfile

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

import subtitles as subs  # noqa: E402
from api.schemas import TitleStyle  # noqa: E402

failures = []


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def dialogues(path, style):
    with open(path, encoding="utf-8-sig") as f:
        return [line for line in f if line.startswith("Dialogue:") and f",{style}," in line]


print("оформление")
check_true("off принимается", subs.normalize_title_style({"mode": "off"})["mode"] == "off")
check_true("неизвестный режим — умолчание",
           subs.normalize_title_style({"mode": "gone"})["mode"] == "intro")
check_true("title_hidden: off", subs.title_hidden({"mode": "off"}))
check_true("title_hidden: static — нет", not subs.title_hidden({"mode": "static"}))
check_true("title_hidden: без оформления — нет", not subs.title_hidden(None))
check_true("схема запроса принимает off", TitleStyle(mode="off").mode == "off")

print("файл субтитров")
words = [{"start": 0.5, "end": 1.5, "words": [
    {"word": "привет", "start": 0.5, "end": 0.9}, {"word": "мир", "start": 1.0, "end": 1.5}]}]
with tempfile.TemporaryDirectory() as tmp:
    shown = os.path.join(tmp, "shown.ass")
    subs.write_ass(segments=words, clip_start=0, clip_end=5, ass_path=shown,
                   title_text="Заголовок", title_style={"mode": "intro", "plate": True},
                   plate_box=(100, 100, 500, 200))
    check_true("обычный режим — надпись есть", len(dialogues(shown, "TitleOverlay")) == 1)
    check_true("обычный режим — подложка есть", len(dialogues(shown, "TitlePlate")) == 1)

    hidden = os.path.join(tmp, "hidden.ass")
    subs.write_ass(segments=words, clip_start=0, clip_end=5, ass_path=hidden,
                   title_text="Заголовок", title_style={"mode": "off", "plate": True},
                   plate_box=(100, 100, 500, 200))
    check_true("off — надписи нет", not dialogues(hidden, "TitleOverlay"))
    check_true("off — подложки нет", not dialogues(hidden, "TitlePlate"))
    check_true("off — субтитры на месте", len(dialogues(hidden, "TikTokClassic")) > 0)

    only_title = os.path.join(tmp, "only.ass")
    subs.write_ass(segments=[], clip_start=0, clip_end=5, ass_path=only_title,
                   title_text="Заголовок", title_style={"mode": "off"})
    check_true("off без слов — файл всё равно пишется (прожиг ждёт его)",
               os.path.exists(only_title) and not dialogues(only_title, "TitleOverlay"))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
