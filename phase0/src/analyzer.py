import argparse
import json
import os
import time
import requests
import pandas as pd
import matplotlib.pyplot as plt
from datetime import timedelta
import re

from config import BASE_DIR
from utils import get_output_dir, get_vod_duration

# --- Step 2: laughter / reaction lexicon --------------------------------------
# High-value "funny" signals: laughter emotes & words (any language).
_LAUGH_PATTERN = re.compile(
    r'kekw+|omegalul|lulw?|kekl|lmf?ao+|rofl|ic?ant|pepelaugh|4head|xd+'
    r'|(?:ах){2,}|(?:ха){2,}|(?:aha){2,}|(?:hah){2,}'
    r'|ор+у|пха+ха*|ржу|ржак\w*|уга+р\w*|кек\w*|ло+л|жиза|смешн\w*',
    re.IGNORECASE,
)
_LAUGH_EMOJI = ('😂', '🤣', '💀', '☠', '😹')

# Lower-value "hype / surprise" signals: real, but not strictly *funny*.
_HYPE_PATTERN = re.compile(
    r'pog+(?:ers|u)?|omg|wtf|о[гб]о+|ниче[сг]е\w*|ва+у|вот\s+это|пздц',
    re.IGNORECASE,
)


def message_weight(text, reaction_weight=4):
    """Graded weight for one chat message from its laughter/emote intensity.

    Plain message -> 1.0. The more (and the funnier) the reactions, the closer
    to (1 + reaction_weight). Laughter counts double vs generic hype, and the
    score saturates so a single spam message can't dominate a window.
    """
    if not text:
        return 1.0
    laugh_hits = len(_LAUGH_PATTERN.findall(text))
    laugh_hits += sum(text.count(e) for e in _LAUGH_EMOJI)
    hype_hits = len(_HYPE_PATTERN.findall(text))
    intensity = min(1.0, (2 * laugh_hits + hype_hits) / 4.0)
    return 1.0 + reaction_weight * intensity


_GQL_URL = "https://gql.twitch.tv/gql"
_GQL_HEADERS = {"Client-Id": "kimne78kx3ncx6brgo4mv6wki5h1ko"}
_GQL_QUERY = """
query VideoCommentsByOffsetOrCursor($videoID: ID!, $contentOffsetSeconds: Int) {
  video(id: $videoID) {
    id
    comments(contentOffsetSeconds: $contentOffsetSeconds) {
      edges {
        node {
          contentOffsetSeconds
          commenter { id }
          message { fragments { text } }
        }
      }
      pageInfo { hasNextPage }
    }
  }
}
"""


def _fetch_page(video_id, offset, retries=3):
    """One page of chat starting at `offset` seconds. Returns a list of
    {'t', 'uid', 'text'} dicts, or None if the request failed."""
    payload = {"query": _GQL_QUERY,
               "variables": {"videoID": video_id, "contentOffsetSeconds": int(offset)}}
    for attempt in range(retries):
        try:
            r = requests.post(_GQL_URL, headers=_GQL_HEADERS, json=payload, timeout=30)
            if r.status_code != 200:
                time.sleep(1 + attempt)
                continue
            jd = r.json()
            if "errors" in jd:
                return None
            video = jd.get("data", {}).get("video")
            if not video or not video.get("comments"):
                return None
            rows = []
            for edge in video["comments"].get("edges", []):
                node = edge.get("node", {})
                t = node.get("contentOffsetSeconds")
                if t is None:
                    continue
                commenter = node.get("commenter")
                rows.append({
                    "t": t,
                    "uid": commenter.get("id") if commenter else "unknown",
                    "text": "".join(f.get("text", "")
                                    for f in node.get("message", {}).get("fragments", [])),
                })
            return rows
        except requests.RequestException:
            time.sleep(1 + attempt)
    return None


