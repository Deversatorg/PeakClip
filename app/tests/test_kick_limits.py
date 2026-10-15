"""Safety bounds for untrusted Kick replay responses and cache files."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import kick_vod


VIDEO_ID = "a15a5db2-1319-4c7a-a185-6b1a3968ef9a"
URL = f"https://kick.com/test_channel/videos/{VIDEO_ID}"
START = datetime(2026, 9, 1, 12, tzinfo=timezone.utc)


def message(index):
    return {"id": str(index), "created_at": (START + timedelta(seconds=index)).isoformat(),
            "content": "message", "sender": {"id": str(index)}}


def info():
    return {"id": VIDEO_ID, "channel": "test_channel", "channel_id": "77",
            "duration": 3600, "start_time": START.isoformat()}


class Response:
    def __init__(self, body, headers=None, chunks=None, status=200):
        self.status_code = status
        self.headers = headers or {}
        self.body = body
        self.chunks = chunks if chunks is not None else [body]
        self.closed = False

    def iter_content(self, chunk_size):
        yield from self.chunks

    def json(self):
        return json.loads(self.body)

    def close(self):
        self.closed = True


class KickLimitsTests(unittest.TestCase):
    def test_response_declared_and_streamed_size_limits(self):
        response = Response(b"{}", {"Content-Length": str(kick_vod.MAX_RESPONSE_BYTES + 1)})
        with self.assertRaises(kick_vod.KickReplayLimitError):
            kick_vod._response_body(response)

        # A missing/false Content-Length cannot bypass the byte counter.
        response = Response(b"12345", {"Content-Length": "1"}, [b"12", b"345"])
        with patch.object(kick_vod, "MAX_RESPONSE_BYTES", 4):
            with self.assertRaises(kick_vod.KickReplayLimitError):
                kick_vod._response_body(response)

        response = Response(b"12345", {}, [b"12345"])
        with patch.object(kick_vod, "MAX_RESPONSE_BYTES", 4):
            with self.assertRaises(kick_vod.KickReplayLimitError):
                kick_vod._response_body(response)

    def test_get_closes_response_when_body_limit_is_exceeded(self):
        response = Response(b"12345", {}, [b"12345"])
        with patch.object(kick_vod, "MAX_RESPONSE_BYTES", 4), \
             patch.object(kick_vod._SESSION, "get", return_value=response):
            with self.assertRaises(kick_vod.KickReplayLimitError):
                kick_vod._get("https://kick.com/api/v2/channels/77/messages")
        self.assertTrue(response.closed)

    def test_total_byte_limit_rejects_page_and_does_not_cache_partial_chat(self):
        with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as folder, \
             patch.object(kick_vod, "CACHE_DIR", folder), \
             patch.object(kick_vod, "MAX_RESPONSE_BYTES", 20), \
             patch.object(kick_vod, "MAX_REPLAY_BYTES", 3), \
             patch.object(kick_vod._SESSION, "get", return_value=Response(b"1234")):
            with self.assertRaises(kick_vod.KickReplayLimitError):
                kick_vod.chat(URL, info(), use_cache=False)
            self.assertFalse(os.path.exists(kick_vod._chat_cache_path(VIDEO_ID)))

    def test_page_and_message_caps_abort_without_partial_cache(self):
        cases = (
            ({"MAX_REPLAY_PAGES": 1}, [([], "100"), ([], None)]),
            ({"MAX_REPLAY_MESSAGES": 1}, [([message(1), message(2)], None)]),
        )
        for limits, pages in cases:
            with self.subTest(limits=limits), tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as folder, \
                 patch.object(kick_vod, "CACHE_DIR", folder), \
                 patch.multiple(kick_vod, **limits), \
                 patch.object(kick_vod, "_page", side_effect=pages):
                with self.assertRaises(kick_vod.KickReplayLimitError):
                    kick_vod.chat(URL, info(), use_cache=False)
                self.assertFalse(os.path.exists(kick_vod._chat_cache_path(VIDEO_ID)))
                self.assertFalse(any(name.startswith(".kick-") for name in os.listdir(folder)))

    def test_elapsed_limit_and_cancellation_are_prompt_and_leave_no_cache(self):
        with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as folder, \
             patch.object(kick_vod, "CACHE_DIR", folder), \
             patch.object(kick_vod, "MAX_REPLAY_SECONDS", -1), \
             patch.object(kick_vod, "_page") as fetch:
            with self.assertRaises(kick_vod.KickReplayLimitError):
                kick_vod.chat(URL, info(), use_cache=False)
            fetch.assert_not_called()
            self.assertFalse(os.path.exists(kick_vod._chat_cache_path(VIDEO_ID)))

        with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as folder, \
             patch.object(kick_vod, "CACHE_DIR", folder), \
             patch.object(kick_vod.progress, "check_cancelled", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                kick_vod.chat(URL, info(), use_cache=False)
            self.assertFalse(any(name.startswith(".kick-") for name in os.listdir(folder)))

    def test_cache_write_cap_has_no_partial_file_and_read_checks_size(self):
        with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as folder, \
             patch.object(kick_vod, "CACHE_DIR", folder), \
             patch.object(kick_vod, "MAX_CACHE_FILE_BYTES", 8), \
             patch.object(kick_vod, "_active_vod_ids", return_value=set()):
            path = kick_vod._chat_cache_path(VIDEO_ID)
            with self.assertRaises(kick_vod.KickReplayLimitError):
                kick_vod._atomic_json(path, {"text": "x" * 100})
            self.assertFalse(os.path.exists(path))
            self.assertFalse(any(name.startswith(".kick-") for name in os.listdir(folder)))

            with open(path, "wb") as handle:
                handle.write(b"x" * 9)
            self.assertIsNone(kick_vod._read_cache(path, VIDEO_ID))
            self.assertFalse(os.path.exists(path))

    def test_cache_prune_expiry_total_limit_and_active_run_safety(self):
        with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as folder, \
             patch.object(kick_vod, "CACHE_DIR", folder), \
             patch.object(kick_vod, "KICK_CACHE_TTL_SECONDS", 1000), \
             patch.object(kick_vod, "MAX_KICK_CACHE_BYTES", 6):
            active_id = "11111111-1111-4111-8111-111111111111"
            expired_id = "22222222-2222-4222-8222-222222222222"
            old_id = "33333333-3333-4333-8333-333333333333"

            def put(vod_id, size, age):
                path = os.path.join(folder, f"kick_chat_{vod_id}.json")
                with open(path, "wb") as handle:
                    handle.write(b"x" * size)
                os.utime(path, (time.time() - age, time.time() - age))
                return path

            active = put(active_id, 4, 500)
            expired = put(expired_id, 2, 2000)
            old = put(old_id, 4, 500)
            ok = kick_vod._prune_kick_cache(required_bytes=2, now=time.time(),
                                             active_vods={active_id})
            self.assertTrue(ok)
            self.assertTrue(os.path.exists(active))
            self.assertFalse(os.path.exists(expired))
            self.assertFalse(os.path.exists(old))
            self.assertLessEqual(sum(item[2] for item in kick_vod._cache_entries()) + 2, 6)

            blocked_id = "44444444-4444-4444-8444-444444444444"
            blocked = os.path.join(folder, f"kick_chat_{blocked_id}.json")
            with patch.object(kick_vod, "_active_vod_ids", return_value={active_id}):
                self.assertFalse(kick_vod._atomic_json(blocked, {"data": "x" * 8}))
            self.assertFalse(os.path.exists(blocked))

    def test_db_failure_skips_cache_deletion(self):
        with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as folder, \
             patch.object(kick_vod, "CACHE_DIR", folder), \
             patch.object(kick_vod, "MAX_CACHE_FILE_BYTES", 1), \
             patch.object(kick_vod, "_active_vod_ids", return_value=None):
            path = kick_vod._chat_cache_path(VIDEO_ID)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{}")
            self.assertIsNone(kick_vod._read_cache(path, VIDEO_ID))
            self.assertTrue(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
