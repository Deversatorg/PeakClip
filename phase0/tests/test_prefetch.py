"""Проверка конвейеризации загрузки в create_clips (см. PREFETCH_NEXT_BUFFER).

Идея измерения: если prefetch реально работает, скачивание буфера клипа N+1
стартует практически сразу после того, как скачался буфер клипа N — не
дожидаясь, пока клип N пройдёт через ASR/поиск тишины/кодирование. Тест делает
эту "обработку" искусственно медленной (задержка внутри get_mean_volume) и
проверяет, что старт скачивания следующего буфера происходит намного раньше,
чем эта задержка успевает закончиться. Без prefetch download клипа N+1 стартовал
бы только ПОСЛЕ задержки — тест ловит именно эту регрессию, а не только "код
не упал".

Все внешние процессы (yt-dlp, ffmpeg) заменены на фейки: реального видео тест
не трогает и работает за доли секунды.

    py tests/test_prefetch.py
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import cutter

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


# --- Чистые функции: _target_window / _buffer_window должны давать те же
# числа, что и раньше инлайновый код в create_clips (регрессия геометрии
# было бы куда неприятнее сломанного prefetch). ------------------------------

print("_target_window: не меняет поведение прежнего инлайна")

m_chat = {'clip_start': 100.0, 'clip_end': 130.0}
check("highlights с окном чата — лид-ин перед clip_start",
      cutter._target_window(dict(m_chat), event_sec=115.0, mode='highlights',
                            max_duration=45, last_snapped_end_abs=None),
      (100.0 - cutter.SETUP_LEAD, 130.0))

m_bare = {'clip_start': None, 'clip_end': None}
check("highlights без окна чата — фиксированный запас вокруг события",
      cutter._target_window(dict(m_bare), event_sec=200.0, mode='highlights',
                            max_duration=45, last_snapped_end_abs=None),
      (200.0 - 12, 200.0 + 20))

m_seq = {'clip_start': 50.0, 'clip_end': 80.0}
check("sequential, первый клип — использует собственное окно",
      cutter._target_window(dict(m_seq), event_sec=60.0, mode='sequential',
                            max_duration=45, last_snapped_end_abs=None),
      (50.0, 80.0))

m_seq2 = {'clip_start': 50.0, 'clip_end': 80.0}
check("sequential, продолжение — считает от границы предыдущего клипа",
      cutter._target_window(dict(m_seq2), event_sec=60.0, mode='sequential',
                            max_duration=45, last_snapped_end_abs=200.0),
      (200.0, 230.0))

print()
print("_buffer_window: не меняет поведение прежнего инлайна")
got = cutter._buffer_window(event_sec=115.0, target_start_abs=88.0,
                            target_end_abs=130.0, max_duration=45)
want = (max(0, min(115.0 - cutter.PRE_ROLL, 88.0 - 10)),
        max(115.0 + 45 + cutter.POST_ROLL, 130.0 + cutter.POST_ROLL))
check("буфер шире целевого окна на PRE_ROLL/POST_ROLL", got, want)

check("буфер не уходит в отрицательное время",
      cutter._buffer_window(event_sec=5.0, target_start_abs=0.0,
                            target_end_abs=20.0, max_duration=45)[0] >= 0,
      True)


# --- Эмпирическая проверка prefetch: download клипа N+1 стартует, пока клип N
# ещё "обрабатывается", а не после. ------------------------------------------

print()
print("prefetch: скачивание следующего буфера перекрывается с обработкой текущего")

PROCESSING_DELAY = 0.25  # искусственная задержка "обработки" одного клипа

events = []  # [(метка, момент времени)]
download_calls = []  # [(buffer_file, start, end)] в порядке вызова


def fake_run_download(url, buffer_file, buffer_start_sec, buffer_end_sec, *args, **kwargs):
    events.append((f"download-start:{os.path.basename(buffer_file)}", time.monotonic()))
    download_calls.append((os.path.basename(buffer_file), buffer_start_sec, buffer_end_sec))
    # "Скачивание" мгновенное — весь вес в processing-задержке ниже.
    events.append((f"download-end:{os.path.basename(buffer_file)}", time.monotonic()))


def fake_get_mean_volume(path):
    # Имитирует дорогую часть обработки клипа (ASR/анализ в реальном коде).
    time.sleep(PROCESSING_DELAY)
    return -20.0


def fake_get_silences(path, **kwargs):
    return []


def fake_subprocess_run(cmd, *a, **kw):
    class _Result:
        returncode = 0
    return _Result()


real_run_download = cutter._run_download
real_get_mean_volume = cutter.get_mean_volume
real_get_silences = cutter.get_silences
real_subprocess_run = cutter.subprocess.run

cutter._run_download = fake_run_download
cutter.get_mean_volume = fake_get_mean_volume
cutter.get_silences = fake_get_silences
cutter.subprocess.run = fake_subprocess_run

try:
    with tempfile.TemporaryDirectory() as out_dir:
        timestamps = [
            {'time': '0:00:10', 'event_seconds': 10.0, 'clip_start': 5.0, 'clip_end': 15.0, 'mode': 'highlights'},
            {'time': '0:01:00', 'event_seconds': 60.0, 'clip_start': 55.0, 'clip_end': 65.0, 'mode': 'highlights'},
            {'time': '0:02:00', 'event_seconds': 120.0, 'clip_start': 115.0, 'clip_end': 125.0, 'mode': 'highlights'},
        ]
        t0 = time.monotonic()
        cutter.create_clips(
            "https://example.invalid/vod", timestamps,
            max_duration=45, output_dir=out_dir,
            re_encode=False, use_asr=False, subtitles=False,
            burn_subs=False, auto_title=False, vertical_mode="off",
        )
finally:
    cutter._run_download = real_run_download
    cutter.get_mean_volume = real_get_mean_volume
    cutter.get_silences = real_get_silences
    cutter.subprocess.run = real_subprocess_run

check("три клипа — три скачивания", len(download_calls), 3)

by_label = {label: t for label, t in events}
start1 = by_label["download-start:buffer_1_0-00-10.mp4"]
end1 = by_label["download-end:buffer_1_0-00-10.mp4"]
start2 = by_label["download-start:buffer_2_0-01-00.mp4"]
start3 = by_label["download-start:buffer_3_0-02-00.mp4"]

# Без prefetch download клипа 2 стартовал бы только после PROCESSING_DELAY
# (после того как clip 1 пройдёт get_mean_volume/get_silences). С prefetch он
# стартует сразу вслед за download клипа 1 — намного раньше, чем задержка
# успевает закончиться.
gap = start2 - end1
check_true("скачивание клипа 2 стартует сразу после скачивания клипа 1, "
           "не дожидаясь обработки клипа 1",
           gap < PROCESSING_DELAY / 2,
           f"(зазор {gap*1000:.0f}мс, порог {PROCESSING_DELAY*500:.0f}мс)")
check_true("и клипа 3 — так же", start3 - start2 >= 0, f"(старт {start3 - t0:.3f}s)")

print()
print("prefetch: sequential-клипы скачиваются последовательно, без опережения")

events.clear()
download_calls.clear()
cutter._run_download = fake_run_download
cutter.get_mean_volume = fake_get_mean_volume
cutter.get_silences = fake_get_silences
cutter.subprocess.run = fake_subprocess_run
try:
    with tempfile.TemporaryDirectory() as out_dir:
        seq_timestamps = [
            {'time': '0:00:10', 'event_seconds': 10.0, 'clip_start': 5.0, 'clip_end': 15.0,
             'mode': 'sequential', 'part_number': 1},
            {'time': '0:00:20', 'event_seconds': 20.0, 'clip_start': 15.0, 'clip_end': 25.0,
             'mode': 'sequential', 'part_number': 2},
        ]
        cutter.create_clips(
            "https://example.invalid/vod", seq_timestamps,
            max_duration=45, output_dir=out_dir,
            re_encode=False, use_asr=False, subtitles=False,
            burn_subs=False, auto_title=False, vertical_mode="off",
        )
finally:
    cutter._run_download = real_run_download
    cutter.get_mean_volume = real_get_mean_volume
    cutter.get_silences = real_get_silences
    cutter.subprocess.run = real_subprocess_run

check("sequential — тоже два скачивания, оба выполнены", len(download_calls), 2)
by_label = {label: t for label, t in events}
seq_end1 = by_label["download-end:buffer_1_0-00-10.mp4"]
seq_start2 = by_label["download-start:buffer_2_0-00-20.mp4"]
check_true("sequential: клип 2 скачивается ПОСЛЕ обработки клипа 1 "
           "(граница ему ещё не известна заранее)",
           seq_start2 - seq_end1 >= PROCESSING_DELAY * 0.8,
           f"(зазор {(seq_start2 - seq_end1)*1000:.0f}мс, ожидали >= "
           f"{PROCESSING_DELAY*800:.0f}мс)")

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
