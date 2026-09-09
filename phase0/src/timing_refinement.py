"""Transparent post-chat timing refinement (diagnostic only).

The chat detector supplies a candidate region and a five-second trace. This
module tests several plausible chat delays, aligns local chat peaks with speech
cues, and proposes a bounded window. It never changes the production bounds.
"""
from __future__ import annotations

import math
import re

from analyzer import TIMING_TRACE_VERSION
from media_timing import TIMING_VERSION, checked_bounds

TIMING_PROPOSAL_VERSION = "chat-audio-timing-v3-experiment"
DELAY_OPTIONS = (0, 5, 10, 15, 20)
MIN_DURATION = 12.0
MAX_SUPPORTED_DURATION = 180.0
MIN_BASELINE_OVERLAP = .25
SETUP_GUARD_MAX_SHIFT = 8.0
SETUP_GUARD_MIN_SPEECH = 1.0
MAX_AUTOMATIC_SHIFT = 8.0  # conservative refinement, not event replacement
_LAUGHTER = re.compile(r"(?:ха){2,}|(?:ах){2,}|kekw|omegalul|лол|ору|ржу", re.I)


def timing_context_bounds(candidate, max_duration, max_context=180):
    """Context around the detected chat region, never the whole VOD."""
    max_duration = float(max_duration)
    if not MIN_DURATION <= max_duration <= MAX_SUPPORTED_DURATION:
        raise ValueError("max_duration must be between 12 and 180 seconds")
    event = float(candidate["event_seconds"])
    start = float(candidate.get("clip_start", event))
    end = float(candidate.get("clip_end", event + max_duration))
    checked_bounds(max(0, start), max(start + .001, end))
    context_limit = min(float(max_context), max(60.0, max_duration + 60.0))
    wanted_start, wanted_end = max(0.0, start - 12.0), end + 18.0
    if wanted_end - wanted_start > context_limit:
        center = min(max(event, start), end)
        wanted_start = max(0.0, center - context_limit / 2)
        wanted_end = wanted_start + context_limit
    vod_duration = candidate.get("vod_duration")
    if vod_duration is not None:
        vod_duration = float(vod_duration)
        wanted_span = wanted_end - wanted_start
        wanted_end = min(vod_duration, wanted_end)
        wanted_start = max(
            0.0,
            min(wanted_start, wanted_end - min(wanted_span, wanted_end)),
        )
    return round(wanted_start, 3), round(wanted_end, 3)


def _validate_context(context):
    window = context.get("analysis_window") or {}
    receipt = context.get("media_timing") or {}
    start, end = checked_bounds(window.get("start"), window.get("end"))
    duration = float(receipt.get("duration", -1))
    if (receipt.get("version") != TIMING_VERSION or receipt.get("kind") != "audio"
            or receipt.get("requested_start") != start or receipt.get("requested_end") != end
            or not math.isfinite(duration) or abs(duration - (end-start)) > .025):
        raise ValueError("Timing refinement requires an exact measured audio context")
    if context.get("media_status") not in {"ok", "no_speech"}:
        raise ValueError("Unavailable ASR is not evidence of silence")
    return start, end


