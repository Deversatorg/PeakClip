"""Local live-pipeline measurement. The output contains only timing and counts."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import os
import shutil
import sys
import tempfile
import time
from collections import Counter
from functools import partial
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from stream import kick_live, twitch_live
from stream.chat import ChatError, ChatMessage, Coverage, Raid, refresh_master
from stream.detector import StreamDetector
from stream.hls import HlsError, HlsHttp, HlsRecorder
from stream.segments import SegmentError, SegmentStore, on_disk


def quantiles(values):
    values = sorted(values)
    return {f"p{p}": round(values[math.ceil(len(values) * p / 100) - 1], 3)
            if values else None for p in (50, 95, 99)}


async def probe(path):
    cmd = shutil.which("ffprobe")
    if not cmd:
        raise SegmentError("ffprobe_missing")
    process = await asyncio.create_subprocess_exec(
        cmd, "-v", "error", "-select_streams", "v:0", "-show_packets",
        "-show_entries", "packet=pts_time,duration_time", "-of", "json", str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(20):
            output, _ = await process.communicate()
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    if process.returncode != 0:
        raise SegmentError("ffprobe_failed")
    try:
        packets = json.loads(output)["packets"]
        start = min(float(p["pts_time"]) for p in packets)
        end = max(float(p["pts_time"]) + float(p.get("duration_time", "0")) for p in packets)
        if not math.isfinite(end - start) or end <= start:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise SegmentError("ffprobe_invalid_packets") from None
    return start, end - start


async def monitor_lag(samples, *, period=.10):
    loop = asyncio.get_running_loop()
    while True:
        target = loop.time() + period
        await asyncio.sleep(period)
        samples.append(max(0, (loop.time() - target) * 1000))


async def trial(platform, channel, seconds, work, http):
    if platform == "twitch":
        lookup = partial(twitch_live.get_source, http, channel)
    else:
        lookup = partial(kick_live.get_source, channel)
    try:
        source = await lookup()
    except (ChatError, HlsError) as error:
        return {"status": error.code, "elapsed_s": 0}
    if source is None:
        return {"status": "offline_at_start", "elapsed_s": 0}

    if platform == "twitch":
        chat = twitch_live.TwitchChat(channel, login=os.getenv("PEAKCLIP_TWITCH_IRC_LOGIN"),
                                     oauth_token=os.getenv("PEAKCLIP_TWITCH_IRC_TOKEN"))
    else:
        chat = kick_live.KickChat(source.channel_id, source.room_id, client=http)
    async with HlsHttp(platform) as hls:
        run = Trial(platform, work, source, lookup, hls, chat)
        return await run.measure(seconds)


class Trial:
    def __init__(self, platform, work, source, lookup, hls, chat):
        self.work = work / platform
        self.work.mkdir()
        self.store = SegmentStore(self.work / "ring", source.broadcast_id)
        self.t0, self.started = time.time(), time.monotonic()
        self.recorder = HlsRecorder(self.store, hls, source.master_url,
                                    refresh=partial(refresh_master, lookup, source.broadcast_id), t0=self.t0)
        self.detector = StreamDetector(source.broadcast_id)
        self.chat, self.lookup, self.broadcast = chat, lookup, source.broadcast_id
        self.latest = 0.0
        self.updated = asyncio.Event()
        self.ended = asyncio.Event()
        self.stopping = False
        self.metrics, self.errors = Counter(), Counter()
        self.lag, self.moments = [], []
        self.cuts = set()
        self.status = "duration_reached"
        self.connected_since = None
        self.coverage_s = 0.0

    def elapsed(self):
        return time.monotonic() - self.started

    def emit(self, event):
        now = self.elapsed()
        if isinstance(event, Coverage):
            if event.connected:
                self.connected_since = now
            elif self.connected_since is not None:
                self.coverage_s += now - self.connected_since
                self.connected_since = None
            moments = self.detector.set_connected(event.connected, now)
        elif isinstance(event, ChatMessage):
            self.metrics["messages"] += 1
            moments = self.detector.message(event.id, event.uid, event.text, event.t_server - self.t0, now)
        elif isinstance(event, Raid):
            self.metrics["raids"] += 1
            moments = self.detector.suppress(now)
        else:
            return
        self.add_moments(moments)

    def add_moments(self, moments):
        for moment in moments:
            event = moment["event_seconds"]
            start = max(0.0, min(event - 15, moment["clip_start"]))
            end = max(start + 60, moment["clip_end"], event + 30)
            row = {"event_s": round(event, 3), "requested_s": [round(start, 3), round(end, 3)]}
            self.moments.append(row)
            task = asyncio.create_task(self.cut(str(len(self.moments)), event, start, end, row))
            self.cuts.add(task)
            task.add_done_callback(self.cuts.discard)

    async def cut(self, key, event, start, end, row):
        pinned = False
        output = self.work / f"trial-{key}.media"
        try:
            await on_disk(self.store.pin, key, start, end)
            pinned = True
            deadline = time.monotonic() + 35
            while self.latest < end and not self.stopping and time.monotonic() < deadline:
                self.updated.clear()
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(2):
                        await self.updated.wait()
            result = await on_disk(self.store.assemble, start, end, output)
            completed = self.elapsed()
            pts, duration = await probe(output)
            row.update(actual_s=[round(result.start, 3), round(result.end, 3)],
                       ready_delay_s=round(completed - event, 3), container=result.container,
                       ffprobe_first_pts_s=round(pts, 3), ffprobe_duration_s=round(duration, 3))
        except (SegmentError, OSError, TimeoutError) as error:
            row["error"] = getattr(error, "code", type(error).__name__)
            if isinstance(error, SegmentError) and error.reason:
                row["reason"] = error.reason
        finally:
            await on_disk(output.unlink, missing_ok=True)
            if pinned:
                await on_disk(self.store.release, key)

    async def capture(self):
        try:
            async for result in self.recorder.polls():
                self.metrics["polls"] += 1
                self.metrics["segments"] += result.written
                self.metrics["ad_seconds"] += result.ad_seconds
                self.metrics["gaps"] += result.gaps
                self.metrics["undated"] += result.undated
                if result.error:
                    self.errors[result.error] += 1
                records = await on_disk(lambda: self.store.records)
                if records:
                    self.latest = max(self.latest, max(item.end for item in records))
                    self.updated.set()
                if result.endlist:
                    self.status = "endlist"
                    self.ended.set()
        except (HlsError, SegmentError, ChatError, OSError) as error:
            self.status = getattr(error, "code", type(error).__name__)
            self.ended.set()

    async def listen(self):
        try:
            await self.chat.run(self.emit)
        except ChatError as error:
            self.errors[error.code] += 1
            await self.ended.wait()

    async def tick(self):
        while True:
            await asyncio.sleep(.20)
            self.add_moments(self.detector.advance(self.elapsed()))

    async def check_broadcast(self):
        while True:
            await asyncio.sleep(60)
            try:
                current = await self.lookup()
            except (ChatError, HlsError) as error:
                self.errors[error.code] += 1
                continue
            if current is None or current.broadcast_id != self.broadcast:
                self.status = "broadcast_offline" if current is None else "broadcast_changed"
                self.ended.set()
                return

    async def heartbeat(self):
        while True:
            await asyncio.sleep(30)
            print(self.work.name, round(self.elapsed()), self.metrics["segments"],
                  self.chat.connections, self.chat.last_error or "-", flush=True)
            if self.elapsed() >= 120 and (not self.metrics["segments"] or not self.chat.connections):
                self.status = "media_not_ready" if not self.metrics["segments"] else "chat_not_ready"
                self.ended.set()
                return

    async def measure(self, seconds):
        tasks = [asyncio.create_task(coro) for coro in (
            self.capture(), self.listen(), self.tick(), self.check_broadcast(),
            self.heartbeat(), monitor_lag(self.lag),
        )]
        stop_task = asyncio.create_task(self.ended.wait())
        try:
            done, _ = await asyncio.wait([stop_task, *tasks], timeout=seconds,
                                         return_when=asyncio.FIRST_COMPLETED)
            for task in done - {stop_task}:
                if not task.cancelled() and task.exception() is not None:
                    raise task.exception()
        finally:
            self.stopping = True
            self.updated.set()
            for task in [stop_task, *tasks]:
                task.cancel()
            await asyncio.gather(stop_task, *tasks, return_exceptions=True)
        elapsed = self.elapsed()
        self.add_moments(self.detector.finish(elapsed))
        if self.cuts:
            await asyncio.gather(*self.cuts)
        samples = await on_disk(lambda: self.store.index_writes_ms)
        variant = self.recorder.variant
        return {
            "status": self.status, "elapsed_s": round(elapsed, 2),
            "variant": ({"width": variant.width, "height": variant.height, "bitrate": variant.bitrate,
                         "fps": variant.fps, "codecs": variant.codecs,
                         "reason": self.recorder.selection_reason} if variant else None),
            "capture": dict(self.metrics), "errors": dict(self.errors),
            "chat_connections": self.chat.connections, "chat_reconnects": self.chat.reconnects,
            "chat_errors": self.chat.errors, "chat_last_error": self.chat.last_error,
            "chat_coverage_s": round(self.coverage_s, 2), "moments": self.moments,
            "peak_spool_bytes": self.store.peak_bytes,
            "index_write_ms": quantiles(samples), "index_writes": len(samples),
            "index_total_ms_per_segment": round(sum(samples) / self.metrics["segments"], 3)
            if self.metrics["segments"] else None,
            "loop_delay_ms": quantiles(self.lag),
        }


async def run(args):
    channels = [(platform, channel) for platform in ("twitch", "kick")
                if (channel := getattr(args, platform))]
    with tempfile.TemporaryDirectory(prefix="peakclip-live-") as directory:
        async with httpx.AsyncClient(trust_env=False, timeout=8) as http:
            data = await asyncio.gather(*(trial(platform, channel, args.seconds, Path(directory), http)
                                          for platform, channel in channels), return_exceptions=True)
    return {platform: ({"status": getattr(result, "code", type(result).__name__)}
                       if isinstance(result, BaseException) else result)
            for (platform, _), result in zip(channels, data)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--twitch")
    parser.add_argument("--kick")
    parser.add_argument("--seconds", type=int, default=1200)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not (args.twitch or args.kick) or not 1 <= args.seconds <= 1800:
        parser.error("choose a platform and a duration up to 1800 seconds")
    metrics = asyncio.run(run(args))
    args.report.write_text(json.dumps(metrics, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    for platform, result in metrics.items():
        print(platform, result["status"], result.get("elapsed_s"), flush=True)


if __name__ == "__main__":
    main()
