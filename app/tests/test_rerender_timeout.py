"""A stalled queued rerender releases its FFmpeg child before RQ's deadline."""
import os
import pathlib
import subprocess
import sys
import tempfile
import time

if sys.platform.startswith("linux"):
    app = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:0] = [app, os.path.join(app, "src")]
    import progress
    from jobs import rerender

    child_pid_file = pathlib.Path(tempfile.gettempdir()) / (
        f"peakclip-render-timeout-{os.getpid()}-{time.time_ns()}.pid")
    script = (
        "import subprocess,sys,time; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        "open(sys.argv[1],'w').write(str(child.pid)); time.sleep(60)"
    )
    original_timeout = rerender.RENDER_ENCODE_TIMEOUT
    rerender.RENDER_ENCODE_TIMEOUT = 0.3
    progress.reset()
    try:
        try:
            rerender._run_render_ffmpeg(
                [sys.executable, "-c", script, str(child_pid_file)])
            raise AssertionError("rerender must time out")
        except subprocess.TimeoutExpired:
            pass
        assert child_pid_file.exists(), "child process was not started"
        child_pid = int(child_pid_file.read_text())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                state = pathlib.Path(f"/proc/{child_pid}/stat").read_text().split()[2]
                if state == "Z":
                    break
            except FileNotFoundError:
                break
            time.sleep(0.02)
        else:
            raise AssertionError(f"timed-out rerender left child {child_pid} running")
        assert not progress._active_procs
    finally:
        rerender.RENDER_ENCODE_TIMEOUT = original_timeout
        child_pid_file.unlink(missing_ok=True)
        progress.reset()
