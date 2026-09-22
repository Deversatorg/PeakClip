"""Перерисовка заголовка: правка .ass и повторный прожиг клипа.

Раньше всё это жило прямо в обработчике `POST /api/clips/rerender-title` и
запускало ffmpeg в веб-процессе. Прожиг — это секунды на NVENC и десятки секунд
без него, а пакет из двадцати клипов — минуты, и всё это время поток API занят
не ответами людям. В сервисе прожиг уходит в очередь `render` (см. queue.py),
в локальном инструменте выполняется на месте, как раньше. Код один, поэтому он
здесь, а не в маршрутах: его зовут и API, и воркер.

Новая версия в хранилище не затирает старую: ключ получает каталог версии
(`.../runs/<задача>/v2/<файл>`), а в таблице clips появляются новые строки.
Прежняя ссылка, уже открытая в чужой вкладке или отправленная кому-то, не
начинает вдруг показывать другое видео. Локальная рабочая копия при этом одна —
последняя: прожигать заново всё равно из неё.
"""
import csv
import os
import shutil
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import cutter
import encoder
import subtitles as subs
import vertical
from api.helpers import _ass_canvas, _drop_lines, _measure_title_box, _put_event, _put_style
from config import FFMPEG, OUTPUT_DIR
from settings import settings


