"""Вставка залипательного видео: каталог, рабочие копии, свои ролики и сведение.

Без сети. Ролики генерирует настоящий ffmpeg, и сплит-скрин собирается им же —
чтобы граф, размер кадра и длительность были проверены делом, а не чтением.

    py tests/test_footage.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from types import SimpleNamespace
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for path in (BASE, os.path.join(BASE, "src")):
    if path not in sys.path:
        sys.path.insert(0, path)

import config  # noqa: E402
import footage  # noqa: E402
from jobs import rerender  # noqa: E402
from settings import settings  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


def refused(name, call, status):
    try:
        call()
        check(name, "не отказано", status)
    except footage.FootageError as exc:
        check(name, exc.status, status)


def make_video(path, size, seconds, audio=True, rate=30, tone=440):
    command = [config.FFMPEG, "-y", "-v", "error",
               "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={seconds}"]
    if audio:
        command += ["-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}"]
    command += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        command += ["-c:a", "aac", "-shortest"]
    subprocess.run(command + [path], check=True)


def make_image(path, size="640x360"):
    subprocess.run([config.FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                    "-i", f"color=c=blue:s={size}:d=1", "-frames:v", "1", path], check=True)


def probe(path):
    out = subprocess.run(
        [config.FFPROBE, "-v", "error", "-show_entries",
         "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json", path],
        capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    return {"size": (video["width"], video["height"]), "rate": video["r_frame_rate"],
            "duration": float(data["format"]["duration"]),
            "audio": any(s["codec_type"] == "audio" for s in data["streams"])}


work = tempfile.mkdtemp()
library = os.path.join(work, "library")
footage.PRESETS_DIR = library
footage.STORE_DIR = os.path.join(work, "store")

print("библиотека пресетов")
os.makedirs(os.path.join(library, "06_gta_mega_ramp"))
os.makedirs(os.path.join(library, "01_soap_cutting"))
os.makedirs(os.path.join(library, "99_new_things"))
gta = os.path.join(library, "06_gta_mega_ramp", "gta5_mega_ramp.mp4")
make_video(gta, "640x360", 2)
with open(os.path.join(library, "06_gta_mega_ramp", "gta5_mega_ramp_thumb.jpg"), "wb") as handle:
    handle.write(b"jpg")
make_video(os.path.join(library, "06_gta_mega_ramp", "gta5 Sky-Race.mp4"), "640x360", 2, audio=False)
make_video(os.path.join(library, "01_soap_cutting", "soap_cubes.mp4"), "360x640", 2)
make_video(os.path.join(library, "99_new_things", "something.mp4"), "360x640", 2)
make_image(os.path.join(library, "99_new_things", "blue_photo.png"))
for junk in ("temp_half.mp4", "broken.mp4.part", "notes.txt"):
    with open(os.path.join(library, "06_gta_mega_ramp", junk), "wb") as handle:
        handle.write(b"x")
with open(os.path.join(library, "manifest.json"), "w", encoding="utf-8") as handle:
    json.dump([
        {"category": "06_gta_mega_ramp", "title": "GTA V Мега рампа (GTA 5 Mega Ramp Stunts)",
         "file": "06_gta_mega_ramp/gta5_mega_ramp.mp4", "duration_sec": 60.0},
        {"category": "01_soap_cutting", "title": "Нет на диске", "file": "01_soap_cutting/gone.mp4"},
        {"category": "x", "title": "Мимо библиотеки", "file": "../outside.mp4"},
    ], handle, ensure_ascii=False)

items = {item["id"]: item for item in footage.catalog("local", True)}
check("ролики из манифеста и из папок, без недокачанного и без чужих путей", sorted(items),
      ["p_blue_photo", "p_gta5_mega_ramp", "p_gta5_sky_race", "p_soap_cubes", "p_something"])
check("фото из папки видно без манифеста, обложка не отдельный пресет",
      items["p_blue_photo"]["media_type"], "image")
check("название — без английского дубля в скобках", items["p_gta5_mega_ramp"]["title"], "GTA V Мега рампа")
check("ролик не из манифеста назван по файлу", items["p_gta5_sky_race"]["title"], "Gta5 sky-race")
check("папка библиотеки — раздел интерфейса",
      (items["p_gta5_mega_ramp"]["category"], items["p_soap_cubes"]["category"],
       items["p_something"]["category"]), ("games", "asmr", "other"))
check("длина до подготовки — из манифеста", items["p_gta5_mega_ramp"]["duration"], 60.0)
check("пресет до первого выбора не готов", items["p_gta5_mega_ramp"]["ready"], False)
check("пресеты выключены — каталог пуст", footage.catalog("local", False), [])
check("обложка пресета — та, что лежит рядом",
      os.path.basename(footage.thumb_path("p_gta5_mega_ramp", "local", True)), "gta5_mega_ramp_thumb.jpg")
refused("выключенный пресет по идентификатору не достать",
        lambda: footage.ensure("p_gta5_mega_ramp", "local", False), 404)
for bad in ("../x", "p_", "u_../../etc", "x_name", ""):
    refused(f"идентификатор {bad!r} отклонён", lambda bad=bad: footage.ensure(bad, "local", True), 404)

print("размеры копий")
def fake_image_probe(width, height):
    payload = {"streams": [{"codec_type": "video", "codec_name": "png",
                            "width": width, "height": height}],
               "format": {"format_name": "image2", "duration": "0"}}
    with mock.patch.object(footage.subprocess, "run", return_value=SimpleNamespace(
            stdout=json.dumps(payload))):
        return footage._probe("image.png")


for image_size in ((16384, 1), (8192, 1), (8192, 8192), ("broken", 100)):
    refused(f"небезопасный размер изображения {image_size} отклонён",
            lambda size=image_size: fake_image_probe(*size), 400)
check("8K 16:9 остаётся допустимым", fake_image_probe(7680, 4320)["media_type"], "image")
check("4K 16:9 уменьшается до полосы 1152 по высоте", footage.work_size(3840, 2160), (2048, 1152))
check("вертикаль 4K уменьшается до ширины 1080", footage.work_size(1216, 2160), (1080, 1918))
check("маленький ролик не увеличивается", footage.work_size(480, 854), (480, 854))
check("1080p 16:9 не увеличивается до полосы", footage.work_size(1920, 1080), (1920, 1080))
check("копия для предпросмотра — короткая сторона 360",
      (footage.preview_size(3840, 2160), footage.preview_size(1080, 1920)), ((640, 360), (360, 640)))
check("очень широкую вставку ограничиваем и в рабочей копии, и в превью",
      (footage.work_size(8192, 1024), footage.preview_size(8192, 1024)),
      ((4096, 512), (1280, 160)))

print("подготовка пресета")
ready = footage.ensure("p_gta5_mega_ramp", "local", True)
check("рабочая копия и копия для предпросмотра на месте",
      (os.path.isfile(ready["work"]), os.path.isfile(ready["preview"])), (True, True))
check("рабочая копия — того же размера, звук сохранён",
      (probe(ready["work"])["size"], probe(ready["work"])["audio"], ready["has_audio"]),
      ((640, 360), True, True))
check("длина — настоящая, а не из манифеста", abs(ready["duration"] - 2.0) < 0.2, True)
check("копия для предпросмотра отдаётся маршруту",
      footage.preview_path("p_gta5_mega_ramp", "local", True), ready["preview"])
check("не подготовленный пресет — без копии", footage.preview_path("p_soap_cubes", "local", True), None)
with mock.patch.object(footage.subprocess, "run") as run:
    again = footage.ensure("p_gta5_mega_ramp", "local", True)
check("второй раз ffmpeg не запускается", (run.call_count, again["work"]), (0, ready["work"]))
check("в каталоге пресет теперь готов",
      {item["id"]: item["ready"] for item in footage.catalog("local", True)}["p_gta5_mega_ramp"], True)
silent = footage.ensure("p_gta5_sky_race", "local", True)
check("ролик без звука так и помечен", silent["has_audio"], False)
check("у пресета без готовой обложки она делается из ролика",
      os.path.basename(footage.thumb_path("p_gta5_sky_race", "local", True)), "thumb.jpg")

print("свой ролик")
alice, bob = "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"
check("владелец — идентификатор вошедшего или local",
      (footage.owner_of(SimpleNamespace(id=alice)), footage.owner_of(None)), (alice, "local"))
refused("владелец с чужими символами отклонён",
        lambda: footage.owner_of(SimpleNamespace(id="../../etc")), 400)
upload = footage.new_upload_path()
make_video(upload[:-len(".upload")] + ".mp4", "360x640", 2)
os.replace(upload[:-len(".upload")] + ".mp4", upload)
mine = footage.add_own(alice, upload, "  Мой   паркур  ")
check("ролик принят и готов", (mine["kind"], mine["category"], mine["ready"], mine["title"]),
      ("own", "own", True, "Мой паркур"))
check("загруженный файл после подготовки удалён", os.path.exists(upload), False)
check("свой ролик — первым в каталоге, перед пресетами",
      [item["id"] for item in footage.catalog(alice, True)][0], mine["id"])
check("у другого владельца его нет", [item["id"] for item in footage.catalog(bob, False)], [])
refused("и по идентификатору чужой ролик не достать",
        lambda: footage.ensure(mine["id"], bob, True), 404)
check("владельцу ролик отдаётся", footage.ensure(mine["id"], alice, False)["id"], mine["id"])
check("обложка своего ролика сделана", os.path.basename(footage.thumb_path(mine["id"], alice, False)), "thumb.jpg")

garbage = footage.new_upload_path()
with open(garbage, "wb") as handle:
    handle.write(b"this is not a video at all")
refused("не видео — отказ", lambda: footage.add_own(alice, garbage, "мусор"), 400)
check("и мусор за собой убран", os.path.exists(garbage), False)
check("неудачная загрузка не оставила записи в каталоге", len(footage.catalog(alice, False)), 1)

print("загрузка читается только как видео или изображение")
# ffmpeg узнаёт формат по содержимому. Плейлист ffconcat в папке загрузок
# ссылается на соседний файл по относительному имени, и без белого списка
# форматов ffmpeg честно его открывает: в превью загрузившего попал бы чужой
# файл сервера.
incoming = os.path.dirname(footage.new_upload_path())
neighbour = os.path.join(incoming, "neighbour.mp4")
make_video(neighbour, "320x240", 2, audio=False)


def text_upload(body):
    path = footage.new_upload_path()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(body)
    return path


# Строка duration даёт ffprobe длительность: без неё плейлист отбился бы
# только как «короче секунды».
concat_upload = text_upload("ffconcat version 1.0\nfile neighbour.mp4\nduration 2\n")
refused("плейлист ffconcat вместо видео — отказ",
        lambda: footage.add_own(alice, concat_upload, "плейлист"), 400)
check("плейлист за собой убран", os.path.exists(concat_upload), False)
hls_upload = text_upload("#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nneighbour.mp4\n#EXT-X-ENDLIST\n")
refused("плейлист HLS вместо видео — отказ",
        lambda: footage.add_own(alice, hls_upload, "плейлист"), 400)


def fake_format_probe(format_name):
    payload = {"streams": [{"codec_type": "video", "codec_name": "h264",
                            "width": 320, "height": 240}],
               "format": {"format_name": format_name, "duration": "2"}}
    with mock.patch.object(footage.subprocess, "run", return_value=SimpleNamespace(
            stdout=json.dumps(payload))):
        return footage._probe("clip.upload")


refused("формат вне белого списка отклонён проверкой", lambda: fake_format_probe("hls"), 400)
check("mp4, mov и webm проходят проверку формата",
      [fake_format_probe(name)["media_type"]
       for name in ("mov,mp4,m4a,3gp,3g2,mj2", "matroska,webm")], ["video", "video"])
# Если проверку формата всё же обманули, сама подготовка чужой формат не откроет.
fooled_upload = text_upload("ffconcat version 1.0\nfile neighbour.mp4\n")
with mock.patch.object(footage, "_probe", return_value={
        "width": 320, "height": 240, "duration": 2.0, "has_audio": False, "media_type": "video"}):
    refused("подготовка не открывает плейлист, даже пропущенный проверкой",
            lambda: footage.add_own(alice, fooled_upload, "плейлист"), 502)
os.remove(neighbour)
check("отказы не оставили записей в каталоге", len(footage.catalog(alice, False)), 1)

with mock.patch.object(footage, "OWN_LIMIT", 1):
    extra = footage.new_upload_path()
    with open(extra, "wb") as handle:
        handle.write(b"x")
    refused("сверх лимита библиотеки — отказ", lambda: footage.add_own(alice, extra, "ещё"), 409)

print("статичное фото во вставке")
img_upload = footage.new_upload_path()
make_image(img_upload[:-len(".upload")] + ".jpg", "1920x1080")
os.replace(img_upload[:-len(".upload")] + ".jpg", img_upload)
img_item = footage.add_own(alice, img_upload, "Красивый фон")
check("фото принято как image", (img_item["kind"], img_item["ready"], img_item["media_type"], img_item["has_audio"]),
      ("own", True, "image", False))
check("обложка фото сделана", os.path.basename(footage.thumb_path(img_item["id"], alice, False)), "thumb.jpg")
img_ready = footage.ensure(img_item["id"], alice, False)
check("у фото есть рабочая копия mp4", os.path.isfile(img_ready["work"]), True)
check("у фото есть превью mp4", os.path.isfile(img_ready["preview"]), True)
photo_teaser = footage.teaser_path(img_item["id"], alice, False)
check("отрывок фото отдаётся", os.path.isfile(photo_teaser), True)
check("отрывок фото не обрывается раньше шести секунд",
      abs(probe(photo_teaser)["duration"] - footage.TEASER_SECONDS) < 0.25, True)

print("отрывок для наведения")
teaser = footage.teaser_path("p_soap_cubes", "local", True)
info = probe(teaser)
check("отрывок немой, короткая сторона 240, не длиннее 6 с",
      (info["audio"], min(info["size"]), info["duration"] <= 6.1), (False, 240, True))
check("отрывок пресета не требует подготовки ролика",
      footage.preview_path("p_soap_cubes", "local", True), None)
with mock.patch.object(footage.subprocess, "run") as run:
    footage.teaser_path("p_soap_cubes", "local", True)
check("второй раз отрывок берётся с диска", run.call_count, 0)
own_teaser = footage.teaser_path(mine["id"], alice, False)
check("отрывок своего ролика — в папке владельца",
      os.path.basename(os.path.dirname(own_teaser)), alice)
refused("чужой ролик — без отрывка", lambda: footage.teaser_path(mine["id"], bob, False), 404)
refused("выключенный пресет — без отрывка", lambda: footage.teaser_path("p_soap_cubes", "local", False), 404)

refused("пресет удалить нельзя", lambda: footage.remove_own(alice, "p_gta5_mega_ramp"), 404)
refused("чужой ролик удалить нельзя", lambda: footage.remove_own(bob, mine["id"]), 404)
footage.remove_own(alice, mine["id"])
check("свой ролик удалён, фото осталось", [item["id"] for item in footage.catalog(alice, False)], [img_item["id"]])
check("и отрывок ролика удалён", os.path.exists(own_teaser), False)


print("раскладка кадра")
check("45% кадра 1080x1920 — чётные высоты", rerender.split_heights(1920, 0.45), (1056, 864))
check("доля, дающая нечётную высоту, округляется", rerender.split_heights(1920, 0.333), (1280, 640))
pick = {"position": "bottom", "share": 0.45, "focus": 0.5, "start": 0.0, "volume": 0.0, "has_audio": True}
graph, mixed = rerender.footage_graph((1080, 1920), pick, 1, "eq=contrast=1.100", "subtitles=a.ass", fps=30)
check("полоса клипа — по центру кадра", "[0:v]crop=1080:1056:0:432,eq=contrast=1.100," in graph, True)
check("вставка заполняет свою часть с обрезкой",
      "scale=1080:864:force_original_aspect_ratio=increase,crop=1080:864" in graph, True)
check("клип сверху, вставка снизу, текст — по готовому кадру",
      "[c][f]vstack=inputs=2:shortest=1,subtitles=a.ass[v]" in graph, True)
check("без звука вставки и без музыки звук не сводится", (mixed, "amix" in graph), (False, False))
top, _ = rerender.footage_graph((1080, 1920), {**pick, "position": "top", "focus": 0.0, "start": 12.5}, 2)
check("вставка сверху — в склейке первой", "[f][c]vstack" in top, True)
check("focus 0 — верх кадра", "[0:v]crop=1080:1056:0:0," in top, True)
check("начало вставки — с выбранной секунды", "[2:v]trim=start=12.50,setpts=PTS-STARTPTS," in top, True)
loud, mixed = rerender.footage_graph((1080, 1920), {**pick, "volume": 0.3, "start": 5}, 2,
                                     music_chain="[1:a]anull[m]", clip_volume=0.8)
check("звук клипа, музыка и вставка — одним amix",
      (mixed, "[0:a]volume=0.80[o]" in loud, "[2:a]atrim=start=5.00,asetpts=PTS-STARTPTS,volume=0.30[fa]" in loud,
       "[o][m][fa]amix=inputs=3:duration=first" in loud), (True, True, True, True))
mute, mixed = rerender.footage_graph((1080, 1920), {**pick, "volume": 0.5, "has_audio": False}, 1)
check("у ролика без звука сводить нечего", mixed, False)

print("масштаб вставки")
check("100% — заполнить полосу без подложки", rerender.footage_placement((1920, 1080), 1080, 864, 1.0),
      (1536, 864, False))
check("150% — крупнее полосы, подложка не нужна", rerender.footage_placement((1920, 1080), 1080, 864, 1.5),
      (2304, 1296, False))
check("50% — ролик мельче полосы, нужна подложка", rerender.footage_placement((1920, 1080), 1080, 864, 0.5),
      (768, 432, True))
plain, _ = rerender.footage_graph((1080, 1920), {**pick, "scale": 1.0, "size": (1920, 1080)}, 1)
check("100% — граф как без масштаба", "force_original_aspect_ratio=increase,crop=1080:864" in plain, True)
big, _ = rerender.footage_graph((1080, 1920), {**pick, "scale": 1.5, "size": (1920, 1080)}, 1)
check("150% — увеличить и срезать по центру", "scale=2304:1296,crop=1080:864," in big, True)
small, _ = rerender.footage_graph((1080, 1920), {**pick, "scale": 0.5, "size": (1920, 1080)}, 1)
check("50% — ролик по центру поверх размытой копии",
      ("boxblur" in small, "scale=768:432,crop=768:432" in small, "overlay=(W-w)/2:(H-h)/2" in small),
      (True, True, True))
mid, _ = rerender.footage_graph((1080, 1920), {**pick, "scale": 0.8, "size": (1920, 1080)}, 1)
check("80% у широкого ролика: по высоте мельче, по ширине шире — бока срезаются",
      "scale=1228:692,crop=1080:692" in mid, True)

print("настоящий ffmpeg: клип 3 с 360x640 + вставка 1 с по кругу")
clip = os.path.join(work, "clip.mp4")
loop = os.path.join(work, "loop.mp4")
make_video(clip, "360x640", 3)
make_video(loop, "640x360", 1, rate=60, tone=880)


def run_burn(name, pick, extra_inputs=(), footage_file=None, **kwargs):
    index = 1 + len(extra_inputs) // 2
    graph, mixed = rerender.footage_graph((360, 640), pick, index, fps=30, **kwargs)
    out = os.path.join(work, name)
    input_foot = footage_file or loop
    done = subprocess.run(
        [config.FFMPEG, "-y", "-v", "error", "-i", clip, *extra_inputs,
         "-stream_loop", "-1", "-i", input_foot, "-filter_complex", graph, "-map", "[v]",
         *(["-map", "[a]", "-c:a", "aac"] if mixed else ["-map", "0:a?", "-c:a", "copy"]),
         "-c:v", "libx264", "-preset", "ultrafast", out],
        capture_output=True, text=True, timeout=120)
    return done, probe(out) if done.returncode == 0 else None


done, info = run_burn("bottom.mp4", {**pick, "start": 0.4})
check("ffmpeg принял граф", (done.returncode, done.stderr.strip()), (0, ""))
check("кадр остался 360x640", info["size"], (360, 640))
check("длина — по клипу: вставка идёт по кругу и не обрывает его", abs(info["duration"] - 3.0) < 0.25, True)
check("звук клипа на месте", info["audio"], True)
done, info = run_burn("top.mp4", {**pick, "position": "top", "share": 0.6, "volume": 0.4})
check("вставка сверху со звуком: граф принят", (done.returncode, done.stderr.strip()), (0, ""))
check("частоту кадров задаёт клип, а не вставка на 60",
      (info["size"], info["rate"], abs(info["duration"] - 3.0) < 0.25), ((360, 640), "30/1", True))
for zoom in (0.6, 1.7):
    done, info = run_burn(f"zoom_{zoom}.mp4", {**pick, "scale": zoom, "size": (640, 360), "start": 0.2})
    check(f"масштаб {int(zoom * 100)}%: граф принят, кадр 360x640, длина по клипу",
          (done.returncode, done.stderr.strip(), info and info["size"],
           info and abs(info["duration"] - 3.0) < 0.25), (0, "", (360, 640), True))
music = os.path.join(work, "music.mp3")
subprocess.run([config.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i",
                "sine=frequency=220:duration=5", music], check=True)
done, info = run_burn("with_music.mp4", {**pick, "volume": 0.2}, extra_inputs=("-i", music),
                      music_chain=rerender._music_chain(1, 1.0, 0.6, 1.5, 0.5), clip_volume=0.9)
check("клип, музыка и звук вставки вместе: граф принят", (done.returncode, done.stderr.strip()), (0, ""))
check("длина — по-прежнему по клипу", (info["audio"], abs(info["duration"] - 3.0) < 0.25), (True, True))
done_img, info_img = run_burn("with_photo.mp4",
                              {"id": img_ready["id"], "position": "bottom", "share": 0.45, "focus": 0.5,
                               "start": 0.0, "volume": 0.0, "scale": 1.0, "has_audio": False},
                              footage_file=img_ready["work"])
check("клип с фото-вставкой: граф принят, кадр 360x640, длина по клипу",
      (done_img.returncode, info_img and info_img["size"], info_img and abs(info_img["duration"] - 3.0) < 0.25),
      (0, (360, 640), True))
footage.remove_own(alice, img_item["id"])
check("фото тоже удалено, каталог пуст", footage.catalog(alice, False), [])

print("вставка в запросе прожига")
check("без вставки — кадр как есть", rerender._fetch_footage({}, None), None)
with mock.patch.object(settings, "footage_presets", False):
    try:
        rerender._fetch_footage({"footage": {"id": "p_gta5_mega_ramp"}}, None)
        check("пресеты выключены — отказ, а не прожиг без вставки", False, True)
    except rerender.RerenderError as exc:
        check("пресеты выключены — отказ, а не прожиг без вставки", exc.status, 404)
with mock.patch.object(settings, "footage_presets", True):
    got = rerender._fetch_footage({"footage": {"id": "p_gta5_mega_ramp", "position": "top",
                                               "share": 0.9, "start": 5.0, "volume": 0.25}}, None)
check("раскладка из запроса, доля — в своих границах",
      (got["position"], got["share"], got["focus"], got["volume"], got["has_audio"]),
      ("top", 0.6, 0.5, 0.25, True))
check("масштаб по умолчанию 100%, размер рабочей копии известен",
      (got["scale"], got["size"]), (1.0, (640, 360)))
check("начало дальше конца ролика — то же место на следующем круге",
      0 <= got["start"] < 2.2, True)
check("файл — рабочая копия из хранилища", got["work"], ready["work"])
check("горизонтальный клип — не вертикаль", (rerender._is_vertical(loop), rerender._is_vertical(clip)),
      (False, True))

print("вход в прод-стек (Caddyfile)")
caddy = open(os.path.join(BASE, "Caddyfile"), encoding="utf-8").read()
check("общий потолок тела запроса не тронут и не касается загрузки ролика",
      "request_body @small" in caddy and "not {\n\t\t\tpath /api/footage/upload" in caddy, True)
check("загрузка ролика проходит выше мегабайта", "request_body /api/footage/upload" in caddy, True)
check("для вставки свои таймауты на последовательные стадии",
      "handle /api/footage/*" in caddy and "read_timeout 25m" in caddy
      and "write_timeout 11m" in caddy, True)
pilot_env = open(os.path.join(BASE, ".env.prod.example"), encoding="utf-8").read()
check("пилотный лимит загрузки ниже потолка Caddy",
      "PEAKCLIP_FOOTAGE_UPLOAD_MB=100" in pilot_env
      and "PEAKCLIP_FOOTAGE_PROXY_MAX=110MB" in pilot_env
      and "max_size {$PEAKCLIP_FOOTAGE_PROXY_MAX:110MB}" in caddy, True)

print("удаление собственного footage вместе с аккаунтом")
owner = str(uuid.uuid4())
other = str(uuid.uuid4())
own_dir = os.path.join(footage.STORE_DIR, "users", owner)
other_dir = os.path.join(footage.STORE_DIR, "users", other)
os.makedirs(own_dir)
os.makedirs(other_dir)
with open(os.path.join(own_dir, "clip.mp4"), "wb") as handle:
    handle.write(b"user footage")
footage.remove_owner(owner)
check("папка удалённого аккаунта очищена", os.path.exists(own_dir), False)
check("папка другого пользователя сохранена", os.path.isdir(other_dir), True)
refused("путь вместо UUID не удаляет соседние файлы",
        lambda: footage.remove_owner("../../local"), 400)

print("уборка старых собственных роликов и прерванных загрузок")
old = os.path.join(own_dir, "abcdef123456")
fresh = os.path.join(other_dir, "abcdef123456")
for folder, created in ((old, time.time() - 11 * 86400), (fresh, time.time())):
    os.makedirs(folder)
    with open(os.path.join(folder, "meta.json"), "w", encoding="utf-8") as handle:
        json.dump({"title": "own", "created": created}, handle)
    with open(os.path.join(folder, "work.mp4"), "wb") as handle:
        handle.write(b"prepared")
stale_upload = footage.new_upload_path()
fresh_upload = footage.new_upload_path()
for path in (stale_upload, fresh_upload):
    with open(path, "wb") as handle:
        handle.write(b"upload")
os.utime(stale_upload, (time.time() - 2 * 86400,) * 2)
stale_stage = os.path.join(own_dir, "abcdef123456.tmpabcdef")
os.makedirs(stale_stage)
os.utime(stale_stage, (time.time() - 2 * 86400,) * 2)
unrelated = os.path.join(own_dir, "notes")
os.makedirs(unrelated)
os.utime(unrelated, (time.time() - 20 * 86400,) * 2)
summary = footage.cleanup_expired()
check("старый ролик и два временных остатка удалены",
      (summary["own"], summary["temporary"], summary["errors"]), (1, 2, 0))
check("свежий ролик другого владельца сохранён", os.path.isdir(fresh), True)
check("свежая загрузка сохранена", os.path.isfile(fresh_upload), True)
check("посторонняя папка не тронута", os.path.isdir(unrelated), True)

if failures:
    print(f"\n{len(failures)} проверок не прошли: {', '.join(failures)}")
    sys.exit(1)
print("\nвсе проверки прошли")
