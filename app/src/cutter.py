import subprocess
import argparse
import errno
import os
import traceback
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress

import csv
import json
import math

import encoder
import progress
import timings
import vertical
from config import FFMPEG, FFPROBE, OUTPUT_DIR, YT_DLP, yt_dlp_cmd, yt_dlp_cookies
from utils import get_output_dir, sanitize_filename, get_vod_title
import speech
from clip_contract import (POST_ROLL, PRE_ROLL, clip_version, final_window,
                           highlight_buffer_window, save_version)
import youtube_captions
# Aliased: create_clips takes a boolean parameter named `subtitles`, which would
# shadow the module inside the function body and turn every call into
# "'bool' object has no attribute ...". The alias keeps the public signature
# (pipeline.py and app.py pass subtitles=...) while leaving the module reachable.
import subtitles as subs

# --- Level 1 tuning constants -------------------------------------------------
PADDING = 0.3          # seconds of breathing room added to each boundary
SETUP_LEAD = 6         # lead-in before the chat reaction starts (chat reacts AFTER
                       # the punchline, so the setup sits just before the spike)
DEFAULT_NOISE_DB = -30  # fallback silence threshold if loudness can't be measured
MIN_CLIP_DURATION = 5.0  # threshold of the original short-window guard
MIN_SILENCE = 0.35     # min pause length (s) counted as a cut point
SILENCE_PROBE_TIMEOUT = 120  # audio-only probe of a bounded clip buffer
OUTPUT_PROBE_TIMEOUT = 15

# How far a sequential clip may run past max_duration when dynamic_duration is
# on, to land on the end of the sentence instead of cutting mid-word. Matches
# speech.snap_to_phrases' own max_extend, so ASR/caption-based boundaries never
# get clamped away right after being computed; the same cap also bounds the
# silence-fallback path (nearest detected silence, otherwise unbounded).
DYNAMIC_DURATION_MAX_EXTEND = 8.0

# Насколько шире целевого окна слушает Whisper (см. speech.get_speech_segments).
#
# Буфер намеренно шире клипа: в нём лежат pre-roll и post-roll, чтобы границам
# было куда двигаться. Но распознавать его целиком незачем — всё, что может
# понадобиться, лежит рядом с целевым окном:
#
#   * snap_to_phrases отодвигает границу максимум на max_extend = 8 с;
#   * PADDING добавляет ещё 0.3 с с каждой стороны;
#   * страховка «клип короче пяти секунд» может дотянуть конец до начала + 15,
#     но начало к тому моменту не раньше target_start − 8.3, так что и этот
#     случай остаётся внутри поля.
#
# Пятнадцать секунд покрывают всё перечисленное с запасом вдвое. Запас именно
# здесь, а не впритык: недобор поля не падает, а тихо портит границу клипа —
# фраза, начавшаяся до окна, придёт обрезанной, и клип начнётся с её середины.
ASR_WINDOW_MARGIN = 15.0


def parse_time(time_str):
    parts = time_str.split(':')
    if len(parts) == 3:
        seconds = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    elif len(parts) == 2:
        seconds = int(parts[0]) * 60 + int(parts[1])
    else:
        seconds = int(parts[0])
    return seconds


def format_time_int(seconds):
    h = int(seconds) // 3600
    m = (int(seconds) % 3600) // 60
    s = int(seconds) % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _verified_clip_duration(path):
    """Check that the final container has playable video and measure its length."""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            raise ValueError("missing or empty output")
        result = progress.run_cancellable(
            [FFPROBE, "-v", "error", "-show_entries",
             "stream=codec_type,codec_name,width,height,nb_frames,sample_rate,channels:"
             "stream_disposition=attached_pic:format=duration", "-of", "json",
             os.path.abspath(path)],
            check=True, capture_output=True, text=True, timeout=OUTPUT_PROBE_TIMEOUT,
        )
        data = json.loads(result.stdout)
        videos = (stream for stream in data["streams"] if stream["codec_type"] == "video"
                  and not stream.get("disposition", {}).get("attached_pic"))
        video = next(videos, {})
        duration = float(data["format"]["duration"])
        if (not video.get("codec_name") or video.get("codec_name") == "unknown"
                or min(video["width"], video["height"]) <= 0
                or video.get("nb_frames") == "0"
                or not math.isfinite(duration) or duration <= 0):
            raise ValueError("missing video or invalid duration")
        for stream in data["streams"]:
            if stream["codec_type"] == "audio" and (
                not stream.get("codec_name") or stream["codec_name"] == "unknown"
                or int(stream["sample_rate"]) <= 0 or stream["channels"] <= 0
            ):
                raise ValueError("invalid audio track")
    except InterruptedError:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Готовый клип повреждён или не содержит видео") from exc
    return duration


# Обе функции ниже читают ТОЛЬКО звук, поэтому обе просят у ffmpeg -vn.
#
# Без него ffmpeg честно раскодирует весь видеопоток буфера — он попадает в
# выход `-f null`, а значит его нужно декодировать, — и это не мелочь:
# замерено на 60 с 1080p 3.9 с против 0.6 с, на 4K 6.8 с против 0.7 с. Два
# вызова на клип, то есть около восьми выброшенных секунд на каждом клипе.
# Результат не меняется ни на знак: volumedetect и silencedetect — фильтры
# аудиоцепочки, видео они не видели и раньше.


def get_mean_volume(video_path):
    """Return the mean volume (dB) of the clip, or None. Used to adapt the
    silence threshold so pauses are found even under loud music/background."""
    cmd = [FFMPEG, "-i", video_path, "-vn", "-af", "volumedetect", "-f", "null", "-"]
    result = progress.run_cancellable(cmd, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace",
                                      timeout=SILENCE_PROBE_TIMEOUT)
    match = re.search(r"mean_volume:\s*(-?\d+\.?\d*) dB", result.stderr)
    return float(match.group(1)) if match else None


def get_silences(video_path, noise_db=DEFAULT_NOISE_DB, min_dur=MIN_SILENCE):
    cmd = [
        FFMPEG,
        "-i", video_path,
        "-vn",
        "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}",
        "-f", "null", "-"
    ]

    result = progress.run_cancellable(cmd, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace",
                                      timeout=SILENCE_PROBE_TIMEOUT)

    silences = []
    start_time = None
    for line in result.stderr.splitlines():
        if "silence_start" in line:
            match = re.search(r"silence_start: (-?\d+\.?\d*)", line)
            if match:
                start_time = float(match.group(1))
        elif "silence_end" in line:
            match = re.search(r"silence_end: (-?\d+\.?\d*)", line)
            if match and start_time is not None:
                end_time = float(match.group(1))
                # Cut at the middle of the silence so we never clip speech.
                silences.append((start_time + end_time) / 2)
                start_time = None

    return silences


def measure_silences(video_path):
    """Паузы в буфере: порог подбирается по его же громкости.

    Две половины держатся вместе, потому что средняя громкость больше нигде и
    не нужна — она существует ровно затем, чтобы задать порог тишины. Раздельно
    их вызывал только один call site, и там они всегда шли подряд.
    """
    mean_vol = get_mean_volume(video_path)
    if mean_vol is not None:
        noise_db = max(-45.0, min(-20.0, mean_vol - 6.0))
    else:
        noise_db = DEFAULT_NOISE_DB
    print(f"Mean volume: {mean_vol} dB -> silence threshold {noise_db:.0f} dB")

    silences = get_silences(video_path, noise_db=noise_db)
    print(f"Found {len(silences)} silences: {[round(s, 2) for s in silences]}")
    return silences


def _part_title(m):
    """Клип «подряд» с номером части: заголовок — «Часть N. Название видео»,
    из транскрипта он не выводится."""
    return m.get('mode') == 'sequential' and bool(m.get('part_number'))


def _normalize_moment(item):
    """Accept either a plain "0:09:45" string or an analyzer moment dict."""
    if isinstance(item, dict):
        event_sec = item.get('event_seconds')
        if event_sec is None:
            event_sec = parse_time(item['time'])
        return {
            'candidate_id': item.get('candidate_id', ''),
            'label': item.get('time') or format_time_int(event_sec),
            'event_sec': float(event_sec),
            'clip_start': item.get('clip_start'),
            'clip_end': item.get('clip_end'),
            'mode': item.get('mode', 'highlights'),
            'part_number': item.get('part_number', None),
            'chapter_title': item.get('chapter_title', None),
            'final_window': item.get('final_window'),
            'vod_duration': item.get('vod_duration'),
            # Дорезка задаёт имя файла сама: порядковый номер «1» в папке
            # готового прогона уже занят (план управления клипами, этап 5).
            'file_token': item.get('file_token'),
        }
    return {'candidate_id': '', 'label': item, 'event_sec': float(parse_time(item)), 'clip_start': None, 'clip_end': None, 'mode': 'highlights', 'part_number': None, 'chapter_title': None}


def _safe_sub_name(sub_path, tag=""):
    """A neutral filename for the subtitle file, used only while burning.

    A filter argument is torn apart by ffmpeg on ',' (filter separator) and ':'
    (option separator), and auto-titles routinely contain both — the title
    "Он ему поверил, и там от комментарии..." turned everything after the first
    comma into a filter name and failed with "Filter not found". Escaping this
    correctly needs two levels of ffmpeg quoting; copying the file to a name
    with nothing to escape does not.

    `tag` disambiguates the horizontal and vertical captions: both are staged
    side by side for the same ffmpeg pass, and without it the second would
    be copied over the first under the same neutral filename.
    """
    suffix = f"_{tag}" if tag else ""
    return f"_burn_subs{suffix}" + os.path.splitext(sub_path)[1].lower()


def _burn_font_name(tag="", index=0):
    # Второе и следующие начертания (курсив «Редакции») — со своим номером:
    # libass читает имя семейства из самого файла, имя на диске ему не важно.
    return f"_burn_font{'_' + tag if tag else ''}{'_' + str(index) if index else ''}.ttf"


