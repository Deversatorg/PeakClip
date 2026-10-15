"""Kick VOD URL, metadata and complete replay contracts."""
from __future__ import annotations

import os
import json
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import sources
import kick_vod
import kick_analyzer
import cutter
import utils
from clip_contract import moment
from jobs import moment_pool


VIDEO_ID = "a15a5db2-1319-4c7a-a185-6b1a3968ef9a"
URL = f"https://kick.com/test_channel/videos/{VIDEO_ID}"
START = datetime(2026, 9, 1, 12, tzinfo=timezone.utc)


def stamp(offset):
    return (START + timedelta(seconds=offset)).isoformat()


def row(number, offset, text="LUL"):
    return {"id": number, "created_at": stamp(offset), "content": text,
            "sender": {"id": number, "username": f"viewer{number}"}}


def check_urls():
    cleaned = sources.normalize(URL + "?utm_source=spam#watch", "kick")
    assert cleaned == URL, cleaned
    bad = [
        "https://kick.com/test_channel", "https://kick.com/test_channel/clips/clip_123",
        "https://kick.com/test_channel/live", "https://kick.com/test_channel/videos/no-id",
        "https://kick.com.evil.test/test_channel/videos/" + VIDEO_ID,
        "https://kick.com:9999/test_channel/videos/" + VIDEO_ID,
        "https://kick.com:bad/test_channel/videos/" + VIDEO_ID,
        "https://kick.com//test_channel/videos/" + VIDEO_ID,
        "file:///test_channel/videos/" + VIDEO_ID,
        "https://user:pass@kick.com/test_channel/videos/" + VIDEO_ID,
    ]
    for address in bad:
        try:
            sources.normalize(address, "kick")
        except sources.SourceError as exc:
            assert "завершённую запись" in str(exc)
        else:
            raise AssertionError(address)
    try:
        sources.normalize(URL, "twitch")
    except sources.SourceError:
        pass
    else:
        raise AssertionError("Cross-platform URL was accepted")


def check_metadata(tmp):
    video = {"data": {"id": VIDEO_ID, "channel": {"id": 77, "slug": "test_channel"},
                      "status": "public", "is_live": False, "duration": 120,
                      "start_time": stamp(0), "title": "Recorded stream",
                      "source": "https://stream.kick.com/test/master.m3u8"}}
    responses = [kick_vod.KickVideoNotFound("missing"),
                 {"id": 77, "slug": "test_channel"}, video]

    def fake_get(_url, **_kwargs):
        value = responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    with patch.object(kick_vod, "CACHE_DIR", tmp), patch.object(kick_vod, "_get", side_effect=fake_get):
        info = kick_vod.metadata(URL, use_cache=False)
        assert info["duration"] == 120 and info["channel_id"] == "77"
        assert info["title"] == "Recorded stream"
        assert info["source"].endswith("master.m3u8")
        assert kick_vod.metadata(URL) == info
    video["data"]["is_live"] = True
    with patch.object(kick_vod, "CACHE_DIR", tmp), patch.object(kick_vod, "_get", side_effect=fake_get):
        responses[:] = [kick_vod.KickVideoNotFound("missing"),
                        {"id": 77, "slug": "test_channel"}, video]
        try:
            kick_vod.metadata(URL, use_cache=False)
        except kick_vod.KickSourceError:
            pass
        else:
            raise AssertionError("Ongoing VOD was accepted")


def check_chat(tmp):
    info = {"id": VIDEO_ID, "channel_id": "77", "channel": "test_channel",
            "duration": 120, "start_time": stamp(0)}
    pages = [([row(4, 119), row(3, 60)], "200"),
             ([], "150"),
             ([row(3, 60), row(2, 10), row(1, -1)], None)]
    with patch.object(kick_vod, "CACHE_DIR", tmp), patch.object(kick_vod, "_page", side_effect=pages):
        messages = kick_vod.chat(URL, info, use_cache=False)
    assert [(item["id"], item["t"], item["uid"]) for item in messages] == [
        ("2", 10, "2"), ("3", 60, "3"), ("4", 119, "4")]
    assert os.path.exists(os.path.join(tmp, f"kick_chat_{VIDEO_ID}.json"))

    with patch.object(kick_vod, "CACHE_DIR", tmp), patch.object(kick_vod, "_page") as fetch:
        assert kick_vod.chat(URL, info) == messages
        fetch.assert_not_called()

    os.unlink(os.path.join(tmp, f"kick_chat_{VIDEO_ID}.json"))
    duplicated = [([row(4, 119)], "200"), ([row(4, 119)], "150")]
    with patch.object(kick_vod, "CACHE_DIR", tmp), patch.object(kick_vod, "_page", side_effect=duplicated):
        try:
            kick_vod.chat(URL, info, use_cache=False)
        except kick_vod.KickSourceError as exc:
            assert "неполная" in str(exc)
        else:
            raise AssertionError("Repeated page was accepted")
    assert not os.path.exists(os.path.join(tmp, f"kick_chat_{VIDEO_ID}.json"))

    with patch.object(kick_vod, "CACHE_DIR", tmp), patch.object(kick_vod, "_page",
                      side_effect=kick_vod.KickSourceError("Kick не ответил")):
        try:
            kick_vod.chat(URL, info, use_cache=False)
        except kick_vod.KickSourceError:
            pass
        else:
            raise AssertionError("Broken chat was accepted")


def check_concurrent_cache_writes(tmp):
    path = os.path.join(tmp, "shared.json")
    barrier = Barrier(8)

    def write(index):
        barrier.wait()
        kick_vod._atomic_json(path, {"writer": index, "messages": ["x" * 50000] * 4})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(8)))
    with open(path, encoding="utf-8") as handle:
        result = json.load(handle)
    assert result["writer"] in range(8) and len(result["messages"]) == 4