def fetch_chat_sampled(video_id, duration, stride=15, ignore_start=0, max_pages=4000):
    """Sample chat across the WHOLE VOD instead of crawling from the start.

    Twitch only serves ~59 messages per request and blocks cursor paging, so
    walking a long stream sequentially never reaches the end (measured: 14% of
    a 3.6h VOD before exhausting a 300-page budget). Instead we seek to points
    across the entire stream: each page is a contiguous sample whose *time span*
    reveals the local chat rate (busy chat -> 59 messages in 8s, quiet -> 66s).

    Returns (messages, observed_intervals). `observed_intervals` records which
    parts of the timeline were actually sampled, so windows can be compared
    fairly regardless of how much of them we saw.
    """
    messages = {}
    intervals = []
    offset = float(ignore_start)
    pages = 0
    failures = 0

    print(f"Sampling chat across the full VOD ({duration/60:.0f} min, stride {stride}s)...")

    while offset < duration and pages < max_pages:
        rows = _fetch_page(video_id, offset)
        pages += 1

        if rows is None:
            failures += 1
            if failures >= 5:
                print("  too many request failures, stopping the scan early")
                break
            offset += stride
            continue

        if rows:
            first_t = min(r["t"] for r in rows)
            last_t = max(r["t"] for r in rows)
            # Everything between where we asked and the last message we got
            # was served contiguously, so that whole span counts as observed.
            intervals.append((min(offset, first_t), last_t))
            for r in rows:
                messages[(r["t"], r["uid"], r["text"])] = r
            offset = max(offset + stride, last_t + 1)
        else:
            offset += stride

        if pages % 50 == 0:
            print(f"  {offset/60:5.1f} / {duration/60:.0f} min "
                  f"({offset/duration*100:4.1f}%) | {len(messages)} unique messages")

    print(f"Scan done: {len(messages)} unique messages in {pages} requests.")
    return list(messages.values()), intervals


CACHE_DIR = os.path.join(BASE_DIR, "cache")


