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
real_verified_clip_duration = cutter._verified_clip_duration

cutter._run_download = fake_run_download
cutter.get_mean_volume = fake_get_mean_volume
cutter.get_silences = fake_get_silences
cutter.subprocess.run = fake_subprocess_run
cutter._verified_clip_duration = lambda path: 10.0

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
    cutter._verified_clip_duration = real_verified_clip_duration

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
# Two background workers may start submitted tasks in either order. What matters
# is that both downloads begin before the current clip finishes processing.
check_true("скачивание клипа 3 тоже не ждёт обработки клипа 1",
           start3 - end1 < PROCESSING_DELAY / 2,
           f"(зазор {(start3 - end1)*1000:.0f}мс, порог {PROCESSING_DELAY*500:.0f}мс)")

print()
print("prefetch: «подряд» тоже качается заранее, а не после обработки прошлого клипа")


def run_sequential(seq_timestamps, **kwargs):
    events.clear()
    download_calls.clear()
    cutter._run_download = fake_run_download
    cutter.get_mean_volume = fake_get_mean_volume
    cutter.get_silences = fake_get_silences
    cutter.subprocess.run = fake_subprocess_run
    cutter._verified_clip_duration = lambda path: 10.0
    try:
        with tempfile.TemporaryDirectory() as out_dir:
            return cutter.create_clips(
                "https://example.invalid/vod", seq_timestamps,
                output_dir=out_dir, re_encode=False, use_asr=False, subtitles=False,
                burn_subs=False, auto_title=False, vertical_mode="off", **kwargs)
    finally:
        cutter._run_download = real_run_download
        cutter.get_mean_volume = real_get_mean_volume
        cutter.get_silences = real_get_silences
        cutter.subprocess.run = real_subprocess_run
        cutter._verified_clip_duration = real_verified_clip_duration


seq_timestamps = [
    {'time': '0:00:10', 'event_seconds': 10.0, 'clip_start': 5.0, 'clip_end': 15.0,
     'mode': 'sequential', 'part_number': 1},
    {'time': '0:00:20', 'event_seconds': 20.0, 'clip_start': 15.0, 'clip_end': 25.0,
     'mode': 'sequential', 'part_number': 2},
]
clips = run_sequential(seq_timestamps, max_duration=45)
check("sequential — два скачивания, оба выполнены", len(download_calls), 2)
check("sequential — оба клипа нарезаны", len(clips or []), 2)
by_label = {label: t for label, t in events}
seq_end1 = by_label["download-end:buffer_1_0-00-10.mp4"]
seq_start2 = by_label["download-start:buffer_2_0-00-20.mp4"]
check_true("sequential: клип 2 качается, не дожидаясь обработки клипа 1",
           seq_start2 - seq_end1 < PROCESSING_DELAY / 2,
           f"(зазор {(seq_start2 - seq_end1)*1000:.0f}мс)")
calls = {name: (start, end) for name, start, end in download_calls}
check("sequential: буфер клипа 1 — окно плюс 10 с до и 15 с после (0 — не раньше начала)",
      calls["buffer_1_0-00-10.mp4"], (0, 30))

print()
print("_buffer_window для «подряд»: окно плюс запасы, без раздувания от «события»")
check("клип 90 с — буфер 115 с",
      cutter._buffer_window(1003.0, 958.0, 1048.0, 90, 'sequential'), (948, 1063))
check("дробные границы округляются наружу до целых секунд",
      cutter._buffer_window(0, 958.4, 1048.4, 90, 'sequential'), (948, 1064))

print()
print("_plan_buffer_windows: прогноз окон «подряд»")
seq90 = [{'time': f'0:{k}', 'event_seconds': 1000 + 90 * k + 45,
          'clip_start': 1000.0 + 90 * k, 'clip_end': 1090.0 + 90 * k,
          'mode': 'sequential', 'part_number': k + 1} for k in range(5)]
plan = cutter._plan_buffer_windows(seq90, 0, 3, None, 90, False)
check("без динамической длительности окна точные",
      plan, {k: (990 + 90 * k, 1105 + 90 * k) for k in range(4)})
plan = cutter._plan_buffer_windows(seq90, 1, 4, 1093.5, 90, True)
check("с динамической — от известного начала, вилка +8 с на каждый клип",
      plan, {1: (1083, 1199), 2: (1173, 1297), 3: (1263, 1395), 4: (1353, 1493)})
check("план не выходит за последний клип",
      sorted(cutter._plan_buffer_windows(seq90, 3, 10, None, 90, False)), [3, 4])
check("вилка покрывает реальное окно при максимальном продлении",
      cutter._covers(plan[3], cutter._buffer_window(0, 1093.5 + 90 + 8 + 90 + 8,
                                                    1093.5 + 90 + 8 + 90 + 8 + 90,
                                                    90, 'sequential')), True)

