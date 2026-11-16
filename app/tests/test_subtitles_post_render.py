"""Субтитры после рендера (план 2026-10-07): слова клипа и предпросмотр.

Что проверяется:
- clip_words режет слова по границам клипа так же, как всегда делал прожиг;
- words.json пишется и читается, чужой формат и битый файл не читаются;
- subtitles_ass — те же субтитры, что write_ass кладёт в файл для прожига
  (предпросмотр обязан совпадать с тем, что ляжет в кадр);
- GET /api/clips/subtitles: стиль, геометрия цели, шрифты, ETag/304,
  отказы (нет слов, неизвестный стиль, нет клипа).

Маршрут проверяется в режиме локального инструмента (без базы): владелец
там не проверяется, а путь к файлам тот же. Проверка владельца — общая с
прожигом (rerender._find_clip) и покрыта его тестами.

    py tests/test_subtitles_post_render.py
"""
import json
from io import BytesIO
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

# Локальный инструмент: без базы и очереди. Ставится до импорта приложения —
# настройки читаются при импорте.
os.environ["PEAKCLIP_DATABASE_URL"] = ""
os.environ["PEAKCLIP_REDIS_URL"] = ""

import config  # noqa: E402,F401 — UTF-8 в консоли Windows
import subtitles as subs  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


SEGMENTS = [{"start": 9.0, "end": 14.0, "text": "", "words": [
    {"word": "до", "start": 9.0, "end": 9.8},          # целиком до клипа
    {"word": "край", "start": 9.8, "end": 10.4},       # задевает начало
    {"word": "Это", "start": 10.5, "end": 10.8},
    {"word": "XM,", "start": 10.9, "end": 11.4},
    {"word": "представь,", "start": 11.5, "end": 12.2},
    {"word": "конец", "start": 13.8, "end": 14.6},     # задевает конец
]}]

print("слова клипа")
words = subs.clip_words(SEGMENTS, 10.0, 14.0)
check("слова снаружи отброшены, на границе — обрезаны",
      [(w["word"], round(w["start"], 2), round(w["end"], 2)) for w in words],
      [("край", 0.0, 0.4), ("Это", 0.5, 0.8), ("XM,", 0.9, 1.4),
       ("представь,", 1.5, 2.2), ("конец", 3.8, 4.0)])
check("без сегментов — пусто", subs.clip_words(None, 0, 5), [])

