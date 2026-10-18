"""A retry after a lost upload response reuses the prepared owner item."""
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

from fastapi import HTTPException  # noqa: E402
from api.routers import public  # noqa: E402
import footage  # noqa: E402


class Upload:
    def __init__(self, body, title="  My   clip.mp4"):
        self.headers = {"x-footage-name": title}
        self.body = body

    async def stream(self):
        for offset in range(0, len(self.body), 3):
            yield self.body[offset:offset + 3]


class DisconnectedUpload(Upload):
    async def is_disconnected(self):
        return True


class InterruptedUpload(Upload):
    async def stream(self):
        yield b"partial source"
        raise RuntimeError("body stream interrupted")


class UndeclaredOversizedUpload(Upload):
    async def stream(self):
        yield b"x" * (1024 * 1024)
        yield b"y"


def wait_for_disconnect(_path, cancel_event=None):
    assert cancel_event is not None and cancel_event.wait(2), \
        "upload preparation did not observe the disconnected client"
    footage._check_upload_cancel(cancel_event)


def encode(command, **_kwargs):
    # Exercise the real metadata staging/publish path without invoking FFmpeg.
    for path in command:
        if path.endswith(("work.mp4", "preview.mp4", "thumb.jpg")):
            with open(path, "wb") as handle:
                handle.write(b"prepared")
    return SimpleNamespace(returncode=0)


async def upload(owner, body=b"source bytes", title="  My   clip.mp4"):
    return await public.footage_upload(Upload(body, title), SimpleNamespace(id=owner))


with tempfile.TemporaryDirectory(prefix="peakclip-upload-retry-") as folder, \
        patch.object(footage, "STORE_DIR", folder), \
        patch.object(public, "spend"), \
        patch.object(public, "_require_pilot_open"), \
        patch.object(footage.encoder, "video_args", return_value=["-c:v", "libx264"]), \
        patch.object(footage, "_probe", return_value={
            "width": 320, "height": 240, "duration": 2, "has_audio": False}), \
        patch.object(footage.subprocess, "run", side_effect=encode) as prepare:
    alice, bob = "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"
    first = asyncio.run(upload(alice))
    prepared_calls = prepare.call_count
    retry = asyncio.run(upload(alice, title="My clip.mp4"))
    assert retry == first, "lost response retry allocated another library item"
    assert prepare.call_count == prepared_calls, "retry encoded the source again"
    assert len(footage.catalog(alice, False)) == 1
    assert os.listdir(os.path.join(folder, "incoming")) == []
    meta_path = os.path.join(footage._prepared_dir(first["id"], alice), "meta.json")
    with open(meta_path, encoding="utf-8") as handle:
        meta = json.load(handle)
    assert meta["source_digest"] == hashlib.sha256(b"source bytes").hexdigest()

    with patch.object(footage, "OWN_LIMIT", 1):
        assert asyncio.run(upload(alice)) == first, "retry failed at library cap"
        try:
            asyncio.run(upload(alice, body=b"different bytes"))
        except HTTPException as exc:
            assert exc.status_code == 409
        else:
            raise AssertionError("new source bypassed library cap")
    assert os.listdir(os.path.join(folder, "incoming")) == []
    assert asyncio.run(upload(alice, body=b"different bytes"))["id"] != first["id"]
    assert asyncio.run(upload(alice, title="Different name.mp4"))["id"] != first["id"]
    assert asyncio.run(upload(bob))["id"] != first["id"], "dedupe crossed owner boundary"

    # Original sources were discarded; historical metadata cannot be matched safely.
    del meta["source_digest"]
    with open(meta_path, "w", encoding="utf-8") as handle:
        json.dump(meta, handle)
    migrated = asyncio.run(upload(alice))
    assert migrated["id"] != first["id"]
    footage.remove_own(alice, migrated["id"])
    replacement = asyncio.run(upload(alice))
    assert replacement["id"] not in (first["id"], migrated["id"])

    with patch.object(footage, "_probe", side_effect=footage.FootageError(400, "invalid")):
        try:
            asyncio.run(upload(alice, body=b"bad source"))
        except HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError("invalid source accepted")
    after_failure = asyncio.run(upload(alice, body=b"bad source"))
    assert after_failure["ready"]
    before_failed_encode = len(footage.catalog(alice, False))
    with patch.object(footage.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "ffmpeg")):
        try:
            asyncio.run(upload(alice, body=b"encode failure"))
        except HTTPException as exc:
            assert exc.status_code == 502
        else:
            raise AssertionError("failed encoding accepted")
    assert len(footage.catalog(alice, False)) == before_failed_encode
    assert not any(".tmp" in name for name in os.listdir(os.path.join(folder, "users", alice)))
    assert asyncio.run(upload(alice, body=b"encode failure"))["ready"]
    assert os.listdir(os.path.join(folder, "incoming")) == []

    before_disconnect = len(footage.catalog(alice, False))
    with patch.object(footage, "_probe", side_effect=wait_for_disconnect):
        try:
            asyncio.run(public.footage_upload(DisconnectedUpload(b"disconnected source"),
                                              SimpleNamespace(id=alice)))
        except HTTPException as exc:
            assert exc.status_code == 499
        else:
            raise AssertionError("disconnected upload continued to publication")
    assert len(footage.catalog(alice, False)) == before_disconnect
    assert os.listdir(os.path.join(folder, "incoming")) == []

    before_stream_failure = len(footage.catalog(alice, False))
    try:
        asyncio.run(public.footage_upload(InterruptedUpload(b""),
                                          SimpleNamespace(id=alice)))
    except RuntimeError as exc:
        assert str(exc) == "body stream interrupted", exc
    else:
        raise AssertionError("interrupted body stream was accepted")
    assert len(footage.catalog(alice, False)) == before_stream_failure
    assert os.listdir(os.path.join(folder, "incoming")) == [], (
        "interrupted upload left a partial file")

    with patch.object(public.settings, "footage_upload_mb", 1):
        try:
            asyncio.run(public.footage_upload(UndeclaredOversizedUpload(b""),
                                              SimpleNamespace(id=alice)))
        except HTTPException as exc:
            assert exc.status_code == 413, exc
        else:
            raise AssertionError("streamed body exceeded the byte cap")
    assert len(footage.catalog(alice, False)) == before_stream_failure
    assert os.listdir(os.path.join(folder, "incoming")) == [], (
        "oversized upload left a partial file")

cancel = threading.Event()
timer = threading.Timer(0.2, cancel.set)
started = time.monotonic()
timer.start()
try:
    try:
        footage._run_media([sys.executable, "-c", "import time; time.sleep(30)"],
                           timeout=35, check=True, cancel_event=cancel)
    except footage.FootageError as exc:
        assert exc.status == 499
    else:
        raise AssertionError("cancelled child process kept running")
finally:
    timer.join()
assert time.monotonic() - started < 5, "cancelled media process held its slot"

print("footage upload retry and disconnect: reuse, stream cap, cleanup, child cancellation")
