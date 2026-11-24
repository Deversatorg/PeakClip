"""Клип попадает на страницу сразу, как готов, а не после всей нарезки.

Прогон из пяти клипов идёт минуты, и всё это время смотреть было не на что —
хотя первый клип лежал на диске уже через минуту. Теперь cutter сообщает о
каждом готовом клипе обработчиком (`on_clip`), а веб-слой сразу кладёт его в
ответ опроса.

Ломается это тихо: клипы всё равно появятся в конце, просто ждать снова
придётся до последнего. Поэтому проверяется не «список непустой», а «запись
пришла ДО того, как нарезка закончилась».

    py tests/test_live_clips.py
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


def check_true(name, condition, detail=""):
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
    {'time': '0:01:00', 'event_seconds': 60.0, 'clip_start': 55.0, 'clip_end': 65.0,
     'mode': 'highlights'},
    {'time': '0:02:00', 'event_seconds': 120.0, 'clip_start': 115.0, 'clip_end': 125.0,
     'mode': 'highlights'},
]

published = []          # (сколько клипов уже готово к этому моменту, имя файла)
finished = {"done": False}


def fake_speech_segments(path, model, language, audio_filter, **kwargs):
    segs = [{'start': 0.0, 'end': 14.0, 'text': 'фраза', 'words': []}]
    return (segs, 'ru', 1.0) if kwargs.get('with_confidence') else (segs, 'ru')


saved = (cutter._run_download, cutter.subprocess.run, cutter._verified_clip_duration,
         cutter.speech.is_available, cutter.speech.get_speech_segments)
cutter._run_download = lambda *a, **kw: None
cutter.subprocess.run = lambda cmd, *a, **kw: _Result()
cutter._verified_clip_duration = lambda path: 10.0
cutter.speech.is_available = lambda: True
cutter.speech.preload = lambda *a, **k: None  # настоящая модель в тестах не грузится
cutter.speech.get_speech_segments = fake_speech_segments

try:
    with tempfile.TemporaryDirectory() as out_dir:
        records = cutter.create_clips(
            "https://example.invalid/vod", MOMENTS,
            max_duration=45, output_dir=out_dir,
            re_encode=False, use_asr=True, subtitles=False,
            burn_subs=False, auto_title=False, vertical_mode="off",
            on_clip=lambda rec: published.append((finished["done"], rec["clip"])),
        )
        finished["done"] = True
finally:
    (cutter._run_download, cutter.subprocess.run, cutter._verified_clip_duration,
     cutter.speech.is_available, cutter.speech.get_speech_segments) = saved

print("каждый клип объявлен по ходу нарезки")
check("объявлено столько же, сколько нарезано", len(published), len(records))
check_true("и ни один не дождался конца прогона",
           all(not was_done for was_done, _ in published),
           f"(отметки: {[w for w, _ in published]})")
check("порядок совпадает с итоговым",
      [name for _, name in published], [r["clip"] for r in records])

print()
print("готовая запись, а не заготовка")
# Обработчик получает ту же запись, что уходит в clips.csv: если бы он звался
# раньше времени, в ней не было бы ни имени файла, ни длительности.
first = records[0]
for field in ("clip", "event_time", "duration_s", "boundary_source"):
    check_true(f"поле {field} заполнено", bool(first.get(field) or first.get(field) == 0),
               f"(получено {first.get(field)!r})")

print()
print("сбой обработчика не роняет нарезку")
# Показ — дело десятое: если страница не смогла принять клип, клипы всё равно
# должны дорезаться до конца.
def explode(rec):
    raise RuntimeError("обработчик упал")


saved = (cutter._run_download, cutter.subprocess.run, cutter._verified_clip_duration,
         cutter.speech.is_available, cutter.speech.get_speech_segments)
cutter._run_download = lambda *a, **kw: None
cutter.subprocess.run = lambda cmd, *a, **kw: _Result()
cutter._verified_clip_duration = lambda path: 10.0
cutter.speech.is_available = lambda: True
cutter.speech.preload = lambda *a, **k: None  # настоящая модель в тестах не грузится
cutter.speech.get_speech_segments = fake_speech_segments
try:
    with tempfile.TemporaryDirectory() as out_dir:
        records = cutter.create_clips(
            "https://example.invalid/vod", MOMENTS,
            max_duration=45, output_dir=out_dir,
            re_encode=False, use_asr=True, subtitles=False,
            burn_subs=False, auto_title=False, vertical_mode="off",
            on_clip=explode)
finally:
    (cutter._run_download, cutter.subprocess.run, cutter._verified_clip_duration,
     cutter.speech.is_available, cutter.speech.get_speech_segments) = saved

check("все клипы нарезаны, несмотря на падающий обработчик",
      len(records), len(MOMENTS))

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
