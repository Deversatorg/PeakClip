# Peakclip — Phase 0

Finds the most engaging moments in a Twitch VOD using **chat engagement**
(spikes of unique viewers + weighted reactions) and cuts them into clips
aligned to speech pauses. Three ways to run it: browser UI, Docker, or CLI.

The contextual path is implemented as an optional second stage. Dataset
collection now has its own faster path and page:

```text
Twitch VOD -> 20 chat candidates -> transcript + acoustics -> local lore
           -> off / heuristic / Ollama reranker -> blind A/B -> manual labels

/training -> Twitch VOD(s) -> pool of 20 chat candidates
          -> 8..10 informative examples -> cached 720p previews
          -> approve / reject / skip -> local SQLite dataset
```

`reranker=off` remains the default and preserves the baseline order. The
heuristic provider is a deterministic architecture check, not AI and not a
"virality probability". The Ollama provider is local-only; transcript and lore
are never sent to a cloud LLM.

The full Russian design/status document is
[`docs/contextual-reranker.md`](../docs/contextual-reranker.md). It includes a
plain-language explanation of the current detector, exact scoring formulas,
implemented work, limitations and the deferred pilot checklist.
The five verified VODs for the next active-learning batch are recorded in
[`docs/next-training-batch.md`](../docs/next-training-batch.md).

### Current pilot status and running without Ollama

Ollama is **not required** to collect the training dataset, validate the chat
detector, run the `heuristic` provider, persist feedback or ingest Telegram
pages. It is required for automatic lore fact extraction, embedding retrieval
and semantic ranking quality.

Training previews can be transcribed and acoustically analyzed without Ollama.
The `heuristic` provider remains deliberately chat-only; it does not silently
claim to use semantic context. See the status document for the exact no-Ollama
test boundary and current experiment results.

## Folder structure

