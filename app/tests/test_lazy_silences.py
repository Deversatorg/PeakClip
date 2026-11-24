"""Паузы считаются только тогда, когда они действительно нужны.

Границы клипа берутся из фраз ASR, и список пауз нужен ровно в одной ветке —
когда распознавание ничего не дало. Раньше он считался всегда, а это два
полных прохода ffmpeg по звуку буфера (volumedetect + silencedetect) на каждом
клипе, результат которых при работающем ASR выбрасывался целиком.

Тест ловит именно эту регрессию: не «код не упал», а «дорогая работа не
выполнена, когда она не нужна» — и, симметрично, «выполнена, когда нужна».

Все внешние процессы (yt-dlp, ffmpeg, whisper) заменены фейками: реального
видео тест не трогает и работает за доли секунды.

    py tests/test_lazy_silences.py
"""
import os
import sys
import tempfile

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


MOMENTS = [
    {'time': '0:00:10', 'event_seconds': 10.0, 'clip_start': 5.0, 'clip_end': 15.0,
     'mode': 'highlights'},
    {'time': '0:01:00', 'event_seconds': 60.0, 'clip_start': 55.0, 'clip_end': 65.0,
     'mode': 'highlights'},
]

# Фразы поверх целевого окна: их достаточно, чтобы snap_to_phrases нашёл
# границы и ветка пауз не понадобилась.
FAKE_SEGMENTS = [
    {'start': 0.0, 'end': 4.0, 'text': 'первая фраза', 'words': []},
    {'start': 5.0, 'end': 14.0, 'text': 'вторая фраза', 'words': []},
    {'start': 16.0, 'end': 20.0, 'text': 'третья фраза', 'words': []},
]


class _Result:
    returncode = 0
    stdout = ""
    stderr = ""


def run_with(segments):
    """Прогон create_clips с подменёнными ASR и внешними процессами.

    Возвращает, сколько раз пришлось платить за разбор звука.
    """
    calls = {'volume': 0, 'silences': 0}

    def fake_run_download(url, buffer_file, start, end, *a, **kw):
        pass

    def fake_get_mean_volume(path):
        calls['volume'] += 1
        return -20.0

    def fake_get_silences(path, **kwargs):
        calls['silences'] += 1
        return [1.0, 16.0]

    # **kwargs, потому что этому тесту всё равно, каким окном cutter просит
    # распознавание (это забота test_asr_window.py) — но подмена не должна
    # разваливаться каждый раз, когда у get_speech_segments появляется параметр.
    def fake_speech_segments(path, model, language, audio_filter, **kwargs):
        return (list(segments), 'ru', 1.0) if kwargs.get('with_confidence') else (list(segments), 'ru')

    saved = (cutter._run_download, cutter.get_mean_volume, cutter.get_silences,
             cutter.subprocess.run, cutter._verified_clip_duration, cutter.speech.is_available,
             cutter.speech.get_speech_segments)

    cutter._run_download = fake_run_download
    cutter.get_mean_volume = fake_get_mean_volume
    cutter.get_silences = fake_get_silences
    cutter.subprocess.run = lambda cmd, *a, **kw: _Result()
    cutter._verified_clip_duration = lambda path: 10.0
    cutter.speech.is_available = lambda: True
    cutter.speech.preload = lambda *a, **k: None  # настоящая модель в тестах не грузится
    cutter.speech.get_speech_segments = fake_speech_segments
    try:
        with tempfile.TemporaryDirectory() as out_dir:
            cutter.create_clips(
                "https://example.invalid/vod", MOMENTS,
                max_duration=45, output_dir=out_dir,
                re_encode=False, use_asr=True, subtitles=False,
                burn_subs=False, auto_title=False, vertical_mode="off",
            )
    finally:
        (cutter._run_download, cutter.get_mean_volume, cutter.get_silences,
         cutter.subprocess.run, cutter._verified_clip_duration, cutter.speech.is_available,
         cutter.speech.get_speech_segments) = saved
    return calls


print("ASR дал фразы — звук буфера не разбирается вовсе")
got = run_with(FAKE_SEGMENTS)
check("volumedetect не запускался", got['volume'], 0)
check("silencedetect не запускался", got['silences'], 0)

print()
print("ASR ничего не дал — паузы считаются, по разу на клип")
got = run_with([])
check("volumedetect по разу на каждый из двух клипов", got['volume'], 2)
check("silencedetect по разу на каждый из двух клипов", got['silences'], 2)

print()
print("-vn и отмена: обе команды читают только звук через ограниченный запуск")
saved_run = cutter.progress.run_cancellable
seen = []
try:
    cutter.progress.run_cancellable = lambda cmd, *a, **kw: (
        seen.append((list(cmd), kw)), _Result())[1]
    cutter.get_mean_volume("buffer.mp4")
    cutter.get_silences("buffer.mp4")
finally:
    cutter.progress.run_cancellable = saved_run

check("volumedetect с -vn", "-vn" in seen[0][0], True)
check("silencedetect с -vn", "-vn" in seen[1][0], True)
check("-vn стоит после входного файла, то есть относится к выходу",
      all(cmd.index("-vn") > cmd.index("-i") for cmd, _ in seen), True)
check("оба прохода ограничены по времени",
      all(kwargs.get("timeout") == cutter.SILENCE_PROBE_TIMEOUT for _, kwargs in seen), True)

def cancelled(*args, **kwargs):
    raise InterruptedError("cancelled")

try:
    cutter.progress.run_cancellable = cancelled
    for name, probe in (("volume", cutter.get_mean_volume),
                        ("silences", cutter.get_silences)):
        try:
            probe("buffer.mp4")
            check(f"{name} передаёт отмену", False, True)
        except InterruptedError:
            check(f"{name} передаёт отмену", True, True)
finally:
    cutter.progress.run_cancellable = saved_run

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
