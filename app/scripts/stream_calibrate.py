"""Compare a private Twitch probe trace with the corresponding public VOD."""

import argparse
import hashlib
import hmac
import json
import math
import tempfile
import time
from bisect import bisect_left, bisect_right
from pathlib import Path
from statistics import median

import requests

from stream_probe import ProbeError, epoch, gql
from stream_replay import analyzer, batch, causal, match_count, percentiles, rate

ARCHIVES = """query($name:String!) {
  user(login:$name){videos(first:12,type:ARCHIVE){edges{node{id createdAt lengthSeconds}}}}
}"""
COMMENTS = """query($video:ID!,$offset:Int!) {
  video(id:$video){comments(contentOffsetSeconds:$offset){
    edges{node{id createdAt contentOffsetSeconds commenter{id} message{fragments{text}}}}
  }}
}"""
VOD = """query($video:ID!){video(id:$video){id createdAt lengthSeconds}}"""


def find_archive(session, channel, trace):
    user = gql(session, ARCHIVES, {"name": channel}).get("user") or {}
    items = [edge["node"] for edge in (user.get("videos") or {}).get("edges", [])]
    eligible = [(abs(stamp - trace["started"]), item) for item in items
                if (stamp := epoch(item["createdAt"])) is not None
                and abs(stamp - trace["started"]) <= 120]
    if not eligible:
        raise ProbeError("archive_for_broadcast_not_found")
    return min(eligible, key=lambda value: value[0])[1]


def signed_summary(values):
    if not values:
        return {"p50": None, "p95_absolute": None}
    return {"p50": round(median(values), 4),
            "p95_absolute": percentiles([abs(value) for value in values])["p95"]}


def discontinuity_stats(segments):
    offsets = []
    for previous, current in zip(segments, segments[1:]):
        if (previous[0] == current[0] and previous[1] + 1 == current[1]
                and previous[2] is not None and current[2] is not None and not current[4]):
            offsets.append(current[2] - (previous[2] + previous[3]))
    return {"adjacent_pairs": len(offsets), "clock_discontinuity_s": signed_summary(offsets)}


def sample_comments(session, archive_id, start, end, max_pages):
    step = max(1, math.ceil((end - start) / max_pages))
    rows = {}
    intervals = []
    fails = 0
    for offset in range(max(0, math.floor(start)), math.ceil(end), step):
        try:
            data = gql(session, COMMENTS, {"video": archive_id, "offset": offset})
        except (ProbeError, requests.RequestException, ValueError):
            fails += 1
            break  # avoid hammering an endpoint after a rate or access error
        edges = (((data.get("video") or {}).get("comments") or {}).get("edges") or [])
        seen = []
        for edge in edges:
            item = edge.get("node") or {}
            t = item.get("contentOffsetSeconds")
            if isinstance(t, (float, int)) and start <= t < end:
                seen.append(t)
                if item.get("id"):
                    rows[item["id"]] = item
        if seen:
            intervals.append((min(seen), max(seen)))
        time.sleep(0.3)
    return rows, analyzer._merge_intervals(intervals), fails, step


def pair_messages(trace, rows):
    key = bytes.fromhex(trace["hash_key"])
    chat = trace["chat"]
    by_id = {row[0]: row for row in chat}
    timeline = sorted(chat, key=lambda row: row[1])
    stamps = [row[1] for row in timeline]
    used = set()
    pairs = []
    for item in rows.values():
        digest = hmac.new(key, item["id"].encode(), hashlib.sha256).hexdigest()[:32]
        found = by_id.get(digest)
        via = "id"
        # If this provider uses different ids for IRC and VOD, require a
        # unique candidate within 20 ms and report that lower-confidence subset.
        if found is None and (created := epoch(item.get("createdAt"))) is not None:
            candidates = timeline[bisect_left(stamps, created - 0.02):
                                  bisect_right(stamps, created + 0.02)]
            if len(candidates) == 1:
                found, via = candidates[0], "timestamp"
        if found is not None and found[0] not in used:
            pairs.append((found, item, via))
            used.add(found[0])
    return pairs


