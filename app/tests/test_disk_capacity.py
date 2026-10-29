"""Low-water admission checks every writable media volume independently."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]),
                str(Path(__file__).resolve().parents[1] / "src")]
from disk_capacity import DiskCapacityError, require_free_disk
from jobs import rerender, rerender_framing


with tempfile.TemporaryDirectory() as temp:
    output = os.path.join(temp, "output")
    cache = os.path.join(temp, "cache")
    os.mkdir(output)
    os.mkdir(cache)

    with patch("disk_capacity.shutil.disk_usage", side_effect=lambda path:
               SimpleNamespace(free=50 if path == output else 5)) as measure:
        try:
            require_free_disk((output, cache), min_free_bytes=10)
            raise AssertionError("low cache volume was accepted")
        except DiskCapacityError as exc:
            assert exc.code == "disk_space_low"
            assert exc.path == cache and exc.free_bytes == 5
            assert cache not in str(exc) and "5" not in str(exc)
        assert measure.call_count == 2

    with patch("disk_capacity.shutil.disk_usage", return_value=SimpleNamespace(free=10)):
        require_free_disk((output, cache), min_free_bytes=10)

    with patch("disk_capacity.shutil.disk_usage") as measure:
        try:
            require_free_disk((os.path.join(temp, "missing"),), min_free_bytes=10)
            raise AssertionError("missing mount was accepted")
        except DiskCapacityError as exc:
            assert exc.free_bytes is None
        measure.assert_not_called()

    with patch("disk_capacity.shutil.disk_usage") as measure:
        require_free_disk((output, cache), min_free_bytes=0)
        measure.assert_not_called()

    # Work that waited in the render queue must check again before locating
    # clip media or starting ffmpeg, and preserve a machine-readable refusal.
    with patch("jobs.rerender.require_free_disk",
               side_effect=DiskCapacityError(output, 10, 5)), \
         patch("jobs.rerender.locate") as locate:
        title_result = rerender.attempt({"clip_url": "/files/a/b.mp4",
                                         "new_title": "test"}, None)
        assert title_result["status"] == 503
        assert title_result["error_type"] == "capacity"
        locate.assert_not_called()

    with patch("jobs.rerender.require_free_disk",
               side_effect=DiskCapacityError(cache, 10, 5)), \
         patch("jobs.rerender_framing.locate_and_validate") as locate:
        try:
            rerender_framing.render_framing({}, None)
            raise AssertionError("framing render bypassed disk guard")
        except rerender.RerenderError as exc:
            assert exc.status == 503 and exc.error_type == "capacity"
        locate.assert_not_called()

print("disk capacity: volumes, threshold, missing mount and render workers OK")
