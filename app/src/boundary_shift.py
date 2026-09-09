"""Opt-in late-reaction locator, not a semantic event detector."""
import math
import numpy as np

from boundary_preserve import propose as preserve

VERSION = "late-speech-energy-v1-experiment"
PARAMETERS = {"min_speech_gap": 10, "min_energy_gain_db": 3,
              "min_late_seconds": 3, "lead": 12, "tail": 18}


def locate(candidate, context, baseline, samples, rate=16000):
    # Reuse exact-context validation; preserve remains the non-shifting fallback.
    fallback = preserve(candidate, context, baseline)
    origin = context["analysis_window"]["start"]
    duration = context["media_timing"]["duration"]
    if rate != 16000 or len(samples)/rate != duration or not np.isfinite(samples).all():
        raise ValueError("Expected the measured mono 16k audio context")
    result = {"version": VERSION, "fallback": fallback, "shift": None,
              "signals": [], "semantic_event_verified": False, "requires_review": True}
    region_start = float(candidate.get("clip_start", baseline[0]))
    region_end = float(candidate.get("clip_end", baseline[1]))
    if not all(math.isfinite(x) for x in (region_start, region_end)):
        raise ValueError("Invalid chat region")
    if region_end-region_start <= 40 or region_end <= baseline[1]+3:
        result["status"] = "not_eligible"
        return result
    segments = sorted((origin+float(s["start"]), origin+float(s["end"]))
                      for s in context.get("transcript", []) if s["end"] > s["start"])
    runs = []
    for start, end in segments:
        if runs and start <= runs[-1][1]:
            runs[-1] = (runs[-1][0], max(end, runs[-1][1]))
        else:
            runs.append((start, end))

    def rms_db(start, end):
        part = samples[round((start-origin)*rate):round((end-origin)*rate)].astype(np.float64)
        return 20*math.log10(max(1e-9, float(np.sqrt(np.mean(part*part)))))

    for previous, current in zip(runs, runs[1:]):
        onset, end = current
        gap = onset-previous[1]
        if (gap < PARAMETERS["min_speech_gap"] or end-onset < .5
                or not baseline[1]+PARAMETERS["min_late_seconds"] <= onset <= region_end):
            continue
        before = rms_db(onset-8, onset-2)
        after = rms_db(onset, min(origin+duration, onset+2))
        gain = after-before
        result["signals"].append({"onset": onset, "speech_gap": round(gap, 3),
            "energy_gain_db": round(gain, 3), "accepted": gain >= PARAMETERS["min_energy_gain_db"]})
    accepted = [s for s in result["signals"] if s["accepted"]]
    if len(accepted) != 1:
        result["status"] = "ambiguous" if accepted else "no_supported_late_anchor"
        return result
    anchor = accepted[0]["onset"]
    start, end = anchor-PARAMETERS["lead"], anchor+PARAMETERS["tail"]
    if start < origin or end > origin+duration:
        result["status"] = "insufficient_context"
        return result
    result.update(status="shift_for_review", shift={"start": round(start, 3), "end": round(end, 3),
        "anchor": anchor, "risks": ["setup_removed", "audio_signal_may_be_unrelated", "visual_event_not_verified"]})
    return result
