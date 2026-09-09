"""Conservative, opt-in start/end experiment. No semantic-understanding claim.

The old window is protected. Local speech continuity can propose an extension;
it cannot justify deleting setup or replacing an event by a later conversation.
"""
import math

from boundary_experiment import _speech_intervals
from media_timing import TIMING_VERSION, checked_bounds

VERSION = "preserve-window-v3-experiment"
PARAMETERS = {"max_duration": 40, "max_lead": 2, "max_tail": 10,
              "phrase_gap": .8, "reaction_padding": 6, "pause_padding": .2}


def propose(candidate, context, baseline):
    start, end = checked_bounds(*baseline)
    window, receipt = context["analysis_window"], context["media_timing"]
    first, last = checked_bounds(window["start"], window["end"])
    duration = float(receipt.get("duration", -1))
    if (receipt.get("version") != TIMING_VERSION or receipt.get("kind") != "audio"
            or receipt.get("requested_start") != first or receipt.get("requested_end") != last
            or not math.isfinite(duration) or abs(duration-(last-first)) > .025
            or start < first or end > last or end-start > PARAMETERS["max_duration"]+.001):
        raise ValueError("Exact context must contain the bounded baseline")
    if context.get("media_status") not in {"ok", "no_speech"}:
        raise ValueError("Unavailable ASR is not absence of speech")

    # Join nearby words into speech runs. These are timing proxies, not topics.
    runs = []
    for a, b in _speech_intervals(context):
        if runs and a-runs[-1][1] < PARAMETERS["phrase_gap"]:
            runs[-1] = (runs[-1][0], max(b, runs[-1][1]))
        else:
            runs.append((a, b))
    desired_start, desired_end = start, end
    risks, reasons = [], []
    for a, b in runs:
        if a < start < b:
            if start-a <= PARAMETERS["max_lead"]:
                desired_start = max(first, a-.1)
                reasons.append("restore_leading_speech")
            else:
                risks.append("leading_speech_exceeds_budget")
            break
    crossing = next(((a, b) for a, b in runs if a < end < b), None)
    if crossing:
        desired_end = min(last, crossing[1]+PARAMETERS["pause_padding"])
        reasons.append("finish_continuous_speech")
    else:
        previous = [b for a, b in runs if b <= end]
        region_end = float(candidate.get("clip_end", end))
        if previous and 0 <= end-max(previous) <= .5 and abs(region_end-end) <= 1:
            # A non-verbal payoff may follow speech; this is explicitly uncertain.
            target = min(last, end+PARAMETERS["reaction_padding"])
            pauses = [b+PARAMETERS["pause_padding"] for a, b in runs
                      if target <= b+PARAMETERS["pause_padding"] <= min(last, end+PARAMETERS["max_tail"])]
            desired_end = min(pauses) if pauses else target
            reasons.append("short_post_reaction_buffer")
            risks.append("nonverbal_tail_needs_review")

    if float(candidate.get("clip_end", end)) > end+1:
        risks.append("chat_region_continues_beyond_clip")
    # Never satisfy duration by moving the protected start forward or end back.
    # Prefer preserving baseline over making a fresh cut inside a speech run.
    new_start = desired_start
    if end-new_start > PARAMETERS["max_duration"]:
        new_start = start
        risks.append("lead_length_conflict")
    new_end = end
    if desired_end > end:
        if desired_end-end <= PARAMETERS["max_tail"] and desired_end-new_start <= PARAMETERS["max_duration"]:
            new_end = desired_end
        else:
            risks.append("tail_length_conflict")
    if not runs:
        risks.append("no_speech_cannot_locate_visual_event")
    if last < end+PARAMETERS["max_tail"]:
        risks.append("limited_right_context")
    return {"version": VERSION, "start": round(new_start, 3), "end": round(new_end, 3),
            "baseline": [start, end], "desired_start": round(desired_start, 3),
            "desired_end": round(desired_end, 3), "reasons": reasons, "risks": risks,
            "changed": abs(new_start-start) > .001 or abs(new_end-end) > .001,
            "requires_review": True, "semantic_event_verified": False}
