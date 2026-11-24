"""Сбой одного клипа не роняет остальные.

Раньше цикл нарезки ловил только сбой ffmpeg (CalledProcessError). Любая
другая ошибка одного клипа — не скачался кусок записи, упал перенос файла,
вертикаль, название — обрывала весь цикл, и прогон падал целиком, хотя
остальные клипы нарезались бы. Теперь пропускается только этот клип (прогон
становится «частичным», src/pipeline.py), а если не вышло ни одного — наружу
уходит первая ошибка: в ней причина, понятная человеку.

    py tests/test_clip_isolation.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import cutter

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


class _Result:
    returncode = 0
    stdout = ""
    stderr = ""


MOMENTS = [
    {'time': '0:00:10', 'event_seconds': 10.0, 'clip_start': 5.0, 'clip_end': 15.0,
     'mode': 'highlights'},
    {'time': '0:05:00', 'event_seconds': 300.0, 'clip_start': 295.0, 'clip_end': 305.0,
     'mode': 'highlights'},
    {'time': '0:10:00', 'event_seconds': 600.0, 'clip_start': 595.0, 'clip_end': 605.0,
     'mode': 'highlights'},
]


def fake_speech_segments(path, model, language, audio_filter, **kwargs):
    segs = [{'start': 0.0, 'end': 14.0, 'text': 'фраза', 'words': []}]
    return (segs, 'ru', 1.0) if kwargs.get('with_confidence') else (segs, 'ru')


def broken_download(bad):
    """Скачивание, которое падает на кусках вокруг моментов из `bad`."""
    def download(url, path, start, end, *args, **kwargs):
        if any(start <= moment <= end for moment in bad):
            raise RuntimeError("ERROR: Video unavailable")
    return download


def cut(download):
    cutter._run_download = download
    with tempfile.TemporaryDirectory() as out_dir:
        return cutter.create_clips(
            "https://example.invalid/vod", MOMENTS,
            max_duration=45, output_dir=out_dir,
            re_encode=False, use_asr=True, subtitles=False,
            burn_subs=False, auto_title=False, vertical_mode="off")


saved = (cutter._run_download, cutter.subprocess.run, cutter._verified_clip_duration,
         cutter.speech.is_available, cutter.speech.get_speech_segments, cutter.speech.preload)
cutter.subprocess.run = lambda cmd, *a, **kw: _Result()
cutter._verified_clip_duration = lambda path: 10.0
cutter.speech.is_available = lambda: True
cutter.speech.preload = lambda *a, **k: None
cutter.speech.get_speech_segments = fake_speech_segments

try:
    records = cut(broken_download({300.0}))
    check("один упавший клип не обрывает нарезку остальных", len(records) == 2,
          f"клипов: {len(records)}")
    check("вышли именно соседние клипы",
          sorted(r['candidate_id'] if r.get('candidate_id') else r['event_time'] for r in records)
          == sorted(['0:00:10', '0:10:00']),
          str([r.get('event_time') for r in records]))

    try:
        cut(broken_download({10.0, 300.0, 600.0}))
        check("если не вышло ни одного клипа, ошибка уходит наружу", False, "исключения нет")
    except RuntimeError as exc:
        check("если не вышло ни одного клипа, наружу уходит первая ошибка",
              "Video unavailable" in str(exc), str(exc))

    # Площадка закрыла всё видео — остальные клипы не пробуются. Считаем не
    # вызовы скачивания (их делает и фоновая предзагрузка), а клипы, за
    # которые взялся цикл.
    import contextlib
    import io

    def blocked(*args, **kwargs):
        raise cutter.SourceBlocked("YouTube просит подтвердить, что вы не бот")
    log = io.StringIO()
    try:
        with contextlib.redirect_stdout(log):
            cut(blocked)
        check("блокировка площадки останавливает нарезку", False, "исключения нет")
    except cutter.SourceBlocked:
        started = log.getvalue().count("--- Processing Clip")
        check("блокировка площадки останавливает нарезку на первом клипе", started == 1,
              f"начато клипов: {started}")

    def cancelled(*args, **kwargs):
        raise InterruptedError("Cancelled by user")
    try:
        cut(cancelled)
        check("отмена останавливает всю нарезку", False, "исключения нет")
    except InterruptedError:
        check("отмена останавливает всю нарезку", True)
finally:
    (cutter._run_download, cutter.subprocess.run, cutter._verified_clip_duration, cutter.speech.is_available,
     cutter.speech.get_speech_segments, cutter.speech.preload) = saved

if failures:
    print(f"\nПРОВАЛЫ: {failures}")
    sys.exit(1)
print("\nсбой одного клипа не роняет остальные")
