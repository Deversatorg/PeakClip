"""Cancel a real child process while vertical scene analysis reads media."""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import framing
import progress


def _run_probe(probe, errors):
    try:
        probe()
    except Exception as exc:
        errors.append(type(exc))


if os.name == "posix":
    with tempfile.TemporaryDirectory() as folder:
        fake_ffmpeg = os.path.join(folder, "ffmpeg")
        with open(fake_ffmpeg, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nexec sleep 30\n")
        os.chmod(fake_ffmpeg, 0o755)
        original_ffmpeg = framing.FFMPEG
        framing.FFMPEG = fake_ffmpeg
        try:
            for probe in (
                lambda: framing.sample_frames("unused", height=270, duration=5),
                lambda: framing.audio_envelope("unused", duration=5),
            ):
                progress.reset()
                errors = []
                thread = threading.Thread(target=lambda: _run_probe(probe, errors))
                thread.start()
                try:
                    deadline = time.monotonic() + 5
                    while not progress._active_procs and time.monotonic() < deadline:
                        time.sleep(0.01)
                    assert progress._active_procs, "scene analysis child was not registered"
                    progress.request_cancel()
                    thread.join(5)
                    assert not thread.is_alive(), "cancelled scene analysis kept the worker busy"
                    assert errors == [InterruptedError], errors
                    assert not progress._active_procs
                finally:
                    progress.request_cancel()
                    thread.join(5)
        finally:
            framing.FFMPEG = original_ffmpeg
            progress.reset()