def prepare_subtitle_burn(sub_path, output_dir, style_id, tag="", extra_styles=()):
    """Stage a subtitle file (and its font) under neutral, tag-suffixed names
    inside output_dir, and return (filter_expr, cleanup_paths).

    Public because the title re-burn in app.py needs exactly the same staging:
    without the font beside the .ass and `fontsdir=.`, libass falls back to
    whatever fontconfig offers (nothing, on Windows) and the same title comes
    out in a different face than the one the clip was cut with.

    `filter_expr` is a bare `ass=...:fontsdir=.` fragment, ready to drop into
    a `-vf` or `-filter_complex` argument run with cwd=output_dir. Raises
    OSError if the files can't be copied; callers decide whether that should
    cost the whole pass or just its captions.

    `extra_styles` — ещё профили, чьи шрифты нужны в этом же .ass: заголовок
    независим от субтитров (план 2026-10-07), и в одном прожиге встречаются
    шрифт стиля субтитров и шрифт профиля заголовка.
    """
    safe_sub = _safe_sub_name(sub_path, tag)
    safe_sub_path = os.path.join(output_dir, safe_sub)
    if os.path.abspath(sub_path) != os.path.abspath(safe_sub_path):
        shutil.copyfile(sub_path, safe_sub_path)
    cleanup = [safe_sub_path]

    style = subs.STYLES.get(style_id or subs.DEFAULT_STYLE_ID,
                            subs.STYLES[subs.DEFAULT_STYLE_ID])
    faces = list(subs.font_faces(style))
    for extra in extra_styles or ():
        if extra not in subs.STYLES:
            continue
        for face in subs.font_faces(subs.STYLES[extra]):
            if face not in faces:
                faces.append(face)
    filter_expr = f"ass={safe_sub}" if safe_sub.endswith(".ass") else f"subtitles={safe_sub}"
    if faces:
        font_dir = os.path.join(output_dir, "_fonts")
        os.makedirs(font_dir, exist_ok=True)
        for index, font_src in enumerate(faces):
            font_path = os.path.join(font_dir, _burn_font_name(tag, index))
            shutil.copyfile(font_src, font_path)
            cleanup.append(font_path)
        filter_expr += ":fontsdir=_fonts"
    else:
        print("  No suitable font found; libass will substitute one.")

    return filter_expr, cleanup


def _burn_clip_subtitles(clean_path, target_path, words, style_id, duration,
                         output_dir, tag, canvas=None, position_y=None, meta_args=None):
    """Вшить субтитры из слов клипа в видеофайл поверх чистого мастера.

    Возвращает (success: bool, error_message: str | None).
    """
    if not os.path.isfile(clean_path) or not words:
        return False, "нет исходного файла или слов"
    if canvas is None:
        try:
            geom = vertical.probe_geometry(clean_path)
            canvas = (geom.src_w, geom.src_h)
        except Exception:
            canvas = (1920, 1080) if tag.startswith("h") else (1080, 1920)
    try:
        ass_text, count = subs.build_ass(
            [{"words": words}], 0.0, duration,
            style_id=style_id, canvas=canvas, position_y=position_y
        )
    except Exception:
        # The error is copied into job history and the user-visible run log.
        return False, "Не удалось подготовить субтитры"
    if not ass_text or not count:
        return False, "нет линий субтитров для прожига"

    ass_path = os.path.join(output_dir, f"_burn_subs_{tag}.ass")
    try:
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(ass_text)
    except OSError:
        return False, "Не удалось создать временный файл субтитров"

    cleanup = [ass_path]
    try:
        filter_expr, font_cleanup = prepare_subtitle_burn(ass_path, output_dir, style_id, tag)
        cleanup.extend(font_cleanup)
        tmp_target = os.path.join(output_dir, f"_tmp_burn_{tag}.mp4")
        cleanup.append(tmp_target)
        cmd = [
            FFMPEG, "-y",
            "-i", clean_path,
            "-vf", filter_expr,
            *encoder.video_args(),
            "-c:a", "copy",
            "-movflags", "+faststart",
            *(meta_args or []),
            tmp_target
        ]
        res = _run_quiet(cmd, cwd=output_dir)
        if res.returncode == 0 and os.path.isfile(tmp_target) and os.path.getsize(tmp_target) > 0:
            os.replace(tmp_target, target_path)
            return True, None
        return False, "Не удалось вшить субтитры (FFmpeg)"
    except InterruptedError:
        raise
    except Exception:
        return False, "Не удалось вшить субтитры"
    finally:
        _cleanup_burn_assets(cleanup)


def link_or_copy(src, dst):
    """Тот же файл под вторым именем: жёсткая ссылка, а где её нельзя — копия.

    Главный файл клипа после нарезки — тот же чистый мастер (план 2026-10-07):
    ссылка не тратит второе место на те же байты. Прожиг потом ставит под
    главное имя новый файл через os.replace, и мастер остаётся нетронутым.
    """
    try:
        if os.path.lexists(dst):
            os.remove(dst)
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _cleanup_burn_assets(paths):
    for p in paths:
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
            parent = os.path.dirname(p)
            if os.path.basename(parent) == "_fonts" and os.path.exists(parent):
                try:
                    os.rmdir(parent)
                except OSError:
                    pass


# Разрешение — это потолок, а не рамка, в которую всё вгоняется.
# «1080p» значит «не больше 1920x1080», а не «ровно 1920x1080»: подписи на
# карточках так и обещают («исходное качество», «лёгкий файл»).
#
# Прежний scale=1920:1080 менял пропорции, потому что scale=w:h их не
# сохраняет. Измерено на синтетических кадрах: 4:3 1440x1080 растягивался до
# 1920x1080 (в 1.33 раза вширь), ultrawide 2560x1080 сплющивался туда же, а
# 720p-VOD апскейлился до 1080p — файл тяжелее, деталей не прибавилось.
# Заодно это ломало субтитры: .ass для горизонтального прожига верстается по
# геометрии буфера, и на 4:3 текст растягивался вместе с картинкой.
RESOLUTION_BOX = {"1080p": (1920, 1080), "720p": (1280, 720), "480p": (854, 480)}


def scale_filter(resolution):
    """Фильтр «вписать в рамку, не растягивая и не увеличивая», или None.

    Кавычки вокруг min(...) обязательны: внутри выражения есть запятая, без
    них парсер ffmpeg примет её за конец фильтра. force_divisible_by=2 держит
    стороны чётными — libx264 с yuv420p отвергает нечётные.
    """
    box = RESOLUTION_BOX.get(resolution)
    if not box:
        return None
    w, h = box
    return (f"scale=w='min({w},iw)':h='min({h},ih)'"
            f":force_original_aspect_ratio=decrease:force_divisible_by=2")


def metadata_args(text):
    """Аргументы -metadata с описанием для публикации — на каждый выход.

    Описание пишется прямо при кодировании. Раньше это был отдельный шаг после
    нарезки: перепаковка каждого из четырёх файлов клипа с +faststart, то есть
    ещё раз прочитать и записать ~265 МБ на клип. На bind-mount папки Windows
    это стоило 12.5 с на клип (62 с на прогон из пяти).

    Пишутся оба поля, description и comment: проводник Windows показывает
    comment, macOS и большинство плееров — description. Чистые мастера
    получают его тоже: повторный прожиг заголовка берёт мастер источником, а
    ffmpeg переносит глобальные метаданные из первого входа.
    """
    if not text:
        return []
    return ["-metadata", f"description={text}", "-metadata", f"comment={text}"]


def _build_trim_cmd(buffer_file, output_file, clip_start, clip_end, output_args=()):
    """Stream-copy trim for --copy mode: instant, but boundaries snap to
    keyframes. Every re-encoding path goes through build_multi_output_cmd."""
    return [
        FFMPEG, "-y",
        "-ss", f"{clip_start:.3f}", "-to", f"{clip_end:.3f}",
        "-i", buffer_file,
        "-c", "copy",
        *output_args,
        output_file,
    ]


# Метки горизонтальных выходов в общем графе прохода. Внутренние метки
# вертикальных ступеней короткие ([bg], [top], [v]...), эти с ними не совпадут.
WIDE_CLEAN_PAD = "pc_wclean"
WIDE_BURNED_PAD = "pc_wburned"


def build_wide_graph(resolution, burn_filter=None):
    """Граф горизонтальной версии от [0:v]: чистый мастер и, если просили,
    копия с субтитрами.

    Субтитры рисуются ДО масштабирования: .ass горизонтали сверстан по
    геометрии буфера (см. _wide_ в create_clips), и масштаб после них
    уменьшает картинку вместе с подписью.
    """
    scale = scale_filter(resolution) or "null"
    graph = f"[0:v]{scale}[{WIDE_CLEAN_PAD}]"
    if burn_filter:
        graph += f";[0:v]{burn_filter},{scale}[{WIDE_BURNED_PAD}]"
    return graph


def wide_companions(clean_path, burned_path, resolution, burn_filter=None):
    """Горизонтальные выходы клипа в виде, который принимает вертикаль
    (vertical.Companions), чтобы всё кодировалось одним проходом."""
    outputs = [(WIDE_CLEAN_PAD, clean_path, encoder.video_args())]
    if burn_filter:
        outputs.append((WIDE_BURNED_PAD, burned_path, encoder.burned_copy_args()))
    return vertical.Companions(build_wide_graph(resolution, burn_filter), outputs)


