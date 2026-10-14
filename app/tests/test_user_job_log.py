"""Worker diagnostics shown in job status must not expose server file paths."""
import io
import os
import sys
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for path in (APP, os.path.join(APP, "src")):
    if path not in sys.path:
        sys.path.insert(0, path)

from jobs import runner  # noqa: E402


forwarded = []
server_output = io.StringIO()
secret_path = "/app/output/42/buffer_1.mp4"
with patch.object(runner.bus, "append_log", side_effect=lambda _job, line: forwarded.append(line)), \
     patch.object(runner.journal, "json_mode", return_value=False):
    stream = runner._LogStream("job-42", server_output)
    stream.write("  Could not read buffer geometry (Could not read video geometry from ")
    stream.write(f"{secret_path}: ffprobe failed).\n")
    stream.close()

assert secret_path in server_output.getvalue(), "operator diagnostics were unexpectedly removed"
assert forwarded and "Could not read buffer geometry" in forwarded[0]
assert secret_path not in forwarded[0], "private path reached the user-visible job log"
