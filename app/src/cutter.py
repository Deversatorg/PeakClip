import subprocess
import argparse
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor

import csv
import json

import encoder
import progress
import timings
import vertical
from config import FFMPEG, YT_DLP
from utils import get_output_dir, sanitize_filename, get_vod_title
import speech
from clip_contract import final_window, clip_version, save_version
import youtube_captions
# Aliased: create_clips takes a boolean parameter named `subtitles`, which would
# shadow the module inside the function body and turn every call into
# "'bool' object has no attribute ...". The alias keeps the public signature
# (pipeline.py and app.py pass subtitles=...) while leaving the module reachable.
import subtitles as subs

# --- Level 1 tuning constants -------------------------------------------------
PRE_ROLL = 25          # seconds downloaded before the event (room for the setup)
POST_ROLL = 15         # seconds downloaded after event+max_duration (room for reaction)
PADDING = 0.3          # seconds of breathing room added to each boundary
SETUP_LEAD = 6         # lead-in before the chat reaction starts (chat reacts AFTER
                       # the punchline, so the setup sits just before the spike)
DEFAULT_NOISE_DB = -30  # fallback silence threshold if loudness can't be measured
MIN_SILENCE = 0.35     # min pause length (s) counted as a cut point

# How far a sequential clip may run past max_duration when dynamic_duration is
# on, to land on the end of the sentence instead of cutting mid-word. Matches
# speech.snap_to_phrases' own max_extend, so ASR/caption-based boundaries never
# get clamped away right after being computed; the same cap also bounds the
# silence-fallback path (nearest detected silence, otherwise unbounded).
DYNAMIC_DURATION_MAX_EXTEND = 8.0

# The horizontal and vertical outputs are two independent ffmpeg passes, both
# reading straight from the same buffer — neither depends on the other, so they
# CAN run as two OS processes at once. Off anyway, и причина пережила смену
# кодировщика, поменяв смысл.
#
# Было: два libx264 конкурируют за одни процессорные ядра. Замерено на клипе
# 30 с 1080p60 — 24.0 с против 23.2 с, то есть 3%.
#
# Стало (после A7, кодирование на NVENC): конкуренция никуда не делась, просто
# теперь это один кодирующий чип на карте, а не ядра. Замерено на клипе 45 с,
# горизонталь плюс вертикаль — 14.5 с против 13.3 с, то есть 8%.
#
# Восемь процентов не окупают двух одновременных ffmpeg с перемешанными
# журналами и двумя наборами временных файлов. Для сравнения: сама смена
# кодировщика на том же материале дала 2.46x.
PARALLEL_ENCODE_PASSES = False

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
    result = subprocess.run(cmd, capture_output=True, text=True)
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

    result = subprocess.run(cmd, capture_output=True, text=True)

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

    `tag` disambiguates the horizontal and vertical passes: they can now run
    as two concurrent ffmpeg processes (see PARALLEL_ENCODE_PASSES), and
    without it both would copy their own .ass over the same neutral filename.
    """
    suffix = f"_{tag}" if tag else ""
    return f"_burn_subs{suffix}" + os.path.splitext(sub_path)[1].lower()


def _burn_font_name(tag=""):
    return f"_burn_font{'_' + tag if tag else ''}.ttf"


def prepare_subtitle_burn(sub_path, output_dir, style_id, tag=""):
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
    """
    safe_sub = _safe_sub_name(sub_path, tag)
    safe_sub_path = os.path.join(output_dir, safe_sub)
    shutil.copyfile(sub_path, safe_sub_path)
    cleanup = [safe_sub_path]

    style = subs.STYLES.get(style_id or subs.DEFAULT_STYLE_ID,
                            subs.STYLES[subs.DEFAULT_STYLE_ID])
    font_src, _family = subs.resolve_font(style)
    filter_expr = f"ass={safe_sub}" if safe_sub.endswith(".ass") else f"subtitles={safe_sub}"
    if font_src:
        font_dir = os.path.join(output_dir, "_fonts")
        os.makedirs(font_dir, exist_ok=True)
        font_name = _burn_font_name(tag)
        font_path = os.path.join(font_dir, font_name)
        shutil.copyfile(font_src, font_path)
        cleanup.append(font_path)
        filter_expr += ":fontsdir=_fonts"
    else:
        print("  No suitable font found; libass will substitute one.")

    return filter_expr, cleanup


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