def _run_quiet(cmd, cwd=None):
    # Explicit UTF-8: ffmpeg echoes the clip path back, and titles carry
    # Cyrillic and emoji. Windows would otherwise decode that output as
    # cp1252, blow up in subprocess' reader thread and leave us with no
    # stderr to report when a pass actually fails.
    return progress.run_cancellable(cmd, cwd=cwd, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace")


def _render_wide(buffer_file, clean_path, burned_path, clip_start, clip_end, output_dir,
                 resolution, burn_filter=None, output_args=()):
    """Горизонталь отдельным проходом — когда вертикаль её с собой не взяла
    (вертикаль выключена, исходник уже вертикальный, общий проход упал).

    Чистый мастер и копия с субтитрами по-прежнему кодируются вместе. Если
    такой проход упал, повторяется без субтитров: клип должен выжить, даже
    если его подписи — нет. Возвращает, прожжены ли субтитры; если не вышел
    и чистый клип, поднимает CalledProcessError, как прежняя обрезка.
    """
    for burn in ((burn_filter, None) if burn_filter else (None,)):
        wide = wide_companions(clean_path, burned_path, resolution, burn)
        cmd = vertical.build_multi_output_cmd(
            os.path.basename(buffer_file), clip_start, clip_end, wide.graph,
            [(label, os.path.basename(path), args) for label, path, args in wide.outputs],
            output_args=output_args)
        with timings.track("encode"):
            result = _run_quiet(cmd, cwd=output_dir)
        if result.returncode == 0:
            return burn is not None
        tail = (result.stderr or "").strip().splitlines()[-3:]
        print(f"  Clip encode failed{' (with subtitles)' if burn else ''}: " + " | ".join(tail))
    raise subprocess.CalledProcessError(result.returncode, cmd, stderr=result.stderr)


def remove_buffer_leftovers(buffer_file):
    """Delete the downloaded buffer and everything yt-dlp left beside it.

    Removes `buffer_file` plus any name that starts with it: `.part` downloads
    and the per-format fragments (`...mp4.f303.mp4`) that stay behind when a
    download is interrupted. Returns how many files were removed.

    Prefix matching, deliberately not glob: stream titles become folder names,
    and a title like "[DELAY] 010 !betboom" makes glob read "[DELAY]" as a
    character class. The pattern then matched nothing, no error was raised, and
    every buffer (~90 MB per clip) silently stayed on disk.
    """
    folder = os.path.dirname(buffer_file)
    prefix = os.path.basename(buffer_file)
    if not prefix:
        return 0
    try:
        names = os.listdir(folder or ".")
    except OSError:
        return 0

    removed = 0
    for name in names:
        if not name.startswith(prefix):
            continue
        try:
            os.remove(os.path.join(folder, name))
            removed += 1
        except OSError:
            pass
    return removed


# Что в папке прогона — промежуточное, а не результат. Всё это создаётся по
# ходу дела и должно исчезать само:
#
#   buffer_*        скачанный кусок VOD и обломки yt-dlp рядом с ним (десятки МБ)
#   *_asr.wav       звук, извлечённый для распознавания
#   _wide_*.ass     субтитры, пересчитанные под горизонтальный кадр
#   _burn_subs*     копия субтитров под нейтральным именем для прожига
#   _sendcmd_*.txt  траектория рамки для вертикали
#   _burn_font*     копия шрифта рядом с субтитрами
#   _meta_*         перепаковка с описанием — остатки прогонов до 2026-09-27,
#                   теперь описание пишется при кодировании (metadata_args)
#   _ytinfo.json    JSON видео от yt-dlp для загрузки буферов (в нём подписанные ссылки)
#
# Ни одно из имён не может принадлежать клипу: клипы называются clip_N_...
_WORK_PREFIXES = ("buffer_", "_wide_", "_burn_subs", "_sendcmd_", "_burn_font", "_fonts",
                  "_meta_", "_ytinfo", "_tmp_burn_")
_WORK_SUFFIXES = ("_asr.wav",)


def sweep_work_files(output_dir):
    """Убирает промежуточные файлы из папки прогона. Возвращает (файлов, байт).

    Вызывается в конце прогона — любого, включая упавший и отменённый, — потому
    что именно там мусор и остаётся. У каждого файла есть свой `finally`, но
    `finally` не выполняется, когда процесс убит с клавиатуры, а это самый
    частый способ прервать долгую нарезку. Замерено на реальной папке: 280 МБ
    недокачанных буферов от прошлых прогонов.

    Заодно подбирает и то, что оставили ПРЕЖНИЕ прогоны в этой же папке: ждать
    от пользователя ручной уборки за нами — плохой план.
    """
    try:
        names = os.listdir(output_dir)
    except OSError:
        return 0, 0

    removed = bytes_freed = 0
    for name in names:
        if not (name.startswith(_WORK_PREFIXES) or name.endswith(_WORK_SUFFIXES)):
            continue
        path = os.path.join(output_dir, name)
        try:
            if os.path.isdir(path):
                size = sum(os.path.getsize(os.path.join(path, f)) for f in os.listdir(path) if os.path.isfile(os.path.join(path, f)))
                shutil.rmtree(path)
            else:
                size = os.path.getsize(path)
                os.remove(path)
        except OSError:
            continue
        removed += 1
        bytes_freed += size
    return removed, bytes_freed


def dub_asr_language(audio_language):
    """Язык распознавания для выбранной дорожки озвучки или None.

    Язык дубляжа известен заранее — подсказка надёжнее автоопределения по
    короткому буферу (музыка, крик). Только базовый код (en-US → en) и только
    из тех, что знает faster-whisper: незнакомый код уронил бы распознавание,
    а без подсказки язык определится сам.
    """
    if not audio_language:
        return None
    base = audio_language.split("-")[0].lower()
    try:
        from faster_whisper.tokenizer import _LANGUAGE_CODES
    except Exception:  # noqa: BLE001 — нет faster-whisper или поменялось устройство
        return None
    return base if base in _LANGUAGE_CODES else None


def _adopt_detected_language(effective_language, detected_lang, confidence=1.0):
    """Decide whether to start pinning an auto-detected language for the rest
    of the run.

    Only the FIRST confident detection sticks — later clips reuse it instead
    of re-running language ID on their own short, noisy buffer, which is both
    more reliable (one confident guess beats several risky ones) and cheaper
    (skips the language-ID pass entirely on the rest). A guess below
    speech.LANGUAGE_PIN_MIN serves only its own clip; the next clip votes
    again (5 s of speech gave ru at 0.31 — right, but not something to bet a
    whole run on). A user-supplied `--language` is never touched:
    `effective_language` starts equal to it, so this function only ever fires
    when it started out None.
    """
    if effective_language is None and detected_lang and confidence >= speech.LANGUAGE_PIN_MIN:
        return detected_lang
    return effective_language


def _target_window(m, event_sec, mode, max_duration, last_snapped_end_abs):
    """Куда целится клип до уточнения по ASR/тишине: (target_start_abs, target_end_abs).

    Для `sequential` результат зависит от границы ПРЕДЫДУЩЕГО клипа
    (`last_snapped_end_abs`), которая известна только после его обработки —
    эту ветку нельзя вызвать заранее, до того как предыдущий клип обработан.
    Для остальных режимов результат зависит только от `m` (event_sec,
    clip_start, clip_end уже лежат в timestamps), поэтому его можно посчитать
    заранее — на этом и держится prefetch следующего буфера в create_clips.

    Мутирует `m['clip_start']`/`m['clip_end']` в sequential-ветке, как и
    раньше; вызывать с `last_snapped_end_abs=None` для прогноза следующего
    клипа поэтому нельзя — только для реальной, текущей итерации.
    """
    locked = final_window(m, max_duration)
    if locked is not None:
        return locked['start'], locked['end']
    if mode == 'sequential':
        if last_snapped_end_abs is not None:
            dur = m['clip_end'] - m['clip_start'] if m['clip_start'] is not None else max_duration
            m['clip_start'] = last_snapped_end_abs
            m['clip_end'] = last_snapped_end_abs + dur
        return m['clip_start'], m['clip_end']
    if m['clip_start'] is not None and m['clip_end'] is not None:
        # Lead-in so the setup that caused the reaction is inside the clip.
        return max(0, m['clip_start'] - SETUP_LEAD), m['clip_end']
    return event_sec - 12, event_sec + 20


def _buffer_window(event_sec, target_start_abs, target_end_abs, max_duration, mode='highlights'):
    """Диапазон, который нужно скачать: шире целевого окна с запасом.

    В «подряд» окно клипа известно точно, и «событие» в его середине — лишь
    условность. Считать буфер от него, как в «хайлайтах», значило качать 160 с
    на 90-секундный клип, а соседние буферы перекрывались примерно на 70 с.
    Поэтому там буфер — ровно окно плюс запасы: SEQ_PRE_ROLL перед началом
    (распознаванию речи нужен разгон) и SEQ_POST_ROLL после конца (подгонке
    конца по фразе, которая уходит вперёд максимум на
    DYNAMIC_DURATION_MAX_EXTEND = 8 с).
    """
    if mode == 'sequential':
        # Целые секунды: --download-sections режет по ним (format_time_int), и
        # дробное начало сдвигало бы все буферные отсчёты на долю секунды.
        return (max(0, math.floor(target_start_abs - SEQ_PRE_ROLL)),
                math.ceil(target_end_abs + SEQ_POST_ROLL))
    return highlight_buffer_window(event_sec, target_start_abs, target_end_abs, max_duration,
                                   pre_roll=PRE_ROLL, post_roll=POST_ROLL)


SEQ_PRE_ROLL = 10
SEQ_POST_ROLL = 15


def _plan_buffer_windows(moments, first, last, first_start, max_duration, dynamic_duration):
    """{индекс: (начало, конец) буфера} для клипов first..last включительно.

    Клипы здесь ещё не обработаны, поэтому окно — прогноз. Для «хайлайтов»
    и зафиксированных правок он точный: окно зависит только от самого момента.
    В «подряд» клип начинается там, где кончился предыдущий, а конец
    предыдущего известен лишь после его обработки. Но известна вилка: конец
    клипа не раньше его запланированного конца (подгонка по фразе только
    продлевает) и не позже начала + max_duration (+ 8 с при динамической
    длительности, см. DYNAMIC_DURATION_MAX_EXTEND). Вилки накапливаются от
    клипа к клипу, и буфер берётся на всю вилку начала: при глубине 3 это не
    больше 24 с лишнего видео, а без динамической длительности — ноль.

    `first_start` — точное начало клипа `first` (граница предыдущего), либо
    None, если его ещё нет (первый клип прогона).

    Прогноз может и промахнуться — например, на последнем клипе видео. Это не
    ошибка: create_clips сверяет скачанное с настоящим окном и при промахе
    докачивает синхронно, как раньше.
    """
    windows = {}
    lo = hi = first_start
    cap_extra = DYNAMIC_DURATION_MAX_EXTEND if dynamic_duration else 0.0
    for j in range(first, min(last, len(moments) - 1) + 1):
        m = _normalize_moment(moments[j])
        mode = m.get('mode', 'highlights')
        locked = final_window(m, max_duration)
        if mode != 'sequential' or locked is not None:
            start, end = _target_window(dict(m), m['event_sec'], mode, max_duration, None)
            windows[j] = _buffer_window(m['event_sec'], start, end, max_duration, mode)
            lo = hi = end if locked is not None else None
            continue
        planned_start = m['clip_start'] if m['clip_start'] is not None else m['event_sec']
        dur = (m['clip_end'] - m['clip_start']) if m['clip_start'] is not None else max_duration
        if lo is None:
            lo = hi = planned_start
        windows[j] = _buffer_window(m['event_sec'], lo, hi + dur, max_duration, mode)
        # Вилка конца этого клипа = вилка начала следующего.
        lo, hi = lo + dur, hi + max(dur, max_duration + cap_extra)
    return windows


def _covers(have, need, eps=0.01):
    """Скачанный диапазон `have` целиком накрывает нужный `need`."""
    return have[0] <= need[0] + eps and have[1] >= need[1] - eps


# Сколько весит один буфер: полторы-две минуты видео в 1080p — это десятки
# мегабайт. Гигабайт — заведомо не он.
MAX_BUFFER_SIZE = "1G"
DOWNLOAD_SOCKET_TIMEOUT = 30


def _format_selector(max_h, audio_language=None):
    """Формат yt-dlp для буфера клипа.

    С `audio_language` впереди встают варианты с этой дорожкой озвучки, за
    ними — прежняя цепочка. Дорожки не оказалось (видео перезалили, язык
    убрали) — клип скачивается со звуком по умолчанию, то есть с оригиналом,
    а не падает.
    """
    fmt = (
        f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={max_h}]+bestaudio/"
        f"best[height<={max_h}][ext=mp4]/"
        f"best[height<={max_h}]/best"
    )
    if not audio_language:
        return fmt
    lang = f"[language={audio_language}]"
    return (
        f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]{lang}/"
        f"bestvideo[height<={max_h}]+bestaudio{lang}/" + fmt
    )


