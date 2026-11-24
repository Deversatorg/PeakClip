import json
import math
import os
import subprocess
from datetime import timedelta
import pandas as pd
import matplotlib.pyplot as plt

import progress
from config import BASE_DIR, yt_dlp_cmd
from utils import extract_vod_id


def get_sequential_moments(start_time_seconds, clip_duration_seconds, num_clips, total_duration=None):
    """
    Generate sequential moments starting from a specific time.
    Returns a list of moment dicts compatible with the cutter.
    If total_duration is provided, moments are safely capped to video bounds.
    """
    moments = []
    current_time = float(start_time_seconds)
    clip_dur = float(clip_duration_seconds)

    for i in range(num_clips):
        if total_duration is not None and current_time >= total_duration:
            break

        clip_end = current_time + clip_dur
        if total_duration is not None and clip_end > total_duration:
            clip_end = float(total_duration)

        moments.append({
            'time': str(timedelta(seconds=int(current_time))),
            'event_seconds': current_time + ((clip_end - current_time) / 2.0),
            'clip_start': current_time,
            'clip_end': clip_end,
            'z': 0.0,
            'part_number': i + 1,
            'mode': 'sequential'
        })
        current_time = clip_end

    return moments


def audio_tracks(formats):
    """Дорожки озвучки видео: [{"language": "ru", "original": False}, ...].

    У роликов с многоязычной озвучкой (свой дубляж автора или автодубляж
    YouTube) каждая дорожка — отдельный набор аудиоформатов со своим полем
    language. Оригинал yt-dlp помечает приоритетом language_preference 10 и
    словом original в format_note. Одна дорожка — выбирать не из чего, и
    список пустой: форма тогда выбор не показывает. Оригинал идёт первым."""
    tracks = {}
    for fmt in formats or []:
        language = fmt.get("language")
        if not language or fmt.get("acodec") in (None, "none") or fmt.get("vcodec") not in (None, "none"):
            continue
        note = (fmt.get("format_note") or "").lower()
        original = (fmt.get("language_preference") or 0) >= 10 or "original" in note
        tracks[language] = tracks.get(language, False) or original
    if len(tracks) < 2:
        return []
    ordered = sorted(tracks.items(), key=lambda item: (not item[1], item[0]))
    return [{"language": language, "original": original} for language, original in ordered]