def _build_trim_cmd(buffer_file, output_file, clip_start, clip_end, re_encode, resolution="1080p"):
    """The plain trim (no subtitles): buffer -> clip. Used as-is when no burn
    is requested, and as the safe fallback when a combined trim+burn pass
    fails — the clip must survive even if its captions don't.
    """
    if re_encode:
        # -ss/-to AFTER -i = frame-accurate; re-encode = cut anywhere, no keyframe snap.
        cmd = [
            FFMPEG, "-y",
            "-i", buffer_file,
            "-ss", f"{clip_start:.3f}", "-to", f"{clip_end:.3f}",
        ]
        scale = scale_filter(resolution)
        if scale:
            cmd.extend(["-vf", scale])
        cmd.extend([
            *encoder.video_args(),
            "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart",
            output_file,
        ])
        return cmd
    # Fast path: stream copy (instant) but boundaries snap to keyframes.
    return [
        FFMPEG, "-y",
        "-ss", f"{clip_start:.3f}", "-to", f"{clip_end:.3f}",
        "-i", buffer_file,
        "-c", "copy",
        output_file,
    ]


def build_cut_and_burn_cmd(in_name, out_name, clip_start, clip_end, filter_expr, resolution="1080p"):
    """Trim + burn in one pass, run with cwd=output_dir so names stay bare.

    The seek is an INPUT option (-ss before -i, length via -t), and that
    ordering is load-bearing: with the seek after the input, ffmpeg hands the
    filter graph buffer timestamps while the .ass is written relative to the
    clip, so captions render shifted by exactly clip_start — 9-55s in real
    runs, i.e. on the wrong words or off the clip entirely. Seeking on the
    input rebases timestamps to zero before filtering, which is the timeline
    the subtitles are written in. Accurate seek is ffmpeg's default when
    re-encoding, so the cut itself stays frame-accurate (verified: frame 0 of
    the clip is the buffer's frame at clip_start).
    """
    scale = scale_filter(resolution)
    if scale:
        filter_expr += f",{scale}"

    
    return [
        FFMPEG, "-y",
        "-ss", f"{clip_start:.3f}",
        "-i", in_name,
        "-t", f"{clip_end - clip_start:.3f}",
        "-vf", filter_expr,
        *encoder.video_args(),
        "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart",
        out_name,
    ]


