"""Light-ASD media reads obey the analysis deadline and user cancellation."""
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

import asd
import progress


def interrupted(*args, **kwargs):
    raise InterruptedError("cancelled")


original_available = asd.available
original_read_mfcc = asd._read_mfcc
try:
    asd.available = lambda: True
    asd._read_mfcc = interrupted
    try:
        asd.speaking_scores("unused", [object(), object()],
                            SimpleNamespace(duration=5), 100, duration=5)
        raise AssertionError("user cancellation was swallowed by the ASD fallback")
    except InterruptedError:
        pass
finally:
    asd.available = original_available
    asd._read_mfcc = original_read_mfcc


if sys.platform.startswith("linux"):
    def wait_for_pid_file(path):
        deadline = time.monotonic() + 5
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert path.exists(), "fake FFmpeg did not start"
        return [int(value) for value in path.read_text().split()]


    def assert_stopped(pids):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            states = []
            for pid in pids:
                try:
                    states.append(pathlib.Path(f"/proc/{pid}/stat").read_text().split()[2])
                except FileNotFoundError:
                    continue
            if all(state == "Z" for state in states):
                return
            time.sleep(0.02)
        raise AssertionError(f"Light-ASD left a process running: {pids}")


    with tempfile.TemporaryDirectory() as folder:
        fake_ffmpeg = pathlib.Path(folder) / "ffmpeg"
        fake_ffmpeg.write_text(
            "#!/usr/bin/env python3\n"
            "import subprocess,sys,time,os\n"
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'], "
            "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
            "with open(sys.argv[sys.argv.index('-i')+1],'w') as out: "
            "out.write(f'{os.getpid()} {child.pid}')\n"
            "time.sleep(30)\n", encoding="utf-8")
        fake_ffmpeg.chmod(0o755)
        original_ffmpeg = asd.FFMPEG
        asd.FFMPEG = str(fake_ffmpeg)
        try:
            progress.reset()
            timeout_pids = pathlib.Path(folder) / "timeout.pids"
            started = time.monotonic()
            try:
                list(asd._iter_frames(str(timeout_pids), 0, 5, 16, 16, 2,
                                      deadline=time.monotonic() + 2))
                raise AssertionError("stalled frame read did not time out")
            except TimeoutError:
                pass
            assert time.monotonic() - started < 8
            assert_stopped(wait_for_pid_file(timeout_pids))
            assert not progress._active_procs

            progress.reset()
            cancel_pids = pathlib.Path(folder) / "cancel.pids"
            errors = []

            def read_frames():
                try:
                    list(asd._iter_frames(str(cancel_pids), 0, 5, 16, 16, 2,
                                          deadline=time.monotonic() + 10))
                except Exception as exc:
                    errors.append(type(exc))

            worker = threading.Thread(target=read_frames)
            worker.start()
            try:
                pids = wait_for_pid_file(cancel_pids)
                progress.request_cancel()
                worker.join(5)
                assert not worker.is_alive(), "cancelled frame read stayed blocked"
                assert errors == [InterruptedError], errors
                assert_stopped(pids)
                assert not progress._active_procs
            finally:
                progress.request_cancel()
                worker.join(5)

            progress.reset()
            import python_speech_features  # noqa: F401 - exclude import cost from this FFmpeg timeout check
            mfcc_pids = pathlib.Path(folder) / "mfcc.pids"
            try:
                asd._read_mfcc(str(mfcc_pids), 0, 5,
                               deadline=time.monotonic() + 2)
                raise AssertionError("stalled MFCC read did not time out")
            except subprocess.TimeoutExpired:
                pass
            assert_stopped(wait_for_pid_file(mfcc_pids))
            assert not progress._active_procs
        finally:
            asd.FFMPEG = original_ffmpeg
            progress.reset()