def _download_cmd(url, buffer_file, buffer_start_sec, buffer_end_sec, resolution="1080p",
                  info_json=None, audio_language=None):
    max_h = 1080
    if resolution == "720p":
        max_h = 720
    elif resolution == "480p":
        max_h = 480

    fmt = _format_selector(max_h, audio_language)

    # С готовым JSON видео yt-dlp не разбирает страницу YouTube заново: это
    # ~5 с на каждый буфер и лишние запросы к площадке, которая за частые
    # запросы отвечает 429 и «подтвердите, что вы не бот».
    source = ["--load-info-json", info_json] if info_json else [url]
    return yt_dlp_cmd(
        "--no-playlist",
        "--ffmpeg-location", FFMPEG,
        "--download-sections", f"*{format_time_int(buffer_start_sec)}-{format_time_int(buffer_end_sec)}",
        "-f", fmt,
        "--merge-output-format", "mp4",
        "--concurrent-fragments", "4",
        "--buffer-size", "16M",
        "--retries", "3",
        "--fragment-retries", "5",
        "--no-warnings",
        # Потолки на случай, когда по ссылке оказалось не то, чего мы ждали
        # (8.1 плана). Буфер клипа — это полторы-две минуты видео, то есть
        # десятки мегабайт; гигабайт здесь означает, что скачивается не наш
        # кусок, а что-то другое, и лучше оборвать это сразу, чем забить диск
        # и уронить вместе с ним все идущие прогоны.
        "--max-filesize", MAX_BUFFER_SIZE,
        # Ответа ждём не вечно: зависший сокет иначе держит слот воркера до
        # часового таймаута задачи.
        "--socket-timeout", str(DOWNLOAD_SOCKET_TIMEOUT),
        "-o", buffer_file,
        *source,
    )


def _stderr_tail(err, limit=15):
    """Что показать из stderr упавшей загрузки.

    Без строк прогресса ffmpeg (их сотни на буфер) и без «Input #0 from
    'https://…'»: там подписанная ссылка на поток, ей не место в журнале.
    """
    lines = [line for line in (err or "").replace("\r", "\n").splitlines()
             if line.strip() and not line.lstrip().startswith(("frame=", "size=", "Input #"))
             and "googlevideo.com" not in line]
    return re.sub(r"https?://\S+", "[media URL]", "\n".join(lines[-limit:]))


def _cut_local(path, buffer_file, buffer_start_sec, buffer_end_sec):
    """Буфер из уже подготовленного файла на диске, а не с площадки.

    С нуля — копированием потоков: начало файла и есть начало буфера. Со
    сдвига — перекодированием, иначе копия начиналась бы с ближайшего
    ключевого кадра, и все отсчёты в буфере уехали бы.
    """
    cmd = [FFMPEG, "-v", "error", "-y"]
    if buffer_start_sec > 0:
        cmd += ["-ss", f"{buffer_start_sec:.3f}", "-i", path,
                "-t", f"{buffer_end_sec - buffer_start_sec:.3f}",
                *encoder.intermediate_args(), "-c:a", "aac", buffer_file]
    else:
        cmd += ["-i", path, "-t", f"{buffer_end_sec:.3f}", "-c", "copy", buffer_file]
    subprocess.run(cmd, check=True, capture_output=True)


def _run_download(url, buffer_file, buffer_start_sec, buffer_end_sec, resolution="1080p",
                  info_json=None, audio_language=None, local_source=None, source_provider=None):
    """Скачивает один буфер: Popen + wait, поднимает исключение при ошибке.

    Вынесено из create_clips, чтобы им можно было пользоваться и синхронно
    (текущий клип), и из фоновых потоков предзагрузки (см. PREFETCH_DEPTH) —
    оба пути должны вести себя идентично.

    С `info_json` сначала пробуется загрузка по сохранённому JSON видео; если
    она упала не из-за отказа площадки (например, ссылки на поток протухли —
    они живут около 6 часов), делается одна попытка по обычной ссылке.

    С `local_source` площадка не трогается: буфер режется из этого файла
    (готовый Twitch Clip без субтитров Twitch, twitch_clip.prepare_clip_file).
    """
    if source_provider is not None:
        start, end = source_provider(buffer_start_sec, buffer_end_sec, buffer_file)
        start, end = float(start), float(end)
        if not (math.isfinite(start) and math.isfinite(end) and start < end):
            raise ValueError("Invalid bounds from source_provider")
        return start, end
    if local_source:
        _cut_local(local_source, buffer_file, buffer_start_sec, buffer_end_sec)
        return
    if info_json:
        try:
            _download_once(url, buffer_file, buffer_start_sec, buffer_end_sec,
                           resolution, info_json, audio_language)
            return
        except subprocess.CalledProcessError:
            progress.check_cancelled()
            print("  Загрузка по сохранённому JSON видео не удалась — пробую по ссылке.")
    try:
        _download_once(url, buffer_file, buffer_start_sec, buffer_end_sec, resolution, None,
                       audio_language)
    except subprocess.CalledProcessError as exc:
        # Kick's website VOD endpoint can outlive a broken yt-dlp page extractor.
        # Its validated metadata includes the HLS master; only Kick takes this
        # path, leaving Twitch and YouTube download semantics untouched.
        from utils import source_platform
        if source_platform(url) != "kick":
            raise
        from kick_vod import KickSourceError, metadata
        media = metadata(url, use_cache=False).get("source")
        if not media:
            raise KickSourceError("Kick не отдал видеопоток этой записи") from exc
        print("  Kick VOD extractor failed; retrying its HLS stream.")
        try:
            _download_once(media, buffer_file, buffer_start_sec, buffer_end_sec,
                           resolution, None, audio_language)
        except subprocess.CalledProcessError as fallback_exc:
            raise KickSourceError("Не удалось скачать фрагмент записи Kick") from fallback_exc


def _download_once(url, buffer_file, buffer_start_sec, buffer_end_sec, resolution, info_json,
                   audio_language=None):
    cmd_dl = _download_cmd(url, buffer_file, buffer_start_sec, buffer_end_sec,
                           resolution=resolution, info_json=info_json,
                           audio_language=audio_language)
    # stderr перехватывается, чтобы узнать причину отказа: блокировку YouTube
    # нельзя пережидать клип за клипом, её надо назвать человеку.
    proc_dl = progress.start_cancellable(
        cmd_dl, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace")
    try:
        _, err = proc_dl.communicate()
        ret_dl = proc_dl.returncode
        if ret_dl != 0:
            if progress.is_cancelled():
                raise InterruptedError("Cancelled by user")
            tail = _stderr_tail(err)
            if tail:
                print(tail)
            blocked = source_blocked_reason(err)
            if blocked:
                raise SourceBlocked(blocked)
            raise subprocess.CalledProcessError(ret_dl, cmd_dl, stderr=tail)
    finally:
        progress.cleanup_cancellable(proc_dl)
        progress.remove_active_process(proc_dl)


class SourceBlocked(RuntimeError):
    """Площадка отказала в доступе ко всему видео, а не к одному куску.

    Повторять загрузку для остальных клипов бессмысленно: каждая получит тот
    же отказ, а прогон закончится «готово» без единого клипа. Текст — для
    человека, он уходит на страницу прогона как есть (obs/failures.py).
    """


def source_blocked_reason(stderr):
    """Человеческая причина, если yt-dlp упал из-за отказа площадки, иначе None."""
    text = stderr or ""
    if "Sign in to confirm" not in text:
        return None
    has_cookies = yt_dlp_cookies() is not None
    if "not a bot" in text:
        if has_cookies:
            return ("YouTube не пускает сервер даже с cookies: похоже, они устарели. "
                    "Выгрузите cookies.txt из браузера заново.")
        return ("YouTube заблокировал загрузку с этого сервера («подтвердите, что вы "
                "не бот»). Нужен файл cookies.txt из браузера, где выполнен вход "
                "в YouTube, — см. PEAKCLIP_YTDLP_COOKIES.")
    if has_cookies:
        return "YouTube требует вход для этого видео, а cookies не подошли."
    return ("YouTube отдаёт это видео только после входа (например, возрастное "
            "ограничение). Нужен файл cookies.txt — см. PEAKCLIP_YTDLP_COOKIES.")


# Пока текущий клип уже скачан и обрабатывается (ASR — CPU, кодирование —
# CPU), скачивание СЛЕДУЮЩЕГО буфера (yt-dlp — сеть, ждёт I/O) может идти
# параллельно: эти два этапа не конкурируют за один и тот же ресурс. Именно
# поэтому конвейеризация загрузки — самая безопасная параллельность в этом
# файле: в отличие от двух одновременных проходов кодирования (два libx264 на
# одних и тех же ядрах дали всего 3%), здесь overlap реальный.
#
# Качается не один следующий буфер, а скользящее окно на PREFETCH_DEPTH
# клипов вперёд, по нескольку сразу: одно соединение с YouTube при
# --download-sections идёт примерно в 1.5 раза быстрее реального времени, и
# последовательная загрузка занимала 41% прогона «подряд».
#
# «Подряд» тоже качается заранее, хотя граница следующего клипа известна лишь
# после обработки текущего: окно берётся с запасом на вилку этой границы (см.
# _plan_buffer_windows), а промах добирается синхронной докачкой.
#
# PEAKCLIP_PREFETCH_DEPTH=0 возвращает строго последовательную загрузку.
PREFETCH_NEXT_BUFFER = True


def _prefetch_depth():
    try:
        return max(0, int(os.environ.get("PEAKCLIP_PREFETCH_DEPTH", "3")))
    except ValueError:
        return 3


class _Prefetcher:
    """Скользящая предзагрузка буферов на `depth` клипов вперёд.

    Буферы клипов i..i+depth ставятся в очередь по порядку (текущий — первым)
    и качаются в `depth` потоков. Контекстный менеджер: на выходе — в том
    числе по ошибке или отмене — ещё не начатые загрузки снимаются, а файлы
    невостребованных буферов удаляются.
    """

    def __init__(self, url, moments, output_dir, *, max_duration, dynamic_duration,
                 resolution, info_json, depth, audio_language=None, local_source=None):
        self.url, self.moments, self.output_dir = url, moments, output_dir
        self.audio_language, self.local_source = audio_language, local_source
        self.max_duration, self.dynamic_duration = max_duration, dynamic_duration
        self.resolution, self.info_json, self.depth = resolution, info_json, depth
        self.pool = ThreadPoolExecutor(max_workers=depth) if depth else None
        self.entries = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)
        for entry in self.entries.values():
            remove_buffer_leftovers(entry['buffer_file'])
        self.entries.clear()
        return False

    def buffer_path(self, j, suffix=""):
        label = _normalize_moment(self.moments[j])['label'].replace(':', '-')
        return os.path.join(self.output_dir, f"buffer_{j+1}_{label}{suffix}.mp4")

    def schedule(self, first, first_start):
        """Поставить в очередь буферы клипов first..first+depth, которых там ещё нет."""
        if self.pool is None or progress.is_cancelled():
            return
        windows = _plan_buffer_windows(self.moments, first, first + self.depth, first_start,
                                       self.max_duration, self.dynamic_duration)
        for j in sorted(windows):
            if j in self.entries:
                continue
            start, end = windows[j]
            path = self.buffer_path(j)
            if j > first:
                print(f"Prefetching buffer {j+1} {format_time_int(start)}-"
                      f"{format_time_int(end)} in the background...")
            future = self.pool.submit(_run_download, self.url, path, start, end,
                                      self.resolution, info_json=self.info_json,
                                      audio_language=self.audio_language,
                                      local_source=self.local_source)
            self.entries[j] = {'future': future, 'buffer_file': path, 'window': (start, end)}

    def take(self, i):
        """Запись о буфере клипа i (и снятие её с учёта) или None."""
        return self.entries.pop(i, None)

    def peek(self, i):
        """Запись о буфере клипа i, не снимая её с учёта, или None."""
        return self.entries.get(i)

    @staticmethod
    def discard(entry):
        """Буфер не пригодился: снять из очереди или удалить, когда докачается."""
        if not entry['future'].cancel():
            path = entry['buffer_file']
            entry['future'].add_done_callback(lambda _f: remove_buffer_leftovers(path))