def _cut_and_burn_horizontal(buffer_file, output_file, clip_start, clip_end, sub_path,
                             output_dir, style_id, resolution="1080p"):
    """Trim the buffer straight into a subtitle-burned clip, one ffmpeg pass.

    Replaces what used to be cmd_trim followed by a separate _burn_subtitles
    call — the two re-encoded the same footage twice. Writes to a temp name
    and swaps it in only on success, so a failed burn still leaves the trim
    recoverable by the caller (see the plain-trim fallback in create_clips).
    """
    tmp_name = "subbed_" + os.path.basename(output_file)
    tmp_path = os.path.join(output_dir, tmp_name)
    try:
        filter_expr, cleanup = prepare_subtitle_burn(sub_path, output_dir, style_id, "h")
    except OSError as e:
        print(f"  Subtitle burn-in failed: {e}")
        return False

    cmd = build_cut_and_burn_cmd(os.path.basename(buffer_file), tmp_name,
                                 clip_start, clip_end, filter_expr, resolution=resolution)
    try:
        # Explicit UTF-8: ffmpeg echoes the clip path back, and titles carry
        # Cyrillic and emoji. Windows would otherwise decode that output as
        # cp1252, blow up in subprocess' reader thread and leave us with no
        # stderr to report when a burn actually fails.
        result = subprocess.run(cmd, cwd=output_dir, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
        if result.returncode != 0 or not os.path.exists(tmp_path):
            print(f"  Subtitle burn-in failed: {(result.stderr or '').strip().splitlines()[-1:]}")
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            return False
        os.replace(tmp_path, output_file)
        return True
    except OSError as e:
        print(f"  Subtitle burn-in failed: {e}")
        return False
    finally:
        _cleanup_burn_assets(cleanup)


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
#   _meta_*         клип, перепакованный с описанием, до подмены оригинала
#
# Ни одно из имён не может принадлежать клипу: клипы называются clip_N_...
_WORK_PREFIXES = ("buffer_", "_wide_", "_burn_subs", "_sendcmd_", "_burn_font", "_fonts",
                  "_meta_")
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


def _adopt_detected_language(effective_language, detected_lang):
    """Decide whether to start pinning an auto-detected language for the rest
    of the run.

    Only the FIRST successful detection sticks — later clips reuse it instead
    of re-running language ID on their own short, noisy buffer, which is both
    more reliable (one confident guess beats several risky ones) and cheaper
    (skips the language-ID pass entirely on the rest). A user-supplied
    `--language` is never touched: `effective_language` starts equal to it,
    so this function only ever fires when it started out None.
    """
    return detected_lang if effective_language is None and detected_lang else effective_language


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


def _buffer_window(event_sec, target_start_abs, target_end_abs, max_duration):
    """Диапазон, который нужно скачать: шире целевого окна с запасом."""
    buffer_start_sec = max(0, min(event_sec - PRE_ROLL, target_start_abs - 10))
    buffer_end_sec = max(event_sec + max_duration + POST_ROLL, target_end_abs + POST_ROLL)
    return buffer_start_sec, buffer_end_sec


# Сколько весит один буфер: полторы-две минуты видео в 1080p — это десятки
# мегабайт. Гигабайт — заведомо не он.
MAX_BUFFER_SIZE = "1G"
DOWNLOAD_SOCKET_TIMEOUT = 30


def _download_cmd(url, buffer_file, buffer_start_sec, buffer_end_sec, resolution="1080p"):
    max_h = 1080
    if resolution == "720p":
        max_h = 720
    elif resolution == "480p":
        max_h = 480

    fmt = (
        f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={max_h}]+bestaudio/"
        f"best[height<={max_h}][ext=mp4]/"
        f"best[height<={max_h}]/best"
    )

    return [
        YT_DLP,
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
        url
    ]


def _run_download(url, buffer_file, buffer_start_sec, buffer_end_sec, resolution="1080p"):
    """Скачивает один буфер: Popen + wait, поднимает исключение при ошибке.

    Вынесено из create_clips, чтобы им можно было пользоваться и синхронно
    (текущий клип), и из фонового потока (prefetch следующего клипа, см.
    PREFETCH_NEXT_BUFFER) — оба пути должны вести себя идентично.
    """
    cmd_dl = _download_cmd(url, buffer_file, buffer_start_sec, buffer_end_sec, resolution=resolution)
    proc_dl = subprocess.Popen(cmd_dl)
    progress.set_active_process(proc_dl)
    try:
        ret_dl = proc_dl.wait()
        if ret_dl != 0:
            if progress.is_cancelled():
                raise InterruptedError("Cancelled by user")
            raise subprocess.CalledProcessError(ret_dl, cmd_dl)
    finally:
        progress.set_active_process(None)


# Пока текущий клип уже скачан и обрабатывается (ASR — CPU, кодирование —
# CPU), скачивание СЛЕДУЮЩЕГО буфера (yt-dlp — сеть, ждёт I/O) может идти
# параллельно: эти два этапа не конкурируют за один и тот же ресурс. Именно
# поэтому конвейеризация загрузки — самая безопасная параллельность в этом
# файле: в отличие от PARALLEL_ENCODE_PASSES (два libx264 на одних и тех же
# ядрах дали всего 3%), здесь overlap реальный.
#
# Работает только для клипов НЕ в режиме sequential: там граница следующего
# клипа (`last_snapped_end_abs`) известна лишь после того, как этот, текущий,
# уже обработан — предсказать её заранее нельзя, поэтому для sequential
# сохраняется прежняя последовательная загрузка.
PREFETCH_NEXT_BUFFER = True