def load_or_fetch_chat(video_id, duration, stride, ignore_start, use_cache=True):
    """Chat scan with an on-disk cache.

    A full scan costs several minutes of requests, so raw messages are cached
    per (vod, stride). Raw text is cached rather than computed weights, so the
    scoring can be re-tuned later without re-downloading anything.
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR, f"chat_{video_id}_s{stride}.json")

    if use_cache and os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                payload = json.load(f)
            print(f"Using cached chat scan ({len(payload['messages'])} messages) "
                  f"from {os.path.basename(cache_path)}")
            return payload["messages"], [tuple(i) for i in payload["intervals"]]
        except (OSError, ValueError, KeyError):
            print("Chat cache unreadable, re-scanning...")

    messages, intervals = fetch_chat_sampled(video_id, duration, stride, ignore_start)

    if messages:
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump({"messages": messages, "intervals": intervals}, f)
            print(f"Chat scan cached to {os.path.basename(cache_path)}")
        except OSError:
            pass

    return messages, intervals


def _merge_intervals(intervals):
    """Merge overlapping [start, end] spans into a minimal sorted list."""
    if not intervals:
        return []
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _observed_seconds(merged, win_start, win_end):
    """How many seconds of [win_start, win_end) were actually sampled."""
    total = 0.0
    for start, end in merged:
        if end <= win_start:
            continue
        if start >= win_end:
            break
        total += min(end, win_end) - max(start, win_start)
    return total

def _spike_extent(values, baselines, index_seconds, pos, window_seconds, max_span_seconds=120):
    """Walk out from a peak while chat stays elevated, to find the spike's span.

    Returns (start_seconds, end_seconds) covering the whole audience reaction:
    the rising edge (where chat took off) through the decay back to baseline.
    """
    n = len(values)
    peak_val = values[pos]
    base = baselines[pos]
    excess = peak_val - base
    if excess <= 0:
        return index_seconds[pos], index_seconds[pos] + window_seconds

    # Reaction is "over" once it drops back near its local baseline.
    threshold = base + 0.25 * excess
    max_windows = max(1, int(max_span_seconds / window_seconds))

    left = pos
    while left - 1 >= 0 and values[left - 1] > threshold and (pos - left) < max_windows:
        left -= 1

    right = pos
    while right + 1 < n and values[right + 1] > threshold and (right - pos) < max_windows:
        right += 1

    return index_seconds[left], index_seconds[right] + window_seconds


def analyze_twitch_vod(url, window_seconds=15, top_k=5, ignore_start=300, reaction_weight=4,
                       delay_compensation=15, output_dir=None, baseline_seconds=180, method="spike",
                       stride=None, use_cache=True):
    match = re.search(r'videos/(\d+)', url)
    if not match:
        print("Invalid Twitch VOD URL. It should contain /videos/ID")
        return
    video_id = match.group(1)

    if output_dir is None:
        output_dir = get_output_dir(url)

    duration = get_vod_duration(url)
    if not duration:
        print("Could not read the VOD duration; cannot scan the full stream.")
        return

    if stride is None:
        stride = window_seconds

    raw, intervals = load_or_fetch_chat(video_id, duration, stride, ignore_start,
                                        use_cache=use_cache)

    if not raw:
        print("No chat messages found or error occurred.")
        return

    data = [{
        'time_in_seconds': m['t'],
        'weight': message_weight(m['text'], reaction_weight),
        'user_id': m['uid'],
    } for m in raw]

    print(f"Scoring {len(data)} messages across {duration/60:.0f} min of stream...")

    df = pd.DataFrame(data)

    # Filter out start of stream
    df = df[df['time_in_seconds'] >= ignore_start]

    if df.empty:
        print("No chat messages found after filtering.")
        return

    df['time'] = pd.to_timedelta(df['time_in_seconds'], unit='s')

    # Group by window and user_id, taking max weight per user, then summing
    grouped = df.groupby([pd.Grouper(key='time', freq=f'{window_seconds}s'), 'user_id'])['weight'].max()
    resampled = grouped.groupby('time').sum()

    resampled = resampled.sort_index()

    # Cover the whole scanned stream, not just windows that happened to have
    # messages: empty windows are real silence (score 0), not missing data.
    full_grid = pd.timedelta_range(
        start=pd.to_timedelta(ignore_start, unit='s'),
        end=pd.to_timedelta(duration, unit='s'),
        freq=f'{window_seconds}s',
    )
    resampled = resampled.reindex(full_grid, fill_value=0.0)

    # --- Normalize by how much of each window we actually sampled ---
    # Sampling sees only part of a busy window (59 messages can span 8s of 15s),
    # so raw counts would systematically UNDER-score the hottest moments —
    # exactly the ones we're looking for. Scale each window to a full-window
    # rate, capped so a sliver of coverage can't be extrapolated wildly.
    merged = _merge_intervals(intervals)
    grid_seconds = resampled.index.total_seconds().values
    coverage = pd.Series(
        [_observed_seconds(merged, s, s + window_seconds) / window_seconds for s in grid_seconds],
        index=resampled.index,
    )
    known = coverage > 0.05
    scale = (1.0 / coverage.where(known)).clip(upper=3.0)
    # Windows we never sampled stay NaN — treating them as 0 would fake silence,
    # deflate the rolling baseline and inflate every z-score around them.
    scored = resampled * scale

    covered = float(known.mean()) * 100
    print(f"Coverage: {covered:.1f}% of the stream's windows were sampled "
          f"(median {coverage[coverage > 0].median()*100:.0f}% within a window).")

    # --- Step 1: relative spike detection (z-score vs local baseline) ---
    # A big moment is a sudden JUMP over the local baseline, not just a
    # generally busy stretch of stream. We score each window by how far it
    # stands out from the surrounding chat level. rolling() skips NaN, so
    # unsampled windows simply don't contribute to the baseline.
    baseline_windows = max(3, int(baseline_seconds / window_seconds))
    rolling_baseline = scored.rolling(baseline_windows, min_periods=3, center=True).median()
    rolling_std = scored.rolling(baseline_windows, min_periods=3, center=True).std()

    global_std = scored.std()
    if pd.isna(global_std) or global_std <= 0:
        global_std = 1.0
    std_floor = max(global_std * 0.3, 1e-9)  # stop tiny-std noise in dead chat from exploding
    rolling_std = rolling_std.clip(lower=std_floor)

    z_scores = ((scored - rolling_baseline) / rolling_std).fillna(0)

    if method == "volume":
        ranking = scored.fillna(0.0)             # old behaviour: absolute volume
    else:
        # Relative jump, gently boosted by absolute size (sqrt) so a spike in a
        # busy chat still outranks a spike over near-zero activity.
        ranking = z_scores.clip(lower=0) * (scored.fillna(0.0) ** 0.5)

    # A window we never sampled can't be a peak — we have no evidence for it.
    ranking = ranking.where(known, 0.0)

    min_distance_seconds = 120
    sorted_windows = ranking.sort_values(ascending=False)

    # Arrays for spike-extent walking (Level 2 clip boundaries). Unsampled
    # windows fall back to the baseline so they neither extend nor cut a span.
    neutral_baseline = rolling_baseline.fillna(scored.median())
    values_arr = scored.fillna(neutral_baseline).values
    baseline_arr = neutral_baseline.values
    index_arr = scored.index.total_seconds().values
    resampled = scored.fillna(neutral_baseline)  # used for plotting/reporting below

    top_peaks_list = []
    for time_idx, rank_score in sorted_windows.items():
        if len(top_peaks_list) >= top_k:
            break

        current_seconds = time_idx.total_seconds()
        too_close = any(
            abs(current_seconds - p['peak_seconds']) < min_distance_seconds
            for p in top_peaks_list
        )
        if too_close:
            continue

        # --- Level 2: measure how long the audience reaction actually lasted ---
        pos = resampled.index.get_loc(time_idx)
        spike_start_chat, spike_end_chat = _spike_extent(
            values_arr, baseline_arr, index_arr, pos, window_seconds
        )

        # Delay compensation: the event happened ~delay_compensation before chat reacted.
        event_seconds = max(0, current_seconds - delay_compensation)
        top_peaks_list.append({
            'peak_seconds': current_seconds,
            'event_seconds': event_seconds,
            'event_td': pd.to_timedelta(event_seconds, unit='s'),
            # Spike span shifted back into video time = the clip's target window.
            'clip_start': max(0, spike_start_chat - delay_compensation),
            'clip_end': max(0, spike_end_chat - delay_compensation),
            'spike_start_chat': spike_start_chat,
            'spike_end_chat': spike_end_chat,
            'raw': float(resampled.loc[time_idx]),
            'z': float(z_scores.loc[time_idx]),
            'rank': float(rank_score),
        })
            
    print(f"\n--- TOP {len(top_peaks_list)} CLIPPABLE MOMENTS "
          f"[method={method}, -{delay_compensation}s chat delay] ---")
    moments = []
    for i, p in enumerate(top_peaks_list, 1):
        total_seconds = int(p['event_td'].total_seconds())
        time_str = str(timedelta(seconds=total_seconds))
        span = p['clip_end'] - p['clip_start']
        moments.append({
            'time': time_str,
            'event_seconds': p['event_seconds'],
            'clip_start': p['clip_start'],
            'clip_end': p['clip_end'],
            'z': p['z'],
        })
        print(f"{i}. Event {time_str} | spike z={p['z']:.1f} | raw={p['raw']:.0f} "
              f"| reaction span {span:.0f}s "
              f"({str(timedelta(seconds=int(p['clip_start'])))} -> "
              f"{str(timedelta(seconds=int(p['clip_end'])))})")
        
    plt.figure(figsize=(12, 6))
    x = resampled.index.total_seconds()
    plt.plot(x, resampled.values, label=f"Laugh score per {window_seconds}s", color="steelblue", linewidth=1)
    plt.plot(x, rolling_baseline.values, label=f"Local baseline ({baseline_seconds}s median)",
             color="gray", linestyle="--", linewidth=1)

    for p in top_peaks_list:
        peak_x = p['peak_seconds']
        peak_y = p['raw']
        # Shade the measured reaction span used as the clip window (Level 2).
        plt.axvspan(p['spike_start_chat'], p['spike_end_chat'], color='orange', alpha=0.15)
        plt.scatter(peak_x, peak_y, color='red', zorder=5)
        plt.annotate(f"{str(timedelta(seconds=int(p['event_td'].total_seconds())))}\nz={p['z']:.1f}",
                     (peak_x, peak_y),
                     textcoords="offset points",
                     xytext=(0, 10),
                     ha='center',
                     fontsize=8)

    plt.title(f"Peakclip v3.1: Chat Spike Detection (method={method}) - VOD {video_id}")
    plt.xlabel("Video Time (seconds)")
    plt.ylabel("Weighted unique laugh score")
    plt.legend()
    plt.grid(True, alpha=0.3)

    output_filename = os.path.join(output_dir, "engagement_plot.png")
    plt.savefig(output_filename)
    print(f"\nGraph saved to {output_filename}")

    # --- Eval artifact: dump candidates so runs can be compared objectively ---
    eval_df = pd.DataFrame([{
        'rank_order': i + 1,
        'event_time': str(timedelta(seconds=int(p['event_td'].total_seconds()))),
        'peak_time': str(timedelta(seconds=int(p['peak_seconds']))),
        'clip_start': str(timedelta(seconds=int(p['clip_start']))),
        'clip_end': str(timedelta(seconds=int(p['clip_end']))),
        'reaction_span_s': round(p['clip_end'] - p['clip_start'], 1),
        'raw_score': round(p['raw'], 1),
        'z_score': round(p['z'], 2),
        'rank_score': round(p['rank'], 2),
        'method': method,
    } for i, p in enumerate(top_peaks_list)])
    csv_path = os.path.join(output_dir, "moments.csv")
    eval_df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(f"Moments log saved to {csv_path}")

    return moments

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Peakclip MVP 3.0: Twitch Chat Analyzer")
    parser.add_argument("url", help="Twitch VOD URL")
    parser.add_argument("--window", type=int, default=15, help="Time window in seconds for aggregation")
    parser.add_argument("--top", type=int, default=5, help="Number of top peaks to find")
    parser.add_argument("--ignore-start", type=int, default=300, help="Seconds to ignore at the start of the stream")
    parser.add_argument("--reaction-weight", type=int, default=4, help="Max weight multiplier for laughter/reaction messages")
    parser.add_argument("--delay-compensation", type=int, default=15, help="Seconds to offset peak to find actual event")
    parser.add_argument("--baseline", type=int, default=180, help="Local baseline window in seconds for spike detection")
    parser.add_argument("--method", choices=["spike", "volume"], default="spike",
                        help="'spike' = relative jump over baseline (default), 'volume' = old absolute volume")
    parser.add_argument("--stride", type=int, default=None,
                        help="Chat sampling stride in seconds (default: same as --window). "
                             "Larger = faster scan, coarser coverage")
    parser.add_argument("--no-cache", action="store_true", help="Ignore the cached chat scan")

    args = parser.parse_args()
    analyze_twitch_vod(args.url, args.window, args.top, args.ignore_start, args.reaction_weight,
                       args.delay_compensation, baseline_seconds=args.baseline, method=args.method,
                       stride=args.stride, use_cache=not args.no_cache)