def _asr_window(target_start_abs, target_end_abs, buffer_start_sec):
    """Окно распознавания речи в секундах буфера — одно для обоих путей."""
    target_start = max(0, target_start_abs - buffer_start_sec)
    target_end = target_end_abs - buffer_start_sec
    return (target_start - ASR_WINDOW_MARGIN, target_end + ASR_WINDOW_MARGIN)


class _AsrAhead:
    """Распознавание речи следующего клипа, пока кодируется текущий.

    Окно следующего клипа известно, как только определены границы текущего
    (у «подряд» оно начинается с его конца), а буфер к тому времени обычно
    уже скачан предзагрузкой. Распознавание идёт на тех же входных данных,
    что и в самом цикле, поэтому и результат тот же — цикл берёт его, только
    если ключ (буфер, окно, модель, язык, фильтр) совпал в точности, иначе
    распознаёт сам, как раньше.

    Кодирование занимает чип NVENC, распознавание — вычислительные блоки
    той же карты. Замерено на клипе 90 с 720p60: распознавание буфера 115 с
    идёт 3.6 с отдельно и 4.1 с под рендером, рендер под ним — 53.5 с против
    51.8 с. На критическом пути остаётся распознавание первого клипа.
    """

    def __init__(self, enabled):
        self.pool = ThreadPoolExecutor(max_workers=1) if enabled else None
        self.pending = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)
        return False

    def submit(self, key, entry, asr_model, audio_filter):
        if self.pool is None or progress.is_cancelled():
            return
        buffer_file, window, _model, language, _filter = key

        def run():
            entry['future'].result()   # буфер докачан (или его ошибка — здесь же)
            return speech.get_speech_segments(buffer_file, asr_model, language,
                                              speech.build_audio_filter(audio_filter),
                                              window=window, with_confidence=True)

        print(f"Recognising speech of the next clip in the background "
              f"({os.path.basename(buffer_file)}, window {window[0]:.1f}-{window[1]:.1f}s)...")
        self.pending = (key, self.pool.submit(run))

    def take(self, key):
        """Результат, посчитанный заранее ровно для `key`, или None.

        Не совпавший дожидается конца: два распознавания на одной модели
        одновременно не запускаются. Упавший тоже даёт None — цикл
        распознает сам и, если дело в буфере, упадёт на своей ошибке.
        """
        pending, self.pending = self.pending, None
        if pending is None:
            return None
        pending_key, future = pending
        try:
            result = future.result()
        except InterruptedError:
            raise
        except Exception as e:
            print(f"  Background speech recognition failed ({e}); recognising again.")
            return None
        if pending_key != key:
            print("  Background speech recognition was for another window; recognising again.")
            return None
        return result


def _provider_skip(moment, reason, requested, available, candidate_window=None):
    print(f"Skipping clip: {reason}")
    return {"status": "skipped", "reason": reason, "candidate_id": moment['candidate_id'],
            "event_time": moment['label'], "requested_window": dict(zip(("start", "end"), requested)),
            "buffer_window": dict(zip(("start", "end"), available)),
            "candidate_window": (dict(zip(("start", "end"), candidate_window))
                                 if candidate_window is not None else None)}


