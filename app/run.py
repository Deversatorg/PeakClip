import argparse
import os
import sys

# Make the src/ modules importable regardless of where run.py is called from.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from pipeline import run_pipeline
from vertical import REQUEST_MODES


def main():
    parser = argparse.ArgumentParser(
        description="Peakclip: one-command runner (analyze chat -> cut clips)"
    )
    parser.add_argument("url", help="Completed Twitch or Kick VOD, or YouTube video URL")
    parser.add_argument("--top", type=int, default=5, help="Number of clips to produce")
    parser.add_argument("--candidates", type=int, default=20,
                        help="Chat candidates passed to the reranker (default 20)")
    parser.add_argument("--reranker", choices=["off", "heuristic", "ollama"], default="off",
                        help="Candidate reranker; off preserves baseline ordering")
    parser.add_argument("--compare", action="store_true",
                        help="Create a blind baseline-vs-reranked A/B bundle")
    parser.add_argument(
        "--signal-mode", choices=["auto", "early", "mature"], default="auto",
        help="Context horizon for registered ML models and artifacts",
    )
    parser.add_argument("--refinement-regions", type=int, default=15,
                        help="How many chat regions to resample at fine resolution")
    parser.add_argument("--ignore-start", type=int, default=300, help="Seconds to ignore at the start")
    parser.add_argument("--reaction-weight", type=int, default=4, help="Weight multiplier for reactions")
    parser.add_argument("--delay-compensation", type=int, default=15, help="Chat delay offset in seconds")
    parser.add_argument("--max-duration", type=int, default=45, help="Max clip duration in seconds")
    parser.add_argument("--no-asr", action="store_true",
                        help="Disable faster-whisper phrase-boundary snapping")
    parser.add_argument("--asr-model", default="small",
                        help="Whisper model size: tiny/base/small/medium (default: small)")
    parser.add_argument("--language", default=None,
                        help="Force ASR language, e.g. 'ru' or 'en' (default: auto-detect)")
    parser.add_argument("--copy", action="store_true",
                        help="Fast stream-copy trim instead of frame-accurate re-encode")
    parser.add_argument("--no-subs", action="store_true", help="Don't write .srt subtitle files")
    parser.add_argument("--burn-subs", action="store_true",
                        help="Hardcode subtitles into the video (extra re-encode)")
    parser.add_argument("--no-title", action="store_true",
                        help="Don't derive clip titles from the transcript")
    parser.add_argument("--stride", type=int, default=None,
                        help="Chat sampling stride in seconds (default 15). Larger = faster scan")
    parser.add_argument("--no-cache", action="store_true", help="Ignore the cached chat scan")
    parser.add_argument("--workers", type=int, default=5,
                        help="Parallel chat requests during the scan (default 5)")
    parser.add_argument("--ignore-end", type=int, default=0,
                        help="Seconds to ignore at the END of the stream (goodbyes, raids)")
    parser.add_argument("--no-refine", action="store_true",
                        help="Skip high-resolution re-sampling of candidate regions")
    parser.add_argument("--fine-stride", type=int, default=5,
                        help="Stride used when refining candidate regions (default 5s)")
    parser.add_argument("--subtitle-style",
                        choices=["tiktok_classic", "minimal_pop", "neon_drop",
                                 "marker_box", "hype_bounce", "editorial_serif",
                                 "podcast_clean", "beast_mode", "impact_caps", "tiktok_box"],
                        default="tiktok_classic",
                        help="Caption look for burned-in subtitles "
                             "(see src/subtitles.py STYLES)")
    parser.add_argument("--vertical", choices=list(REQUEST_MODES),
                        default="off",
                        help="Also render a 9:16 version of each clip for "
                             "TikTok/Reels/Shorts (default: off). 'auto' walks "
                             "the cascade: asd -> smart -> static -> blur")
    parser.add_argument("--resolution", choices=["1080p", "720p", "480p"], default="1080p",
                        help="Target output video quality (default: 1080p)")
    parser.add_argument("--audio-filter", choices=["raw", "clean", "clean+denoise"],
                        default="clean+denoise",
                        help="Preprocess audio before speech recognition only — "
                             "does not touch the clip's own sound (default: "
                             "clean+denoise, see src/speech.py compare_presets)")
    parser.add_argument("--platform", choices=["twitch", "kick", "youtube"], default="twitch",
                        help="Platform to fetch video from (default: twitch)")
    parser.add_argument("--mode", choices=["highlights", "sequential", "clip"], default="highlights",
                        help="Slicing mode: 'highlights', 'sequential', or 'clip' — a finished "
                             "Twitch Clip URL rendered whole (default: highlights)")
    parser.add_argument("--seq-start", type=int, default=0,
                        help="Start time in seconds for sequential mode (default: 0)")
    parser.add_argument("--dynamic-duration", action="store_true",
                        help="Sequential mode only: let a clip run a bit past "
                             "--max-duration to finish the sentence instead of "
                             "cutting it off mid-phrase")
    args = parser.parse_args()
    if args.candidates < args.top:
        parser.error("--candidates must be greater than or equal to --top")
    if args.refinement_regions < 1:
        parser.error("--refinement-regions must be at least 1")

    try:
        run_pipeline(
            args.url,
            top=args.top,
            candidate_count=args.candidates,
            reranker=args.reranker,
            comparison_mode=args.compare,
            refinement_count=args.refinement_regions,
            ignore_start=args.ignore_start,
            reaction_weight=args.reaction_weight,
            delay_compensation=args.delay_compensation,
            max_duration=args.max_duration,
            re_encode=not args.copy,
            use_asr=not args.no_asr,
            asr_model=args.asr_model,
            language=args.language,
            subtitles=not args.no_subs,
            burn_subs=args.burn_subs,
            auto_title=not args.no_title,
            stride=args.stride,
            use_cache=not args.no_cache,
            workers=args.workers,
            ignore_end=args.ignore_end,
            refine=not args.no_refine,
            fine_stride=args.fine_stride,
            vertical_mode=args.vertical,
            subtitle_style=args.subtitle_style,
            signal_mode=args.signal_mode,
            audio_filter=args.audio_filter,
            resolution=args.resolution,
            platform=args.platform,
            mode=args.mode,
            seq_start=args.seq_start,
            dynamic_duration=args.dynamic_duration,
        )
    except RuntimeError as e:
        print(f"\n{e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
