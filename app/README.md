# Peakclip — the application

Finds the most engaging moments in a Twitch VOD using **chat engagement**
(spikes of unique viewers + weighted reactions) and cuts them into clips
aligned to speech pauses. Three ways to run it: browser UI, Docker, or CLI.

## Folder structure

```
app/
├── app.py              # Web UI (FastAPI): paste a link, watch progress, get clips
├── web/index.html       # The single page app.py serves
├── Dockerfile / docker-compose.yml   # Containerized version of the web UI
├── Peakclip.bat        # Double-click CLI launcher: paste a link, get clips
├── run.py              # CLI entry point (thin wrapper over src/pipeline.py)
├── requirements.txt    # Python deps
│
├── src/                # Source code
│   ├── config.py       # Central paths; resolves ffmpeg/yt-dlp from bin/ (Windows)
│   │                   # or system PATH (Docker/Linux) automatically
│   ├── pipeline.py      # Shared orchestration used by both run.py and app.py
│   ├── analyzer.py     # Twitch chat -> spike peaks + reaction spans -> moments + plot
│   ├── cutter.py       # Moments -> buffer -> chat span + ASR/silence -> clips
│   ├── speech.py       # Optional faster-whisper ASR (phrase-boundary cutting)
│   └── utils.py        # VOD title -> safe output folder name, run-lock
│
├── bin/                # Windows binaries (local dev only, unused in Docker)
│   ├── ffmpeg.exe
│   ├── ffprobe.exe
│   └── yt-dlp.exe
│
├── bench/              # Reference clips: every framing/ASR rung is accepted against these
├── tests/              # Test scripts — `py tests/run_all.py` runs all of them
├── assets/             # Retention footage for split-screen (git-ignored, ~1 GB)
├── output/             # Generated results (clips + engagement_plot.png).
│                       # Intermediates (buffer_*, *_asr.wav, _wide_*.ass …) are
│                       # swept at the end of every run, including failed ones.
│
└── _archive/           # Unused / leftovers (safe to delete to free space):
                        # ffmpeg.zip, TwitchDownloaderCLI(.exe/.zip),
                        # licenses, extracted ffmpeg temp, old test_gql*.py
```

## How to run

**Browser (recommended):**
```bash
py -m pip install -r requirements.txt
py app.py
```
Open http://localhost:8420, paste the VOD link, set the parameters (clip count,
max length, seconds to skip at the start/end, chat delay, subtitles) and click
"Запустить".

Progress is shown as interface elements rather than a log dump: a stage bar,
step chips, and live counters (stream length, scan coverage, current clip).
Found moments appear in a table with their spike strength. Finished clips are
shown as **playable video cards** right on the page (seeking works — the server
answers range requests), each with its duration, a download link and a subtitles
link when one exists, followed by the engagement graph. The raw log stays
available under a collapsible section for debugging. One job runs at a time — starting a second one while the
first is still going is rejected with a clear message instead of corrupting both.

If 8420 is taken, set another port — no code change needed:
```bash
set PEAKCLIP_PORT=9090 && py app.py
```
For Docker, change only the host side of the mapping in `docker-compose.yml`
(e.g. `"9090:8420"`).

**Docker (same web UI, no local Python/ffmpeg/yt-dlp needed):**