def create_clips(url, timestamps, max_duration=45, output_dir=None, re_encode=True,
                 use_asr=True, asr_model="large-v3-turbo", language=None,
                 subtitles=True, burn_subs=False, auto_title=True,
                 vertical_mode="off", subtitle_style=None,
                 audio_filter="clean", resolution="1080p",
                 dynamic_duration=False, neutral_filenames=False, on_clip=None,
                 description="", used_titles=None, write_index=True, audio_language=None,
                 local_source=None, *, source_provider=None, source_metadata=None,
                 min_stream_clip_seconds=None):
    """Cut clips. A provider writes dest and returns source bounds in seconds.

    Provider calls can pass url=None and metadata with title, platform, and
    broadcast_id. They return successful clip records and explicit skipped
    records in input order. Only successful clips reach on_clip and clips.csv.
    """
    from_provider = source_provider is not None
    if from_provider and local_source is not None:
        raise ValueError("Choose local_source or source_provider")
    if from_provider:
        if min_stream_clip_seconds is None:
            min_stream_clip_seconds = os.environ.get("PEAKCLIP_MIN_STREAM_CLIP_SECONDS", "15")
        min_stream_clip_seconds = float(min_stream_clip_seconds)
        if not math.isfinite(min_stream_clip_seconds) or min_stream_clip_seconds <= 0:
            raise ValueError("min_stream_clip_seconds must be positive and finite")
        min_stream_clip_seconds = min(min_stream_clip_seconds, max_duration)
    metadata = dict(source_metadata or {}) if from_provider else None
    version_source = {"source_metadata": metadata} if from_provider else {}
    # Validate every explicit window before downloads or partial output. Copy
    # mode seeks to keyframes and cannot honour the final-window contract.
    for item in timestamps:
        locked = final_window(_normalize_moment(item), max_duration)
        if locked is not None and not re_encode:
            raise ValueError("Final windows require re_encode=True for frame-accurate cuts")
    yt_dlp = YT_DLP
    if not from_provider and not os.path.exists(yt_dlp):
        print(f"yt-dlp.exe not found at {yt_dlp}")
        return

    if output_dir is None:
        if from_provider:
            broadcast_id = sanitize_filename(str(metadata.get("broadcast_id") or "stream"))[:80]
            output_dir = os.path.join(OUTPUT_DIR, f"live_{broadcast_id}")
            os.makedirs(output_dir, exist_ok=True)
        else:
            output_dir = get_output_dir(url)

    # Sequential clips are chronological pieces of ONE video, so its own
    # YouTube captions (one request, whole video) cover every clip's
    # boundary-snapping need at once — cheaper and just as accurate as
    # running faster-whisper on each clip's buffer separately, which is what
    # would otherwise happen per clip below. Only sequential moments carry
    # this mode (see get_sequential_moments), and that mode only exists for
    # YouTube URLs (see pipeline.py), so no platform check is needed here.
    #
    # Тот же запрос отдаёт полный JSON видео, и он сохраняется: буферы потом
    # качаются по нему (--load-info-json), не разбирая страницу заново.
    youtube_segments = None
    captions_language = None
    info_json = None
    if not from_provider and timestamps and _normalize_moment(timestamps[0]).get('mode') == 'sequential':
        with timings.track("captions"):
            info_path = os.path.join(output_dir, "_ytinfo.json")
            info = youtube_captions.fetch_info(url, save_to=info_path)
            if info is not None:
                info_json = info_path
            # Субтитры YouTube написаны под речь оригинала: с дубляжом они на
            # другом языке и по таймингам расходятся с звуком клипа (фразы
            # дубляжа длиннее или короче). Тогда речь распознаётся по звуку
            # самого буфера — текст и границы фраз совпадут с дубляжом.
            if info is not None and not audio_language:
                captions, captions_language = youtube_captions.fetch_captions(
                    url, language, info=info, info_path=info_path)
            else:
                captions = []
                if audio_language:
                    print(f"Озвучка {audio_language}: субтитры YouTube не подходят, "
                          "распознаю речь по звуку клипа.")
        youtube_segments = captions or None

    asr_on = use_asr and speech.is_available() and youtube_segments is None
    if use_asr and not asr_on and youtube_segments is None:
        print("Note: faster-whisper not installed -> silence-based boundaries, "
              "no subtitles, no auto-titles.\n"
              "      Install with:  py -m pip install faster-whisper")

    clip_records = []
    results = [] if from_provider else clip_records
    # Названия, которые уже есть в наборе: дорезка не должна повторять
    # названия клипов своего прогона.
    session_titles = list(used_titles or [])

    # Pinned across the loop once ASR detects it for the first clip (see
    # _adopt_detected_language). Stays as the user's own --language if given.
    # Субтитры YouTube выбраны на языке речи — он и есть язык прогона.
    effective_language = language or (captions_language if youtube_segments else None)
    if effective_language and not language:
        print(f"Язык речи: {effective_language} (по субтитрам YouTube).")
    dub_language = None if language else dub_asr_language(audio_language)
    if dub_language:
        effective_language = dub_language
        print(f"Язык речи: {effective_language} (по выбранной озвучке).")

    # Checked ONCE per run, not per clip: an unreachable Ollama used to cost
    # a silent ~4s timeout on every single clip (40s of dead time on a
    # 10-clip run). See speech.check_llm_backend / title_engine.check_llm_backend.
    #
    # Модель нужна только заголовкам из транскрипта. У «подряд» заголовок —
    # «Часть N. Название видео», модель не вызывается вовсе, а прогрев стоил
    # там 27 с чистого ожидания. Где она нужна, прогрев идёт фоном, под
    # загрузкой первого буфера и распознаванием его речи, а ждут его только у
    # первого заголовка.
    if asr_on:
        # Под загрузкой первого буфера (см. speech.preload); первый клип,
        # если дойдёт до распознавания раньше, дождётся её, а не начнёт вторую.
        threading.Thread(target=speech.preload, args=(asr_model,), daemon=True).start()

    llm_available = False
    llm_warmup = None
    if auto_title and asr_on and not all(_part_title(_normalize_moment(x)) for x in timestamps):
        warmup_pool = ThreadPoolExecutor(max_workers=1)
        llm_warmup = warmup_pool.submit(speech.check_llm_backend)
        warmup_pool.shutdown(wait=False)

    last_snapped_end_abs = None
    # Первая ошибка клипа, не похожая на сбой ffmpeg: см. except в цикле.
    first_error = None

    prefetcher = _Prefetcher(
        url, timestamps, output_dir, max_duration=max_duration,
        dynamic_duration=dynamic_duration, resolution=resolution, info_json=info_json,
        depth=_prefetch_depth() if PREFETCH_NEXT_BUFFER and not from_provider else 0,
        audio_language=audio_language,
        local_source=local_source)

    with prefetcher, _AsrAhead(asr_on and prefetcher.depth > 0) as asr_ahead:
        for i, moment in enumerate(timestamps):
            progress.check_cancelled()
            m = _normalize_moment(moment)
            t = m['label']
            event_sec = m['event_sec']
            mode = m.get('mode', 'highlights')

            # --- Level 2: target window = the measured chat reaction span ---
            target_start_abs, target_end_abs = _target_window(
                m, event_sec, mode, max_duration, last_snapped_end_abs)

            # Buffer must cover the whole target window plus room to extend outward.
            buffer_start_sec, buffer_end_sec = _buffer_window(
                event_sec, target_start_abs, target_end_abs, max_duration, mode)

            if from_provider:
                target_start_abs = max(0, target_start_abs)
            requested = (target_start_abs, target_end_abs)

            # Начало этого клипа теперь известно точно — от него прогноз окон
            # для следующих. Текущий клип встаёт в очередь первым.
            prefetcher.schedule(i, target_start_abs if mode == 'sequential' else None)

            buffer_file = prefetcher.buffer_path(i)
            file_token = (m.get('file_token')
                          or (sanitize_filename(m['candidate_id'])[:20]
                              if neutral_filenames and m['candidate_id'] else str(i + 1)))
            base_name = f"clip_{file_token}_{t.replace(':', '-')}"  # title may be appended later
            locked = final_window(m, max_duration)
            if locked is not None:
                # Different edits must not overwrite the legacy/original clip.
                edit_id = clip_version(
                    m, url, {k: locked[k] for k in ('start', 'end')},
                    {k: locked[k] for k in ('start', 'end')},
                    boundary_source=locked['source'],
                    settings={'resolution': resolution, 'vertical_mode': vertical_mode,
                              'asr_model': asr_model, 'language': language,
                              'use_asr': use_asr, 'audio_filter': audio_filter,
                              'subtitles': subtitles, 'burn_subs': burn_subs,
                              'subtitle_style': subtitle_style, 'auto_title': auto_title,
                              # Только при дубляже: у прежних клипов id версии не меняется.
                              **({'audio_language': audio_language} if audio_language else {})},
                    **version_source)['version_id']
                base_name += f"_v{edit_id}"

            progress.set_cutting(i + 1, len(timestamps), t,
                                 "собираю буфер" if from_provider else "скачиваю фрагмент")
            print(f"\n--- Processing Clip {i+1} for event at {t} ---")

            # Копии субтитров и шрифтов под нейтральными именами для прожига.
            burn_assets = []
            pending_outputs = ()
            try:
                # Замеряется ожидание, а не работа: у предзагруженного буфера
                # скачивание уже прошло фоном под обработкой прошлого клипа, и
                # здесь остаётся только его остаток. Именно это и есть цена
                # загрузки для прогона — см. timings.
                with timings.track("download"):
                    ready = prefetcher.take(i)
                    if ready is not None and _covers(ready['window'],
                                                     (buffer_start_sec, buffer_end_sec)):
                        if not ready['future'].done():
                            print(f"Waiting for buffer {format_time_int(ready['window'][0])}-"
                                  f"{format_time_int(ready['window'][1])} "
                                  f"(queued in the background)...")
                        # Упавшая фоновая загрузка поднимает свою ошибку здесь,
                        # на своём клипе, — ровно как упала бы синхронная.
                        ready['future'].result()
                        buffer_file = ready['buffer_file']
                        buffer_start_sec, buffer_end_sec = ready['window']
                        print(f"Using prefetched buffer {format_time_int(buffer_start_sec)}-"
                              f"{format_time_int(buffer_end_sec)} "
                              f"-> {os.path.basename(buffer_file)}")
                    else:
                        if ready is not None:
                            # Прогноз промахнулся (граница прошлого клипа ушла
                            # дальше вилки). Страховка, не штатный путь.
                            print(f"Prefetched buffer {format_time_int(ready['window'][0])}-"
                                  f"{format_time_int(ready['window'][1])} misses the clip "
                                  f"window, downloading it again.")
                            prefetcher.discard(ready)
                            buffer_file = prefetcher.buffer_path(i, "_retry")
                        if from_provider:
                            print(f"Assembling buffer {format_time_int(buffer_start_sec)} "
                                  f"to {format_time_int(buffer_end_sec)}...")
                            buffer_start_sec, buffer_end_sec = _run_download(
                                url, buffer_file, buffer_start_sec, buffer_end_sec,
                                source_provider=source_provider,
                            )
                        else:
                            print(f"Downloading buffer {format_time_int(buffer_start_sec)} "
                                  f"to {format_time_int(buffer_end_sec)}...")
                            _run_download(url, buffer_file, buffer_start_sec, buffer_end_sec,
                                          resolution=resolution, info_json=info_json,
                                          audio_language=audio_language,
                                          local_source=local_source)

                progress.check_cancelled()
                if from_provider and not buffer_start_sec <= event_sec < buffer_end_sec:
                    results.append(_provider_skip(m, "event_outside_window", requested,
                                                  (buffer_start_sec, buffer_end_sec)))
                    continue

                progress.set_cut_step("ищу границы")

                # Everything below is buffer-relative.
                relative_event = event_sec - buffer_start_sec
                target_start = max(0, target_start_abs - buffer_start_sec)
                target_end = target_end_abs - buffer_start_sec
                if from_provider:
                    buffer_duration = buffer_end_sec - buffer_start_sec
                    target_start = min(buffer_duration, target_start)
                    target_end = min(buffer_duration, max(0.0, target_end))
                print(f"Chat-reaction target: {target_start:.1f}s -> {target_end:.1f}s "
                      f"(event at {relative_event:.1f}s)")

                clip_start, clip_end = target_start, target_end
                source = "chat span"

                # --- Level 3: snap to phrase boundaries so we never cut mid-sentence ---
                from_captions = youtube_segments is not None
                detected_conf = 0.0
                if from_captions:
                    segments = youtube_captions.slice_to_window(
                        youtube_segments, buffer_start_sec, buffer_end_sec)
                    detected_lang = None
                elif not asr_on:
                    segments, detected_lang = [], None
                else:
                    if from_provider:
                        window = (max(0.0, target_start - ASR_WINDOW_MARGIN),
                                  min(buffer_duration, target_end + ASR_WINDOW_MARGIN))
                    else:
                        window = _asr_window(target_start_abs, target_end_abs, buffer_start_sec)
                    with timings.track("asr"):
                        # Засчитывается ожидание: фоновое распознавание шло
                        # под кодированием прошлого клипа.
                        ahead = asr_ahead.take((buffer_file, window, asr_model,
                                                effective_language, audio_filter))
                        if ahead is not None:
                            segments, detected_lang, detected_conf = ahead
                            print(f"Speech recognised in the background ({len(segments)} phrases).")
                        else:
                            segments, detected_lang, detected_conf = speech.get_speech_segments(
                                buffer_file, asr_model, effective_language,
                                speech.build_audio_filter(audio_filter), window=window,
                                with_confidence=True)
                was_unset = effective_language is None
                effective_language = _adopt_detected_language(effective_language, detected_lang,
                                                               detected_conf)
                if was_unset and effective_language:
                    print(f"Язык речи: {effective_language} (уверенность {detected_conf:.2f}) — "
                          f"закреплён на весь прогон.")
                elif was_unset and detected_lang:
                    print(f"Язык речи этого клипа: {detected_lang} (уверенность "
                          f"{detected_conf:.2f}) — мало, на следующем клипе определю заново.")
                clip_language = effective_language or detected_lang
                if locked is not None:
                    source = locked['source']
                elif segments:
                    if mode == 'sequential':
                        _, clip_end = speech.snap_to_phrases(segments, target_start, target_end)
                    else:
                        clip_start, clip_end = speech.snap_to_phrases(segments, target_start, target_end)
                    source = (f"chat span + YouTube captions ({len(segments)} cues)" if from_captions
                             else f"chat span + ASR ({len(segments)} phrases)")
                else:
                    # Fallback: nearest natural pauses around the target window.
                    #
                    # Паузы считаются ЗДЕСЬ, а не заранее: при работающем ASR
                    # границы берутся из фраз, и до этой ветки дело не доходит
                    # вовсе — а это дефолт. Прежний безусловный расчёт гонял по
                    # звуку буфера два лишних прохода ffmpeg на каждом клипе и
                    # выбрасывал их результат целиком.
                    with timings.track("silences"):
                        silences = measure_silences(buffer_file)
                    if mode != 'sequential':
                        before = [s for s in silences if s <= target_start]
                        if before:
                            clip_start = before[-1]
                    after = [s for s in silences if s >= target_end]
                    if after:
                        clip_end = after[0]
                    if silences:
                        source = "chat span + silence"

                print(f"Boundaries from: {source}")

                # Breathing room so word onsets/tails aren't clipped.
                if locked is None and mode != 'sequential':
                    clip_start = max(0, clip_start - PADDING)
                    clip_end = clip_end + PADDING

                # Guard rails: cap length, and avoid absurdly short clips.
                if locked is None and clip_end - clip_start > max_duration:
                    if mode == 'sequential':
                        if dynamic_duration:
                            # snap_to_phrases already stopped at the end of the
                            # sentence (or the silence-fallback below found the
                            # nearest pause) — clamping straight back to
                            # max_duration here would throw that away and cut
                            # mid-phrase anyway, defeating the whole point of
                            # having found the boundary in the first place.
                            # Still capped, so a stray far-off silence can't
                            # blow a clip up unboundedly.
                            clip_end = min(clip_end, clip_start + max_duration + DYNAMIC_DURATION_MAX_EXTEND)
                        else:
                            clip_end = clip_start + max_duration
                    else:
                        # Долгий всплеск чата растягивает окно на минуту и больше.
                        # Раньше хвост просто отрубался по max_duration, а событие часто
                        # лежит во второй половине окна — клип уезжал в раскачку, сам
                        # момент и вся речь вокруг него в кадр не попадали (у клипа с
                        # окном 10-91 с и событием на 61 с оставалось 10-45 с, то есть
                        # без события вовсе). Держим событие в кадре с небольшой
                        # раскачкой перед ним.
                        lead = min(SETUP_LEAD, max_duration / 3.0)
                        latest_start = clip_end - max_duration
                        clip_start = min(max(relative_event - lead, clip_start), latest_start)
                        clip_end = clip_start + max_duration
                if not from_provider and locked is None and clip_end - clip_start < MIN_CLIP_DURATION:
                    clip_end = clip_start + min(15, max_duration)

                if from_provider:
                    # Whole HLS segments can start before the session origin.
                    clip_start = max(0.0, -buffer_start_sec, min(clip_start, buffer_duration))
                    clip_end = max(clip_start, min(clip_end, buffer_duration))
                    reason = None
                    if not clip_start <= relative_event < clip_end:
                        reason = "event_outside_window"
                    elif clip_end - clip_start < min_stream_clip_seconds - 1e-6:
                        reason = "window_too_short"
                    if reason:
                        results.append(_provider_skip(
                            m, reason, requested, (buffer_start_sec, buffer_end_sec),
                            (buffer_start_sec + clip_start, buffer_start_sec + clip_end)))
                        continue

                # Границы этого клипа окончательны, значит, известно и окно
                # следующего: его речь распознаётся, пока этот кодируется.
                if asr_on and i + 1 < len(timestamps):
                    nxt = _normalize_moment(timestamps[i + 1])
                    nxt_mode = nxt.get('mode', 'highlights')
                    nxt_start, nxt_end = _target_window(nxt, nxt['event_sec'], nxt_mode,
                                                        max_duration, buffer_start_sec + clip_end)
                    entry = prefetcher.peek(i + 1)
                    if entry is not None and _covers(entry['window'], _buffer_window(
                            nxt['event_sec'], nxt_start, nxt_end, max_duration, nxt_mode)):
                        asr_ahead.submit(
                            (entry['buffer_file'],
                             _asr_window(nxt_start, nxt_end, entry['window'][0]),
                             asr_model, effective_language, audio_filter),
                            entry, asr_model, audio_filter)

                # --- D3: title from contextual engine (chat + ASR transcript) ---
                title = None
                if _part_title(m):
                    vod_title = (metadata.get("title") if from_provider else get_vod_title(url)) or "Video"
                    title = f"Часть {m['part_number']}. {vod_title}"
                elif auto_title:
                    if llm_warmup is not None:
                        # Засчитывается только ожидание: остальное прогрев
                        # отработал фоном.
                        with timings.track("llm_warmup"):
                            llm_available = llm_warmup.result()
                        llm_warmup = None
                    punchline = min(max(target_start + SETUP_LEAD, clip_start), clip_end)
                    chat_msgs = m.get("chat_messages") if isinstance(m, dict) else None
                    clip_segments = [s for s in (segments or []) if s.get("end", 0) >= clip_start and s.get("start", 0) <= clip_end]
                    with timings.track("title"):
                        title = speech.pick_title(clip_segments or segments, punchline,
                                                  chat_messages=chat_msgs,
                                                  vod_title=(metadata.get("title") if from_provider
                                                             else get_vod_title(url)),
                                                  used_titles=session_titles,
                                                  llm_available=llm_available,
                                                  language=clip_language)
                    if not title and m.get('chapter_title'):
                        title = m['chapter_title']
                    if title:
                        session_titles.append(title)
                        print(f"Auto title: {title}")
                elif m.get('chapter_title'):
                    title = m['chapter_title']

                safe_title = sanitize_filename(title)[:100].rstrip(" .") if title else ""
                if safe_title:
                    base_name = f"{base_name}_{safe_title}"
                output_file = os.path.join(output_dir, f"{base_name}.mp4")

                # --- Субтитры: слова клипа, а не вшитый текст (план 2026-10-07) ---
                # Клип рендерится чистым. Субтитры — правка окна клипа, как
                # заголовок и музыка: стиль и положение выбираются после
                # нарезки, предпросмотр рисует их поверх чистого видео (libass
                # в браузере), а вшиваются они прожигом вместе с остальным
                # оформлением (jobs/rerender.burn). Для этого слова клипа
                # сохраняются в words.json — ниже, когда известны геометрия
                # обеих версий и якорь раскладки «вебка + экран».
                #
                # Слова и .ass сохраняются для последующего редактирования;
                # burn_subs отдельно оформляет копии чистых мастеров.
                speech_known = bool(subtitles) and (from_captions or asr_on)
                clip_word_list = (subs.clip_words(segments, clip_start, clip_end)
                                  if speech_known else [])
                sub_count = 0
                if clip_word_list:
                    _ass_text, sub_count = subs.build_ass(segments, clip_start, clip_end,
                                                          style_id=subtitle_style)
                    print(f"Subtitles: {sub_count} lines ready for the clip window")
                words_path = os.path.join(output_dir, f"{base_name}.words.json")

                want_vertical = vertical_mode != "off"

                # Геометрия буфера и есть геометрия кадрирования вертикали:
                # обрезка не масштабирует.
                buf_geom = None
                if want_vertical:
                    try:
                        buf_geom = vertical.probe_geometry(buffer_file)
                    except RuntimeError as e:
                        print(f"  Could not read buffer geometry ({e}).")

                clean_output_file = os.path.splitext(output_file)[0] + ".clean.mp4"
                vert_out = vertical.vertical_path(output_file)
                clean_v_file = os.path.splitext(vert_out)[0] + ".clean.mp4"
                meta_args = metadata_args(description)
                ass_path = os.path.join(output_dir, f"{base_name}.ass")
                pending_outputs = tuple(path for path in (output_file, clean_output_file, words_path,
                                                           vert_out, clean_v_file, ass_path)
                                        if not os.path.exists(path))

                # Чистые мастера горизонтали и вертикали кодируются одним
                # проходом ffmpeg (vertical.build_multi_output_cmd): горизонталь
                # едет в первой попытке вертикали. Копий с субтитрами больше
                # нет — у NVENC вдвое меньше выходов, а он и был потолком
                # (раздел 2 оптимизации, 2026-09-27).
                vertical_file, vertical_used, vertical_conf = "", "", 0.0
                vertical_template, vertical_reason = "", ""
                report = None
                wide_done = False
                try:
                    if want_vertical:
                        progress.set_cut_step("собираю клип и вертикаль" if re_encode
                                              else "собираю вертикаль")
                        print(f"Rendering clip + vertical 9:16 version [{vertical_mode}]: "
                              f"start={clip_start:.2f}s end={clip_end:.2f}s "
                              f"duration={clip_end - clip_start:.2f}s")
                        # Интервалы идут относительно готового клипа. Полсекунды
                        # контекста сохраняют начало/конец слова у границы ASR,
                        # а полностью тихие окна Light-ASD сможет не считать.
                        speech_intervals = None
                        if segments is not None:
                            speech_intervals = []
                            for seg in segments:
                                lo = max(clip_start, float(seg.get("start", 0.0)))
                                hi = min(clip_end, float(seg.get("end", 0.0)))
                                if hi > lo:
                                    speech_intervals.append((
                                        max(0.0, lo - clip_start - 0.5),
                                        min(clip_end - clip_start,
                                            hi - clip_start + 0.5)))
                        focus_time = max(
                            0.0, min(clip_end - clip_start,
                                     relative_event - clip_start))
                        report = vertical.render_vertical_from_source(
                            buffer_file, clean_v_file,
                            clip_start, clip_end, mode=vertical_mode,
                            geometry=buf_geom, cwd=output_dir,
                            resolution=resolution,
                            focus_time=focus_time,
                            speech_intervals=speech_intervals,
                            analysis_cache_key=(
                                f"{m.get('candidate_id', '')}:"
                                f"{clip_start:.3f}:{clip_end:.3f}"),
                            # --copy режет копированием потоков: ему нечего
                            # делить с проходом, который и так перекодирует.
                            companions=(wide_companions(clean_output_file, output_file,
                                                        resolution)
                                        if re_encode else None),
                            output_args=meta_args,
                        )
                        wide_done = bool(report.get("companions_done"))
                        for note in report["fallback_from"]:
                            print(f"  declined -> {note}")
                        vertical_used = report["mode_used"] or ""
                        vertical_template = report.get("template_used") or ""
                        vertical_reason = report.get("decision_reason") or ""
                        if vertical_template:
                            print(f"  Smart 9:16 -> {vertical_template} "
                                  f"({report.get('decision_confidence', 0):.2f}): "
                                  f"{vertical_reason}")
                        if report.get("timing_breakdown"):
                            timing_text = ", ".join(
                                f"{key}={value:.2f}s"
                                for key, value in report["timing_breakdown"].items())
                            print(f"  Framing timing: {timing_text}")
                except InterruptedError:
                    raise
                except Exception as e:
                    print(f"  Vertical rendering failed: {e}")
                    report = None

                if not wide_done:
                    progress.set_cut_step("режу и кодирую")
                    print(f"Trimming: start={clip_start:.2f}s end={clip_end:.2f}s "
                          f"duration={clip_end - clip_start:.2f}s "
                          f"({'re-encode' if re_encode else 'copy'})")
                    if re_encode:
                        _render_wide(buffer_file, clean_output_file, output_file,
                                     clip_start, clip_end, output_dir, resolution,
                                     output_args=meta_args)
                    else:
                        with timings.track("encode"):
                            progress.run_cancellable(
                                _build_trim_cmd(buffer_file, clean_output_file,
                                                clip_start, clip_end,
                                                output_args=meta_args), check=True)
                # A native vertical source uses the wide clean master. Establish
                # this before recording geometry for subtitle layout.
                if report is not None and vertical_used == vertical.NATIVE_MODE:
                    link_or_copy(clean_output_file, clean_v_file)
                canvases = {}
                if speech_known:
                    for target, path in (("horizontal", clean_output_file),
                                         ("vertical", clean_v_file if want_vertical else None)):
                        if path and os.path.isfile(path) and os.path.getsize(path) > 0:
                            try:
                                geom = vertical.probe_geometry(path)
                                canvases[target] = [geom.src_w, geom.src_h]
                            except Exception as e:  # noqa: BLE001 — холст подберётся по умолчанию
                                print(f"  Could not read {target} geometry for subtitles ({e}).")
                    try:
                        subs.save_words(words_path, clip_word_list, clip_end - clip_start,
                                        language=clip_language or effective_language or "",
                                        anchor_y=(report or {}).get("subtitle_anchor_y"),
                                        canvas=canvases)
                    except OSError as e:
                        print(f"  Could not save clip words ({e}).")

                    if clip_word_list:
                        try:
                            subs.write_ass([{"words": clip_word_list}], 0.0, clip_end - clip_start,
                                           ass_path=ass_path, style_id=subtitle_style,
                                           canvas=canvases.get("horizontal") or (1920, 1080))
                        except Exception as e:
                            print(f"  Could not save .ass subtitle file ({e}).")

                # Определяем вертикальную версию
                if report is not None:
                    if report["out_path"] and os.path.isfile(clean_v_file):
                        vertical_file = os.path.basename(vert_out)
                        vertical_conf = report["confidence"]
                    elif vertical_used == vertical.NATIVE_MODE:
                        vertical_file = os.path.basename(vert_out)
                        print("  Source is already vertical; the clip itself is the 9:16 version.")
                    else:
                        print("  No vertical version produced; horizontal clip is unaffected.")

                subtitle_warning = None
                subtitle_error = None
                wide_burned = False
                vert_burned = False

                if burn_subs:
                    if not speech_known or not clip_word_list:
                        subtitle_warning = "Субтитры не вшиты: речь в клипе не обнаружена"
                        print(f"  [Внимание] {subtitle_warning}.")
                        if os.path.exists(clean_output_file):
                            link_or_copy(clean_output_file, output_file)
                        if vertical_file and os.path.isfile(clean_v_file):
                            link_or_copy(clean_v_file, vert_out)
                    else:
                        progress.set_cut_step("вшиваю субтитры")
                        print(f"Burning subtitles into clip ({subtitle_style or subs.DEFAULT_STYLE_ID})...")
                        ok_h, err_h = _burn_clip_subtitles(
                            clean_output_file, output_file, clip_word_list, subtitle_style,
                            clip_end - clip_start, output_dir, tag=f"h_{file_token}",
                            canvas=canvases.get("horizontal"), meta_args=meta_args
                        )
                        if ok_h:
                            wide_burned = True
                            print(f"  Subtitles burned into horizontal clip: {os.path.basename(output_file)}")
                        else:
                            subtitle_error = err_h or "Ошибка прожига горизонтали"
                            print(f"  [Ошибка] Не удалось вшить субтитры в горизонталь: {subtitle_error}")
                            if os.path.exists(clean_output_file):
                                link_or_copy(clean_output_file, output_file)

                        if vertical_file and os.path.isfile(clean_v_file):
                            ok_v, err_v = _burn_clip_subtitles(
                                clean_v_file, vert_out, clip_word_list, subtitle_style,
                                clip_end - clip_start, output_dir, tag=f"v_{file_token}",
                                canvas=canvases.get("vertical"),
                                position_y=(report or {}).get("subtitle_anchor_y"),
                                meta_args=meta_args
                            )
                            if ok_v:
                                vert_burned = True
                                print(f"  Subtitles burned into vertical clip: {os.path.basename(vert_out)}")
                            else:
                                if not subtitle_error:
                                    subtitle_error = err_v or "Ошибка прожига вертикали"
                                print(f"  [Ошибка] Не удалось вшить субтитры в вертикаль: {err_v}")
                                link_or_copy(clean_v_file, vert_out)
                else:
                    if speech_known and not clip_word_list:
                        subtitle_warning = "Речь в клипе не обнаружена"
                    if os.path.exists(clean_output_file):
                        link_or_copy(clean_output_file, output_file)
                    if vertical_file and os.path.isfile(clean_v_file):
                        link_or_copy(clean_v_file, vert_out)

                if not os.path.exists(output_file) and os.path.exists(clean_output_file):
                    link_or_copy(clean_output_file, output_file)
                try:
                    actual_duration = _verified_clip_duration(output_file)
                except RuntimeError:
                    for path in pending_outputs:
                        with suppress(OSError):
                            os.unlink(path)
                    raise
                if vertical_file:
                    try:
                        _verified_clip_duration(vert_out)
                    except RuntimeError as exc:
                        print(f"  Vertical verification failed: {exc}")
                        for path in (vert_out, clean_v_file):
                            if path in pending_outputs:
                                with suppress(OSError):
                                    os.unlink(path)
                        vertical_file, vertical_used, vertical_template, vertical_conf = "", "", "", 0.0
                        vertical_reason, vert_burned = "invalid_media", False
                print(f"Clip successfully saved to {output_file}")
                if vertical_file and os.path.isfile(vert_out):
                    print(f"  Vertical [{vertical_used}] -> {vertical_file} ({report.get('analysis_seconds', 0) if report else 0}s)")

                if from_provider:
                    progress.check_cancelled()
                last_snapped_end_abs = buffer_start_sec + clip_end

                version = clip_version(
                    m, url,
                    dict(zip(("start", "end"), requested)),
                    {'start': buffer_start_sec + clip_start,
                     'end': buffer_start_sec + clip_end},
                    boundary_source=source,
                    verification='duration_only', measured_duration=round(actual_duration, 3),
                    settings={'renderer': 'cutter-v1', 'max_duration': max_duration,
                              'resolution': resolution, 're_encode': re_encode,
                              'asr_model': asr_model, 'language': effective_language,
                              'use_asr': use_asr, 'audio_filter': audio_filter,
                              'vertical_mode': vertical_mode, 'subtitles': subtitles,
                              'subtitle_style': subtitle_style, 'burn_subs': burn_subs,
                              'auto_title': auto_title, 'dynamic_duration': dynamic_duration,
                              **({'audio_language': audio_language} if audio_language else {})},
                    **version_source)
                clip_records.append({
                    'clip_version': version,
                    'version_manifest': save_version(output_dir, version),
                    'candidate_id': m['candidate_id'],
                    'clip': os.path.basename(output_file),
                    'event_time': t,
                    'duration_s': round(actual_duration, 3),
                    'title': title or "",
                    'subtitle_lines': sub_count,
                    'boundary_source': source,
                    'vertical_file': vertical_file,
                    'vertical_mode': vertical_used,
                    'vertical_confidence': vertical_conf,
                    'vertical_template': vertical_template,
                    'vertical_reason': vertical_reason,
                    # Профиль, под которым клип нарезан. Теперь это профиль
                    # заголовка (он независим от субтитров, план 2026-10-07):
                    # имя поля осталось ради уже открытых страниц.
                    'subtitle_style': subtitle_style or subs.DEFAULT_STYLE_ID,
                    'title_profile': subtitle_style or subs.DEFAULT_STYLE_ID,
                    # Есть слова — у клипа есть вкладка «Субтитры»; вшиты
                    # субтитры только после прожига (jobs/rerender.burn) или при burn_subs.
                    'words': bool(speech_known and os.path.isfile(words_path)),
                    'subtitles': {
                        'burned': bool(wide_burned or vert_burned),
                        'style': subtitle_style or subs.DEFAULT_STYLE_ID,
                        'position': 'auto',
                        **({'error': subtitle_error} if subtitle_error else {}),
                        **({'warning': subtitle_warning} if subtitle_warning else {}),
                    },
                    'subtitle_warning': subtitle_warning or "",
                    'subtitle_error': subtitle_error or "",
                    'audio_filter': audio_filter if asr_on else "",
                    # Язык речи клипа (определён сам, см. _adopt_detected_language) —
                    # страница показывает его чипом в шапке результатов.
                    'language': clip_language or "",
                    # Текст для публикации («twitch: ninja», «youtube: MrBeast»). Колонка есть
                    # всегда, пустая при выключенной опции: у clips.csv одна
                    # шапка на все строки.
                    'description': description or "",
                })
                # Клип готов целиком — и горизонталь, и вертикаль уже на диске.
                # Веб-интерфейс показывает его сразу, не дожидаясь остальных:
                # прогон из пяти клипов идёт минуты, и всё это время смотреть
                # было не на что. Сбой обработчика не должен ронять нарезку —
                # он касается показа, а не результата.
                if from_provider:
                    results.append(clip_records[-1])
                if on_clip:
                    try:
                        on_clip(clip_records[-1])
                    except Exception as e:
                        print(f"  (не удалось показать клип сразу: {e})")

            except subprocess.CalledProcessError as e:
                print(f"Failed to create clip: {e}")
            except InterruptedError:
                for path in pending_outputs:
                    with suppress(OSError):
                        os.unlink(path)
                raise
            except (MemoryError, SourceBlocked):
                # SourceBlocked — площадка закрыла всё видео: следующие клипы
                # получат тот же отказ, и пробовать их — только тратить время.
                raise
            except Exception as e:  # noqa: BLE001 — один клип не роняет остальные
                # Кончился диск — дальше резать бессмысленно, это авария прогона.
                if isinstance(e, OSError) and e.errno == errno.ENOSPC:
                    raise
                # Раньше любая ошибка кроме сбоя ffmpeg (перенос файла,
                # вертикаль, название) обрывала цикл, и прогон падал целиком,
                # хотя остальные клипы нарезались бы. Теперь пропускается этот
                # клип, а прогон становится «частичным» (pipeline). Не вышло
                # ни одного — наружу уходит первая ошибка, как и раньше: в ней
                # причина («видео недоступно»), понятная человеку.
                print(f"Failed to create clip ({type(e).__name__}): {e}")
                traceback.print_exc()
                if first_error is None:
                    first_error = e
            finally:
                _cleanup_burn_assets(burn_assets)
                remove_buffer_leftovers(buffer_file)

    # Индекс папки пишется заново целиком — для прогона. Дорезка кладёт клип
    # в папку готового прогона, и перезапись стёрла бы строки всех прежних
    # клипов: она дописывает свою строку сама (clip_versions.append_row).
    if clip_records and write_index:
        index_path = os.path.join(output_dir, "clips.csv")
        with open(index_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(clip_records[0].keys()))
            writer.writeheader()
            writer.writerows({
                **record,
                'clip_version': json.dumps(record['clip_version'], ensure_ascii=False,
                                           allow_nan=False),
                'subtitles': json.dumps(record['subtitles'], ensure_ascii=False,
                                        allow_nan=False),
            } for record in clip_records)
        print(f"\nClip index saved to {index_path}")

    if not results and first_error is not None:
        raise first_error
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Peakclip v3.1: Smart Cutter")
    parser.add_argument("url", help="Twitch VOD URL")
    parser.add_argument("--times", nargs="+", required=True, help="List of timestamps e.g. 0:01:35 0:11:20")
    parser.add_argument("--max-duration", type=int, default=45, help="Maximum duration of clip in seconds")
    parser.add_argument("--copy", action="store_true",
                        help="Fast stream-copy trim (instant, but boundaries snap to keyframes)")
    parser.add_argument("--no-asr", action="store_true",
                        help="Disable faster-whisper phrase-boundary snapping")
    parser.add_argument("--asr-model", default="small",
                        help="Whisper model size: tiny/base/small/medium (default: small)")
    parser.add_argument("--language", default=None,
                        help="Force ASR language, e.g. 'ru' or 'en' (default: auto-detect)")
    parser.add_argument("--no-subs", action="store_true", help="Don't write .ass subtitle files")
    parser.add_argument("--burn-subs", action="store_true",
                        help="Hardcode subtitles into the video (extra re-encode)")
    parser.add_argument("--no-title", action="store_true",
                        help="Don't derive clip titles from the transcript")
    parser.add_argument("--vertical",
                        choices=list(vertical.REQUEST_MODES),
                        default="off",
                        help="Also render a 9:16 version of each clip (default: off)")
    parser.add_argument("--subtitle-style", choices=list(subs.STYLE_IDS),
                        default=subs.DEFAULT_STYLE_ID,
                        help="Caption look for burned-in subtitles")
    parser.add_argument("--audio-filter", choices=["raw", *speech.AUDIO_FILTER_PRESETS],
                        default="clean+denoise",
                        help="Preprocess audio before ASR only — does not touch the "
                             "clip's own sound. Default clean+denoise chosen after a "
                             "bench/asr reference-free comparison (see speech.py "
                             "compare_presets); pass raw to go back to no preprocessing")

    args = parser.parse_args()
    create_clips(args.url, args.times, args.max_duration, re_encode=not args.copy,
                 use_asr=not args.no_asr, asr_model=args.asr_model, language=args.language,
                 subtitles=not args.no_subs, burn_subs=args.burn_subs,
                 auto_title=not args.no_title, vertical_mode=args.vertical,
                 subtitle_style=args.subtitle_style, audio_filter=args.audio_filter,
                 resolution=args.resolution)