def fetch_youtube_metadata(url, use_cache=True):
    """
    Fetch and cache YouTube video metadata (heatmap, chapters, duration, title,
    audio tracks). Uses cache/yt_{vod_id}.json for instant lookups on subsequent runs.
    """
    vod_id = extract_vod_id(url)
    cache_dir = os.path.join(BASE_DIR, "cache")
    cache_file = os.path.join(cache_dir, f"yt_{vod_id}.json")

    if use_cache and os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                # Записи до выбора озвучки дорожек не знают — их запрашиваем заново.
                if data and isinstance(data, dict) and "duration" in data and "audio_tracks" in data:
                    return data
        except Exception:
            pass

    cmd = yt_dlp_cmd("--no-playlist", "--dump-single-json", url)
    result = progress.run_cancellable(cmd, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", check=True, timeout=120)
    full_data = json.loads(result.stdout)

    # Keep only essential fields to prevent megabyte-sized cache files
    data = {
        "id": full_data.get("id") or vod_id,
        "title": full_data.get("title", "Unknown Title"),
        "duration": full_data.get("duration", 0),
        "heatmap": full_data.get("heatmap"),
        "chapters": full_data.get("chapters") or [],
        "audio_tracks": audio_tracks(full_data.get("formats")),
    }

    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except OSError:
        pass

    return data


def _peak_widths(values, baselines):
    """Сколько соседних бакетов подряд держатся выше локальной базы.

    Одиночный всплеск и широкое плато интереса в карте перемоток одинаковы по
    высоте, но клип из них выходит разный: узкий пик часто приходится на
    монтажную склейку или мем-вставку, широкий — на связный кусок разговора.
    Ширину считаем от самого бакета в обе стороны.
    """
    widths = []
    for index in range(len(values)):
        if values[index] <= baselines[index]:
            widths.append(0)
            continue
        width = 1
        left = index - 1
        while left >= 0 and values[left] > baselines[left]:
            width += 1
            left -= 1
        right = index + 1
        while right < len(values) and values[right] > baselines[right]:
            width += 1
            right += 1
        widths.append(width)
    return widths


def _extract_chapter_moments(chapters, duration, top_k, max_duration, ignore_start=0, ignore_end=0):
    """Fallback 1: extract clippable moments from YouTube chapters."""
    valid_chapters = []
    end_cutoff = duration - ignore_end if duration else float('inf')

    for ch in chapters:
        ch_start = float(ch.get('start_time', 0))
        ch_end = float(ch.get('end_time', ch_start + max_duration))
        if ch_start < ignore_start or ch_end > end_cutoff:
            continue
        valid_chapters.append(ch)

    # Pick up to top_k evenly spaced chapters
    step = max(1, len(valid_chapters) // top_k)
    chosen = valid_chapters[::step][:top_k]

    moments = []
    for i, ch in enumerate(chosen):
        ch_start = float(ch.get('start_time', 0))
        ch_end = float(ch.get('end_time', ch_start + max_duration))
        clip_end = min(ch_end, ch_start + max_duration)
        ch_title = ch.get('title', f'Chapter {i+1}').strip()

        moments.append({
            'time': str(timedelta(seconds=int(ch_start))),
            'event_seconds': ch_start + (clip_end - ch_start) / 2.0,
            'clip_start': ch_start,
            'clip_end': clip_end,
            'z': 1.0,
            'raw': 1.0,
            'mode': 'highlights',
            'chapter_title': ch_title,
        })
    return moments


def _extract_uniform_moments(duration, top_k, max_duration, ignore_start=0, ignore_end=0):
    """Fallback 2: generate evenly distributed moments across usable duration."""
    start = float(ignore_start)
    end = float(duration - ignore_end)
    if end <= start:
        return []

    usable_span = end - start
    interval = usable_span / max(top_k, 1)

    moments = []
    for i in range(top_k):
        m_start = start + (i * interval)
        m_end = min(end, m_start + max_duration)
        moments.append({
            'time': str(timedelta(seconds=int(m_start))),
            'event_seconds': m_start + (m_end - m_start) / 2.0,
            'clip_start': m_start,
            'clip_end': m_end,
            'z': 0.5,
            'raw': 0.5,
            'mode': 'highlights',
        })
    return moments


def _finite(value, default=None):
    """Число, если оно конечно, иначе default (None — пропуск для модели)."""
    if isinstance(value, float) and not math.isfinite(value):
        return default
    return value


def get_heatmap_moments(url, top_k=5, window_seconds=15, output_dir=None,
                        max_duration=45, ignore_start=30, ignore_end=0, use_cache=True,
                        pool_size=None):
    """
    Extract YouTube heatmap data and detect top clippable peak moments.
    Includes smart fallbacks to chapters or distributed highlights if heatmap is unavailable.

    pool_size задаёт пул кандидатов для переранжирования (как candidate_count на
    Twitch): моменты возвращаются в порядке силы, сильнейший первым, и несут
    признаки перемоток в ключе 'replay'. Без pool_size поведение прежнее —
    ровно top_k моментов в хронологическом порядке.
    """
    progress.set_stage("resolving")
    print("Fetching YouTube video info and replay heatmap...")

    try:
        video_data = fetch_youtube_metadata(url, use_cache=use_cache)
    except InterruptedError:
        raise
    except Exception as e:
        print(f"Error fetching YouTube data: {e}")
        return []

    raw_duration = video_data.get('duration')
    duration = float(raw_duration or 0)
    title = video_data.get('title', 'Unknown Title')
    if raw_duration in (None, '') or not math.isfinite(duration) or duration < 0:
        raise RuntimeError("Не удалось определить длительность записи YouTube")
    progress.set_vod(title, duration)
    progress.check_cancelled()

    heatmap = video_data.get('heatmap')
    chapters = video_data.get('chapters') or []

    # --- FALLBACK 1: Chapters if no heatmap ---
    if not heatmap:
        if chapters:
            print("No Most-Replayed heatmap found; falling back to YouTube Chapters...")
            progress.set_stage("scoring")
            moments = _extract_chapter_moments(chapters, duration, top_k, max_duration,
                                               ignore_start=ignore_start, ignore_end=ignore_end)
            if not moments:
                moments = _extract_uniform_moments(duration, top_k, max_duration,
                                                   ignore_start=ignore_start, ignore_end=ignore_end)
            for moment in moments:
                moment['replay_source'] = 'chapters' if moment.get('chapter_title') else 'uniform'
            progress.set_moments(moments)
            return moments
        elif duration > 0:
            print("No heatmap or chapters found; generating evenly distributed highlights...")
            progress.set_stage("scoring")
            moments = _extract_uniform_moments(duration, top_k, max_duration,
                                               ignore_start=ignore_start, ignore_end=ignore_end)
            for moment in moments:
                moment['replay_source'] = 'uniform'
            progress.set_moments(moments)
            return moments
        else:
            print("No replay data, chapters, or duration found for this video.")
            return []

    progress.set_stage("scoring")
    df = pd.DataFrame(heatmap)
    df['center_time'] = (df['start_time'] + df['end_time']) / 2.0

    # Minimum start buffer (skip first 20s or ignore_start to avoid video-start bias)
    effective_ignore_start = max(float(ignore_start), 15.0)
    effective_ignore_end = float(ignore_end)
    end_cutoff = (duration - effective_ignore_end) if duration else float('inf')

    # Rolling statistics for baseline and z-score
    baseline_windows = max(3, int(180 / window_seconds))
    df['rolling_baseline'] = df['value'].rolling(window=baseline_windows, min_periods=1, center=True).median()
    # На плоском участке разброс нулевой (или не определён у одиночного
    # бакета), и 0/0 давал NaN: такой момент роняет JSON прогресса и запись
    # результата в JSONB. Без разброса выраженности нет — z нейтральный, 0.
    rolling_std = df['value'].rolling(window=baseline_windows, min_periods=1, center=True).std()
    df['rolling_std'] = rolling_std.where(rolling_std > 0)
    df['z_score'] = ((df['value'] - df['rolling_baseline']) / df['rolling_std']).fillna(0.0)

    # Признаки перемоток для модели. Абсолютной интенсивности мало: у одного
    # видео вся карта лежит в диапазоне 0.2-0.4, у другого 0.6-1.0, поэтому
    # рядом идут доля в собственном видео (percentile) и выраженность над
    # локальной базой. Шаг бакета тоже признак: часовое видео даёт бакеты по 36
    # секунд, десятиминутное — по 6, и «пик» там означает разное.
    df['value_percentile'] = df['value'].rank(pct=True)
    df['prominence'] = df['value'] - df['rolling_baseline']
    df['peak_width'] = _peak_widths(df['value'].to_numpy(), df['rolling_baseline'].to_numpy())
    bucket_seconds = float((df['end_time'] - df['start_time']).median())

    # Filter out intro and outro
    valid_mask = (df['center_time'] >= effective_ignore_start) & (df['center_time'] <= end_cutoff)
    df_valid = df[valid_mask].copy()

    if df_valid.empty:
        moments = _extract_uniform_moments(duration, top_k, max_duration,
                                           ignore_start=ignore_start, ignore_end=ignore_end)
        for moment in moments:
            moment['replay_source'] = 'uniform'
        progress.set_moments(moments)
        return moments

    # Detect local peaks (values greater than immediate neighbors)
    vals = df_valid['value'].values
    indices = df_valid.index.values
    is_local_max = []
    n = len(vals)
    for idx in range(n):
        left = vals[idx - 1] if idx > 0 else vals[idx]
        right = vals[idx + 1] if idx < n - 1 else vals[idx]
        is_local_max.append(vals[idx] >= left and vals[idx] >= right)

    df_valid['is_peak'] = is_local_max

    # Combined ranking score: normalized value + z_score prominence
    max_val = df_valid['value'].max() or 1.0
    df_valid['score'] = (df_valid['value'] / max_val) * 0.4 + (df_valid['z_score'].clip(lower=0) / 3.0) * 0.6

    # Prefer local peaks first, fall back to highest values
    peaks_df = df_valid[df_valid['is_peak']].sort_values(by='score', ascending=False)
    if len(peaks_df) < top_k:
        remaining = df_valid[~df_valid['is_peak']].sort_values(by='score', ascending=False)
        candidates = pd.concat([peaks_df, remaining])
    else:
        candidates = peaks_df

    top_peaks = []
    limit = max(int(pool_size or top_k), 1)
    clip_gap_seconds = max(float(max_duration) * 0.8, 30.0)

    for _, row in candidates.iterrows():
        if len(top_peaks) >= limit:
            break

        peak_time = row['center_time']

        # Avoid overlapping clips
        if any(abs(peak_time - p['event_seconds']) < clip_gap_seconds for p in top_peaks):
            continue

        # Match chapter title if peak is within a chapter
        ch_title = None
        for ch in chapters:
            if ch.get('start_time', 0) <= peak_time <= ch.get('end_time', float('inf')):
                ch_title = ch.get('title')
                break

        # Center clip around peak with small setup lead
        lead = min(6.0, max_duration / 3.0)
        clip_start = max(float(ignore_start), peak_time - lead)
        # Keep the requested length at the right edge by moving the start
        # left. With an unknown duration (0), the heatmap has no end bound.
        clip_end = min(end_cutoff, clip_start + max_duration)
        clip_start = max(float(ignore_start), clip_end - max_duration)

        top_peaks.append({
            'time': str(timedelta(seconds=int(peak_time))),
            'event_seconds': peak_time,
            'clip_start': clip_start,
            'clip_end': clip_end,
            'z': float(row['z_score']),
            'raw': float(row['value']),
            'mode': 'highlights',
            'chapter_title': ch_title,
            'replay_source': 'heatmap',
            'replay': {
                'value': float(row['value']),
                'value_percentile': float(row['value_percentile']),
                'z': float(row['z_score']),
                'prominence': float(row['prominence']),
                'local_baseline': float(row['rolling_baseline']),
                'score': float(row['score']),
                'peak_width': float(row['peak_width']),
                'is_local_max': 1.0 if bool(row['is_peak']) else 0.0,
                'position_ratio': (peak_time / duration) if duration else float('nan'),
                'has_chapter': 1.0 if ch_title else 0.0,
                'bucket_seconds': bucket_seconds,
            },
        })

    # Нечисловое (NaN, бесконечность) не переживает JSON и JSONB: в выдаче
    # его место занимает None, признаки модели читают None как пропуск.
    for peak in top_peaks:
        peak['z'] = _finite(peak['z'], 0.0)
        peak['replay'] = {key: _finite(value) for key, value in peak['replay'].items()}

    # Порядок силы нужен только пулу: из него реранкер берёт свой топ, а
    # хронология внутри пула ничего не значит. Без пула поведение прежнее —
    # ровно top_k моментов по времени, как их и резали до сих пор.
    if pool_size:
        top_peaks.sort(key=lambda p: -p['replay']['score'])
    else:
        top_peaks.sort(key=lambda p: p['event_seconds'])
    for rank, peak in enumerate(top_peaks, 1):
        # Место в пуле по силе перемоток: у Twitch-модели это rank_percentile.
        if 'replay' in peak:
            peak['replay']['rank_percentile'] = (len(top_peaks) - rank + 1) / len(top_peaks)

    print(f"\n--- TOP {len(top_peaks)} CLIPPABLE MOMENTS (YouTube Heatmap) ---")
    for i, p in enumerate(top_peaks, 1):
        span = p['clip_end'] - p['clip_start']
        ch_info = f" [{p['chapter_title']}]" if p.get('chapter_title') else ""
        print(f"{i}. Event {p['time']} | spike z={p['z']:.1f} | raw={p['raw']:.4f} "
              f"| span {span:.0f}s{ch_info}")

    # Generate engagement plot
    if output_dir:
        try:
            fig, ax = plt.subplots(figsize=(12, 5), facecolor="#101015")
            ax.set_facecolor("#16161d")

            ax.plot(df['center_time'], df['value'], label="Replay Heatmap", color="#3da9fc", linewidth=2)

            for p in top_peaks:
                ax.scatter(p['event_seconds'], p['raw'], color="#d8ff3e", s=60, zorder=5)
                ax.axvspan(p['clip_start'], p['clip_end'], color="#d8ff3e", alpha=0.18)

            ax.set_title("Peakclip: YouTube Replay Heatmap & Highlights", color="#f4f1ea", fontsize=13, pad=12)
            ax.set_xlabel("Video Time (seconds)", color="#979489")
            ax.set_ylabel("Replay Intensity", color="#979489")
            ax.tick_params(colors="#979489")
            ax.grid(True, color="#2b2b36", linestyle="--", alpha=0.6)

            legend = ax.legend(facecolor="#101015", edgecolor="#2b2b36")
            for text in legend.get_texts():
                text.set_color("#f4f1ea")

            fig.tight_layout()
            # Save as engagement_plot.png for app.py web UI integration
            plot_path = os.path.join(output_dir, "engagement_plot.png")
            fig.savefig(plot_path, dpi=120)
            # Also save as heatmap_plot.png for backward compatibility
            fig.savefig(os.path.join(output_dir, "heatmap_plot.png"), dpi=120)
            plt.close(fig)
            print(f"\nEngagement graph saved to {plot_path}")
        except Exception as e:
            print(f"Warning: could not generate plot ({e})")

    # Кривая под пиками: у YouTube это карта перемоток, у Twitch — активность
    # чата. Разные измерения, но вопрос один — как выглядит запись целиком.
    progress.set_signal(progress.signal_preview(
        zip(df['center_time'], df['value']), duration))

    # То же, что в analyzer.py: пул отдаётся переранжированию целиком, а в
    # «Найденные пики» идёт только итог. Пул (pool_size) означает, что отбор
    # переделает модель, и показанный сейчас топ по перемоткам сменился бы
    # другим набором посреди прогона, — итог опубликует конвейер перед нарезкой.
    # Без пула top_k и есть результат.
    if not pool_size:
        progress.set_moments(top_peaks[:max(int(top_k), 1)])
    return top_peaks