print()
print("words.json")
tmp = tempfile.mkdtemp()
try:
    path = os.path.join(tmp, "clip.words.json")
    doc = subs.save_words(path, words, 4.0, language="ru", anchor_y=820,
                          canvas={"horizontal": [1280, 720], "vertical": [720, 1280]})
    back = subs.load_words(path)
    check("читается то, что записано", back, doc)
    check("формат помечен", back["format"], subs.WORDS_FORMAT)
    check("якорь и холсты сохранены", (back["anchor_y"], back["canvas"]["vertical"]),
          (820, [720, 1280]))
    check("нет файла — None", subs.load_words(os.path.join(tmp, "nope.json")), None)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({**doc, "format": subs.WORDS_FORMAT + 1}, fh)
    check("чужой формат не читается", subs.load_words(path), None)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{битый")
    check("битый файл не читается", subs.load_words(path), None)
    empty = subs.save_words(path, [], 4.0)
    check("пустая речь — тоже ответ", subs.load_words(path)["words"], [])
    check("пустые слова — субтитров нет", subs.subtitles_ass(empty, None, "vertical"), None)

    print()
    print("предпросмотр совпадает с прожигом")
    for style in subs.STYLES:
        for target, canvas, anchor in (("vertical", (720, 1280), 820),
                                       ("horizontal", (1280, 720), None)):
            ass_path = os.path.join(tmp, "burn.ass")
            subs.write_ass([{"words": doc["words"]}], 0.0, 4.0, ass_path, style_id=style,
                           canvas=canvas, title_text=None, position_y=anchor)
            with open(ass_path, encoding="utf-8") as fh:
                burned = fh.read()
            check(f"{style} / {target}", subs.subtitles_ass(doc, style, target), burned)
finally:
    shutil.rmtree(tmp, ignore_errors=True)


def _style_line(text, name):
    return next(line for line in text.splitlines() if line.startswith(f"Style: {name},"))


def _alignment(text, name):
    # Alignment — 19-е поле строки стиля (после «Style: »).
    return int(_style_line(text, name).split(",")[18])


print()
print("положение субтитров")
one = [{"words": [{"word": "Привет", "start": 0.2, "end": 0.6}]}]
for placement, expected in (("top", 8), ("middle", 5), ("bottom", 2)):
    text, _n = subs.build_ass(one, 0, 2, style_id="tiktok_classic", canvas=(720, 1280),
                              placement=placement)
    check(f"{placement} — выравнивание {expected}", _alignment(text, "TikTokClassic"), expected)
text, _n = subs.build_ass(one, 0, 2, style_id="tiktok_classic", canvas=(720, 1280),
                          position_y=820, placement="top")
check("явное положение сильнее якоря раскладки", _alignment(text, "TikTokClassic"), 8)
auto, _n = subs.build_ass(one, 0, 2, style_id="tiktok_classic", canvas=(720, 1280),
                          position_y=820, placement="auto")
check("«авто» с якорем — у стыка зон (как раньше)", _alignment(auto, "TikTokClassic"), 8)
plain, _n = subs.build_ass(one, 0, 2, style_id="minimal_pop", canvas=(720, 1280))
check("без выбора — зона самого стиля", _alignment(plain, "MinimalPop"), 5)

print()
print("заголовок независим от субтитров")
neon_title, _n = subs.build_ass(one, 0, 2, style_id="neon_drop", canvas=(720, 1280),
                                title_text="Заголовок", title_profile="tiktok_classic")
classic_title, _n = subs.build_ass(one, 0, 2, style_id="tiktok_classic", canvas=(720, 1280),
                                   title_text="Заголовок")
check("вид заголовка — от своего профиля, не от стиля субтитров",
      _style_line(neon_title, "TitleOverlay"), _style_line(classic_title, "TitleOverlay"))
check("без профиля — как раньше (от стиля субтитров)",
      _style_line(subs.build_ass(one, 0, 2, style_id="neon_drop", canvas=(720, 1280),
                                 title_text="Заголовок")[0], "TitleOverlay")
      != _style_line(classic_title, "TitleOverlay"), True)

print()
print("блок subtitles запроса прожига")
from jobs import rerender  # noqa: E402
check("нет блока — субтитров нет", rerender.subtitle_choice(None), None)
check("выключены — субтитров нет", rerender.subtitle_choice({"enabled": False, "style": "neon_drop"}), None)
check("включены", rerender.subtitle_choice({"enabled": True, "style": "neon_drop", "position": "top"}),
      {"style": "neon_drop", "position": "top"})
check("неизвестное — умолчания", rerender.subtitle_choice({"enabled": True, "style": "x", "position": "y"}),
      {"style": subs.DEFAULT_STYLE_ID, "position": "auto"})


print()
print("прожиг: субтитры после рендера (настоящий ffmpeg)")
import csv  # noqa: E402
import hashlib  # noqa: E402
import subprocess  # noqa: E402

from config import FFMPEG, OUTPUT_DIR  # noqa: E402
from jobs import clip_versions  # noqa: E402


def _digest(path):
    with open(path, "rb") as fh:
        return hashlib.sha1(fh.read()).hexdigest()


def _dialogues(text):
    events = [line.split(",", 9) for line in text.splitlines() if line.startswith("Dialogue:")]
    return [e[3] for e in events]


burn_job = f"subburn-{uuid.uuid4().hex[:8]}"
burn_dir = os.path.join(OUTPUT_DIR, burn_job)
os.makedirs(burn_dir)
try:
    base = "clip_1_0-00-05_Прожиг"
    for name, size in ((f"{base}.clean.mp4", "640x360"), (f"{base}_vertical.clean.mp4", "360x640")):
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30:duration=2",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        os.path.join(burn_dir, name)], check=True)
    import cutter  # noqa: E402
    cutter.link_or_copy(os.path.join(burn_dir, f"{base}.clean.mp4"), os.path.join(burn_dir, f"{base}.mp4"))
    cutter.link_or_copy(os.path.join(burn_dir, f"{base}_vertical.clean.mp4"),
                        os.path.join(burn_dir, f"{base}_vertical.mp4"))
    with open(os.path.join(burn_dir, "clips.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["clip", "title", "duration_s"])
        writer.writeheader()
        writer.writerow({"clip": f"{base}.mp4", "title": "Исходное", "duration_s": "2.0"})
    subs.save_words(os.path.join(burn_dir, base + ".words.json"),
                    [{"word": "Привет", "start": 0.2, "end": 0.7},
                     {"word": "мир", "start": 0.8, "end": 1.4}], 2.0, language="ru",
                    canvas={"horizontal": [640, 360], "vertical": [360, 640]})
    clean_h = _digest(os.path.join(burn_dir, f"{base}.clean.mp4"))
    clean_v = _digest(os.path.join(burn_dir, f"{base}_vertical.clean.mp4"))
    ass_path = os.path.join(burn_dir, base + ".ass")
    item = {"clip_url": f"/files/{burn_job}/{base}.mp4",
            "vertical_url": f"/files/{burn_job}/{base}_vertical.mp4",
            "new_title": "Заголовок", "subtitle_style": "tiktok_classic"}

    result = rerender.burn(dict(item), None)
    with open(ass_path, encoding="utf-8") as fh:
        burned = fh.read()
    check("без блока subtitles — в .ass только заголовок",
          sorted(set(_dialogues(burned))), ["TitleOverlay"])
    check("версия помнит: субтитры выключены", result["subtitles"], "off")
    check("главный файл стал другим (вшит заголовок)",
          _digest(os.path.join(burn_dir, f"{base}.mp4")) != clean_h, True)

    result = rerender.burn({**item, "subtitles": {"enabled": True, "style": "neon_drop",
                                                  "position": "top"}}, None)
    with open(ass_path, encoding="utf-8") as fh:
        burned = fh.read()
    check("включены — субтитры выбранного стиля в .ass", "NeonDrop" in _dialogues(burned), True)
    check("и заголовок рядом с ними", "TitleOverlay" in _dialogues(burned), True)
    check("положение «верх» дошло до прожига", _alignment(burned, "NeonDrop"), 8)
    check("заголовок — своим профилем, не неоном",
          _style_line(burned, "TitleOverlay").split(",")[1],
          subs.resolve_font(subs.STYLES["tiktok_classic"])[1])
    check("версия помнит стиль и положение", result["subtitles"],
          {"style": "neon_drop", "position": "top"})
    history = clip_versions.load(burn_dir, base)
    check("подпись версии в истории", history["versions"][-1]["details"]["subtitles"],
          {"style": "neon_drop", "position": "top"})

    rerender.burn({**item, "subtitles": {"enabled": False}, "title_style": {"mode": "off"}}, None)
    check("нечего вшивать — .ass нет (перекадрированию нечего вжигать)",
          os.path.exists(ass_path), False)

    # v1 — чистый исходник, v2 — только заголовок, v3 — неон сверху, v4 — пусто.
    clip_versions.activate(burn_dir, base, "v3")
    with open(ass_path, encoding="utf-8") as fh:
        check("вернулись к версии с субтитрами — её .ass вернулся",
              "NeonDrop" in _dialogues(fh.read()), True)
    clip_versions.activate(burn_dir, base, "v1")
    check("вернулись к чистому исходнику — .ass ушёл", os.path.exists(ass_path), False)

    # История (этап 6): «Скачать» спрашивает, только когда в файл ничего не вшито.
    from jobs import history as job_history  # noqa: E402
    record = {"clip": f"{base}.mp4", "words": base + ".words.json"}
    check("исходник: ничего не вшито", clip_versions.burned_subtitles(record, burn_job), None)
    check("исходник в истории — голый", job_history._decor(record, burn_job),
          {"words": True, "bare": True, "subtitlesBurned": None})
    clip_versions.activate(burn_dir, base, "v3")
    check("версия с неоном — вшито", job_history._decor(record, burn_job),
          {"words": True, "bare": False, "subtitlesBurned": {"style": "neon_drop", "position": "top"}})
    clip_versions.activate(burn_dir, base, "v2")
    check("только заголовок — тоже вшито (субтитры выключены)",
          job_history._decor(record, burn_job)["subtitlesBurned"], "off")
    check("старый клип (без слов) — не спрашиваем",
          job_history._decor({"clip": f"{base}.mp4"}, burn_job)["bare"], False)
    check("подробности активной версии", clip_versions.active_details(burn_dir, base).get("subtitles"), "off")
    clip_versions.activate(burn_dir, base, "v1")
    check("чистые мастера не тронуты прожигами",
          (_digest(os.path.join(burn_dir, f"{base}.clean.mp4")),
           _digest(os.path.join(burn_dir, f"{base}_vertical.clean.mp4"))), (clean_h, clean_v))
finally:
    shutil.rmtree(burn_dir, ignore_errors=True)


print()
print("маршрут предпросмотра")
from fastapi.testclient import TestClient  # noqa: E402

import app as webapp  # noqa: E402
from config import OUTPUT_DIR  # noqa: E402

job = f"subtest-{uuid.uuid4().hex[:8]}"
folder = os.path.join(OUTPUT_DIR, job)
os.makedirs(folder)
try:
    base = "clip_1_0-00-10_Проверка"
    for name in (f"{base}.mp4", f"{base}_vertical.mp4"):
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(b"\0")
    subs.save_words(os.path.join(folder, base + ".words.json"), words, 4.0, language="ru",
                    canvas={"horizontal": [1280, 720], "vertical": [720, 1280]})
    # Without accounts the API answers only loopback Host names (audit item 7).
    with TestClient(webapp.app, base_url="http://localhost") as client:
        url = f"/api/clips/subtitles?clip=/files/{job}/{base}_vertical.mp4"
        answer = client.get(url + "&style=neon_drop&target=vertical")
        body = answer.json()
        check("200", answer.status_code, 200)
        check("стиль и цель в ответе", (body["style"], body["target"]), ("neon_drop", "vertical"))
        check("сетка — геометрия вертикали", "PlayResX: 720\nPlayResY: 1280" in body["ass"], True)
        check("шрифт профиля", body["fonts"], ["/fonts/subtitle/neon_drop.ttf"])
        check("заголовка в предпросмотре субтитров нет",
              "Dialogue: 0," in body["ass"] and ",TitleOverlay," not in body["ass"].split("[Events]")[1],
              True)
        horizontal = client.get(url + "&style=neon_drop&target=horizontal").json()
        check("горизонталь — своя сетка", "PlayResX: 1280\nPlayResY: 720" in horizontal["ass"], True)
        italic = client.get(url + "&style=editorial_serif").json()
        check("курсив профиля тоже отдаётся", len(italic["fonts"]), 2)
        tag = answer.headers.get("etag")
        again = client.get(url + "&style=neon_drop&target=vertical", headers={"if-none-match": tag})
        check("повтор того же стиля — 304", again.status_code, 304)

        # Expensive preview reads must stop before touching the clip once the
        # per-user/IP request budget is exhausted.
        from fastapi import HTTPException
        with mock.patch("api.routers.public.spend",
                        side_effect=HTTPException(429, "rate_limited")) as spend, \
             mock.patch("api.routers.public.rerender._find_clip") as find_clip:
            limited = client.get(url + "&style=neon_drop&target=vertical")
            check("предпросмотр субтитров ограничен по частоте", limited.status_code, 429)
            check("лимит применяется до чтения клипа", find_clip.called, False)
            check("лимит предпросмотра — 60 запросов в минуту",
                  spend.call_args.args[2:], ("subtitle-preview:minute", 60))
        frame_url = url.replace("/api/clips/subtitles?", "/api/clips/subtitles/frame?")
        frame = client.get(frame_url + "&t=0.75&style=neon_drop&target=vertical")
        check("запасной кадр: PNG без кеширования",
              (frame.status_code, frame.headers.get("content-type"),
               frame.headers.get("cache-control")),
              (200, "image/png", "private, no-store"))
        if frame.status_code == 200:
            from PIL import Image
            with Image.open(BytesIO(frame.content)) as image:
                alpha = image.convert("RGBA").getchannel("A")
                check("запасной кадр: прозрачный фон и видимый текст",
                      (image.size, alpha.getextrema()[0] == 0,
                       alpha.getextrema()[1] > 0),
                      ((720, 1280), True, True))
        wide_frame = client.get(frame_url + "&t=0.75&target=horizontal")
        if wide_frame.status_code == 200:
            with Image.open(BytesIO(wide_frame.content)) as image:
                check("запасной кадр: горизонтальный холст", image.size, (1280, 720))
        else:
            check("запасной кадр: горизонтальный ответ", wide_frame.status_code, 200)
        check("кадр за пределами клипа — 422",
              client.get(frame_url + "&t=5").status_code, 422)
        check("NaN не попадает в ffmpeg",
              client.get(frame_url + "&t=NaN").status_code, 422)
        with mock.patch("api.routers.public.rerender._find_clip",
                        side_effect=rerender.RerenderError(404, "Файл клипа не найден")):
            with mock.patch("api.routers.public.subtitle_frame.render") as render_frame:
                check("чужой клип: кадр не рендерится",
                      client.get(frame_url + "&t=0.75").status_code, 404)
                check("чужой клип: ffmpeg не запущен", render_frame.called, False)
        with mock.patch("api.subtitle_frame.subprocess.run",
                        side_effect=subprocess.TimeoutExpired("ffmpeg", 8)):
            slow = client.get(frame_url + "&t=0.75")
            check("зависший ffmpeg: управляемый отказ",
                  (slow.status_code, slow.headers.get("retry-after")), (503, "5"))
        check("неизвестный стиль — 422", client.get(url + "&style=nope").status_code, 422)
        check("нет клипа — 404",
              client.get(f"/api/clips/subtitles?clip=/files/{job}/missing.mp4").status_code, 404)

        # Исходник из меню «Скачать»: чистый мастер нужной формы, не главный файл.
        for name, data in ((f"{base}_vertical.clean.mp4", b"clean-v"), (f"{base}.clean.mp4", b"clean-h")):
            with open(os.path.join(folder, name), "wb") as fh:
                fh.write(data)
        src = client.get(f"/api/clips/source?clip=/files/{job}/{base}_vertical.mp4&target=vertical")
        check("исходник 9:16 — чистый мастер вертикали", (src.status_code, src.content), (200, b"clean-v"))
        check("исходник для плеера открывается inline",
              src.headers.get("content-disposition", "").startswith("inline;"), True)
        check("исходник владельца не кэшируется общим прокси",
              src.headers.get("cache-control"), "private, no-store")
        src = client.get(f"/api/clips/source?clip=/files/{job}/{base}.mp4&target=horizontal")
        check("исходник 16:9 — чистый мастер горизонтали", (src.status_code, src.content), (200, b"clean-h"))
        os.remove(os.path.join(folder, f"{base}.clean.mp4"))
        with open(os.path.join(folder, f"{base}.v1.mp4"), "wb") as fh:
            fh.write(b"first")
        src = client.get(f"/api/clips/source?clip=/files/{job}/{base}.mp4&target=horizontal")
        check("нет мастера — файл сразу после нарезки (v1)", (src.status_code, src.content), (200, b"first"))
        os.remove(os.path.join(folder, f"{base}.v1.mp4"))
        src = client.get(f"/api/clips/source?clip=/files/{job}/{base}.mp4&target=horizontal")
        check("нет ни мастера, ни v1 — 404 no_source",
              (src.status_code, src.json()["detail"]["code"]), (404, "no_source"))
        check("чужой или несуществующий клип — 404",
              client.get(f"/api/clips/source?clip=/files/{job}/missing.mp4").status_code, 404)

        os.remove(os.path.join(folder, base + ".words.json"))
        gone = client.get(url)
        check("нет слов (старый клип) — 404 no_words",
              (gone.status_code, gone.json()["detail"]["code"]), (404, "no_words"))
finally:
    shutil.rmtree(folder, ignore_errors=True)

print()
print("ограничение запасного рендера")
from contextlib import ExitStack  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from api import subtitle_frame  # noqa: E402

with ExitStack() as slots:
    slots.enter_context(subtitle_frame.slot())
    slots.enter_context(subtitle_frame.slot())
    try:
        with subtitle_frame.slot():
            pass
    except HTTPException as exc:
        check("третий одновременный кадр отклонён", exc.status_code, 503)
    else:
        check("третий одновременный кадр отклонён", 200, 503)
with subtitle_frame.slot():
    check("слоты освобождены после завершения", True, True)

print()
if failures:
    print(f"FAIL: {len(failures)} — {', '.join(failures)}")
    sys.exit(1)
print("OK")
