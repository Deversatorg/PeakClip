"""Opt-in boundary proposals. Not used by serving/ranking until reviewed.

Inputs are a chat candidate and a measured, wider media context. Public clips,
reference timestamps, grades and candidate IDs are never selection features.
"""
from __future__ import annotations

import math

from media_timing import TIMING_VERSION, checked_bounds

BOUNDARY_EXPERIMENT_VERSION = "context-tail-pause-v2-experiment"


def context_bounds(candidate, limit=90):
    event = float(candidate["event_seconds"])
    first = float(candidate.get("clip_start", event))
    last = float(candidate.get("clip_end", event + 15))
    checked_bounds(max(0, first), max(first + .01, last))
    start = max(0, min(first, event) - 12)
    end = max(last + 25, event + 30)
    if end-start > limit:
        end = start + limit
    if candidate.get("vod_duration") is not None:
        end = min(end, float(candidate["vod_duration"]))
    checked_bounds(start, end)
    return round(start, 3), round(end, 3)


def _speech_intervals(context):
    origin = context["analysis_window"]["start"]
    duration = context["media_timing"]["duration"]
    intervals = []
    for segment in context.get("transcript", []):
        # Word gaps locate phrase ends more accurately than a long ASR segment.
        for item in segment.get("words") or [segment]:
            first, last = float(item.get("start", 0)), float(item.get("end", 0))
            if all(math.isfinite(x) for x in (first, last)) and 0 <= first < last <= duration + .001:
                intervals.append((origin + first, origin + last))
    # Merge overlaps before determining pauses (ASR words sometimes overlap).
    merged = []
    for first, last in sorted(intervals):
        if merged and first <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return merged


def propose_bounds(candidate, context, max_duration=40):
    """Try preserving the reaction tail + next speech pause; expose uncertainty.

    A displaced peak is deliberately not a hard anchor: guests may arrive late
    in a merged chat region. Shifting past that peak always requires review.
    """
    if not 12 <= max_duration <= 60:
        raise ValueError("Experimental clip length must be between 12 and 60 seconds")
    window = context.get("analysis_window") or {}
    receipt = context.get("media_timing") or {}
    first, last = checked_bounds(window.get("start"), window.get("end"))
    duration = float(receipt.get("duration", -1))
    if (receipt.get("version") != TIMING_VERSION
            or receipt.get("kind") != "audio"
            or receipt.get("requested_start") != first
            or receipt.get("requested_end") != last
            or not math.isfinite(duration)
            or abs(duration - (last-first)) > .025):
        raise ValueError("Boundary proposals require a measured exact audio context")
    event = float(candidate["event_seconds"])
    region_start = float(candidate.get("clip_start", event))
    region_end = float(candidate.get("clip_end", event + 15))
    # The extra tail is for reaction/payoff. Do not blindly take a longer clip:
    # shift a bounded window, then let human comparison approve that tradeoff.
    desired_end = region_end + 6
    speech = _speech_intervals(context)
    pauses = [left[1] + min(.3, (right[0]-left[1])/2)
              for left, right in zip(speech, speech[1:]) if right[0]-left[1] >= .45]
    if speech and last-speech[-1][1] >= .45:
        pauses.append(speech[-1][1] + .3)
    endings = [point for point in pauses if desired_end <= point <= min(last, region_end+20)]
    end = min(last, min(endings) if endings else desired_end)
    start = max(first, end-max_duration, region_start-8)
    # Advance a hard leading edge to a nearby pause; never grow past the cap.
    starts = [point for point in pauses if start <= point <= min(start+3, end-12)]
    if starts:
        start = min(starts)
    if end-start < 12:
        start = max(first, end-12)
    checked_bounds(start, end)
    risks = []
    if not start <= event <= end:
        risks.append("chat_peak_outside_clip")
    if start > region_start:
        risks.append("setup_may_be_shortened")
    if end >= last-.05:
        risks.append("context_exhausted")
    if not speech:
        risks.append("no_speech_boundaries")
    if not endings:
        risks.append("no_tail_pause_found")
    return {"start": round(start, 3), "end": round(end, 3),
            "version": BOUNDARY_EXPERIMENT_VERSION, "requires_review": True,
            "risks": risks, "end_basis": "speech_pause" if endings else "chat_tail",
            "context_start": first, "context_end": last}
