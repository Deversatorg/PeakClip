"""Regression tests for buffer cleanup after a clip is cut.

The buffer is ~90 MB per clip, so a cleanup that silently does nothing fills a
disk quietly. It did: cleanup used glob, stream titles become folder names, and
a title like "[DELAY] 010 !betboom" turns "[DELAY]" into a character class, so
the pattern matched nothing and eight buffers (750 MB) stayed on disk.

Real files in a temp folder — the bug lived in path semantics, so mocking the
filesystem would have hidden exactly the thing under test. No video, no network.

    py tests/test_cleanup.py
"""
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import cutter
import utils

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def make_case(folder_name):
    """One output folder with a buffer, its yt-dlp leftovers and a real clip."""
    root = tempfile.mkdtemp(prefix="peakclip_test_")
    folder = os.path.join(root, folder_name)
    os.makedirs(folder)
    buffer_file = os.path.join(folder, "buffer_1_0-28-45.mp4")
    for name in ("buffer_1_0-28-45.mp4",
                 "buffer_1_0-28-45.mp4.part",
                 "buffer_1_0-28-45.mp4.f303.mp4",
                 "clip_1_0-28-45.mp4",          # must survive
                 "clips.csv"):                  # must survive
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write("x")
    return root, folder, buffer_file


print("buffer cleanup")

# The folder name that broke it: brackets, spaces, exclamation marks.
root, folder, buffer_file = make_case("[DELAY] 010 ! !betboom_2849558123")
removed = cutter.remove_buffer_leftovers(buffer_file)
left = sorted(os.listdir(folder))
check("removes buffer and leftovers in a bracketed folder", removed, 3)
check("keeps the clip and the index", left, ["clip_1_0-28-45.mp4", "clips.csv"])
shutil.rmtree(root, ignore_errors=True)

# Ordinary name: the path that always worked, kept as a guard.
root, folder, buffer_file = make_case("@ravshann_2858844591")
removed = cutter.remove_buffer_leftovers(buffer_file)
check("removes buffer and leftovers in a plain folder", removed, 3)
check("keeps the clip and the index", sorted(os.listdir(folder)),
      ["clip_1_0-28-45.mp4", "clips.csv"])
shutil.rmtree(root, ignore_errors=True)

# Other titles that survive sanitize_filename: it strips ? and * (illegal on
# Windows) but keeps brackets, which are exactly the ones glob reads as syntax.
for tricky in ("100% КЕКВ_1", "[18+] нарезка_2", "стрим [2] финал_3"):
    root, folder, buffer_file = make_case(tricky)
    removed = cutter.remove_buffer_leftovers(buffer_file)
    check(f"cleans folder named {tricky!r}", removed, 3)
    shutil.rmtree(root, ignore_errors=True)

# Nothing to clean, and a folder that is already gone: both are normal after a
# failed download, and neither may raise.
root, folder, buffer_file = make_case("plain_1")
os.remove(os.path.join(folder, "buffer_1_0-28-45.mp4"))
os.remove(os.path.join(folder, "buffer_1_0-28-45.mp4.part"))
os.remove(os.path.join(folder, "buffer_1_0-28-45.mp4.f303.mp4"))
check("no leftovers -> nothing removed", cutter.remove_buffer_leftovers(buffer_file), 0)
shutil.rmtree(root, ignore_errors=True)
check("missing folder -> no exception", cutter.remove_buffer_leftovers(buffer_file), 0)

print("замок прогона: PID не является опознанием")
# Настоящий отказ, а не выдуманный: замок с PID 25 пролежал в папке VOD четыре
# дня, контейнер за это время перезапускался, номер 25 достался вспомогательному
# процессу multiprocessing — и проверка «процесс жив?» отвечала «да». Папка VOD
# оказалась заблокирована навсегда, а человек видел «Another Peakclip run (PID
# 25) is already processing this VOD».
with tempfile.TemporaryDirectory() as tmp:
    lock = os.path.join(tmp, utils._LOCK_FILENAME)

    # Замок нового формата от чужого запуска, чей PID теперь занят кем-то другим.
    with open(lock, "w", encoding="utf-8") as fh:
        json.dump({"pid": os.getpid(), "identity": "linux:НЕ-ТОТ-ЗАПУСК"}, fh)
    try:
        utils.acquire_run_lock(tmp)
        check_true("чужой отпечаток по живому PID замком не считается", True)
    except RuntimeError as e:
        check_true("чужой отпечаток по живому PID замком не считается", False, f"({e})")
    utils.release_run_lock(lock)

    # А совпавший отпечаток — считается: это и есть настоящий параллельный прогон.
    other_pid = os.getppid()
    identity = utils.process_identity(other_pid)
    if identity:
        with open(lock, "w", encoding="utf-8") as fh:
            json.dump({"pid": other_pid, "identity": identity}, fh)
        try:
            utils.acquire_run_lock(tmp)
            check_true("живой чужой прогон папку держит", False, "(замок не сработал)")
        except RuntimeError:
            check_true("живой чужой прогон папку держит", True)
        os.remove(lock)

    # Свой же брошенный замок забирается молча: сервер живёт долго и обязан
    # уметь повторить VOD после упавшего прогона, не перезапускаясь.
    with open(lock, "w", encoding="utf-8") as fh:
        json.dump({"pid": os.getpid(), "identity": utils.process_identity(os.getpid())}, fh)
    try:
        utils.acquire_run_lock(tmp)
        check_true("свой брошенный замок забирается", True)
    except RuntimeError as e:
        check_true("свой брошенный замок забирается", False, f"({e})")
    utils.release_run_lock(lock)

    # Старый формат — голое число. Опознать по нему нечего, поэтому такие
    # замки держатся ещё и сроком годности.
    with open(lock, "w", encoding="utf-8") as fh:
        fh.write(str(os.getppid()))
    old = time.time() - (utils._LOCK_MAX_AGE_HOURS + 1) * 3600
    os.utime(lock, (old, old))
    try:
        utils.acquire_run_lock(tmp)
        check_true("протухший замок старого формата снимается", True)
    except RuntimeError as e:
        check_true("протухший замок старого формата снимается", False, f"({e})")
    utils.release_run_lock(lock)

    # Испорченное содержимое не должно ронять прогон.
    with open(lock, "w", encoding="utf-8") as fh:
        fh.write("не число и не json")
    try:
        path = utils.acquire_run_lock(tmp)
        check_true("мусор в файле замка не роняет запуск", True)
        utils.release_run_lock(path)
    except Exception as e:
        check_true("мусор в файле замка не роняет запуск", False, f"({e})")

    # После снятия файла быть не должно.
    path = utils.acquire_run_lock(tmp)
    utils.release_run_lock(path)
    check_true("снятый замок не оставляет файла", not os.path.exists(lock))

check("несуществующий процесс отпечатка не имеет", utils.process_identity(999999), None)
check_true("у текущего процесса отпечаток есть",
           bool(utils.process_identity(os.getpid())))


print()
if failures:
    print(f"{len(failures)} check(s) failed")
    sys.exit(1)
print("all checks passed")