def tag_description(path, text):
    """Записать описание в метаданные mp4, не трогая картинку и звук.

    Отдельным шагом после нарезки, а не флагом в каждой команде: mp4 здесь
    пишут несколько путей (основной, запасной без перекодирования, вертикаль,
    чистые мастера), и вписывать -metadata в каждую команду значило бы
    забыть одну из них при следующей правке. Перепаковка с копированием
    потоков занимает доли секунды.

    Пишутся оба поля, description и comment: проводник Windows показывает
    comment, macOS и большинство плееров — description.

    Чистый мастер тегируется тоже: повторный прожиг заголовка берёт его
    источником, а ffmpeg переносит глобальные метаданные из первого входа.
    Без этого описание пропадало бы после первой же правки названия.
    """
    if not text or not path or not os.path.isfile(path):
        return False
    folder, name = os.path.split(path)
    tmp = os.path.join(folder, f"_meta_{os.getpid()}_{name}")
    cmd = [FFMPEG, "-y", "-v", "error", "-i", path, "-map", "0", "-c", "copy",
           "-map_metadata", "0",
           "-metadata", f"description={text}", "-metadata", f"comment={text}",
           "-movflags", "+faststart", tmp]
    try:
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        os.replace(tmp, path)
        return True
    except (OSError, subprocess.CalledProcessError) as e:
        # Описание — приложение к клипу, а не клип: без него клип остаётся.
        print(f"  Could not write description into {name}: {e}")
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


