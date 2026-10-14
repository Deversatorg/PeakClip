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
signed_url = "https://usher.ttvnw.net/api/channel/hls/demo.m3u8?sig=SECRET-SIGNATURE&token=SECRET-TOKEN"
with patch.object(runner.bus, "append_log", side_effect=lambda _job, line: forwarded.append(line)), \
     patch.object(runner.journal, "json_mode", return_value=False):
    stream = runner._LogStream("job-42", server_output)
    stream.write("  Could not read buffer geometry (Could not read video geometry from ")
    stream.write(f"{secret_path}: ffprobe failed).\n")
    stream.write(f"ERROR: unable to fetch {signed_url}: HTTP 403\n")
    stream.close()

assert secret_path in server_output.getvalue(), "operator diagnostics were unexpectedly removed"
assert forwarded and "Could not read buffer geometry" in forwarded[0]
assert secret_path not in forwarded[0], "private path reached the user-visible job log"
assert signed_url in server_output.getvalue(), "operator URL diagnostic was unexpectedly removed"
assert "HTTP 403" in forwarded[1], "useful download failure context was lost"
assert "SECRET-SIGNATURE" not in forwarded[1], "signed media URL reached the user-visible job log"
assert "SECRET-TOKEN" not in forwarded[1], "signed media token reached the user-visible job log"
