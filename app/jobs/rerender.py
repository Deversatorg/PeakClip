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
начинает вдруг показывать другое видео. Локально прожиг тоже ничего не затирает:
результат становится новой версией в истории клипа (см. clip_versions), а под
главными именами файлов стоит активная версия.
"""
import csv
import os
import re
import shutil
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import cutter
import encoder
import progress
import subtitles as subs
import vertical
from api.helpers import _ass_canvas, _drop_lines, _measure_title_box, _put_event, _put_style
from config import FFMPEG, FFPROBE, OUTPUT_DIR
from disk_capacity import DiskCapacityError, require_free_disk
from jobs import clip_versions
from jobs.output_budget import OutputBudgetExceeded
from obs import failures
from settings import settings


# A single encode must leave room for the rest of the render job before RQ's
# 30-minute hard deadline. This also bounds synchronous/local rerenders.
RENDER_ENCODE_TIMEOUT = 900


def _run_render_ffmpeg(cmd, **kwargs):
    """Run one rerender encode with cancellation and a hard per-encode limit."""
    kwargs["timeout"] = RENDER_ENCODE_TIMEOUT
    return progress.run_cancellable(cmd, **kwargs)


class RerenderError(Exception):
    """Отказ с кодом ответа: API превращает его в HTTP, пакет — в строку итога."""

    def __init__(self, status, message, error_type="error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.error_type = error_type


def require_render_disk():
    """Recheck disk in the render worker after waiting in the queue."""
    try:
        require_free_disk()
    except DiskCapacityError as exc:
        raise RerenderError(503, str(exc), error_type="capacity") from exc


def _service():
    return bool(settings.database_url)


def render_owner(user_id):
    """Recheck the account when RQ starts work, after any queue wait."""
    if not _service():
        return None
    from db import session_factory
    from models import User
    key = uuid.UUID(str(user_id))
    with session_factory()() as db:
        owner = db.get(User, key)
        if owner is None or owner.deleted_at is not None:
            raise RerenderError(404, "Аккаунт удалён")
    return SimpleNamespace(id=key)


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
    from jobs.file_access import output_file
    expected = rel_sub.split("/", 1)[0] if _service() else None
    target_file = output_file(rel_sub, expected_folder=expected)
    if target_file is None or not os.path.isfile(target_file):
        raise RerenderError(404, "Файл клипа не найден")
    if _service():
        # A deleted clip can remain on disk while the durable cleanup task
        # waits for S3. Ownership of the run alone is insufficient here.
        from db import session_factory
        from jobs import clip_files
        from auth.sessions import now
        from models import Clip, DeletionTask, Job, User
        from sqlalchemy import select
        try:
            job_id = uuid.UUID(expected)
        except ValueError:
            raise RerenderError(404, "Файл клипа не найден") from None
        with session_factory()() as db:
            owner = db.get(User, user.id) if user is not None else None
            job = db.get(Job, job_id)
            from jobs import clip_visibility
            if (owner is None or owner.deleted_at is not None or not clip_visibility.available(job)
                    or job.user_id != user.id or job.kind != "run"
                    or job.retention_state != "live"):
                raise RerenderError(404, "Файл клипа не найден")
            if db.execute(select(DeletionTask.id).where(
                    DeletionTask.job_id == job_id).limit(1)).first():
                raise RerenderError(404, "Файл клипа не найден")
            folder = os.path.dirname(target_file)
            if not target_file.lower().endswith(".mp4"):
                raise RerenderError(404, "Файл клипа не найден")
            # A file may still be on disk between expiry and the hourly cleanup.
            # Require the active media row to be live before serving its clean
            # master, captions, or a new render from this clip family.
            for record in (job.result or {}).get("clips") or []:
                if not isinstance(record, dict) or target_file not in clip_files.clip_files(folder, record):
                    continue
                base = clip_files.base_of(record)
                kind = ("vertical" if os.path.basename(target_file).startswith(base + "_vertical")
                        else "horizontal")
                filename = record.get("vertical_file" if kind == "vertical" else "clip")
                try:
                    file_id = uuid.UUID(str((record.get("files") or {}).get(kind)))
                except (ValueError, TypeError, AttributeError):
                    continue
                row = db.get(Clip, file_id)
                if (row is not None and row.user_id == user.id and row.job_id == job_id
                        and row.kind == kind and row.expires_at is not None
                        and row.expires_at > now() and filename
                        and os.path.basename(row.storage_key) == filename):
                    return target_file
            raise RerenderError(404, "Файл клипа не найден")
    return target_file


def _media_duration(path):
    """Длительность файла по ffprobe; 0 — если не удалось узнать."""
    try:
        done = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                               "-of", "default=nw=1:nk=1", path],
                              capture_output=True, text=True, timeout=20, check=True)
        return float(done.stdout.strip() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def music_graph(video_chain, start, volume, clip_volume, window, offset=0.0):
    """Граф ffmpeg: видео с заголовком и звук клипа, сведённый с треком.

    Трек (второй вход) — фрагмент длиной window с секунды start, вступает на
    секунде offset клипа; громкость его и звука клипа — с ползунков вкладки
    «Музыка». Фрагмент входит за 0,4 с и уходит за 1,5 с до своего конца,
    adelay сдвигает его к месту вступления, apad добивает тишиной, и amix по
    первому входу даёт звук ровно длиной с клип. normalize=0 — иначе amix
    делит громкость на число входов, и ползунки врали бы.
    """
    return (f"[0:v]{video_chain or 'null'}[v];"
            f"{_music_chain(1, start, volume, window, offset)};"
            f"[0:a]volume={clip_volume:.2f}[o];"
            f"[o][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")


def _music_chain(index, start, volume, window, offset):
    """Ветка графа с фрагментом трека — общая для прожига с вставкой и без."""
    fade_out = max(0.0, window - 1.5)
    delay = f"adelay={int(round(offset * 1000))}:all=1," if offset > 0 else ""
    return (f"[{index}:a]atrim=start={start:.2f}:duration={window:.2f},asetpts=PTS-STARTPTS,"
            f"volume={volume:.2f},afade=t=in:st=0:d=0.4,afade=t=out:st={fade_out:.2f}:d=1.5,"
            f"{delay}apad[m]")


def split_heights(frame_h, share):
    """(высота полосы клипа, высота вставки) для кадра высотой frame_h.

    Обе чётные: libx264 с yuv420p нечётный размер не принимает.
    """
    foot = int(round(frame_h * share / 2.0)) * 2
    return frame_h - foot, foot


def footage_placement(size, width, height, zoom):
    """Ролик size=(w, h) в полосе width x height с масштабом zoom, по центру.

    (ширина, высота) ролика в кадре и признак «нужна подложка». zoom 1 —
    заполнить полосу с обрезкой; больше — крупнее, края срезаются поровну;
    меньше — ролик мельче полосы, свободное место закрывает размытая копия.
    Та же арифметика — у предпросмотра (frontend/src/shared/media/footage.ts:
    footagePlacement).
    """
    w, h = size
    scale = max(width / w, height / h) * zoom
    return (int(round(w * scale / 2.0)) * 2, int(round(h * scale / 2.0)) * 2,
            w * scale < width - 0.5 or h * scale < height - 0.5)


def _footage_fit(index, lead, width, height, pick):
    """Ветка графа с роликом вставки, приведённым к полосе width x height → [f]."""
    zoom = pick.get("scale") or 1.0
    size = pick.get("size") or (0, 0)
    fill = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}")
    if abs(zoom - 1) < 1e-3 or not all(size):
        return f"[{index}:v]{lead}{fill},setsar=1,format=yuv420p[f];"
    shown_w, shown_h, padded = footage_placement(size, width, height, zoom)
    if not padded:
        # Крупнее полосы: увеличить и срезать поровну со всех сторон.
        return (f"[{index}:v]{lead}scale={shown_w}:{shown_h},crop={width}:{height},"
                f"setsar=1,format=yuv420p[f];")
    # Мельче полосы: ролик по центру поверх размытой копии самого себя. Если
    # по одной стороне он всё ещё шире полосы, лишнее срезается.
    return (f"[{index}:v]{lead}split=2[fa][fb];"
            f"[fa]{fill},boxblur=20:2,eq=brightness=-0.08,setsar=1[fbg];"
            f"[fb]scale={shown_w}:{shown_h},crop={min(shown_w, width)}:{min(shown_h, height)},"
            f"setsar=1[ffg];"
            f"[fbg][ffg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[f];")


def footage_graph(frame, pick, index, color_filter="", subtitle_filter="", fps=0.0,
                  music_chain=None, clip_volume=1.0):
    """Граф сплит-скрина: полоса клипа и вставка друг над другом, поверх — текст.

    Клип (вход 0) обрезается до полосы во всю ширину; какая полоса остаётся,
    задаёт focus (0 — верх кадра, 1 — низ). Вставка (вход index, зацикленная
    ключом -stream_loop) заполняет свою часть с обрезкой по центру. Цветокор —
    только клипу и до склейки; субтитры и заголовок — после неё, по готовому
    кадру: сверстаны они под весь холст.

    Возвращает граф и признак «звук сведён»: без музыки и без звука вставки
    звук клипа не трогается и копируется как есть.
    """
    width, height = frame
    clip_h, foot_h = split_heights(height, pick["share"])
    top = int(round((height - clip_h) * pick["focus"]))
    colour = f",{color_filter}" if color_filter else ""
    text = f",{subtitle_filter}" if subtitle_filter else ""
    # Начало вставки — отрезанием первых секунд зацикленного потока: у петли
    # время не обрывается на стыке, и отсчёт остаётся непрерывным.
    skip = pick["start"] > 0
    video_skip = f"trim=start={pick['start']:.2f},setpts=PTS-STARTPTS," if skip else ""
    # Вставка приводится к частоте кадров клипа: иначе при расположении сверху
    # частоту готового видео задавала бы она.
    rate = f"fps={fps:.3f}," if fps > 0 else ""
    order = "[c][f]" if pick["position"] == "bottom" else "[f][c]"
    graph = (f"[0:v]crop={width}:{clip_h}:0:{top}{colour},setsar=1,format=yuv420p[c];"
             f"{_footage_fit(index, video_skip + rate, width, foot_h, pick)}"
             f"{order}vstack=inputs=2:shortest=1{text}[v]")
    sounds = pick["volume"] > 0 and pick["has_audio"]
    if not music_chain and not sounds:
        return graph, False
    parts = [f"[0:a]volume={clip_volume:.2f}[o]"]
    labels = "[o]"
    if music_chain:
        parts.append(music_chain)
        labels += "[m]"
    if sounds:
        audio_skip = f"atrim=start={pick['start']:.2f},asetpts=PTS-STARTPTS," if skip else ""
        parts.append(f"[{index}:a]{audio_skip}volume={pick['volume']:.2f}[fa]")
        labels += "[fa]"
    mix = (f"{labels}amix=inputs={labels.count('[')}:duration=first:"
           f"dropout_transition=0:normalize=0[a]")
    return ";".join([graph, *parts, mix]), True


def _fetch_music(item, folder):
    """Трек для вшивания: файл со звуком и параметры сведения, или None.

    Только при PEAKCLIP_MUSIC_BURN — звук без лицензии, для личного
    просмотра (settings.py). Выключено, а трек прислали — отказ, а не молчаливый
    прожиг без музыки: иначе человек решил бы, что трек вшит.

    Звук — тот, от которого интерфейс считал секунды фрагмента: превью Deezer
    (временный файл на один прожиг, `temp`) или полный трек из кэша
    music_full.py — его не удаляем, им же пользуется лента в интерфейсе.
    """
    music = item.get("music")
    if hasattr(music, "model_dump"):
        music = music.model_dump()
    if not music:
        return None
    if not settings.music_burn:
        raise RerenderError(403, "Вшивание музыки на этом сервере выключено")
    import music_trends
    if music.get("source") == "full":
        if not settings.music_full:
            raise RerenderError(403, "Полный трек на этом сервере выключен")
        import music_full
        try:
            found = music_full.ensure(music["track_id"])
        except (music_trends.BadQuery, music_trends.TrendsUnavailable,
                music_full.FullUnavailable) as exc:
            raise RerenderError(502, f"Не удалось получить трек: {exc}") from exc
        path, length, temp = found["path"], float(found["duration"]), False
    else:
        path = os.path.join(folder, f"_music_{uuid.uuid4().hex[:8]}.mp3")
        try:
            music_trends.download_preview(music["track_id"], path)
        except (music_trends.BadQuery, music_trends.TrendsUnavailable) as exc:
            raise RerenderError(502, f"Не удалось получить трек: {exc}") from exc
        length, temp = _media_duration(path), True
    return {"path": path, "length": length, "temp": temp,
            "start": float(music.get("start") or 0),
            "fragment": float(music["length"]) if music.get("length") else None,
            "offset": float(music.get("offset") or 0),
            "volume": float(music.get("volume", 0.6)),
            "clip_volume": float(music.get("clip_volume", 1.0)),
            "track_id": music["track_id"]}


def _drop_music(music):
    """Превью живёт ровно один прожиг: хранить чужой трек в папке клипа незачем.
    Полный трек лежит в общем кэше и остаётся там."""
    if music and music["temp"]:
        try:
            os.remove(music["path"])
        except OSError:
            pass


def _fetch_footage(item, user):
    """Вставка из вкладки «Вставка»: рабочая копия ролика и раскладка, или None.

    Ролик ищется по каталогу в библиотеке того, кто прожигает: чужой свой
    ролик или выключенный пресет — отказ, а не молчаливый прожиг без вставки.
    """
    pick = item.get("footage")
    if hasattr(pick, "model_dump"):
        pick = pick.model_dump()
    if not pick:
        return None
    import footage as library
    try:
        ready = library.ensure(pick["id"], library.owner_of(user), settings.footage_presets)
    except library.FootageError as exc:
        status = exc.status if exc.status in (400, 404) else 502
        raise RerenderError(status, f"Вставка: {exc.message}") from exc
    duration = max(1.0, ready["duration"])
    return {"id": ready["id"], "work": ready["work"], "has_audio": ready["has_audio"],
            "position": "top" if pick.get("position") == "top" else "bottom",
            "share": min(0.6, max(0.3, float(pick.get("share") or 0.45))),
            "focus": min(1.0, max(0.0, float(pick.get("focus", 0.5)))),
            # Начало дальше конца ролика — это то же место на следующем круге.
            "start": float(pick.get("start") or 0) % duration,
            "volume": min(1.0, max(0.0, float(pick.get("volume") or 0))),
            "scale": min(2.0, max(0.5, float(pick.get("scale") or 1))),
            "size": (ready.get("width") or 0, ready.get("height") or 0),
            "media_type": ready.get("media_type", "video")}


def _is_vertical(path):
    try:
        geom = vertical.probe_geometry(path)
        return geom.src_h > geom.src_w
    except Exception:  # noqa: BLE001 — не прочитался — значит, не вертикаль
        return False


def subtitle_choice(raw):
    """Блок `subtitles` запроса прожига → {style, position} или None.

    None — субтитров в кадре нет: выключены во вкладке или блока нет вовсе
    (клип после нарезки чистый, пока субтитры не включили). Неизвестный стиль
    или положение не роняют прожиг, а заменяются умолчанием.
    """
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    if not raw or not raw.get("enabled"):
        return None
    style = raw.get("style") if raw.get("style") in subs.STYLES else subs.DEFAULT_STYLE_ID
    position = raw.get("position") if raw.get("position") in subs.PLACEMENTS else "auto"
    return {"style": style, "position": position}


def _burn(item, user):
    """Перерисовать заголовок одного клипа. Возвращает итог для интерфейса."""
    require_render_disk()
    target_file = locate(item, user)
    new_title = item["new_title"].strip()

    folder = os.path.dirname(target_file)
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    clean_base = base_name[:-9] if base_name.endswith("_vertical") else base_name

    ass_path = os.path.join(folder, f"{clean_base}.ass")
    if not os.path.exists(ass_path) and item.get("subtitle_url"):
        sub_rel = relative_clip_path(item["subtitle_url"])
        from jobs.file_access import output_file
        cand_ass = output_file(sub_rel, expected_folder=os.path.basename(folder))
        if cand_ass and os.path.exists(cand_ass):
            ass_path = cand_ass

    targets = [target_file]
    if item.get("vertical_url"):
        v_rel = relative_clip_path(item["vertical_url"])
        from jobs.file_access import output_file
        v_file = output_file(v_rel, expected_folder=os.path.basename(folder))
        # Вертикаль обязана лежать в той же папке прогона, что и горизонталь:
        # владелец проверен по папке горизонтали, и чужая вертикаль в запросе
        # иначе прошла бы мимо этой проверки.
        if (v_file and os.path.dirname(v_file) == folder
                and os.path.isfile(v_file)):
            targets.append(v_file)

    # Вставка и трек — до точки возврата и до правки .ass: нет ролика или не
    # скачался трек — отказ, пока ничего не тронуто.
    footage = _fetch_footage(item, user)
    if footage and not any(_is_vertical(path) for path in targets):
        raise RerenderError(400, "Вставка ложится на вертикальную версию 9:16, "
                                 "а у этого клипа её нет")
    music = _fetch_music(item, folder)

    # Capture the original version under the per-clip lock before touching
    # ASS, CSV or video aliases. A second edit cannot migrate history at once.
    try:
        history = clip_versions.begin_render_update(folder, clean_base)
    except Exception:
        _drop_music(music)
        raise
    was_active = history.get("active")

    # --- субтитры после рендера (план 2026-10-07) ---------------------------
    # У клипа, нарезанного после переноса, есть слова (words.json), а главные
    # файлы — чистые. Тогда оформление каждой версии собирается заново под её
    # кадр из чистого мастера: заголовок своим профилем и — если их включили во
    # вкладке «Субтитры» — субтитры выбранным стилем и положением. У старых
    # клипов (слов нет) всё идёт прежним путём ниже, ничего не меняется.
    words_doc = subs.load_words(os.path.join(folder, f"{clean_base}.words.json"))
    composed = words_doc is not None
    sub_choice = subtitle_choice(item.get("subtitles")) if composed else None
    # Заголовок независим от субтитров: у него свой профиль. Старый клиент
    # его не присылает — тогда профиль, под которым клип нарезан.
    title_profile = (item.get("title_profile") if item.get("title_profile") in subs.STYLES
                     else None) or item.get("subtitle_style") or subs.DEFAULT_STYLE_ID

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
    if composed:
        # .ass не правится, а собирается заново после прожига (composed_ass):
        # в нём остаётся ровно то, что вшито в вертикаль.
        pass
    elif os.path.exists(ass_path):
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
            hidden = subs.title_hidden(override)
            plate_box = (_measure_title_box(folder, style_key, override, new_title, ass_canvas)
                         if values["plate"] and not hidden else None)

            # Стиль переписывается целиком, а не дописывается при отсутствии:
            # иначе клип, нарезанный прошлой версией, навсегда остался бы со
            # старым оформлением, и правка стиля в коде до него не доехала бы.
            content = _put_style(content, "TitleOverlay",
                                 subs.title_style_line(style_key, family, k, override=override,
                                                       plate_drawn=plate_box is not None))
            if hidden:
                # Крестик на вкладке «Заголовок»: надписи в кадре нет. Стиль
                # остаётся (вернуть заголовок — та же правка), событие уходит.
                content = re.sub(r"^Dialogue:\s*\d+,[^,]+,[^,]+,TitleOverlay,.*\n?", "",
                                 content, flags=re.M)
            else:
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

    def composed_ass(frame, duration, path):
        """Оформление одной версии клипа — .ass под её кадр. Путь или None.

        Субтитры — из слов клипа, если их включили; заголовок — своим профилем
        (подложка меряется по этому же кадру). Нечего рисовать — None: версия
        выходит чистой (с цветом, музыкой или вставкой, если они есть).
        """
        vertical_frame = frame[1] > frame[0]
        values = subs.normalize_title_style(override, title_profile)
        box = (_measure_title_box(folder, title_profile, override, new_title, frame)
               if values["plate"] and not subs.title_hidden(override) else None)
        text, count = subs.build_ass(
            [{"words": words_doc.get("words") or []}] if sub_choice else [], 0.0, duration,
            style_id=(sub_choice or {}).get("style") or title_profile, canvas=frame,
            title_text=new_title, title_style=override, plate_box=box,
            position_y=words_doc.get("anchor_y") if vertical_frame else None,
            placement=(sub_choice or {}).get("position"), title_profile=title_profile)
        if text is None or not count:
            return None
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def _burn_single_target(idx_tf):
        idx, tf = idx_tf
        clean_master = os.path.splitext(tf)[0] + ".clean.mp4"
        if not os.path.isfile(clean_master):
            alt_clean = tf.replace(".mp4", ".clean.mp4")
            if os.path.isfile(alt_clean):
                clean_master = alt_clean
        is_clean = os.path.isfile(clean_master)

        # Совпадает ли кадр с сеткой, под которую сверстан .ass.
        frame_fps = 0.0
        try:
            geom = vertical.probe_geometry(tf)
            frame = (geom.src_w, geom.src_h)
            frame_fps = geom.fps or 0.0
            target_duration = geom.duration if geom.duration > 0 else clip_duration
        except Exception as e:
            print(f"Could not probe {os.path.basename(tf)} ({e}); assuming the .ass canvas")
            frame = ass_canvas
            target_duration = clip_duration
        same_grid = abs(frame[0] / frame[1] - ass_canvas[0] / ass_canvas[1]) < 0.01

        target_scratch = []
        # Какими профилями набран .ass этой цели: шрифты обоих кладутся рядом.
        burn_styles = (style_key, ())
        if composed and is_clean:
            # Субтитры после рендера: всё оформление — заново из чистого
            # мастера, под геометрию этой версии.
            src_video = clean_master
            burn_ass = composed_ass(
                frame, target_duration,
                os.path.join(folder, f"_compose_{idx}_{uuid.uuid4().hex[:4]}.ass"))
            if burn_ass:
                target_scratch.append(burn_ass)
            burn_styles = ((sub_choice or {}).get("style") or title_profile, (title_profile,))
        elif is_clean and same_grid:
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
                       if values["plate"] and not subs.title_hidden(override) else None)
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
            if burn_ass is None:
                # Рисовать нечего (субтитры выключены, заголовок убран).
                filter_expr, staged = "", []
            else:
                filter_expr, staged = cutter.prepare_subtitle_burn(
                    burn_ass, folder, burn_styles[0], tag=tag_name,
                    extra_styles=burn_styles[1])
        except OSError as e:
            print(f"Could not stage subtitles for burning ({e}); using the raw path")
            escaped = burn_ass.replace("\\", "/").replace(":", "\\:")
            filter_expr = f"subtitles='{escaped}'"
            staged = []

        filter_chain = ",".join(part for part in (color_filter, filter_expr) if part)

        temp_out = os.path.join(folder, f"_tmp_burn_{uuid.uuid4().hex[:6]}_{os.path.basename(tf)}")
        if music:
            # Исходник — чистый мастер или копия до заголовка, музыки в них нет:
            # повторный прожиг не накладывает трек на трек, а снятый выбор
            # возвращает клипу его собственный звук.
            # Фрагмент звучит не дольше, чем выбрали, чем осталось от превью
            # после начала и чем осталось клипа после места вступления.
            offset = min(music["offset"], max(0.0, target_duration - 0.5))
            window = target_duration - offset
            if music["fragment"]:
                window = min(window, music["fragment"])
            if music["length"] > 0:
                window = min(window, music["length"] - music["start"])
            window = max(0.5, window)
        # Вставка — только вертикальному кадру: горизонтальная версия клипа
        # прожигается тем же запросом и остаётся как была.
        if footage and frame[1] > frame[0]:
            # Вставка идёт по кругу (-stream_loop): ролик на минуту покрывает
            # клип любой длины, а конец задаёт клип (vstack shortest, amix first).
            inputs = ["-i", src_video]
            if music:
                inputs += ["-i", music["path"]]
            index = len(inputs) // 2
            inputs += ["-stream_loop", "-1", "-i", footage["work"]]
            graph, mixed = footage_graph(
                frame, footage, index, color_filter, filter_expr, fps=frame_fps,
                music_chain=(_music_chain(1, music["start"], music["volume"], window, offset)
                             if music else None),
                clip_volume=music["clip_volume"] if music else 1.0)
            cmd = [
                FFMPEG, "-y", *inputs,
                "-filter_complex", graph,
                "-map", "[v]",
                *(["-map", "[a]", "-c:a", "aac", "-b:a", "192k"] if mixed
                  else ["-map", "0:a?", "-c:a", "copy"]),
                *encoder.title_burn_args(),
                "-movflags", "+faststart",
                temp_out
            ]
        elif music:
            graph = music_graph(filter_chain, music["start"], music["volume"],
                                music["clip_volume"], window, offset)
            cmd = [
                FFMPEG, "-y",
                "-i", src_video,
                "-i", music["path"],
                "-filter_complex", graph,
                "-map", "[v]", "-map", "[a]",
                *encoder.title_burn_args(),
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                temp_out
            ]
        else:
            cmd = [
                FFMPEG, "-y",
                "-i", src_video,
                "-vf", filter_chain or "null",
                *encoder.title_burn_args(),
                "-c:a", "copy",
                "-movflags", "+faststart",
                temp_out
            ]
        try:
            # cwd=folder: filter_expr ссылается на файлы короткими именами рядом
            # с ними, иначе двоеточие диска в пути ломает разбор фильтра.
            _run_render_ffmpeg(cmd, cwd=folder, stdout=subprocess.PIPE,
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
    try:
        if len(indexed_targets) > 1:
            with ThreadPoolExecutor(max_workers=len(indexed_targets)) as pool:
                list(pool.map(_burn_single_target, indexed_targets))
        elif indexed_targets:
            _burn_single_target(indexed_targets[0])
    except Exception:
        # Одна из целей могла уже встать под главное имя, а .ass переписан.
        # Возвращаем всё к активной версии: полупрожжённый клип хуже отказа.
        try:
            clip_versions.activate(folder, clean_base, was_active)
        except Exception as e:  # noqa: BLE001 — исходная ошибка важнее
            print(f"Could not roll back {clean_base} to {was_active}: {e}")
        raise
    finally:
        _drop_music(music)

    norm_title_style = subs.normalize_title_style(override, title_profile)
    _update_csv(folder, os.path.basename(target_file), new_title,
                title_style=norm_title_style, color_values=color_values)

    if composed:
        # .ass клипа — то, что теперь вшито в вертикаль: его берёт
        # перекадрирование, чтобы новый кадр получил то же оформление. Нечего
        # вшивать — файла нет, и перекадрирование оставит вертикаль чистой.
        canvas_v = tuple((words_doc.get("canvas") or {}).get("vertical")
                         or (subs.CANVAS_W, subs.CANVAS_H))
        try:
            duration_v = float(words_doc.get("duration") or 0) or clip_duration
            if not composed_ass(canvas_v, duration_v, ass_path) and os.path.exists(ass_path):
                os.remove(ass_path)
        except Exception as e:  # noqa: BLE001 — прожиг уже сделан
            print(f"Could not write the burned .ass for {clean_base}: {e}")

    # Прожиг не затирает прежний клип: результат — новая версия в истории.
    main = clip_versions.main_names(clean_base)
    burned = {os.path.basename(path) for path in targets}
    changed = ["ass"] + [role for role in ("horizontal", "vertical") if main[role] in burned]
    entry, history = clip_versions.add(folder, clean_base, "burn", changed, details={
        "music": {"track_id": music["track_id"]} if music else None,
        "footage": {"id": footage["id"]} if footage else None,
        # Подпись версии в полосе «Версии»: заголовок убран крестиком.
        "title_off": subs.title_hidden(override) or None,
        # Какие субтитры вшиты: стиль и положение или "off". По ним полоса
        # «Версии» подписывает версию, а вкладка восстанавливает ручки.
        "subtitles": (sub_choice or "off") if composed else None,
        "title_profile": title_profile if composed else None,
    }, prune=False)
    versions, active = clip_versions.public(history)

    result = {
        "ok": True,
        "title": new_title,
        "title_style": norm_title_style,
        "color_grade": color_values,
        "version_id": entry["id"],
        "active_version": active,
        "versions": versions,
        # Какой трек вшит — интерфейс помечает им клип.
        "music": {"track_id": music["track_id"]} if music else None,
        "footage": {"id": footage["id"]} if footage else None,
        "subtitles": (sub_choice or "off") if composed else None,
        "restorable": True,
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
        try:
            files, urls = clip_versions.upload_with_rollback(
                lambda: uploads.store_version(
                    job_id, paths, new_title,
                    publish_filename=os.path.basename(target_file),
                    publish_user_id=user.id,
                    before_commit=lambda ids: clip_versions.set_blob(
                        folder, clean_base, entry["id"], ids)),
                folder, clean_base, entry["id"], was_active)
        except OutputBudgetExceeded as exc:
            raise RerenderError(402, str(exc), error_type="storage") from exc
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
    published = (True if files is not None else
                 store.rename_clip(os.path.basename(folder), os.path.basename(target_file),
                                   new_title, user, files=files))
    if _service() and user is not None and not published:
        raise RuntimeError("Clip result disappeared before render publication")
    clip_versions.finish_add(folder, clean_base)
    clip_versions.finish_render_update(folder, clean_base)
    result["versions"], result["active_version"] = clip_versions.public(
        clip_versions.load(folder, clean_base))
    return result


def burn(item, user):
    """Burn one clip and release its crash-recovery lock on every exit."""
    try:
        return _burn(item, user)
    except Exception:
        clip_versions.abort_current_render_update()
        raise
    finally:
        clip_versions.release_current_render_update()


def restore_available(job_id, clip):
    """Whether the original version can be selected for this clip."""
    filename = clip.get("clip") or clip.get("vertical_file")
    if not isinstance(filename, str) or os.path.basename(filename) != filename:
        return False
    folder = os.path.join(OUTPUT_DIR, str(job_id))
    clean_base = clip_versions.clean_base_of(filename)
    history = clip_versions.load(folder, clean_base)
    if history:
        return (history.get("active") != "v1"
                and clip_versions.entry_of(history, "v1") is not None)
    # Older runs may still have the original pre-version restore snapshot.
    return os.path.isfile(os.path.join(folder, clean_base + ".restore.json"))


def restore(item, user):
    """Вернуть клип к исходнику — то есть сделать активной версию v1.

    Раньше это была отдельная точка возврата, снятая при первом прожиге. Теперь
    исходник — первая версия истории (см. clip_versions), и возврат к нему —
    обычное переключение версии. Маршрут остался ради уже открытых вкладок.
    """
    res = clip_versions.switch({**item, "version_id": "v1"}, user)
    res["restorable"] = False
    return res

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
            clip_versions.write_csv_rows(csv_path, fields, rows)
    except Exception as e:
        print(f"Warning: could not update clips.csv: {e}")


def attempt(item, user):
    """Один клип пакета: отказ — строка итога, а не падение всего пакета."""
    try:
        return burn(item, user)
    except RerenderError as exc:
        error, status, error_type = failures.describe(exc)["human"], exc.status, exc.error_type
    except Exception as exc:  # noqa: BLE001 — один клип не должен ронять остальные
        error, status, error_type = failures.describe(exc)["human"], 500, "error"
    return {"ok": False, "status": status, "error": error,
            "error_type": error_type,
            "clip_url": item.get("clip_url"), "title": item.get("new_title")}


def run_batch(items, user_id, render_id=None):
    """Задача очереди `render`: вся пачка одной задачей.

    Одна задача на пакет, а не по задаче на клип: кнопка «вшить все» иначе
    ставила бы в очередь двадцать задач разом и отодвигала всех остальных.
    """
    from jobs import render_requests, run_edit_claims

    # Redis AOF may still contain two-argument jobs from the previous release.
    # They have no durable claim and must not write after this migration.
    if render_id is None:
        from rq import get_current_job
        if get_current_job() is not None:
            raise RuntimeError("render_admission_not_committed")
    if render_id is not None and not render_requests.begin(render_id):
        # A duplicate RQ delivery must never encode over the first worker.
        return {}
    try:
        if render_id is not None:
            run_edit_claims.await_claims(render_id, items, user_id)
        user = render_owner(user_id)
        result = {"results": [attempt(item, user) for item in items]}
        if render_id is not None:
            render_requests.finish(render_id, result)
        return result
    except Exception:
        if render_id is not None:
            render_requests.fail(render_id)
        raise
    finally:
        if render_id is not None:
            run_edit_claims.release(render_id)
