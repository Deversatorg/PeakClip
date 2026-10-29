"""A stalled title probe releases FFmpeg and does not hide user cancellation."""
import os
import pathlib
import sys
import tempfile
import threading
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

from api import helpers
import progress


if sys.platform.startswith("linux"):
    def wait_for_pids(path):
        deadline = time.monotonic() + 5
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert path.exists(), "fake title FFmpeg did not start"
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
        raise AssertionError(f"title probe left a process running: {pids}")


    with tempfile.TemporaryDirectory() as folder:
        fake_ffmpeg = pathlib.Path(folder) / "ffmpeg"
        fake_ffmpeg.write_text(
            "#!/usr/bin/env python3\n"
            "import subprocess,sys,time,os\n"
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'], "
            "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
            "with open(os.environ['PEAKCLIP_TEST_TITLE_PIDS'],'w') as out: "
            "out.write(f'{os.getpid()} {child.pid}')\n"
            "time.sleep(30)\n", encoding="utf-8")
        fake_ffmpeg.chmod(0o755)
        original_ffmpeg = helpers.FFMPEG
        original_timeout = helpers.TITLE_BOX_PROBE_TIMEOUT
        original_pid_path = os.environ.get("PEAKCLIP_TEST_TITLE_PIDS")
        helpers.FFMPEG = str(fake_ffmpeg)
        helpers.TITLE_BOX_PROBE_TIMEOUT = 2
        try:
            progress.reset()
            timed_pids = pathlib.Path(folder) / "timed.pids"
            os.environ["PEAKCLIP_TEST_TITLE_PIDS"] = str(timed_pids)
            started = time.monotonic()
            result = helpers._measure_title_box(
                folder, "tiktok_classic", {"plate": True}, "Timeout probe", (720, 1280))
            assert result is None, "timeout must use the existing plate fallback"
            assert time.monotonic() - started < 8
            assert_stopped(wait_for_pids(timed_pids))
            assert not progress._active_procs

            progress.reset()
            cancel_pids = pathlib.Path(folder) / "cancel.pids"
            os.environ["PEAKCLIP_TEST_TITLE_PIDS"] = str(cancel_pids)
            errors = []

            def measure():
                try:
                    helpers._measure_title_box(
                        folder, "tiktok_classic", {"plate": True},
                        "Cancel probe", (720, 1280))
                except Exception as exc:
                    errors.append(type(exc))

            worker = threading.Thread(target=measure)
            worker.start()
            try:
                pids = wait_for_pids(cancel_pids)
                progress.request_cancel()
                worker.join(5)
                assert not worker.is_alive(), "cancelled title probe stayed blocked"
                assert errors == [InterruptedError], errors
                assert_stopped(pids)
                assert not progress._active_procs
            finally:
                progress.request_cancel()
                worker.join(5)
        finally:
            helpers.FFMPEG = original_ffmpeg
            helpers.TITLE_BOX_PROBE_TIMEOUT = original_timeout
            if original_pid_path is None:
                os.environ.pop("PEAKCLIP_TEST_TITLE_PIDS", None)
            else:
                os.environ["PEAKCLIP_TEST_TITLE_PIDS"] = original_pid_path
            progress.reset()
