"""Render failures shown to a clip owner must not reveal internal locations."""
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "src")]

from jobs import bus, queue, render_requests, rerender, rerender_framing  # noqa: E402
from api.routers import public  # noqa: E402
from rq.job import Job as RQJob, JobStatus  # noqa: E402


SECRET_PATH = "/app/output/private/clip.mp4"
SECRET_URL = "https://media.example/clip.mp4?token=SECRET-TOKEN"
MESSAGE = f"Не удалось обработать {SECRET_PATH}; источник {SECRET_URL}"


def safe(message):
    assert SECRET_PATH not in message, message
    assert SECRET_URL not in message, message
    assert "SECRET-TOKEN" not in message, message
    assert "Не удалось обработать" in message, message


item = {"clip_url": "/files/owned/clip.mp4", "new_title": "new"}
with patch.object(rerender, "burn", side_effect=rerender.RerenderError(502, MESSAGE)):
    result = rerender.attempt(item, None)
assert result["status"] == 502 and result["error_type"] == "error"
safe(result["error"])

with patch.object(rerender, "burn", side_effect=RuntimeError(MESSAGE)):
    result = rerender.attempt(item, None)
assert result["status"] == 500
safe(result["error"])

# A result written before the fix must also be safe when the owner polls it.
old = {"ok": False, "error": MESSAGE, "refusal": MESSAGE,
       "results": [{"ok": False, "error": MESSAGE, "refusal": MESSAGE}]}
renewed = render_requests._fresh_urls(old, "owner")
assert old["error"] == MESSAGE, "read-time cleanup mutated the database value"
for entry in (renewed, renewed["results"][0]):
    safe(entry["error"])
    safe(entry["refusal"])

# A queued framing refusal must not persist raw exception details either.
with patch.object(rerender, "render_owner", return_value=None), \
     patch.object(rerender_framing, "render_framing",
                  side_effect=rerender.RerenderError(400, MESSAGE, error_type="refusal")):
    framing = rerender_framing.run_framing({"mode": "blur"}, user_id=None)
for entry in (framing, framing["results"][0]):
    safe(entry["error"])
    safe(entry["refusal"])

http_error = public._render_http_error(rerender.RerenderError(502, MESSAGE))
assert http_error.status_code == 502
safe(http_error.detail)

# If the DB result is still pending, the status route falls back to RQ.
owner = uuid.uuid4()
rq_result = SimpleNamespace(
    func_name=queue.RENDER_FUNC, meta={"user_id": str(owner)},
    get_status=lambda: JobStatus.FINISHED,
    return_value=lambda: old,
)
with patch.object(render_requests, "status", return_value={"status": "running"}), \
     patch.object(bus, "raw_client", return_value=object()), \
     patch.object(RQJob, "fetch", return_value=rq_result):
    polled = queue.render_status(str(uuid.uuid4()), owner)
assert polled["status"] == "done"
for entry in (polled, polled["results"][0]):
    safe(entry["error"])
    safe(entry["refusal"])

print("render error redaction OK")