def compare_peaks(pairs, rows, intervals, offset, length, drift, coverage):
    if coverage < 0.8 or len(pairs) < 100:
        return {"status": "insufficient_vod_chat_coverage"}
    local_intervals = [(start - offset, end - offset) for start, end in intervals]
    live_rows = [{"t": event[1] - drift - offset, "uid": str((item.get("commenter") or {}).get("id")),
                  "id": event[0], "weight": event[2]} for event, item, method in pairs if method == "id"]
    live_rows = [row for row in live_rows if 0 <= row["t"] < length]
    if len(live_rows) < 100:
        return {"status": "insufficient_id_matched_chat"}
    base_rows = [{"t": item["contentOffsetSeconds"] - offset,
                  "uid": str((item.get("commenter") or {}).get("id")), "id": item["id"],
                  "text": "".join(fragment.get("text", "") for fragment in
                                  (item.get("message") or {}).get("fragments", []))}
                 for item in rows.values()]
    live = causal("calibration", length, local_intervals, live_rows, 5)
    with tempfile.TemporaryDirectory(prefix="peakclip-stage0-calibrate-") as temp:
        reference = batch("calibration", "twitch", length, local_intervals, base_rows,
                          len(live), temp)
    matches = match_count(live, reference)
    return {"status": "measured_on_id_matched_chat", "live": len(live),
            "reference": len(reference), "matched": matches, "recall": rate(matches, len(reference))}


def calibrate(session, trace, archive, max_pages):
    segments = [row for row in trace["segments"] if row[2] is not None]
    if not trace.get("started") or not segments or not trace.get("chat"):
        raise ProbeError("trace_has_no_joinable_hls_and_chat")
    archive_epoch = epoch(archive["createdAt"])
    if archive_epoch is None or abs(archive_epoch - trace["started"]) > 120:
        raise ProbeError("archive_does_not_match_broadcast_start")
    start = max(0.0, segments[0][2] - archive_epoch)
    end = min(float(archive["lengthSeconds"]), segments[-1][2] + segments[-1][3] - archive_epoch)
    if end - start < 30:
        raise ProbeError("archive_does_not_cover_probe_interval")
    rows, intervals, failures, step = sample_comments(session, archive["id"], start, end, max_pages)
    coverage = sum(right - left for left, right in intervals) / (end - start)
    pairs = pair_messages(trace, rows)
    by_method = {
        method: [event[1] - archive_epoch - item["contentOffsetSeconds"]
                 for event, item, via in pairs if via == method]
        for method in ("id", "timestamp")
    }
    peak_comparison = {"status": "insufficient_id_matched_chat"}
    if by_method["id"] and end - start > 300:
        inferred_vod_zero = archive_epoch + median(by_method["id"])
        peak_comparison = compare_peaks(pairs, rows, intervals, start, end - start,
                                        inferred_vod_zero, coverage)
    return {
        "environment": "developer_machine",
        "archive_offset_vs_broadcast_start_s": round(archive_epoch - trace["started"], 3),
        "observed_media_span_s": round(end - start, 3),
        "archive_sample": {"rows": len(rows), "coverage": round(coverage, 5),
                           "request_stride_s": step, "request_failures": failures},
        "server_chat_minus_archive_created_and_content_offset_s": {
            method: {"pairs": len(values), **signed_summary(values)}
            for method, values in by_method.items()},
        "pdt": discontinuity_stats(trace["segments"]),
        "live_peak_comparison": peak_comparison,
        "reaction_delay_compensation_s": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", required=True, type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--twitch-channel")
    source.add_argument("--vod-id")
    parser.add_argument("--max-pages", default=180, type=int)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    if not 1 <= args.max_pages <= 240:
        parser.error("--max-pages must be between 1 and 240")
    if args.vod_id and not args.vod_id.isdigit():
        parser.error("--vod-id must be a numeric public archive id")
    trace = json.loads(args.trace.read_text(encoding="utf-8"))
    if trace.get("platform") != "twitch" or not trace.get("started"):
        parser.error("a Twitch trace with a broadcast start is required")
    try:
        with requests.Session() as session:
            archive = (find_archive(session, args.twitch_channel, trace) if args.twitch_channel else
                       gql(session, VOD, {"video": args.vod_id}).get("video"))
            if not archive:
                raise ProbeError("archive_not_found")
            report = calibrate(session, trace, archive, args.max_pages)
    except (ProbeError, requests.RequestException, ValueError, KeyError) as exc:
        report = {"status": str(exc) if isinstance(exc, ProbeError) else type(exc).__name__,
                  "environment": "developer_machine"}
    serialized = json.dumps(report, indent=2, allow_nan=False)
    args.report.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)


if __name__ == "__main__":
    main()