Run this **from the `app` folder** (that's where `docker-compose.yml` lives):
```bash
docker compose up --build
```
Open http://localhost:8420. Clips land in `./output/` and the chat scan in
`./cache/` on the host (both mounted as volumes), so results and the expensive
scan survive the container being recreated.

The default image comes with **speech recognition enabled** (`faster-whisper` for ASR, word-level subtitles and auto-titles). To build a lightweight version without ASR:
```bash
docker compose build --build-arg WITH_ASR=false
```

If the page loads but a run does nothing, check http://localhost:8420/api/health —
it lists any missing external tool. The page also shows a red banner in that case.

**CLI, no terminal:** double-click `Peakclip.bat`, paste the VOD link, press Enter.

**CLI, one command:**
```bash
py run.py "https://www.twitch.tv/videos/VOD_ID"
```

Clips and the engagement graph land in `output/`, either way.

### Useful flags (for run.py)
| Flag | Default | Meaning |
|------|---------|---------|
| `--top` | 5 | Number of clips to produce |
| `--max-duration` | 45 | Max clip length (seconds) |
| `--ignore-start` | 300 | Skip the first N seconds of the stream |
| `--delay-compensation` | 15 | Offset for chat reaction delay |
| `--reaction-weight` | 4 | Weight multiplier for reaction messages |
| `--no-asr` | off | Disable phrase-boundary cutting (use silence only) |
| `--asr-model` | small | Whisper size: tiny/base/small/medium |
| `--language` | auto | Force ASR language, e.g. `ru` (auto-detected once per run otherwise) |
| `--audio-filter` | clean+denoise | Preprocess audio before speech recognition (`raw`/`clean`/`clean+denoise`) — does not affect the clip's own sound |
| `--copy` | off | Instant stream-copy trim instead of frame-accurate re-encode |
| `--burn-subs` | off | Hardcode subtitles into the video (extra re-encode) |
| `--no-subs` | off | Don't write `.ass` subtitle files |
| `--no-title` | off | Don't name clips from the transcript |
| `--stride` | 15 | Chat sampling stride (s). Larger = faster scan, less coverage |
| `--no-cache` | off | Ignore the cached chat scan and re-download |
| `--workers` | 5 | Parallel chat requests. Higher = faster, more rate-limit risk |
| `--ignore-end` | 0 | Skip the last N seconds (goodbyes, raids) |
| `--no-refine` | off | Skip high-resolution re-sampling of candidate regions |
| `--fine-stride` | 5 | Resolution used when refining candidates |
| `--dynamic-duration` | off | Sequential mode only: let a clip run a bit past `--max-duration` to finish the sentence instead of cutting it off mid-phrase |

## How the whole stream gets analyzed
Twitch serves only ~59 chat messages per request and blocks cursor paging, so
crawling a long VOD sequentially never reaches the end (measured: **14% of a
3.6h stream** before the request budget ran out — every "top" moment came from
the first half hour). Instead Peakclip **samples across the entire stream**:
it seeks to points spread over the whole VOD, and each page's *time span*
reveals the local chat rate (59 messages in 8s = busy, in 66s = quiet).

Scores are then normalized by how much of each window was actually observed,
so a hot window we only sampled partially isn't under-counted, and windows
never sampled stay unknown rather than pretending to be silence.

The scan runs on a fixed grid of offsets, so every request is independent and
they execute in parallel (`--workers`, default 5). Measured on a 3.6h VOD:
**full 100% coverage in ~60s**, versus ~9 minutes sequentially.

Because one request returns at most ~59 messages, the *busiest* windows are the
least completely observed — measured median coverage in the top windows was only
60%. So after the first pass the top candidate regions are **re-sampled at 5s
resolution**, replacing extrapolated scores with real data and sharpening the
clip boundaries.

Scans are cached in `cache/chat_<vod>.json` (raw messages, so scoring can be
re-tuned without re-downloading). The cache is stride-independent: coarse,
fine and refinement passes all accumulate into it, so changing a parameter
extends the scan instead of restarting it. VOD title/duration are cached in
`cache/meta_<vod>.json`. A fully cached re-run takes ~6s.
The cache also records which grid points were already fetched, so a scan cut
short by Ctrl+C, a crash, or Twitch throttling **resumes** rather than restarting.
Scattered request failures no longer abort a scan — only ~12 failures in a row
(a real outage) stop it, and progress is always kept.

## Subtitles & auto-titles (need faster-whisper)
Each clip gets a matching `.srt` (clip-relative timing, wrapped to 2 short lines).
`--burn-subs` hardcodes them into the video for social platforms.
Clip filenames get a title taken from the punchline line of the transcript, and
`clips.csv` lists every clip with its title, duration and how its boundaries were chosen.
Without `faster-whisper` installed these are skipped and clips keep their plain names.

## How clip boundaries are chosen
1. **Chat reaction span** — the analyzer measures how long the spike lasted
   (rising edge → decay back to baseline) and passes it as the target window,
   plus a short lead-in so the setup before the punchline is included.
2. **Phrase snapping (ASR)** — if `faster-whisper` is installed, boundaries move
   out to the nearest phrase edges so a clip never starts or ends mid-word.
3. **Silence fallback** — without ASR, boundaries snap to the nearest pauses,
   detected with a threshold adapted to that clip's own loudness (works under music).
4. Cuts are **frame-accurate re-encodes** (`libx264`), so nothing is lost to keyframe snapping.

## First-time setup
```bash
py -m pip install -r requirements.txt
```
`ffmpeg.exe`, `ffprobe.exe`, `yt-dlp.exe` must be present in `bin/` (already included).

## Tests
```bash
py tests/run_all.py              # everything, with a summary
py tests/run_all.py framing asr  # only files matching those names
py tests/test_framing.py         # one file, while working on it
```
Tests are scripts with their own checks, not pytest functions — they read as
reasoning rather than as a list of assertions. Each runs in its own process,
because they patch module globals (`speech.get_speech_segments`,
`cutter.subprocess.run`) and sharing one process would make the run order
matter.

`pytest tests` works too and collects the same files (see `tests/conftest.py`).
On Windows prefix it with `PYTHONIOENCODING=utf-8`, otherwise pytest prints the
Cyrillic in failure reports escaped.

## Running the stages separately
```bash
py src/analyzer.py "https://www.twitch.tv/videos/VOD_ID"          # peaks + plot
py src/cutter.py   "https://www.twitch.tv/videos/VOD_ID" --times 0:09:45 0:12:00
```


## ML development

The ML training, graded comparison, and timing experiments are available alongside
the normal Twitch/YouTube pipeline. See [the ML guide](docs/ML_GUIDE.md) and
[the integration notes](docs/INTEGRATION.md) for setup, data paths, and checks.