```
phase0/
├── app.py              # Web UI (FastAPI): paste a link, watch progress, get clips
├── web/index.html       # Production clipping page (no labeling controls)
├── web/training.html    # Dedicated multi-VOD dataset labeling workspace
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
│   ├── reranker.py     # off / heuristic / Ollama providers and score formula
│   ├── candidate_media.py # cached 90s audio, transcript and acoustic features
│   ├── lore.py         # public t.me/s ingestion + exact/embedding retrieval
│   ├── storage.py      # SQLite runs, candidates, comparisons, lore and feedback
│   ├── training.py     # pool -> informative 8..10 -> cached 720p previews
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
Open http://localhost:8420, paste the VOD link, set the parameters (clip count,
max length, seconds to skip at the start/end, chat delay, subtitles) and click
"Запустить".

The main page is for producing clips only. It has no rating or dataset controls.
Choose `Проверочная формула` or `Локальная Qwen` there only when that provider
should determine the final clip order.

Open http://localhost:8420/training for dataset collection. Paste 1–10 Twitch
VOD links, one per line, and choose 8 or 10 previews per stream. Peakclip first
builds a pool of 20 or 30 chat candidates, then chooses a compact labeling batch:
up to three heuristic leaders, up to three separate ML choices and the largest
rank disagreements. If the model is unavailable, baseline and middle examples
form a deterministic fallback. Only the selected candidates become cached 720p
previews; transcript and acoustic enrichment reuse those MP4 files.

Every preview has `Хороший` / `Плохой` / `Не уверен`, optional boundary deltas
and a note. All previews from one VOD must have a verdict before its labels can
be saved. Keys `1`, `2`, `3` select the three verdicts and move to the next
card. Saved labels can be reopened and updated while the current server task is
still available.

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

Run this **from the `phase0` folder** (that's where `docker-compose.yml` lives):
```bash
docker compose up --build
```
Open http://localhost:8420. Clips land in `./output/` and the chat scan in
`./cache/` on the host (both mounted as volumes), so results and the expensive
scan survive the container being recreated.

For an isolated Git worktree, set `PEAKCLIP_CACHE_HOST_DIR` in `phase0/.env` to
the canonical host cache (for example `C:/projects/PeakClip/phase0/cache`). The
Compose file then mounts that directory at `/app/cache`, so labels and trained
models do not split between worktrees. Native Python can use the equivalent
`PEAKCLIP_CACHE_DIR` environment variable.

The default image has **no speech recognition** — it keeps the build small and
fast, and clips are cut on silence instead of phrase boundaries (no `.srt`, no
transcript-derived names). To include it:
```bash
docker compose build --build-arg WITH_ASR=true
```

### Semantic Docker profile (ASR + local Ollama)

Stop the lightweight service first if it is using port 8420, then run:

```bash
docker compose --profile semantic up -d ollama
docker compose --profile semantic exec ollama ollama pull qwen3.5:4b
docker compose --profile semantic exec ollama ollama pull qwen3-embedding:0.6b
docker compose --profile semantic up --build peakclip-semantic ollama
```

Ollama has no host port in this profile. The app reaches it over the internal
Docker network, models persist in `ollama-data`, and chat/SQLite/Whisper/audio
persist in `./cache`.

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
| `--candidates` | 20 | Number of chat candidates passed to the reranker |
| `--reranker` | off | `off`, deterministic `heuristic`, or local `ollama` |
| `--compare` | off | Create the blind baseline/reranked A/B bundle |
| `--signal-mode` | auto | Context model/signals: `auto`, `early`, or `mature` |
| `--refinement-regions` | 15 | Number of regions re-sampled at fine resolution |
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
| `--workers` | 5 | Parallel chat requests. Higher = faster, more rate-limit risk |
| `--ignore-end` | 0 | Skip the last N seconds (goodbyes, raids) |
| `--no-refine` | off | Skip high-resolution re-sampling of candidate regions |
| `--fine-stride` | 5 | Resolution used when refining candidates |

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

Only successful Twitch responses are marked complete. A transient failed
offset is retried on the next run. Aggregation windows are anchored to the
exact `ignore_start`, including values that are not divisible by 15.

## Contextual reranking

Every candidate has a stable `candidate_id` plus raw chat score, z-score,
ranking score/percentile, coverage, local baseline, unique chatters, reaction
users and reaction share. Expensive refinement count, candidate count and final
output count are independent.

For Ollama runs, Peakclip caches a 45-second-before/45-second-after mono 16 kHz
audio window under `cache/candidates/<vod>/<candidate_id>/`. The transcript
keeps segment and word timestamps. Acoustic analysis is transparent and stores
RMS, event loudness delta, energy variance, silence count/ratio, speech ratio
and speech rate. One candidate failing audio or ASR does not stop the VOD.

The model emits bounded editorial components and suggested boundaries. Peakclip,
not the model, computes the final versioned score. Invalid structured JSON is
retried once, then that candidate falls back to the heuristic. If Ollama or the
configured model is unavailable, the job completes as `degraded` in baseline
order and skips the expensive semantic media pass.

Each output folder contains:

```text
candidates.json       all candidates and available features
rerank_bundle.json    stable provider-neutral semantic input
comparison.json       baseline/reranked IDs and the persisted blind mapping
moments.csv           human-readable chat candidate report
```

## Local lore

Create `cache/lore_sources.json` with 3–5 public sources. Private channels,
credentials, comments and media are deliberately unsupported:

```json
[
  {"url":"https://t.me/s/example_official","type":"official","weight":1.0},
  {"url":"https://t.me/s/example_news","type":"news","weight":0.9},
  {"url":"https://t.me/s/example_fans","type":"fan","weight":0.6}
]
```

Alternatively set `PEAKCLIP_LORE_SOURCES` to the same JSON. Fresh public pages
are checked at most every six hours; ingestion is incremental by Telegram
message ID. A fetch or HTML parse failure keeps existing facts and never blocks
clipping. Facts live in `cache/peakclip.sqlite3`, use type-specific TTLs, and
automatic facts never become permanent until manually pinned in SQLite/API code.
Retrieval first matches aliases, then uses `qwen3-embedding:0.6b`, freshness,
source trust and corroboration; only top-5 facts reach the editorial prompt.

API endpoints:

```text
GET  /api/jobs/{job_id}
POST /api/jobs/{job_id}/feedback
GET  /api/lore/status
POST /api/lore/refresh
```

## Windows semantic setup

Python 3.13 is the reference environment (3.14 is not the only supported/test
target). Create an isolated environment and install ASR separately:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-asr.txt
```

Install Ollama, then download models once:

```powershell
ollama pull qwen3.5:4b
ollama pull qwen3-embedding:0.6b
.\.venv\Scripts\python.exe app.py
```

The default local endpoint is `http://127.0.0.1:11434`; override it with
`OLLAMA_URL`. Model files remain in Ollama's own local storage and never enter Git.

## Context dataset and local ML

Dedicated training-page labels and legacy blind A/B labels use the same export.
Approve/reject/skip, boundary deltas and notes are stored together with VOD/run
IDs, algorithm version, run parameters and the full feature payload. Export:

```bash
python export_training.py --output cache/training_feedback.csv
```

Before retraining, enrich the existing previews. This reuses local MP4 files and
does not download their VOD windows again:

```bash
python -m pip install -r requirements-asr.txt  # optional but recommended
python enrich_dataset.py
```

