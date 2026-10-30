"""The GPU pipeline records file plans and never waits for object storage."""
import os
import sys
import tempfile
import uuid
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for path in (APP, os.path.join(APP, "src")):
    if path not in sys.path:
        sys.path.insert(0, path)

from jobs import runner  # noqa: E402


def fake_pipeline(_url, **kwargs):
    records = [{"clip": "one.mp4", "duration_s": 1.0},
               {"clip": "two.mp4", "duration_s": 1.0}]
    for record in records:
        kwargs["on_clip"](record)
    return {"clips": records, "output_dir": kwargs["output_dir"]}


with tempfile.TemporaryDirectory() as folder:
    staged = []
    job_id = str(uuid.uuid4())
    with patch("pipeline.run_pipeline", side_effect=fake_pipeline), \
         patch.object(runner.blobs, "enabled", return_value=True), \
         patch("jobs.publication.stage_clip",
               side_effect=lambda jid, record, directory: staged.append(
                   (jid, record["clip"], directory))), \
         patch.object(runner.uploads, "store_clip",
                      side_effect=AssertionError("GPU worker called S3")), \
         patch.object(runner.uploads, "store_plot",
                      side_effect=AssertionError("GPU worker called S3")):
        result = runner._run_pipeline("https://www.twitch.tv/videos/123", {},
                                      job_id, folder)

    assert [row[1] for row in staged] == ["one.mp4", "two.mp4"]
    assert all(row[0] == job_id and row[2] == folder for row in staged)
    assert [record["clip"] for record in result["clips"]] == ["one.mp4", "two.mp4"]
    assert all("files" not in record for record in result["clips"]), (
        "unconfirmed files must not be shown as published")

print("GPU render stages durable clip plans without object-storage I/O")
