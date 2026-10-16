"""Вспомогательный код маршрутов: журнал прогона, ссылки, замер заголовка.

Заголовки кеширования лежат здесь же: их читают и отдача интерфейса (spa.py), и
отдача шрифта субтитров (public.py), а два экземпляра одной политики кеширования
разъехались бы при первой правке.
"""
import io
import os
import re
import subprocess
import threading
import uuid

import cutter
import progress
import subtitles as subs
from config import FFMPEG


class _LogCapture(io.TextIOBase):
    """Mirrors writes to the real stdout (visible in the server console) while
    also collecting them for the job's on-screen log."""

    def __init__(self, real_stdout, target):
        self.real_stdout = real_stdout
        self.target = target
        self.buffer = []

    def write(self, s):
        self.real_stdout.write(s)
        self.buffer.append(s)
        self.target["log"] = "".join(self.buffer)
        return len(s)

    def flush(self):
        self.real_stdout.flush()


def _attach_urls(clip, output_dir):
    """Дополняет запись клипа адресами, по которым страница его покажет.

    Вынесено из общего разбора результата, потому что делается теперь дважды:
    по каждому клипу сразу, как он готов, и по всему списку в конце (там могли
    остаться записи, до которых обработчик не дошёл).
    """
    vod_folder = os.path.basename(output_dir)
    clip["url"] = f"/files/{vod_folder}/{clip['clip']}"
    # .ass is what the pipeline writes now; .srt is kept so clips from
    # older runs still offer their subtitle file instead of a dead link.
    for ext in (".ass", ".srt"):
        sub = os.path.splitext(clip["clip"])[0] + ext
        if os.path.exists(os.path.join(output_dir, sub)):
            clip["subtitle_url"] = f"/files/{vod_folder}/{sub}"
            break
    if clip.get("vertical_file"):
        clip["vertical_url"] = f"/files/{vod_folder}/{clip['vertical_file']}"
    return clip


def _url_matches_platform(url, platform):
    """Годится ли ссылка для этой площадки.

    Проверка живёт в sources.py и разбирает адрес, а не ищет подстроку.
    Здесь остался только вызов: имя осталось прежним, потому что им
    пользуются маршруты, а поведение поменялось целиком — прежняя версия
    пропускала `https://evil.example/videos/1` и отправляла туда yt-dlp
    от имени сервера (8.1 плана).
    """
    import sources
    return sources.is_allowed(url, platform)


_TITLE_BOX_CACHE = {}
_CACHE_LOCK = threading.Lock()
TITLE_BOX_PROBE_TIMEOUT = 30


def _title_box_cache_key(title, canvas, style_key, override):
    values = subs.normalize_title_style(override, style_key)
    return (
        title.strip(),
        int(canvas[0]),
        int(canvas[1]),
        str(style_key),
        round(float(values.get("size", 1.0)), 3),
        round(float(values.get("outline", 0.0)), 2),
        str(values.get("position", "middle")),
    )


