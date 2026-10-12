"""Hourly cleanup repairs a clip after its renderer exits mid-publication."""
import os
import sys
import tempfile
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

from jobs import cleanup, clip_versions


def run():
    with tempfile.TemporaryDirectory() as output:
        folder = os.path.join(output, "run")
        os.mkdir(folder)
        base = "clip"
        active = os.path.join(folder, clip_versions.main_names(base)["vertical"])
        with open(active, "wb") as handle:
            handle.write(b"old vertical")
        clip_versions.ensure(folder, base)
        clip_versions.begin_render_update(folder, base)
        replacement = os.path.join(folder, "replacement.mp4")
        with open(replacement, "wb") as handle:
            handle.write(b"new vertical")
        os.replace(replacement, active)

        with mock.patch.object(cleanup, "OUTPUT_DIR", output):
            live = cleanup.recover_interrupted_render_updates()
            assert live == {"recovered": 0, "active": 1, "errors": 0}, live
            with open(active, "rb") as handle:
                assert handle.read() == b"new vertical"

            # The kernel releases this lock on worker death. Its journal must
            # then restore the previous alias during the next hourly sweep.
            clip_versions.release_render_update(folder, base)
            recovered = cleanup.recover_interrupted_render_updates()
            assert recovered == {"recovered": 1, "active": 0, "errors": 0}, recovered
            with open(active, "rb") as handle:
                assert handle.read() == b"old vertical"
            assert not os.path.exists(os.path.join(folder, base + ".render-update.json"))


if __name__ == "__main__":
    run()
    print("render update cleanup passed")