def _speech_runs(context, merge_gap=.8):
    origin = float(context["analysis_window"]["start"])
    intervals = []
    for segment in context.get("transcript") or []:
        words = segment.get("words") or [segment]
        for word in words:
            try:
                start, end = origin + float(word["start"]), origin + float(word["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(start) and math.isfinite(end) and start < end:
                intervals.append((start, end))
    runs = []
    for start, end in sorted(intervals):
        if runs and start-runs[-1][1] <= merge_gap:
            runs[-1] = (runs[-1][0], max(end, runs[-1][1]))
        else:
            runs.append((start, end))
    return runs


def _audio_cues(context):
    origin = float(context["analysis_window"]["start"])
    runs = _speech_runs(context)
    cues = []
    for previous, current in zip(runs, runs[1:]):
        gap = current[0] - previous[1]
        if gap >= 3:
            cues.append({"time": current[0], "kind": "speech_resume", "strength": min(1.0, gap/12),
                         "gap": round(gap, 3)})
    for segment in context.get("transcript") or []:
        text = str(segment.get("text", ""))
        if _LAUGHTER.search(text):
            cues.append({"time": origin + float(segment.get("start", 0)), "kind": "laughter",
                         "strength": .9})
        elif "!" in text:
            cues.append({"time": origin + float(segment.get("start", 0)), "kind": "exclamation",
                         "strength": .55})
    return sorted(cues, key=lambda cue: cue["time"])


def _trace(candidate):
    trace = candidate.get("timing_trace") or {}
    if (trace.get("version") != TIMING_TRACE_VERSION or trace.get("clock") != "chat"
            or float(trace.get("stride_seconds", 0)) != 5):
        return None, []
    points = []
    previous = -math.inf
    for raw in trace.get("points") or []:
        try:
            start, end = float(raw["chat_start"]), float(raw["chat_end"])
            ranking = float(raw.get("ranking") or 0)
            coverage = float(raw.get("coverage") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (start, end, ranking, coverage)) or not start < end:
            continue
        if start < previous:
            raise ValueError("Timing trace must be ordered")
        previous = start
        if not raw.get("known") or coverage <= .05:
            continue
        points.append({"start": start, "end": end, "center": (start+end)/2,
                       "ranking": max(0.0, ranking), "coverage": min(1.0, max(0.0, coverage)),
                       "local_peak": bool(raw.get("local_peak"))})
    peaks = [point for point in points if point["local_peak"] and point["ranking"] > 0]
    if not peaks and points:
        peaks = [max(points, key=lambda point: point["ranking"])]
    return trace, peaks


def _snap_window(start, end, anchor, runs, context_start, context_end, max_duration):
    # Avoid cutting a word/run when a nearby safe edge exists. Never exceed the
    # requested maximum: compensate at the opposite, already padded edge.
    reasons = []
    for first, last in runs:
        if first < start < last and start-first <= 2:
            start = first-.1
            reasons.append("start_snapped_before_speech")
        if first < end < last and last-end <= 3:
            end = last+.2
            reasons.append("end_snapped_after_speech")
    if end-start > max_duration:
        lead = anchor-start
        if lead >= min(6, max_duration*.2):
            end = start+max_duration
        else:
            start = end-max_duration
    if start < context_start:
        end += context_start-start
        start = context_start
    if end > context_end:
        start -= end-context_end
        end = context_end
    return max(context_start, start), min(context_end, end), sorted(set(reasons))


def _window_score(window, anchor, peak, delay, peaks, cues, runs, baseline,
                  max_duration, source_delay):
    start, end = window
    weights = [point["ranking"]*point["coverage"] for point in peaks]
    total = sum(weights) or 1.0
    inside = sum(weight for point, weight in zip(peaks, weights)
                 if start <= point["center"]-delay <= end)
    mass = inside/total
    peak_strength = peak["ranking"] / max(p["ranking"] for p in peaks)
    cue_matches = [
        (cue, cue["strength"] * max(0.0, 1-abs((cue["time"]-anchor)-5)/15))
        for cue in cues if -3 <= cue["time"]-anchor <= 20
    ]
    cue, cue_support = max(cue_matches, key=lambda item: item[1], default=(None, 0.0))
    speech_before = any(start <= a < anchor and b >= start for a, b in runs)
    speech_after = any(a <= end and b > anchor for a, b in runs)
    narrative = (float(speech_before)+float(speech_after))/2
    speech_seconds = sum(max(0.0, min(end, b)-max(start, a)) for a, b in runs)
    speech_density = min(1.0, speech_seconds/max(1.0, end-start))
    cuts = sum(a < edge < b for edge in (start, end) for a, b in runs)
    delay_prior = max(0.0, 1-abs(delay-source_delay)/20)
    overlap = max(0, min(end, baseline[1])-max(start, baseline[0])) / max(1, baseline[1]-baseline[0])
    # A moderate chat peak that coincides with a strong audio boundary is more
    # useful for timing than a larger isolated peak elsewhere in a merged
    # reaction region. Audio still cannot create a candidate by itself.
    score = (.22*peak_strength + .14*mass + .36*cue_support + .10*narrative
             + .06*peak["coverage"] + .05*delay_prior + .04*overlap
             + .03*speech_density - .08*cuts)
    return round(score, 6), cue, {"peak_strength": round(peak_strength, 4),
        "chat_peak_mass": round(mass, 4), "audio_cue_support": round(cue_support, 4),
        "narrative_sides": round(narrative, 4), "boundary_cuts": cuts,
        "baseline_overlap": round(overlap, 4), "speech_density": round(speech_density, 4)}


def _speech_seconds(runs, start, end):
    if end <= start:
        return 0.0
    return sum(max(0.0, min(end, last)-max(start, first)) for first, last in runs)


def refine_timing(candidate, context, max_duration):
    """Return a proposal and confidence without mutating working bounds."""
    context_start, context_end = _validate_context(context)
    max_duration = float(max_duration)
    if not MIN_DURATION <= max_duration <= MAX_SUPPORTED_DURATION:
        raise ValueError("max_duration must be between 12 and 180 seconds")
    suggested = candidate.get("timing_baseline") or candidate.get("suggested_bounds") or {}
    suggested_start, suggested_end = suggested.get("start"), suggested.get("end")
    suggested_valid = False
    if suggested_start is not None and suggested_end is not None:
        suggested_start, suggested_end = float(suggested_start), float(suggested_end)
        suggested_valid = 5 <= suggested_end-suggested_start <= max_duration
    preview_start, preview_end = candidate.get("preview_start"), candidate.get("preview_end")
    baseline_start = float(
        preview_start if preview_start is not None
        else suggested_start if suggested_valid
        else candidate.get("clip_start", candidate["event_seconds"])
    )
    baseline_end = float(
        preview_end if preview_end is not None
        else suggested_end if suggested_valid
        else candidate.get("clip_end", baseline_start+max_duration)
    )
    baseline_start = max(context_start, baseline_start)
    baseline_end = min(context_end, baseline_end)
    if baseline_end-baseline_start > max_duration:
        baseline_start = max(context_start, float(candidate["event_seconds"])-min(10, max_duration/3))
        baseline_end = min(context_end, baseline_start+max_duration)
    checked_bounds(baseline_start, baseline_end)
    baseline = (baseline_start, baseline_end)
    trace, peaks = _trace(candidate)
    runs, cues = _speech_runs(context), _audio_cues(context)
    diagnostic = {"version": TIMING_PROPOSAL_VERSION, "activated": False,
                  "max_duration": max_duration, "baseline": [round(x, 3) for x in baseline],
                  "delay_options": list(DELAY_OPTIONS), "alternatives": []}
    if trace is None or not peaks:
        diagnostic.update(start=round(baseline_start, 3), end=round(baseline_end, 3),
                          timing_confidence="low", reason_codes=["missing_reliable_chat_trace"],
                          selected=False)
        return diagnostic

    baseline_duration = baseline_end-baseline_start
    durations = {
        round(value, 3) for value in
        (baseline_duration, max_duration, 20, 30, 40, 60, 90, 120)
        if MIN_DURATION <= value <= max_duration
    }
    if not durations:
        durations = {max_duration}
    candidates = {}
    for peak in peaks:
        for delay in DELAY_OPTIONS:
            anchor = peak["center"]-delay
            for duration in durations:
                lead = min(12.0, max(4.0, duration*.25))
                start, end = anchor-lead, anchor-lead+duration
                start, end, boundary_reasons = _snap_window(
                    start, end, anchor, runs, context_start, context_end, duration,
                )
                if end-start < MIN_DURATION-.001 or not start <= anchor <= end:
                    continue
                key = (round(start, 1), round(end, 1))
                score, cue, parts = _window_score(
                    (start, end), anchor, peak, delay, peaks, cues,
                    runs, baseline, max_duration,
                    float(trace.get("source_delay_seconds", 15)),
                )
                item = {"start": round(start, 3), "end": round(end, 3),
                        "duration": round(end-start, 3), "anchor": round(anchor, 3),
                        "delay": delay, "score": score, "chat_peak": round(peak["center"], 3),
                        "evidence": parts, "audio_cue": cue,
                        "boundary_reasons": boundary_reasons}
                if key not in candidates or score > candidates[key]["score"]:
                    candidates[key] = item
    alternatives = sorted(candidates.values(), key=lambda item: (-item["score"], item["start"]))
    diagnostic["alternatives"] = alternatives[:8]
    if not alternatives:
        diagnostic.update(start=round(baseline_start, 3), end=round(baseline_end, 3),
                          timing_confidence="low", reason_codes=["no_valid_window"], selected=False)
        return diagnostic
    best = alternatives[0]
    # Adjacent windows generated from the same chat peak are corroborating
    # delay hypotheses, not competing events. Confidence should fall when a
    # *different* local peak is equally plausible.
    competing_peak = next(
        (item for item in alternatives[1:]
         if abs(item["chat_peak"] - best["chat_peak"]) >= 10),
        None,
    )
    margin = best["score"]-(competing_peak["score"] if competing_peak else 0)
    aggressive = abs(best["start"]-baseline_start) > max(8, max_duration*.25)
    supported_resume = (best["audio_cue"] or {}).get("kind") == "speech_resume"
    if (best["score"] >= .58 and margin >= .03
            and best["evidence"]["audio_cue_support"] >= .8):
        confidence = "high"
    elif best["score"] >= .62 and margin >= .06 and best["evidence"]["audio_cue_support"] >= .45:
        confidence = "high"
    elif best["score"] >= .56 and margin >= .035:
        confidence = "medium"
    else:
        confidence = "low"
    signal_confidence = confidence
    reasons = ["chat_local_peak", "tested_multiple_chat_delays"]
    if best["audio_cue"]:
        reasons.append("aligned_"+best["audio_cue"]["kind"])
    reasons.extend(best.get("boundary_reasons") or [])
    cue_time = (best["audio_cue"] or {}).get("time")
    cue_already_safe = (
        cue_time is not None
        and baseline_start+1 <= float(cue_time) <= baseline_end-1
    )
    if aggressive and cue_already_safe:
        confidence = "low"
        reasons.append("existing_window_already_contains_audio_cue")
    if aggressive and not (confidence == "high" and supported_resume):
        confidence = "low"
        reasons.append("aggressive_shift_not_supported")
    baseline_overlap = float(best["evidence"].get("baseline_overlap", 0))
    right_shift = max(0.0, float(best["start"])-baseline_start)
    absolute_shift = abs(float(best["start"])-baseline_start)
    removed_prefix_speech = _speech_seconds(
        runs, baseline_start, min(float(best["start"]), baseline_end),
    )
    # Chat/audio peaks may point at a neighbouring reaction inside a merged
    # candidate. Never replace the original event with a nearly disjoint one.
    if baseline_overlap < MIN_BASELINE_OVERLAP:
        confidence = "low"
        reasons.append("insufficient_baseline_overlap")
    # A tiny right shift is rarely worth deleting spoken setup: it saves only
    # seconds but can remove the subject that makes the clip understandable.
    if (.5 <= right_shift <= SETUP_GUARD_MAX_SHIFT
            and removed_prefix_speech >= SETUP_GUARD_MIN_SPEECH):
        confidence = "low"
        reasons.append("spoken_setup_would_be_lost")
    # Version 3 is deliberately an edge refiner. Medium-confidence proposals
    # and shifts large enough to select another event remain diagnostic only.
    if signal_confidence != "high":
        confidence = "low"
        reasons.append("automatic_shift_requires_high_confidence")
    if absolute_shift > MAX_AUTOMATIC_SHIFT:
        confidence = "low"
        reasons.append("automatic_shift_exceeds_limit")
    selected = confidence != "low"
    chosen = best if selected else {"start": baseline_start, "end": baseline_end}
    diagnostic.update(start=round(chosen["start"], 3), end=round(chosen["end"], 3),
                      timing_confidence=confidence, reason_codes=reasons,
                      selected=selected, score_margin=round(margin, 6),
                      preferred=best, safety={
                          "minimum_baseline_overlap": MIN_BASELINE_OVERLAP,
                          "maximum_automatic_shift_seconds": MAX_AUTOMATIC_SHIFT,
                          "baseline_overlap": round(baseline_overlap, 4),
                          "signal_confidence": signal_confidence,
                          "absolute_shift_seconds": round(absolute_shift, 3),
                          "right_shift_seconds": round(right_shift, 3),
                          "removed_prefix_speech_seconds": round(removed_prefix_speech, 3),
                      })
    return diagnostic
