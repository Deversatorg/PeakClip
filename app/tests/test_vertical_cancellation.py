"""Vertical FFmpeg passes stop when their pipeline is cancelled."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import progress
import vertical


progress.reset()
started = threading.Event()
outcome = []


def run_long_vertical_pass():
    started.set()
    try:
        vertical._run_ffmpeg(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            "Test vertical render")
    except InterruptedError:
        outcome.append("cancelled")


thread = threading.Thread(target=run_long_vertical_pass)
thread.start()
assert started.wait(2), "vertical render thread did not start"
deadline = time.monotonic() + 5
while not progress._active_procs and time.monotonic() < deadline:
    time.sleep(0.01)
assert progress._active_procs, "vertical FFmpeg process was not registered"

progress.request_cancel()
thread.join(5)
assert not thread.is_alive(), "cancelled vertical render kept waiting"
assert outcome == ["cancelled"]
assert not progress._active_procs
progress.reset()