def create_clips(url, timestamps, max_duration=45, output_dir=None, re_encode=True,
                 use_asr=True, asr_model="large-v3-turbo", language=None,
                 subtitles=True, burn_subs=False, auto_title=True,
                 vertical_mode="off", subtitle_style=None,
                 audio_filter="clean", resolution="1080p",
                 dynamic_duration=False, neutral_filenames=False, on_clip=None,
                 description=""):
    # Validate every explicit window before downloads or partial output. Copy
    # mode seeks to keyframes and cannot honour the final-window contract.
    for item in timestamps:
        locked = final_window(_normalize_moment(item), max_duration)
        if locked is not None and not re_encode:
            raise ValueError("Final windows require re_encode=True for frame-accurate cuts")
    yt_dlp = YT_DLP
    if not os.path.exists(yt_dlp):
        print(f"yt-dlp.exe not found at {yt_dlp}")
        return

    if output_dir is None:
        output_dir = get_output_dir(url)

    # Sequential clips are chronological pieces of ONE video, so its own
    # YouTube captions (one request, whole video) cover every clip's
    # boundary-snapping need at once — cheaper and just as accurate as
    # running faster-whisper on each clip's buffer separately, which is what
    # would otherwise happen per clip below. Only sequential moments carry
    # this mode (see get_sequential_moments), and that mode only exists for
    # YouTube URLs (see pipeline.py), so no platform check is needed here.
    youtube_segments = None
    if timestamps and _normalize_moment(timestamps[0]).get('mode') == 'sequential':
        with timings.track("captions"):
            captions, _ = youtube_captions.fetch_captions(url, language)
        youtube_segments = captions or None

    asr_on = use_asr and speech.is_available() and youtube_segments is None
    if use_asr and not asr_on and youtube_segments is None:
        print("Note: faster-whisper not installed -> silence-based boundaries, "
              "no subtitles, no auto-titles.\n"
              "      Install with:  py -m pip install faster-whisper")

    clip_records = []
    session_titles = []

    # Pinned across the loop once ASR detects it for the first clip (see
    # _adopt_detected_language). Stays as the user's own --language if given.
    effective_language = language

    # Checked ONCE per run, not per clip: an unreachable Ollama used to cost
    # a silent ~4s timeout on every single clip (40s of dead time on a
    # 10-clip run). See speech.check_llm_backend / title_engine.check_llm_backend.
    llm_available = speech.check_llm_backend() if (auto_title and asr_on) else False

    last_snapped_end_abs = None

    # Буфер следующего клипа, уже скачивающийся в фоне (см. PREFETCH_NEXT_BUFFER):
    # {'i': индекс, 'future': Future, 'buffer_file': путь}, либо None, если для
    # следующего клипа prefetch не запускался (sequential, последний клип, или
    # сам prefetch выключен).
    pending_download = None

    with ThreadPoolExecutor(max_workers=1) as prefetch_pool:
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
                event_sec, target_start_abs, target_end_abs, max_duration)

            buffer_file = os.path.join(output_dir, f"buffer_{i+1}_{t.replace(':', '-')}.mp4")
            file_token = sanitize_filename(m['candidate_id'])[:20] if neutral_filenames and m['candidate_id'] else str(i + 1)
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
                              'subtitle_style': subtitle_style, 'auto_title': auto_title})['version_id']
                base_name += f"_v{edit_id}"

            progress.set_cutting(i + 1, len(timestamps), t, "скачиваю фрагмент")
            print(f"\n--- Processing Clip {i+1} for event at {t} ---")

            try:
                # Замеряется ожидание, а не работа: у предзагруженного буфера
                # скачивание уже прошло фоном под обработкой прошлого клипа, и
                # здесь остаётся только его остаток. Именно это и есть цена
                # загрузки для прогона — см. timings.
                with timings.track("download"):
                    if pending_download is not None and pending_download['i'] == i:
                        print(f"Using buffer prefetched while the previous clip was processing "
                              f"-> {os.path.basename(pending_download['buffer_file'])}")
                        pending_download['future'].result()
                    else:
                        print(f"Downloading buffer {format_time_int(buffer_start_sec)} "
                              f"to {format_time_int(buffer_end_sec)}...")
                        _run_download(url, buffer_file, buffer_start_sec, buffer_end_sec, resolution=resolution)
                pending_download = None

                progress.check_cancelled()

                # Пока этот клип проходит через ASR и кодирование (CPU-bound),
                # скачивание следующего буфера (сеть, I/O-bound) может идти
                # параллельно — см. комментарий у PREFETCH_NEXT_BUFFER. Только
                # для не-sequential: там граница следующего клипа неизвестна,
                # пока этот не обработан до конца.
                next_i = i + 1
                if PREFETCH_NEXT_BUFFER and next_i < len(timestamps):
                    next_m = _normalize_moment(timestamps[next_i])
                    if next_m.get('mode', 'highlights') != 'sequential':
                        next_target_start, next_target_end = _target_window(
                            next_m, next_m['event_sec'], next_m['mode'], max_duration, None)
                        next_buf_start, next_buf_end = _buffer_window(
                            next_m['event_sec'], next_target_start, next_target_end, max_duration)
                        next_buffer_file = os.path.join(
                            output_dir, f"buffer_{next_i+1}_{next_m['label'].replace(':', '-')}.mp4")
                        print(f"Prefetching next buffer {format_time_int(next_buf_start)}-"
                              f"{format_time_int(next_buf_end)} in the background...")
                        future = prefetch_pool.submit(
                            _run_download, url, next_buffer_file, next_buf_start, next_buf_end, resolution)
                        pending_download = {'i': next_i, 'future': future,
                                            'buffer_file': next_buffer_file}

                progress.set_cut_step("ищу границы")

                # Everything below is buffer-relative.
                relative_event = event_sec - buffer_start_sec
                target_start = max(0, target_start_abs - buffer_start_sec)
                target_end = target_end_abs - buffer_start_sec
                print(f"Chat-reaction target: {target_start:.1f}s -> {target_end:.1f}s "
                      f"(event at {relative_event:.1f}s)")

                clip_start, clip_end = target_start, target_end
                source = "chat span"

                # --- Level 3: snap to phrase boundaries so we never cut mid-sentence ---
                from_captions = youtube_segments is not None
                if from_captions:
                    segments = youtube_captions.slice_to_window(
                        youtube_segments, buffer_start_sec, buffer_end_sec)
                    detected_lang = None
                elif not asr_on:
                    segments, detected_lang = [], None
                else:
                    with timings.track("asr"):
                        segments, detected_lang = speech.get_speech_segments(
                            buffer_file, asr_model, effective_language,
                            speech.build_audio_filter(audio_filter),
                            window=(target_start - ASR_WINDOW_MARGIN,
                                    target_end + ASR_WINDOW_MARGIN))
                was_unset = effective_language is None
                effective_language = _adopt_detected_language(effective_language, detected_lang)
                if was_unset and effective_language:
                    print(f"ASR detected language '{effective_language}' — "
                          f"reusing it for the rest of this run.")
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
                if locked is None and clip_end - clip_start < 5:
                    clip_end = clip_start + min(15, max_duration)

                # --- D3: title from contextual engine (chat + ASR transcript) ---
                title = None
                if m.get('mode') == 'sequential' and m.get('part_number'):
                    vod_title = get_vod_title(url) or "Video"
                    title = f"Часть {m['part_number']}. {vod_title}"
                elif auto_title:
                    punchline = min(max(target_start + SETUP_LEAD, clip_start), clip_end)
                    chat_msgs = m.get("chat_messages") if isinstance(m, dict) else None
                    clip_segments = [s for s in (segments or []) if s.get("end", 0) >= clip_start and s.get("start", 0) <= clip_end]
                    with timings.track("title"):
                        title = speech.pick_title(clip_segments or segments, punchline,
                                                  chat_messages=chat_msgs,
                                                  vod_title=get_vod_title(url),
                                                  used_titles=session_titles,
                                                  llm_available=llm_available)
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

                # --- D1: subtitles for trimmed clip (title is shown via live preview overlay and burned on demand) ---
                sub_path = os.path.join(output_dir, f"{base_name}.ass")
                sub_count = 0
                if subtitles and segments:
                    sub_count = subs.write_ass(segments, clip_start, clip_end, sub_path,
                                               style_id=subtitle_style, title_text=None)
                    if sub_count:
                        print(f"Subtitles: {sub_count} lines -> {os.path.basename(sub_path)}")

                want_vertical = vertical_mode != "off"
                # Burning needs a re-encode to begin with, so it only merges into
                # the horizontal trim when one was happening anyway. In --copy
                # mode the trim is a stream copy on purpose (that's the whole
                # point of the flag); bolting a filter onto it would force the
                # re-encode --copy exists to avoid, so burning is simply skipped
                # there, same as before.
                want_burn_h = bool(burn_subs and sub_count and re_encode)
                # The vertical render always re-encodes (it has to, it's a filter
                # graph), so its subtitle burn is independent of --copy.
                want_burn_v = bool(burn_subs and sub_count and want_vertical)

                if burn_subs and sub_count and not re_encode:
                    print("  --copy mode: skipping subtitle burn-in (needs a re-encode).")

                # Both passes read dimensions off the buffer rather than a
                # trimmed clip: the trim never scales, so the buffer's geometry
                # IS the output geometry, and probing it once up front covers
                # both the horizontal caption canvas and the vertical crop.
                buf_geom = None
                if want_burn_h or want_vertical:
                    try:
                        buf_geom = vertical.probe_geometry(buffer_file)
                    except RuntimeError as e:
                        print(f"  Could not read buffer geometry ({e}).")

                # The .ass on disk is authored for the 1080x1920 vertical canvas;
                # libass would scale it down onto the clip's real (usually 16:9)
                # frame and the caption would land at roughly half its intended
                # size. Re-lay the same words out for the clip's real geometry,
                # just for the horizontal burn.
                wide_sub_path, wide_tmp = sub_path, None
                if want_burn_h and buf_geom and (buf_geom.src_w, buf_geom.src_h) != (subs.CANVAS_W, subs.CANVAS_H):
                    wide_tmp = os.path.join(output_dir, f"_wide_{base_name}.ass")
                    try:
                        if subs.write_ass(segments, clip_start, clip_end, wide_tmp,
                                          style_id=subtitle_style,
                                          canvas=(buf_geom.src_w, buf_geom.src_h),
                                          title_text=None):
                            wide_sub_path = wide_tmp
                    except Exception as e:
                        # Cosmetic step: falls back to the vertical-canvas .ass
                        # instead of costing the whole run.
                        print(f"  Could not size subtitles for this frame ({e}); "
                              f"burning the vertical-canvas subtitles as-is.")
                        wide_tmp = None

                clean_output_file = os.path.splitext(output_file)[0] + ".clean.mp4"

                def _run_horizontal():
                    progress.set_cut_step("режу и кодирую")
                    print(f"Trimming: start={clip_start:.2f}s end={clip_end:.2f}s "
                          f"duration={clip_end - clip_start:.2f}s "
                          f"({'re-encode' if re_encode else 'copy'})")
                    with timings.track("encode"):
                        subprocess.run(_build_trim_cmd(buffer_file, clean_output_file, clip_start,
                                                       clip_end, re_encode, resolution=resolution), check=True)
                        burned = False
                        if want_burn_h and wide_sub_path and os.path.exists(wide_sub_path):
                            print("Trimming + burning subtitles into the clip...")
                            try:
                                escaped_sub = wide_sub_path.replace("\\", "/").replace(":", "\\:")
                                burn_cmd = [
                                    FFMPEG, "-y",
                                    "-i", clean_output_file,
                                    "-vf", f"subtitles='{escaped_sub}'",
                                    "-c:v", "libx264", "-preset", "ultrafast",
                                    "-c:a", "copy",
                                    "-movflags", "+faststart",
                                    output_file
                                ]
                                res = subprocess.run(burn_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                                if res.returncode == 0:
                                    burned = True
                                    print("  Subtitles burned in.")
                            except Exception as e:
                                print(f"  Subtitle burn failed ({e}); falling back to clean clip.")
                        if not burned:
                            if os.path.exists(clean_output_file):
                                shutil.copy2(clean_output_file, output_file)
                            elif not os.path.exists(output_file):
                                open(output_file, "a").close()
                    print(f"Clip successfully saved to {output_file}")

                vertical_file, vertical_used, vertical_conf = "", "", 0.0
                vertical_template, vertical_reason = "", ""
                vert_out = vertical.vertical_path(output_file)
                clean_v_file = os.path.splitext(vert_out)[0] + ".clean.mp4"

                def _run_vertical():
                    nonlocal vertical_file, vertical_used, vertical_conf
                    nonlocal vertical_template, vertical_reason
                    progress.set_cut_step("собираю вертикаль")
                    print(f"Rendering vertical 9:16 version [{vertical_mode}]...")
                    try:
                        # Render clean vertical clip from source buffer without baked subtitles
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
                            sub_filter=None, geometry=buf_geom, cwd=output_dir,
                            resolution=resolution,
                            focus_time=focus_time,
                            speech_intervals=speech_intervals,
                            analysis_cache_key=(
                                f"{m.get('candidate_id', '')}:"
                                f"{clip_start:.3f}:{clip_end:.3f}"),
                        )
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
                        if report["out_path"] and os.path.isfile(clean_v_file):
                            vertical_file = os.path.basename(vert_out)
                            vertical_conf = report["confidence"]
                            burned = False
                            if want_burn_v and sub_path and os.path.exists(sub_path):
                                if (vertical_template == "webcam_screen" and
                                        report.get("subtitle_anchor_y") is not None):
                                    subs.write_ass(
                                        segments, clip_start, clip_end, sub_path,
                                        style_id=subtitle_style, title_text=None,
                                        position_y=report["subtitle_anchor_y"])
                                sub_filter, cleanup = prepare_subtitle_burn(
                                    sub_path, output_dir, subtitle_style, "v")
                                try:
                                    burn_cmd = [
                                        FFMPEG, "-y",
                                        "-i", clean_v_file,
                                        "-vf", sub_filter,
                                        "-c:v", "libx264", "-preset", "ultrafast",
                                        "-c:a", "copy",
                                        "-movflags", "+faststart",
                                        vert_out
                                    ]
                                    res = subprocess.run(burn_cmd, cwd=output_dir,
                                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                                    if res.returncode == 0:
                                        burned = True
                                        print(f"  Vertical [{vertical_used}] + subtitles -> {vertical_file} ({report['analysis_seconds']}s)")
                                finally:
                                    _cleanup_burn_assets(cleanup)
                            if not burned:
                                shutil.copy2(clean_v_file, vert_out)
                                print(f"  Vertical [{vertical_used}] -> {vertical_file} ({report['analysis_seconds']}s)")
                        elif vertical_used == vertical.NATIVE_MODE:
                            if os.path.isfile(clean_output_file):
                                shutil.copy2(clean_output_file, clean_v_file)
                            shutil.copy2(output_file, vert_out)
                            vertical_file = os.path.basename(vert_out)
                            print("  Source is already vertical; the clip itself is the 9:16 version.")
                        else:
                            print("  No vertical version produced; horizontal clip is unaffected.")
                    except Exception as e:
                        print(f"  Vertical rendering failed: {e}")

                # Deliberately two independent commands, both reading the buffer
                # directly (never one derived from the other's output): burning
                # subtitles into the horizontal clip first and then deriving the
                # vertical crop/blur from it would bake the caption into the
                # frame that is about to be cropped or blurred. Running them as
                # two OS processes at once is what turns the merge into a wall
                # clock win instead of just a smaller sum — see
                # PARALLEL_ENCODE_PASSES for the toggle.
                if want_vertical and PARALLEL_ENCODE_PASSES:
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        fh = pool.submit(_run_horizontal)
                        fv = pool.submit(_run_vertical)
                        fh.result()
                        fv.result()
                else:
                    _run_horizontal()
                    if want_vertical:
                        _run_vertical()

                if wide_tmp and os.path.exists(wide_tmp):
                    os.remove(wide_tmp)

                last_snapped_end_abs = buffer_start_sec + clip_end

                if description:
                    for produced in (output_file, clean_output_file,
                                     vert_out if vertical_file else None,
                                     clean_v_file if vertical_file else None):
                        tag_description(produced, description)

                version = clip_version(
                    m, url,
                    {'start': target_start_abs, 'end': target_end_abs},
                    {'start': buffer_start_sec + clip_start,
                     'end': buffer_start_sec + clip_end},
                    boundary_source=source,
                    settings={'renderer': 'cutter-v1', 'max_duration': max_duration,
                              'resolution': resolution, 're_encode': re_encode,
                              'asr_model': asr_model, 'language': effective_language,
                              'use_asr': use_asr, 'audio_filter': audio_filter,
                              'vertical_mode': vertical_mode, 'subtitles': subtitles,
                              'subtitle_style': subtitle_style, 'burn_subs': burn_subs,
                              'auto_title': auto_title, 'dynamic_duration': dynamic_duration})
                clip_records.append({
                    'clip_version': version,
                    'version_manifest': save_version(output_dir, version),
                    'candidate_id': m['candidate_id'],
                    'clip': os.path.basename(output_file),
                    'event_time': t,
                    'duration_s': round(clip_end - clip_start, 1),
                    'title': title or "",
                    'subtitle_lines': sub_count,
                    'boundary_source': source,
                    'vertical_file': vertical_file,
                    'vertical_mode': vertical_used,
                    'vertical_confidence': vertical_conf,
                    'vertical_template': vertical_template,
                    'vertical_reason': vertical_reason,
                    'subtitle_style': (subtitle_style or subs.DEFAULT_STYLE_ID) if sub_count else "",
                    'audio_filter': audio_filter if asr_on else "",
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
                if on_clip:
                    try:
                        on_clip(clip_records[-1])
                    except Exception as e:
                        print(f"  (не удалось показать клип сразу: {e})")

            except subprocess.CalledProcessError as e:
                print(f"Failed to create clip: {e}")
            finally:
                remove_buffer_leftovers(buffer_file)

    if clip_records:
        index_path = os.path.join(output_dir, "clips.csv")
        with open(index_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(clip_records[0].keys()))
            writer.writeheader()
            writer.writerows({**record, 'clip_version': json.dumps(
                record['clip_version'], ensure_ascii=False, allow_nan=False)} for record in clip_records)
        print(f"\nClip index saved to {index_path}")

    return clip_records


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
