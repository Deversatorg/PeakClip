"""Shared orchestration: analyze chat -> cut clips.

Used by both the CLI (run.py) and the web UI (app.py) so the two front-ends
never drift apart. Argument parsing lives in the callers; this module only
knows about the pipeline itself.
"""
import progress
import timings
from analyzer import analyze_twitch_vod
from config import missing_tools
from cutter import create_clips, sweep_work_files
from utils import get_output_dir, acquire_run_lock, release_run_lock
from youtube_analyzer import get_heatmap_moments, get_sequential_moments


def run_pipeline(url, top=5, ignore_start=300, reaction_weight=4, delay_compensation=15,
                 max_duration=45, re_encode=True, use_asr=True, asr_model="small",
                 language=None, subtitles=True, burn_subs=False, auto_title=True,
                 stride=None, use_cache=True, workers=5, ignore_end=0,
                 refine=True, fine_stride=5, vertical_mode="off",
                 subtitle_style=None, audio_filter="clean+denoise",
                 resolution="1080p", platform="twitch", mode="highlights", seq_start=0,
                 dynamic_duration=False):
    """Run the full pipeline for one VOD. Returns a result dict:

        {'output_dir': str, 'moments': [...], 'clips': [...]}

    `clips` is [] if no moments were found; each clip dict matches the rows
    written to clips.csv. Raises RuntimeError if another run already holds
    the lock for this VOD's output folder.

    All progress is plain print() (same as the rest of the pipeline) so a
    caller can capture it uniformly with contextlib.redirect_stdout.
    """
    missing = missing_tools()
    if missing:
        raise RuntimeError(
            f"Missing required tool(s): {', '.join(missing)}.\n"
            f"On Windows they belong in app/bin/ (ffmpeg.exe, ffprobe.exe, yt-dlp.exe).\n"
            f"In Docker they come from the image — rebuild with "
            f"'docker compose up --build'."
        )

    timings.reset()   # общий секундомер прогона, см. отчёт в конце

    print("=" * 60)
    print("Resolving stream title...")
    output_dir = get_output_dir(url)
    print(f"Output folder: {output_dir}")
    print("=" * 60)

    lock_path = acquire_run_lock(output_dir)  # raises RuntimeError if busy
    try:
        print(f"STEP 1/2: Analyzing {platform} ({mode} mode)...")
        print("=" * 60)
        
        moments = []
        with timings.track("scan"):
            if platform == "twitch":
                moments = analyze_twitch_vod(
                    url,
                    top_k=top,
                    ignore_start=ignore_start,
                    reaction_weight=reaction_weight,
                    delay_compensation=delay_compensation,
                    output_dir=output_dir,
                    stride=stride,
                    use_cache=use_cache,
                    workers=workers,
                    ignore_end=ignore_end,
                    refine=refine,
                    fine_stride=fine_stride,
                )
            elif platform == "youtube":
                if mode == "sequential":
                    from utils import get_vod_duration
                    total_dur = get_vod_duration(url)
                    moments = get_sequential_moments(seq_start, max_duration, top, total_duration=total_dur)
                else:
                    moments = get_heatmap_moments(
                        url,
                        top_k=top,
                        window_seconds=15,
                        output_dir=output_dir,
                        max_duration=max_duration,
                        ignore_start=ignore_start,
                        ignore_end=ignore_end,
                        use_cache=use_cache,
                    )

        if not moments:
            print("\nNo clippable moments found. Nothing to cut. Aborting.")
            return {'output_dir': output_dir, 'moments': [], 'clips': []}

        print("\n" + "=" * 60)
        print(f"STEP 2/2: Cutting {len(moments)} clips at: "
              f"{', '.join(m['time'] for m in moments)}")
        print("=" * 60)
        clips = create_clips(url, moments, max_duration, output_dir=output_dir,
                             re_encode=re_encode, use_asr=use_asr, asr_model=asr_model,
                             language=language, subtitles=subtitles, burn_subs=burn_subs,
                             auto_title=auto_title, vertical_mode=vertical_mode,
                             subtitle_style=subtitle_style, audio_filter=audio_filter,
                             resolution=resolution, dynamic_duration=dynamic_duration) or []

        print("\n" + "=" * 60)
        print(f"DONE! {len(clips)} clips are ready in:")
        print(f"  {output_dir}")
        print("=" * 60)

        progress.finish()
        return {'output_dir': output_dir, 'moments': moments, 'clips': clips}
    finally:
        # Уборка и отчёт — до снятия блокировки и на ЛЮБОМ исходе, включая
        # падение и отмену: именно там мусор и остаётся, а отчёт там нужнее
        # всего — видно, на какой стадии всё встало.
        removed, freed = sweep_work_files(output_dir)
        if removed:
            print(f"Убрано промежуточных файлов: {removed} ({freed / 1e6:.0f} МБ)")
        timings.report()
        release_run_lock(lock_path)