The same workflow is available in Docker without Ollama. The explicit `ml`
profile includes ffmpeg/ffprobe, faster-whisper and LightGBM:

```bash
docker compose --profile ml build peakclip-ml
docker compose --profile ml run --rm peakclip-ml python enrich_dataset.py
docker compose --profile ml run --rm peakclip-ml python train_ranker.py --experimental --feature-set all --signal-mode both
```

Without faster-whisper the command still stores acoustic features and marks ASR
as unavailable. Twitch failures preserve the previous snapshot and never turn
missing data into a reject label.

Public Twitch GraphQL may request a short-lived anonymous integrity token. The
collector obtains it from Twitch's public integrity endpoint only after that
specific response, keeps it in memory, and never requests account credentials.

An explicitly experimental run is available before that production gate:

```bash
python -m pip install -r requirements-ml.txt
python train_ranker.py --experimental --feature-set all --signal-mode both
```

The suite evaluates chat-only, chat+Twitch, chat+media and combined variants.
It freezes `dataset.csv`, excludes `skip`, weak labels and legacy comparison
labels by default, and performs leave-one-VOD-out evaluation: a prediction for
a VOD is always made by a model whose LightGBM and TF-IDF/SVD preprocessors
never saw that VOD. Human notes,
verdicts and boundary corrections are audit/target data and are not model
features. The run writes the following local, Git-ignored artifacts under
`cache/ml/experiments/<experiment-id>/`:

```text
dataset.csv          exact training snapshot
oof_predictions.csv baseline/heuristic/out-of-fold ML ranks
model.txt            final experimental model fitted on the full snapshot
preprocessor.joblib  numeric and local TF-IDF/SVD transformation
feature_schema.json  exact ordered model feature contract
report.json          parameters, package versions, folds and exact metrics
report.md            readable experiment summary
```

The successful suite updates `cache/ml/model_registry.json` with separate
`early` and `mature` entries. It records the active experiment, exact dataset
hash, bundle paths, training VOD IDs and locked evaluation VOD IDs. A repeated
`(vod_id, candidate_id)` keeps only its newest manual answer when
the next snapshot is loaded, so reviewing the same deterministic candidate
again does not give it double weight.

Without `--experimental`, training keeps the conservative 500-label/20-VOD
volume gate. Context activation additionally requires gains over both baseline
and chat-only ML in NDCG@5 and Precision@5, wins/ties on at least 6 of 9 VODs,
and no per-VOD NDCG@5 regression worse than 0.20. Baseline stays default if the
gate fails.

The first frozen **chat-only** Booster experiment used 115 binary labels from 9 VODs (47
approve, 68 reject; 20 skips excluded). Macro leave-one-VOD-out NDCG@5 was
`0.530` for baseline, `0.580` for heuristic and `0.508` for LightGBM. Therefore
the model remains disconnected from the live pipeline; this result is evidence
that the current small chat-only feature set is not yet universal enough, not a
reason to replace the heuristic.

The first real context backfill reused all 135 previews: 127 produced
transcripts (8080 words) and 8 were marked `no_speech`. Chat+acoustic reached
`0.493` NDCG@5; adding fold-local transcript TF-IDF/SVD reached `0.463`. Both
remain below baseline and heuristic, so neither is activated. Twitch GraphQL
was incomplete due intermittent `IntegrityCheckFailed`; Twitch/combined runs
were deliberately skipped instead of treating unavailable data as zero.

### Visual baseline versus model comparison

After restarting the app, open:

```text
http://localhost:8420/compare
```

Paste one Twitch VOD and keep the default top-10. Peakclip analyzes one common
candidate pool, keeps the baseline chat order for the left column and reranks
the same candidates with the registered LightGBM model for the right column.
The union contains at most 20 unique clips, and an overlap is downloaded only
once. This is a reranker comparison: the ML model does not scan the full stream
instead of the chat detector.

Select `auto`, `early` or `mature`. Auto uses mature only after six hours when a
fresh complete Twitch snapshot exists. Candidate cards show Twitch completeness,
independent curators and ASR/acoustic availability.

The page checks the registry before and after a run. If the VOD was used to fit
the active model, it displays a prominent warning: the result is useful as a
demo but is not an honest generalization test. Use a new VOD for that.

Docker can run this without Ollama through the dedicated profile:

```bash
docker compose --profile ml up --build peakclip-ml
```

Do not start `peakclip`, `peakclip-ml` and `peakclip-semantic` together because
they intentionally expose the same local port.

## Tests

```bash
python tests/test_detection.py
python tests/test_subtitles.py
python tests/test_vertical.py
python tests/test_context_reranker.py
python -m unittest tests.test_context_ml
docker compose config
docker compose --profile semantic config
```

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