def check_identity():
    with patch.object(kick_vod, "metadata", return_value={
        "id": VIDEO_ID, "channel": "test_channel", "title": "Test VOD", "duration": 120,
    }):
        assert utils.source_credit(URL) == "kick: test_channel"
    identity = moment({"candidate_id": "peak-1", "event_seconds": 37}, URL)
    assert identity["platform"] == "kick" and identity["source_id"] == VIDEO_ID


def check_api_and_retry():
    from fastapi import HTTPException
    from api.routers import public
    from api.schemas import JobRequest

    request = JobRequest(url=URL, platform="kick")
    assert request.platform == "kick"
    with patch.object(kick_vod, "metadata", return_value={"title": "VOD", "duration": 120}), \
         patch.object(public, "spend"), \
         patch.object(public, "source_preview_slot", return_value=nullcontext()):
        assert public.kick_info(URL, SimpleNamespace(headers={}), user=None) == {"title": "VOD", "duration": 120}
    try:
        with patch.object(public, "spend"):
            public.kick_info("https://kick.com/test_channel", SimpleNamespace(headers={}), user=None)
    except HTTPException as exc:
        assert exc.status_code == 400 and "завершённую" in exc.detail
    else:
        raise AssertionError("Channel page was accepted by info API")

    with patch.object(public, "missing_tools", return_value=[]), \
         patch.object(public, "spend"), \
         patch.object(public, "accounts_enabled", return_value=False), \
         patch.object(public.store, "create", return_value="kick-job") as create:
        result = public.create_job(
            JobRequest(url=URL + "?utm_source=test", platform="kick"),
            SimpleNamespace(headers={}), user=None)
        assert result == {"job_id": "kick-job"}
        queued = create.call_args.args[0]
        assert queued.platform == "kick" and queued.url == URL

    responses = [SimpleNamespace(status_code=429, headers={"Retry-After": "3"}),
                 SimpleNamespace(status_code=200, headers={}, json=lambda: {"data": {}})]
    with patch.object(kick_vod._SESSION, "get", side_effect=responses), \
         patch.object(kick_vod, "_pause") as pause:
        assert kick_vod._get("https://kick.com/api/v2/channels/77/messages") == {"data": {}}
        pause.assert_called_once_with(3.0)


def check_media_fallback():
    media = "https://stream.kick.com/test/master.m3u8"
    failure = subprocess.CalledProcessError(1, ["yt-dlp"])
    with patch.object(cutter, "_download_once", side_effect=[failure, None]) as download, \
         patch.object(kick_vod, "metadata", return_value={"source": media}):
        cutter._run_download(URL, "buffer.mp4", 100, 160, "480p")
        assert download.call_count == 2
        assert download.call_args_list[0].args[0] == URL
        assert download.call_args_list[1].args[0] == media
    with patch.object(cutter, "_download_once", side_effect=failure), \
         patch.object(kick_vod, "metadata", return_value={"source": ""}):
        try:
            cutter._run_download(URL, "buffer.mp4", 100, 160, "480p")
        except kick_vod.KickSourceError as exc:
            assert "видеопоток" in str(exc)
        else:
            raise AssertionError("Missing Kick media source was accepted")


def check_peaks_and_widen(tmp):
    info = {"id": VIDEO_ID, "channel_id": "77", "channel": "test_channel",
            "title": "Test VOD", "duration": 900, "start_time": stamp(0)}
    messages = [{"id": f"base-{second}", "t": second, "uid": "base",
                 "text": "hello"} for second in range(0, 900, 15)]
    messages += [{"id": f"spike-{index}", "t": 600 + index % 5,
                  "uid": f"viewer-{index}", "text": "KEKW"} for index in range(40)]
    with patch.object(kick_analyzer, "metadata", return_value=info), \
         patch.object(kick_analyzer, "chat", return_value=messages):
        found = kick_analyzer.analyze_kick_vod(
            URL, top_k=2, ignore_start=0, delay_compensation=15, output_dir=tmp)
    assert found and 580 <= found[0]["event_seconds"] <= 595, found
    assert found[0]["unique_chatters"] >= 30
    assert found[0]["vod_id"] == VIDEO_ID
    assert found[0]["timing_trace"]["source_delay_seconds"] == 15
    assert os.path.exists(os.path.join(tmp, "engagement_plot.png"))

    existing = {"candidates": [found[0]], "clips": [{"candidate_id": found[0]["candidate_id"]}]}
    next_one = dict(found[0], candidate_id="new-peak", event_seconds=700,
                    clip_start=680, clip_end=720)
    calls = []

    def scan(_url, **kwargs):
        calls.append(kwargs)
        return [found[0], next_one]

    added = moment_pool.widen(existing, {"ignore_start": 0, "top": 1}, URL,
                              "kick", VIDEO_ID, twitch_scan=scan)
    assert len(added) == 1 and added[0]["candidate_id"] == "new-peak"
    assert added[0]["widened"] is True and calls[0]["use_cache"] is True

    with patch.object(kick_analyzer, "metadata", return_value=info), \
         patch.object(kick_analyzer, "chat", return_value=messages[:2]):
        try:
            kick_analyzer.analyze_kick_vod(URL, output_dir=tmp)
        except kick_vod.KickSourceError as exc:
            assert "слишком мало" in str(exc)
        else:
            raise AssertionError("Sparse one-author chat was accepted as a peak")


if __name__ == "__main__":
    check_urls()
    with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as directory:
        check_metadata(directory)
        check_chat(directory)
        check_concurrent_cache_writes(directory)
        check_peaks_and_widen(directory)
    check_identity()
    check_api_and_retry()
    check_media_fallback()
    print("Kick VOD URL, metadata and replay: OK")
