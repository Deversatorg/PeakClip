"""Active encode subprocesses are registered and stop on pipeline cancel."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import progress


class FakeProcess:
    def __init__(self, cmd, **kwargs):
        self.returncode = 0
        self.terminated = False

    def communicate(self):
        progress.request_cancel()
        return "out", "err"

    def terminate(self):
        self.terminated = True
        self.returncode = -15


print("cancel interrupts active encode process")
saved_popen = progress.subprocess.Popen
created = []

def fake_popen(cmd, **kwargs):
    proc = FakeProcess(cmd, **kwargs)
    created.append(proc)
    return proc

progress.subprocess.Popen = fake_popen
progress.reset()
try:
    try:
        progress.run_cancellable(["ffmpeg", "-i", "input.mp4"])
        raise AssertionError("expected cancellation to interrupt the encode")
    except InterruptedError:
        pass
    assert created[0].terminated
    assert created[0] not in progress._active_procs
    print("  ok  registered process is terminated and removed")
finally:
    progress.subprocess.Popen = saved_popen
    progress.reset()

print("captured FFmpeg-style output uses subprocess.run semantics")
result = progress.run_cancellable(
    [sys.executable, "-c", "print('encoded')"],
    capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
)
assert result.stdout.strip() == "encoded" and result.returncode == 0

print("real active process is terminated promptly")
started = threading.Event()
outcome = []

def run_long_encode():
    try:
        started.set()
        progress.run_cancellable([sys.executable, "-c", "import time; time.sleep(30)"],
                                 check=True)
    except InterruptedError:
        outcome.append("cancelled")

thread = threading.Thread(target=run_long_encode)
thread.start()
assert started.wait(2)
deadline = time.monotonic() + 5
while not progress._active_procs and time.monotonic() < deadline:
    time.sleep(0.01)
assert progress._active_procs, "encode process did not start"
progress.request_cancel()
thread.join(5)
assert not thread.is_alive() and outcome == ["cancelled"]
assert not progress._active_procs
progress.reset()
