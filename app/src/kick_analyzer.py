"""Chat-peak analysis for completed Kick recordings."""
from types import SimpleNamespace

import progress
from analyzer import TIMING_TRACE_STRIDE, finish_chat_analysis, score_windows
from kick_vod import KickSourceError, chat, metadata
from utils import get_output_dir


def analyze_kick_vod(url, *, top_k=5, ignore_start=300, ignore_end=0,
                     reaction_weight=4, delay_compensation=15, output_dir=None,
                     use_cache=True, refine=True, preview_count=None, **_unused):
    info = metadata(url, use_cache=use_cache)
    progress.set_vod(info["title"], info["duration"])
    rows = chat(url, info, use_cache=use_cache)
    if len(rows) < 20 or len({row["uid"] for row in rows}) < 5:
        raise KickSourceError(
            "В архиве этой записи Kick слишком мало сообщений от разных зрителей "
            "для поиска лучших моментов")
    duration = info["duration"]
    # Kick's replay is a complete ordered archive. The thorough option scores
    # five-second bins directly; Twitch retains its separate network rescan.
    window_seconds = 5 if refine else 15
    cache = SimpleNamespace(messages={item["id"]: item for item in rows},
                            intervals=[(0, duration)])
    scores = score_windows(rows, cache.intervals, duration, ignore_start,
                           ignore_end, window_seconds, reaction_weight)
    if scores is None:
        return []
    # A lone author's rare message is not an audience reaction, even if its
    # z-score is high against an otherwise silent recording.
    scores["ranking"] = scores["ranking"].where(scores["unique_chatters"] >= 3, 0.0)
    progress.set_stage("scoring")
    progress.set_coverage(100)
    timing = score_windows(rows, cache.intervals, duration, ignore_start,
                           ignore_end, TIMING_TRACE_STRIDE, reaction_weight)
    return finish_chat_analysis(
        info["id"], duration, cache, scores, timing, top_k, window_seconds,
        delay_compensation, 180, "spike", output_dir or get_output_dir(url),
        preview_count)
