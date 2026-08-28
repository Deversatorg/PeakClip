# Peakclip — Phase 0

Finds the most engaging moments in a Twitch VOD using **chat engagement**
(spikes of unique viewers + weighted reactions) and cuts them into clips
aligned to speech pauses. Three ways to run it: browser UI, Docker, or CLI.

## Folder structure

```
phase0/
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
├── output/             # Generated results (clips + engagement_plot.png)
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
Open http://localhost:8000, paste the VOD link, click "Запустить". Progress
streams live; finished clips appear as download links. One job runs at a
time — starting a second one while the first is still going is rejected
with a clear message instead of corrupting both.

**Docker (same web UI, no local Python/ffmpeg/yt-dlp needed):**
```bash
docker compose up --build
```
Open http://localhost:8000. Clips land in `./output/` on the host (mounted
as a volume) so they survive the container stopping.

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
| `--asr-model` | base | Whisper size: tiny/base/small/medium |
| `--language` | auto | Force ASR language, e.g. `ru` |
| `--copy` | off | Instant stream-copy trim instead of frame-accurate re-encode |
| `--burn-subs` | off | Hardcode subtitles into the video (extra re-encode) |
| `--no-subs` | off | Don't write `.srt` files |
| `--no-title` | off | Don't name clips from the transcript |
| `--stride` | 15 | Chat sampling stride (s). Larger = faster scan, less coverage |
| `--no-cache` | off | Ignore the cached chat scan and re-download |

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

Scans are cached in `cache/chat_<vod>_s<stride>.json` (raw messages, so scoring
can be re-tuned without re-downloading). Re-runs of the same VOD are instant.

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

## Running the stages separately
```bash
py src/analyzer.py "https://www.twitch.tv/videos/VOD_ID"          # peaks + plot
py src/cutter.py   "https://www.twitch.tv/videos/VOD_ID" --times 0:09:45 0:12:00
```
