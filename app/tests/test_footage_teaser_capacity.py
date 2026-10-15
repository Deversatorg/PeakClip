"""An uncached teaser must share the pilot's bounded FFmpeg capacity."""
import os
import sys
import tempfile
import uuid
from contextlib import nullcontext
from threading import BoundedSemaphore
from types import SimpleNamespace
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

from fastapi import HTTPException  # noqa: E402
from api import footage_slots  # noqa: E402
from api.routers import public  # noqa: E402
import footage  # noqa: E402


owner = str(uuid.uuid4())
item = {"id": "o_test", "kind": "own", "source": "", "media_type": "video"}
with tempfile.TemporaryDirectory(prefix="peakclip-teaser-capacity-") as folder:
    source = os.path.join(folder, "source.mp4")
    with open(source, "wb") as handle:
        handle.write(b"test source")
    item["source"] = source
    with patch.object(footage, "STORE_DIR", folder), \
            patch.object(footage, "_find", return_value=item), \
            patch.object(footage, "_probe", return_value={
                "width": 320, "height": 240, "duration": 20.0}), \
            patch.object(footage.subprocess, "run") as encode, \
            patch.object(public, "live_owner_slot", return_value=nullcontext()), \
            patch.object(footage_slots.settings, "redis_url", ""), \
            patch.object(footage_slots, "_local_slots", BoundedSemaphore(2)):
        with footage_slots.slot(), footage_slots.slot():
            try:
                public.footage_teaser("o_test", user=SimpleNamespace(id=owner))
            except HTTPException as exc:
                assert exc.status_code == 503, exc.detail
                assert exc.detail == "footage_busy"
            else:
                raise AssertionError("uncached teaser bypassed both busy FFmpeg slots")
        encode.assert_not_called()

        with patch.object(footage_slots.settings, "pilot_paused", True):
            try:
                public.footage_teaser("o_test", user=SimpleNamespace(id=owner))
            except HTTPException as exc:
                assert exc.status_code == 503, exc.detail
                assert exc.detail == "pilot_paused"
            else:
                raise AssertionError("paused pilot admitted a cold teaser encode")
        encode.assert_not_called()

        class InlineThread:
            def __init__(self, *, target, **_kwargs):
                self.target = target

            def start(self):
                self.target()

        with patch.object(footage, "catalog", return_value=[item]), \
                patch.object(footage.threading, "Thread", InlineThread):
            with footage_slots.slot(), footage_slots.slot():
                footage.warm_teasers(owner, False, guard=lambda: nullcontext(),
                                     encode_guard=footage_slots.slot)
        encode.assert_not_called()

        # A teaser already on disk is an ordinary authenticated file read.
        cached = os.path.join(folder, "teasers", owner, "o_test.mp4")
        os.makedirs(os.path.dirname(cached), exist_ok=True)
        with open(cached, "wb") as handle:
            handle.write(b"cached")
        with footage_slots.slot(), footage_slots.slot():
            response = public.footage_teaser("o_test", user=SimpleNamespace(id=owner))
            assert response.path == cached
        encode.assert_not_called()

print("footage teaser: uncached encodes bounded, cached reads available")