def _measure_title_box(folder, style_key, override, title, canvas):
    """Коробка реально нарисованного заголовка, в пикселях кадра `canvas`.

    Меряется пробным кадром, а не считается по метрикам шрифта. Проверено:
    Pillow для той же строки тем же файлом шрифта даёт 315px, а libass рисует
    190px — он иначе трактует кегль и сам решает, где доломать строку. По таким
    числам подложка встала бы мимо текста.

    Результат кэшируется в памяти по (текст, геометрия, кегль, обводка, позиция),
    так как цвета и прозрачность не меняют габаритов надписи.
    Подложка на пробе выключена: меряется именно текст с его обводкой.
    """
    import numpy as np

    cache_key = _title_box_cache_key(title, canvas, style_key, override)
    with _CACHE_LOCK:
        if cache_key in _TITLE_BOX_CACHE:
            return _TITLE_BOX_CACHE[cache_key]

    width, height = canvas
    probe_style = dict(override or {})
    probe_style["plate"] = False
    unique_tag = f"prb_{width}x{height}_{uuid.uuid4().hex[:6]}"
    probe = os.path.join(folder, f"_{unique_tag}.ass")
    staged = []
    try:
        subs.write_ass(segments=[], clip_start=0, clip_end=1.0, ass_path=probe,
                       style_id=style_key, canvas=canvas, title_text=title,
                       title_style=probe_style)
        try:
            with open(probe, "r", encoding="utf-8-sig") as f:
                content = f.read()
            clean_content = re.sub(r"\\fad\([^)]+\)", "", content)
            if clean_content != content:
                with open(probe, "w", encoding="utf-8-sig") as f:
                    f.write(clean_content)
        except Exception:
            pass

        filter_expr, staged = cutter.prepare_subtitle_burn(
            probe, folder, style_key, tag=unique_tag)
        raw = progress.run_cancellable(
            [FFMPEG, "-v", "error", "-f", "lavfi",
             "-i", f"color=c=black:s={width}x{height}:d=0.04",
             "-vf", filter_expr, "-frames:v", "1",
             "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=TITLE_BOX_PROBE_TIMEOUT, check=True).stdout
        frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width)
        ink = frame > 40
        cols = np.where(ink.any(axis=0))[0]
        rows = np.where(ink.any(axis=1))[0]
        if not len(cols) or not len(rows):
            return None
        box = (int(cols[0]), int(rows[0]), int(cols[-1]), int(rows[-1]))
        with _CACHE_LOCK:
            _TITLE_BOX_CACHE[cache_key] = box
        return box
    except InterruptedError:
        raise
    except Exception as exc:
        print(f"Could not measure the title ({type(exc).__name__}); "
              "the plate falls back to per-line boxes")
        return None
    finally:
        for path in staged + [probe]:
            try:
                os.remove(path)
            except OSError:
                pass


def _put_style(content, name, line):
    """Заменить строку стиля или вставить её после Format в [V4+ Styles]."""
    pattern = rf"^Style:\s*{name},.*$"
    if re.search(pattern, content, flags=re.M):
        return re.sub(pattern, lambda _: line, content, count=1, flags=re.M)
    if "[V4+ Styles]" in content:
        return re.sub(r"^(Format:.*\n)", lambda m: m.group(1) + line + "\n",
                      content, count=1, flags=re.M)
    return content


def _put_event(content, style_name, line):
    """Заменить событие этого стиля или вставить его после Format в [Events]."""
    pattern = rf"^Dialogue:\s*\d+,[^,]+,[^,]+,{style_name},.*$"
    if re.search(pattern, content, flags=re.M):
        return re.sub(pattern, lambda _: line, content, count=1, flags=re.M)
    if "[Events]" in content:
        return re.sub(r"^(Format:\s*Layer,.*\n)", lambda m: m.group(1) + line + "\n",
                      content, count=1, flags=re.M)
    return content + ("\n[Events]\nFormat: Layer, Start, End, Style, Name, "
                      "MarginL, MarginR, MarginV, Effect, Text\n" + line + "\n")


def _drop_lines(content, name):
    """Убрать стиль и событие: подложку выключили, следов оставаться не должно."""
    content = re.sub(rf"^Style:\s*{name},.*\n?", "", content, flags=re.M)
    return re.sub(rf"^Dialogue:\s*\d+,[^,]+,[^,]+,{name},.*\n?", "", content, flags=re.M)


_PLAYRES = re.compile(r"^PlayRes([XY]):\s*(\d+)", re.M)


def _ass_canvas(content):
    """Сетка, под которую свёрстан .ass, — из его собственного заголовка.

    Размеры в ASS заданы в единицах PlayRes, и без них нельзя пересчитать ни
    кегль, ни поля: то же число означает разный размер на разной сетке.
    """
    found = {axis: int(value) for axis, value in _PLAYRES.findall(content)}
    return found.get("X", subs.CANVAS_W), found.get("Y", subs.CANVAS_H)


# Браузеру нельзя разрешать самому решать, свежа ли копия страницы: без
# Cache-Control он применяет эвристику — обычно десятую долю возраста файла —
# и держит устаревший i18n.js, ничего не перепроверяя. На этом уже дважды
# попадались: правка текста доезжала до сервера, но не до вкладки.
#
# no-cache — это не «не кешируй», а «перед показом переспроси». ETag и
# Last-Modified FileResponse уже отдаёт, так что переспрашивание стоит один
# ответ 304 без тела. Файлы в assets/ Vite называет по хешу содержимого:
# новая сборка — новое имя, их можно держать сколько угодно.
_REVALIDATE = {"Cache-Control": "no-cache"}
_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