print()
print("промах прогноза: буфер докачивается синхронно, клип не теряется")
real_plan = cutter._plan_buffer_windows
cutter._plan_buffer_windows = lambda *a, **kw: {
    j: (9000, 9001) for j in real_plan(*a, **kw)}
try:
    clips = run_sequential(seq_timestamps, max_duration=45)
finally:
    cutter._plan_buffer_windows = real_plan
names = [name for name, _, _ in download_calls]
check("оба клипа нарезаны", len(clips or []), 2)
check_true("для каждого клипа есть докачка *_retry",
           sum(name.endswith("_retry.mp4") for name in names) == 2, repr(names))

print()
print("PEAKCLIP_PREFETCH_DEPTH=0 — строго последовательная загрузка")
os.environ["PEAKCLIP_PREFETCH_DEPTH"] = "0"
try:
    run_sequential(seq_timestamps, max_duration=45)
finally:
    os.environ.pop("PEAKCLIP_PREFETCH_DEPTH", None)
by_label = {label: t for label, t in events}
check_true("клип 2 качается только после обработки клипа 1",
           by_label["download-start:buffer_2_0-00-20.mp4"]
           - by_label["download-end:buffer_1_0-00-10.mp4"] >= PROCESSING_DELAY * 0.8)

print()
print("речь следующего клипа распознаётся фоном, пока обрабатывается текущий")
import threading  # noqa: E402

asr_calls = []  # (буфер, окно, в главном ли потоке)
llm_calls = []


def fake_asr(path, model, language, audio_filter=None, window=None, with_confidence=False):
    asr_calls.append((os.path.basename(path), window,
                      threading.current_thread() is threading.main_thread()))
    time.sleep(0.05)
    segs = [{'start': 0.0, 'end': 200.0, 'text': 'речь', 'words': []}]
    return (segs, 'ru', 1.0) if with_confidence else (segs, 'ru')


saved_speech = (cutter.speech.is_available, cutter.speech.get_speech_segments,
                cutter.speech.check_llm_backend, cutter.youtube_captions.fetch_info,
                cutter.get_vod_title)
cutter.speech.is_available = lambda: True
cutter.speech.preload = lambda *a, **k: None  # настоящая модель в тестах не грузится
cutter.speech.get_speech_segments = fake_asr
cutter.speech.check_llm_backend = lambda: llm_calls.append(1) or True
cutter.youtube_captions.fetch_info = lambda url, save_to=None: None   # без субтитров YouTube
cutter.get_vod_title = lambda url: "Видео"
cutter._run_download = fake_run_download
cutter.subprocess.run = fake_subprocess_run
cutter._verified_clip_duration = lambda path: 10.0
try:
    with tempfile.TemporaryDirectory() as out_dir:
        parts = [{'time': f'0:00:{10 * k:02d}', 'event_seconds': 10.0 * k,
                  'clip_start': 10.0 * k - 5, 'clip_end': 10.0 * k + 5,
                  'mode': 'sequential', 'part_number': k} for k in (1, 2, 3)]
        clips = cutter.create_clips("https://example.invalid/vod", parts, max_duration=10,
                                    output_dir=out_dir, re_encode=False, use_asr=True,
                                    subtitles=False, burn_subs=False, auto_title=True,
                                    vertical_mode="off")
finally:
    (cutter.speech.is_available, cutter.speech.get_speech_segments,
     cutter.speech.check_llm_backend, cutter.youtube_captions.fetch_info,
     cutter.get_vod_title) = saved_speech
    cutter._run_download = real_run_download
    cutter.subprocess.run = real_subprocess_run
    cutter._verified_clip_duration = real_verified_clip_duration

check("все три клипа нарезаны", len(clips or []), 3)
check("каждый клип распознан ровно один раз — фоновый результат подошёл циклу",
      len(asr_calls), 3)
check("первый — в самом цикле", [main for *_, main in asr_calls[:1]], [True])
check("второй и третий — фоном", [main for *_, main in asr_calls[1:]], [False, False])
check("«подряд» с номерами частей: модель заголовков не прогревается", llm_calls, [])

print()
print("отмена гасит все загрузки, а не последнюю")
import progress  # noqa: E402


class FakeProc:
    def __init__(self):
        self.terminated = False

    def terminate(self):
        self.terminated = True


procs = [FakeProc() for _ in range(3)]
progress.reset()
for proc in procs:
    progress.add_active_process(proc)
progress.request_cancel()
check("все три процесса погашены", [p.terminated for p in procs], [True] * 3)
late = FakeProc()
progress.add_active_process(late)
check("процесс, запущенный после отмены, гасится сразу", late.terminated, True)
for proc in procs + [late]:
    progress.remove_active_process(proc)
progress.reset()

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