class RerenderError(Exception):
    """Отказ с кодом ответа: API превращает его в HTTP, пакет — в строку итога."""

    def __init__(self, status, message, error_type="error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.error_type = error_type


def _service():
    return bool(settings.database_url)


def relative_clip_path(url):
    """Путь файла относительно output из ссылки, которую прислал интерфейс.

    Ссылок три вида, и все нужно понимать:

        /files/<папка>/<файл>                             — локальный инструмент;
        https://<хранилище>/<бакет>/users/<id>/runs/<задача>/<файл>?X-Amz-...
                                                          — сервис с хранилищем;
        .../runs/<задача>/v2/<файл>?X-Amz-...             — то же после перерисовки.

    В последних двух случаях папкой служит идентификатор задачи: локальная
    рабочая копия прогона лежит в output/<задача>/ (см. jobs/runner.py), и
    версия в ней одна, поэтому каталог версии из пути выбрасывается.
    """
    from urllib.parse import unquote, urlparse
    path = unquote(urlparse(url).path if "://" in url else url.split("?")[0])
    if "/runs/" in path:
        parts = path.split("/runs/", 1)[1].split("/")
        return f"{parts[0]}/{parts[-1]}" if len(parts) > 1 else parts[0]
    if path.startswith("/files/"):
        return path[len("/files/"):]
    if "files/" in path:
        return path.split("files/", 1)[1]
    return path.lstrip("/")


def _inside_output(path):
    root = os.path.abspath(OUTPUT_DIR)
    # Сравнение с разделителем, а не по префиксу строки: иначе соседняя папка
    # `output-что-нибудь` прошла бы проверку как «внутри output».
    return os.path.abspath(path).startswith(root + os.sep)


def locate(item, user):
    """Проверить запрос и найти файл клипа. Дёшево: без ffmpeg и без хранилища.

    API зовёт это до постановки в очередь, чтобы пустое название и чужой клип
    получили отказ сразу, а не через опрос. Воркер зовёт ещё раз: между
    постановкой и выполнением прогон могли удалить, и проверка владельца на
    стороне того, кто пишет файлы, — не лишняя.
    """
    if not str(item.get("new_title") or "").strip():
        raise RerenderError(400, "Название не может быть пустым")
    return _find_clip(item.get("clip_url") or "", user)


def _find_clip(clip_url, user):
    if not clip_url or str(clip_url).strip() in ("", "undefined", "null"):
        raise RerenderError(400, "Не указан адрес клипа (clip_url)")
    rel_sub = relative_clip_path(clip_url)
    # Чужой клип перерисовывать нельзя: без этой проверки любой вошедший
    # человек, зная адрес, прожигал бы свой заголовок в чужое видео.
    if _service():
        from jobs.service import owns_folder
        if not owns_folder(rel_sub.split("/", 1)[0], user):
            raise RerenderError(404, "Файл клипа не найден")

    target_file = os.path.normpath(os.path.join(OUTPUT_DIR, *rel_sub.split("/")))
    if not _inside_output(target_file) or not os.path.isfile(target_file):
        raise RerenderError(404, f"Файл клипа не найден: {os.path.basename(target_file)}")
    return target_file


def burn(item, user):
    """Перерисовать заголовок одного клипа. Возвращает итог для интерфейса."""
    target_file = locate(item, user)
    new_title = item["new_title"].strip()

    folder = os.path.dirname(target_file)
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    clean_base = base_name[:-9] if base_name.endswith("_vertical") else base_name

    ass_path = os.path.join(folder, f"{clean_base}.ass")
    if not os.path.exists(ass_path) and item.get("subtitle_url"):
        sub_rel = relative_clip_path(item["subtitle_url"])
        cand_ass = os.path.normpath(os.path.join(OUTPUT_DIR, *sub_rel.split("/")))
        if _inside_output(cand_ass) and os.path.exists(cand_ass):
            ass_path = cand_ass

    targets = [target_file]
    if item.get("vertical_url"):
        v_rel = relative_clip_path(item["vertical_url"])
        v_file = os.path.normpath(os.path.join(OUTPUT_DIR, *v_rel.split("/")))
        # Вертикаль обязана лежать в той же папке прогона, что и горизонталь:
        # владелец проверен по папке горизонтали, и чужая вертикаль в запросе
        # иначе прошла бы мимо этой проверки.
        if (_inside_output(v_file) and os.path.dirname(v_file) == folder
                and os.path.isfile(v_file)):
            targets.append(v_file)

    # Точка возврата снимается ДО того, как тронут .ass и видео: после этого
    # прежнего состояния уже нет нигде.
    _snapshot(folder, clean_base, target_file, targets, ass_path)

    # --- заголовок в .ass ------------------------------------------------
    # Стиль и событие собирает subtitles.py и только он. Раньше эндпоинт имел
    # свою копию этого кода, и копии разошлись: здесь не было множителя холста,
    # а поля стояли числом, поэтому на не-1080x1920 кадре размер отличался.
    style_key = item.get("subtitle_style") or subs.DEFAULT_STYLE_ID
    # Пусто — значит «как в профиле». Дальше по коду это единственный источник
    # оформления: и для строки стиля, и для длительности события, и для
    # заголовка, который верстается под геометрию кадра.
    override = item.get("title_style") or None
    color_values = encoder.normalize_color_grade(
        item["color_grade"].model_dump() if hasattr(item.get("color_grade"), "model_dump")
        else item.get("color_grade"))
    color_filter = encoder.color_grade_filter(color_values)
    _font_path, family = subs.resolve_font(
        subs.STYLES.get(style_key, subs.STYLES[subs.DEFAULT_STYLE_ID]))

    try:
        target_geom = vertical.probe_geometry(target_file)
        clip_duration = target_geom.duration if target_geom.duration > 0 else 10 * 60 * 60
    except Exception as e:
        print(f"Could not probe title duration for {os.path.basename(target_file)} ({e})")
        clip_duration = 10 * 60 * 60

    ass_canvas = (subs.CANVAS_W, subs.CANVAS_H)
    if os.path.exists(ass_path):
        try:
            with open(ass_path, "r", encoding="utf-8-sig") as f:
                content = f.read()

            # Масштаб берётся из самого файла: сетка, под которую его сверстали,
            # записана в PlayRes. Догадываться о ней нельзя — на клипе с другой
            # геометрией заголовок вышел бы не того размера.
            ass_canvas = _ass_canvas(content)
            k = ass_canvas[0] / subs.CANVAS_W

            # Подложка рисуется фигурой под измеренным текстом, поэтому сначала
            # меряем заголовок на сетке этого же файла.
            values = subs.normalize_title_style(override, style_key)
            plate_box = (_measure_title_box(folder, style_key, override, new_title, ass_canvas)
                         if values["plate"] else None)

            # Стиль переписывается целиком, а не дописывается при отсутствии:
            # иначе клип, нарезанный прошлой версией, навсегда остался бы со
            # старым оформлением, и правка стиля в коде до него не доехала бы.
            content = _put_style(content, "TitleOverlay",
                                 subs.title_style_line(style_key, family, k, override=override,
                                                       plate_drawn=plate_box is not None))
            content = _put_event(content, "TitleOverlay",
                                 subs.title_event_line(new_title, override=override,
                                                       clip_duration=clip_duration))
            if plate_box:
                content = _put_style(content, "TitlePlate",
                                     subs.plate_style_line(values, family))
                content = _put_event(content, "TitlePlate",
                                     subs.plate_event_line(plate_box, override, k,
                                                           style_key=style_key,
                                                           clip_duration=clip_duration))
            else:
                content = _drop_lines(content, "TitlePlate")

            with open(ass_path, "w", encoding="utf-8-sig") as f:
                f.write(content)
        except Exception as e:
            print(f"Error updating ASS subtitles: {e}")
    else:
        try:
            subs.write_ass(segments=[], clip_start=0, clip_end=clip_duration,
                           ass_path=ass_path, style_id=style_key,
                           title_text=new_title, title_style=override)
        except Exception as e:
            print(f"Error writing new ASS: {e}")

    def _burn_single_target(idx_tf):
        idx, tf = idx_tf
        clean_master = os.path.splitext(tf)[0] + ".clean.mp4"
        if not os.path.isfile(clean_master):
            alt_clean = tf.replace(".mp4", ".clean.mp4")
            if os.path.isfile(alt_clean):
                clean_master = alt_clean
        is_clean = os.path.isfile(clean_master)

        # Совпадает ли кадр с сеткой, под которую сверстан .ass.
        try:
            geom = vertical.probe_geometry(tf)
            frame = (geom.src_w, geom.src_h)
            target_duration = geom.duration if geom.duration > 0 else clip_duration
        except Exception as e:
            print(f"Could not probe {os.path.basename(tf)} ({e}); assuming the .ass canvas")
            frame = ass_canvas
            target_duration = clip_duration
        same_grid = abs(frame[0] / frame[1] - ass_canvas[0] / ass_canvas[1]) < 0.01

        target_scratch = []
        if is_clean and same_grid:
            # Чистый мастер без прожига: субтитры и заголовок ложатся одним
            # проходом из нетронутого исходника.
            src_video = clean_master
            burn_ass = ass_path
        else:
            # Либо мастера нет, либо кадр другой формы. В обоих случаях речь уже
            # вожжена в сам файл на этапе нарезки, поэтому добавляется ТОЛЬКО
            # заголовок — иначе субтитры задвоятся. Копия до заголовка держится
            # рядом, чтобы повторная правка не накладывала текст поверх текста.
            orig_backup = tf + ".orig.mp4"
            if not os.path.exists(orig_backup):
                try:
                    shutil.copy2(tf, orig_backup)
                except Exception as e:
                    print(f"Could not create backup of {tf}: {e}")
                    orig_backup = tf
            src_video = orig_backup if os.path.exists(orig_backup) else tf

            burn_ass = os.path.join(folder, f"_title_{idx}_{uuid.uuid4().hex[:4]}_{os.path.basename(tf)}.ass")
            try:
                # Подложка меряется по этому же кадру: на другой геометрии
                # заголовок ломается по-другому, и коробка была бы не та.
                values = subs.normalize_title_style(override, style_key)
                box = (_measure_title_box(folder, style_key, override, new_title, frame)
                       if values["plate"] else None)
                subs.write_ass(segments=[], clip_start=0, clip_end=target_duration,
                               ass_path=burn_ass, style_id=style_key,
                               canvas=frame, title_text=new_title, title_style=override,
                               plate_box=box)
                target_scratch.append(burn_ass)
            except Exception as e:
                print(f"Error writing title-only ASS: {e}")
                burn_ass = ass_path

        # Шрифт кладётся рядом с .ass и подключается через fontsdir — без этого
        # libass берёт что найдёт (на Windows не находит ничего), и заголовок
        # выходит не тем начертанием, которым нарезан клип.
        tag_name = f"title_{idx}_{uuid.uuid4().hex[:4]}"
        try:
            filter_expr, staged = cutter.prepare_subtitle_burn(
                burn_ass, folder, style_key, tag=tag_name)
        except OSError as e:
            print(f"Could not stage subtitles for burning ({e}); using the raw path")
            escaped = burn_ass.replace("\\", "/").replace(":", "\\:")
            filter_expr = f"subtitles='{escaped}'"
            staged = []

        filter_chain = ",".join(part for part in (color_filter, filter_expr) if part)

        temp_out = os.path.join(folder, f"_tmp_burn_{uuid.uuid4().hex[:6]}_{os.path.basename(tf)}")
        cmd = [
            FFMPEG, "-y",
            "-i", src_video,
            "-vf", filter_chain,
            *encoder.title_burn_args(),
            "-c:a", "copy",
            "-movflags", "+faststart",
            temp_out
        ]
        try:
            # cwd=folder: filter_expr ссылается на файлы короткими именами рядом
            # с ними, иначе двоеточие диска в пути ломает разбор фильтра.
            subprocess.run(cmd, cwd=folder, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, check=True)
            os.replace(temp_out, tf)
            print(f"Re-burned title into {os.path.basename(tf)} "
                  f"(from {'clean master' if src_video == clean_master else 'orig backup'}, "
                  f"frame {frame[0]}x{frame[1]})")
        except Exception as e:
            if os.path.exists(temp_out):
                try:
                    os.remove(temp_out)
                except OSError:
                    pass
            print(f"FFmpeg burn failed for {tf}: {e}")
            raise RerenderError(500, f"Ошибка перерендера видео: {e}") from e
        finally:
            for path in staged + target_scratch:
                try:
                    os.remove(path)
                except OSError:
                    pass

    indexed_targets = list(enumerate(targets))
    if len(indexed_targets) > 1:
        with ThreadPoolExecutor(max_workers=len(indexed_targets)) as pool:
            list(pool.map(_burn_single_target, indexed_targets))
    elif indexed_targets:
        _burn_single_target(indexed_targets[0])

    norm_title_style = subs.normalize_title_style(override, style_key)
    _update_csv(folder, os.path.basename(target_file), new_title,
                title_style=norm_title_style, color_values=color_values)

    result = {
        "ok": True,
        "title": new_title,
        "title_style": norm_title_style,
        "color_grade": color_values,
        # Интерфейс по этому флагу показывает «Вернуть как было».
        "restorable": os.path.isfile(_restore_manifest(folder, clean_base)),
    }
    files = None
    import blobs
    if _service() and blobs.enabled() and user is not None:
        # Новая версия — новые ключи и новые строки clips; ссылки в ответе —
        # свежие подписи на них. К подписанной ссылке нельзя дописать ?t=:
        # подпись перестанет сходиться.
        from jobs import uploads
        paths = {"horizontal": target_file,
                 "vertical": targets[1] if len(targets) > 1 else None,
                 "subtitle": ass_path if os.path.isfile(ass_path) else None}
        job_id = os.path.basename(folder)
        files, urls = uploads.store_version(job_id, paths, new_title)
        result.update({"url": urls.get("horizontal"), "vertical_url": urls.get("vertical"),
                       "subtitle_url": urls.get("subtitle"), "files": files})
    else:
        ts = int(time.time())
        result["url"] = f"{item['clip_url'].split('?')[0]}?t={ts}"
        result["vertical_url"] = (f"{item['vertical_url'].split('?')[0]}?t={ts}"
                                  if item.get("vertical_url") else None)

    # Название клипа хранится ещё и в списке прогона: в базе (режим сервиса)
    # или в памяти процесса (локальный инструмент). Имя папки результата — это
    # идентификатор задачи, поэтому искать прогон не нужно.
    from jobs import store
    store.rename_clip(os.path.basename(folder), os.path.basename(target_file),
                      new_title, user, files=files)
    return result


# --- возврат к состоянию до первого прожига ------------------------------
#
# Прожиг заменяет mp4 на месте (os.replace), и до сих пор вернуть прежний файл
# было нечем: `.orig.mp4` создаётся не всегда (при чистом мастере его нет
# намеренно) и служит источником для повторного прожига, а не точкой возврата.
#
# Поэтому при ПЕРВОМ прожиге клипа снимается отдельная точка возврата: видео,
# .ass и строка clips.csv, какими они были. Повторные прожиги её не трогают —
# возвращают всегда к исходнику, а не к предпоследней правке: именно исходник
# и нельзя было получить никак иначе.
#
# Видео сохраняется жёсткой ссылкой, а не копией. Прожиг подменяет файл через
# os.replace, то есть меняет запись каталога, а ссылка продолжает указывать на
# прежние данные. Места на диске это не стоит; копия — запасной путь для
# файловых систем без ссылок.
_RESTORE_SUFFIX = ".restore.mp4"


def _restore_manifest(folder, clean_base):
    return os.path.join(folder, f"{clean_base}.restore.json")


def _csv_row(folder, target_base):
    csv_path = os.path.join(folder, "clips.csv")
    if not os.path.isfile(csv_path):
        return None
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("clip") == target_base or row.get("vertical_file") == target_base:
                    return row
    except Exception as e:
        print(f"Warning: could not read clips.csv: {e}")
    return None


def _snapshot(folder, clean_base, target_file, targets, ass_path):
    import json
    manifest = _restore_manifest(folder, clean_base)
    if os.path.exists(manifest):
        return
    videos = []
    for tf in targets:
        backup = tf + _RESTORE_SUFFIX
        try:
            if os.path.exists(backup):
                os.remove(backup)
            try:
                os.link(tf, backup)
            except OSError:
                shutil.copy2(tf, backup)
            videos.append(os.path.basename(tf))
        except OSError as e:
            # Без точки возврата прожиг всё равно идёт: он и до этого был
            # необратимым. Кнопка «вернуть» просто не появится.
            print(f"Could not snapshot {tf} for restore: {e}")
            return
    ass_existed = os.path.isfile(ass_path)
    if ass_existed:
        shutil.copy2(ass_path, ass_path + ".restore")
    row = _csv_row(folder, os.path.basename(target_file)) or {}
    data = {
        "videos": videos,
        "ass": os.path.basename(ass_path),
        "ass_existed": ass_existed,
        # Значения строки как есть, строками: вернуть нужно ровно то, что было,
        # включая «поля не было».
        "row": {key: row.get(key) for key in ("title", "title_style", "color_grade")},
    }
    with open(manifest, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def _restore_csv(folder, target_base, row):
    csv_path = os.path.join(folder, "clips.csv")
    if not os.path.isfile(csv_path):
        return
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            fields = list(reader.fieldnames or [])
        for r in rows:
            if r.get("clip") == target_base or r.get("vertical_file") == target_base:
                for key, value in row.items():
                    if key in fields:
                        r[key] = value if value is not None else ""
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    except Exception as e:
        print(f"Warning: could not restore clips.csv: {e}")


def restore(item, user):
    """Вернуть клип к состоянию до первого прожига заголовка."""
    import json
    target_file = _find_clip(item.get("clip_url") or "", user)
    folder = os.path.dirname(target_file)
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    clean_base = base_name[:-9] if base_name.endswith("_vertical") else base_name
    manifest = _restore_manifest(folder, clean_base)
    if not os.path.isfile(manifest):
        raise RerenderError(409, "Заголовок этого клипа не перерисовывали — возвращать нечего")
    with open(manifest, encoding="utf-8") as f:
        data = json.load(f)

    restored = []
    for name in data.get("videos") or []:
        # Имена из манифеста, а не из запроса, и только внутри той же папки:
        # манифест лежит рядом с клипом и путь за её пределы не укажет, но
        # проверка дешевле, чем объяснение, почему она не нужна.
        tf = os.path.normpath(os.path.join(folder, os.path.basename(name)))
        backup = tf + _RESTORE_SUFFIX
        if os.path.dirname(tf) == folder and os.path.isfile(backup):
            os.replace(backup, tf)
            restored.append(tf)
    if not restored:
        raise RerenderError(409, "Точка возврата повреждена: исходного видео нет")

    ass_path = os.path.join(folder, os.path.basename(data.get("ass") or f"{clean_base}.ass"))
    if os.path.isfile(ass_path + ".restore"):
        os.replace(ass_path + ".restore", ass_path)
    elif not data.get("ass_existed") and os.path.isfile(ass_path):
        # .ass создал сам прожиг — до него файла не было, и его быть не должно.
        os.remove(ass_path)

    row = data.get("row") or {}
    _restore_csv(folder, os.path.basename(target_file), row)
    os.remove(manifest)

    title = row.get("title") or ""
    parse = lambda raw: json.loads(raw) if raw else None  # noqa: E731
    try:
        title_style, color_grade = parse(row.get("title_style")), parse(row.get("color_grade"))
    except ValueError:
        title_style = color_grade = None

    horizontal = next((p for p in restored if p == target_file), restored[0])
    vertical_file = next((p for p in restored if p != horizontal), None)
    result = {"ok": True, "restored": True, "restorable": False, "title": title,
              "title_style": title_style, "color_grade": color_grade}
    files = None
    import blobs
    if _service() and blobs.enabled() and user is not None:
        # В хранилище прежняя версия никуда не делась, но ссылки интерфейса уже
        # смотрят на новую. Возврат — ещё одна версия из восстановленных файлов:
        # так он проходит тем же путём, что и прожиг, и ссылки снова свежие.
        from jobs import uploads
        paths = {"horizontal": horizontal, "vertical": vertical_file,
                 "subtitle": ass_path if os.path.isfile(ass_path) else None}
        files, urls = uploads.store_version(os.path.basename(folder), paths, title)
        result.update({"url": urls.get("horizontal"), "vertical_url": urls.get("vertical"),
                       "subtitle_url": urls.get("subtitle"), "files": files})
    else:
        ts = int(time.time())
        result["url"] = f"{item['clip_url'].split('?')[0]}?t={ts}"
        result["vertical_url"] = (f"{item['vertical_url'].split('?')[0]}?t={ts}"
                                  if item.get("vertical_url") else None)

    if title:
        from jobs import store
        store.rename_clip(os.path.basename(folder), os.path.basename(target_file),
                          title, user, files=files)
    return result


def _update_csv(folder, target_base, new_title, title_style=None, color_values=None):
    csv_path = os.path.join(folder, "clips.csv")
    if not os.path.isfile(csv_path):
        return
    import json
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            fields = reader.fieldnames
        if fields and "title" in fields:
            fields = list(fields)
            for extra in ("title_style", "color_grade"):
                if extra not in fields:
                    fields.append(extra)
            for r in rows:
                if r.get("clip") == target_base or (r.get("vertical_file") and r.get("vertical_file") == target_base):
                    r["title"] = new_title
                    if title_style is not None:
                        r["title_style"] = json.dumps(title_style, ensure_ascii=False)
                    if color_values is not None:
                        r["color_grade"] = json.dumps(color_values, ensure_ascii=False)
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
    except Exception as e:
        print(f"Warning: could not update clips.csv: {e}")


def attempt(item, user):
    """Один клип пакета: отказ — строка итога, а не падение всего пакета."""
    try:
        return burn(item, user)
    except RerenderError as exc:
        error, status = exc.message, exc.status
    except Exception as exc:  # noqa: BLE001 — один клип не должен ронять остальные
        error, status = str(exc), 500
    return {"ok": False, "status": status, "error": error,
            "clip_url": item.get("clip_url"), "title": item.get("new_title")}


def run_batch(items, user_id):
    """Задача очереди `render`: вся пачка одной задачей.

    Одна задача на пакет, а не по задаче на клип: кнопка «вшить все» иначе
    ставила бы в очередь двадцать задач разом и отодвигала всех остальных.
    """
    # Маршрутам и хранилищу от человека нужен только идентификатор, поэтому
    # строку пользователя из базы ради этого не читаем.
    user = SimpleNamespace(id=uuid.UUID(str(user_id)))
    return {"results": [attempt(item, user) for item in items]}
