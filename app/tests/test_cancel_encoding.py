"""Active encode subprocesses are registered and stop on pipeline cancel."""
import os
import pathlib
import sys
import tempfile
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

print("wait exceptions terminate and unregister the active process")
class WaitFailureProcess:
    returncode = None
    terminated = False

    def communicate(self):
        raise RuntimeError("simulated wait interruption")

    def terminate(self):
        self.terminated = True
        self.returncode = -15

saved_popen = progress.subprocess.Popen
failed_wait = WaitFailureProcess()
progress.subprocess.Popen = lambda *a, **kw: failed_wait
progress.reset()
try:
    try:
        progress.run_cancellable(["fake-command"])
        raise AssertionError("expected communicate failure")
    except RuntimeError as exc:
        assert str(exc) == "simulated wait interruption"
    assert failed_wait.terminated
    assert failed_wait not in progress._active_procs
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

if sys.platform.startswith("linux"):
    print("cancel terminates descendants of an active process")
    # CI mounts tests/ read-only to the unprivileged application user.
    pid_file = (pathlib.Path(tempfile.gettempdir()) /
                f"peakclip-cancel-child-{os.getpid()}-{time.time_ns()}.pid")
    script = (
        "import subprocess,sys,time; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        "open(sys.argv[1],'w').write(str(child.pid)); time.sleep(60)"
    )
    tree_outcome = []

    def run_process_tree():
        try:
            progress.run_cancellable([sys.executable, "-c", script, str(pid_file)])
        except InterruptedError:
            tree_outcome.append("cancelled")

    progress.reset()
    tree_thread = threading.Thread(target=run_process_tree)
    tree_thread.start()
    deadline = time.monotonic() + 5
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert pid_file.exists(), "child process was not started"
    child_pid = int(pid_file.read_text())
    progress.request_cancel()
    tree_thread.join(5)
    assert not tree_thread.is_alive() and tree_outcome == ["cancelled"]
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
        raise AssertionError(f"child process {child_pid} remained alive after cancellation")
    assert not progress._active_procs
    pid_file.unlink(missing_ok=True)
    progress.reset()
