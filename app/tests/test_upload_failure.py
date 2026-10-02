"""Storage failure must not report a finished job with broken clip links."""
import os
import sys
import tempfile
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for path in (APP, os.path.join(APP, "src")):
    if path not in sys.path:
        sys.path.insert(0, path)

from jobs import runner  # noqa: E402


def pipeline_for(records, folder):
    def fake(_url, **kwargs):
        for record in records:
            kwargs["on_clip"](record)
        return {"clips": records, "output_dir": folder}
    return fake


def run_case(records, folder, store, plot_error=None):
    published = []
    with patch("pipeline.run_pipeline", pipeline_for(records, folder)), \
         patch.object(runner.blobs, "enabled", return_value=True), \
         patch.object(runner.uploads, "store_clip", side_effect=store), \
         patch.object(runner.uploads, "store_plot", side_effect=plot_error), \
         patch.object(runner, "_save_partial", side_effect=lambda _id, clips: published.append(list(clips))):
        try:
            result = runner._run_pipeline("https://www.twitch.tv/videos/123", {},
                                          "test-job", folder)
            return result, published, None
        except runner.IncompleteUpload as exc:
            return exc.result, published, exc


with tempfile.TemporaryDirectory() as folder:
    one = {"clip": "one.mp4", "duration_s": 1.0}
    attempts = 0

    def transient(_job, _record, _folder):
        global attempts
        attempts += 1
        if attempts == 1:
            raise ConnectionError("storage temporarily unavailable")
        return {"horizontal": "stored-one"}

    result, interim, failure = run_case([one], folder, transient)
    assert failure is None
    assert attempts == 2, "final collection should retry an interim upload failure"
    assert result["clips"][0]["files"]["horizontal"] == "stored-one"
    assert interim == [], "an unavailable clip must not appear during the run"

    two = {"clip": "two.mp4", "duration_s": 1.0}

    def partial(_job, record, _folder):
        if record["clip"] == "two.mp4":
            raise ConnectionError("storage remains unavailable")
        return {"horizontal": "stored-one"}

    result, interim, failure = run_case([one, two], folder, partial)
    assert isinstance(failure, runner.IncompleteUpload)
    assert failure.failed == 1
    assert [clip["clip"] for clip in result["clips"]] == ["one.mp4"]
    assert [clip["clip"] for clip in interim[-1]] == ["one.mp4"]

    result, _, failure = run_case([one, two], folder, partial,
                                  ConnectionError("plot unavailable"))
    assert isinstance(failure, runner.IncompleteUpload)
    assert [clip["clip"] for clip in result["clips"]] == ["one.mp4"]

print("storage failure: retry succeeded; persistent clip and plot failures kept playable clips")
