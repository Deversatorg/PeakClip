# 🎬 Peakclip

> **AI & Engagement-Driven Highlight & Clipping Engine for Streamers**
> 
> Peakclip finds the best, funniest, and most viral moments in long video streams (Twitch VODs) by analyzing **real audience engagement signals** (chat spikes, unique chatters velocity, reaction keywords) and cuts them cleanly with **speech and silence boundary alignment**.

> [!NOTE]
> В проекте реализован контекстный ML-контур: chat-кандидаты,
> публичные Twitch Clips, локальные transcript/acoustic features, отдельные
> early/mature LightGBM bundles и режимы off/heuristic/Ollama,
> слепой A/B и сбор ручной разметки. Разметка вынесена на отдельную страницу
> `/compare`: полный пул 40 кэшируемых 720p-превью, graded-оценки 0–3 и
> отдельный слепой validation gate для новой v3;
> на главной странице оценок больше нет. Добавлен воспроизводимый локальный
> LightGBM-эксперимент с проверкой на целиком отложенных VOD. Первая chat-only
> модель пока не превзошла heuristic; новая context-модель включается только
> после формального gate. Точный статус,
> результаты и описание алгоритма,
> ограничения проверки без Ollama и план пилота собраны в
> [docs/contextual-reranker.md](docs/contextual-reranker.md).

---

## ⚡ Key Highlights

- 🎯 **Proof-Based Moment Detection:** Unlike traditional tools that guess highlights solely from raw transcripts, Peakclip relies on genuine audience engagement peaks (chat velocity, reaction density, unique user surges).
- 🎙️ **Smart Boundary Snapping (No Mid-Word Cuts):** Uses `ffmpeg silencedetect` and optional `faster-whisper` ASR to start and end clips precisely on natural phrase and sentence boundaries.
- 💬 **Subtitles & Auto-Titles:** Automatically creates synchronized `.srt` subtitles and can burn them directly into clips (`--burn-subs`) for TikTok, YouTube Shorts, and Reels.
- 🌐 **Multiple Run Modes:** Modern Web UI (FastAPI), Dockerized container, or double-click CLI (`Peakclip.bat`).
- 🧪 **Dedicated Dataset Workspace:** Queue 1–10 Twitch VODs, review cached 720p previews, and save approve/reject/skip labels locally.
- 🧠 **Free Local Context Signals:** Reuses preview audio for acoustic/Whisper features and public Twitch Clips for early/mature ranking; no cloud LLM is required.
- ⚡ **Full-Stream Adaptive Sampling:** Overcomes Twitch pagination limits by sampling across the entire VOD timeline, enabling fast processing of multi-hour streams with caching.

---

## 📁 Project Structure

```
Peakclip/
├── app/
│   ├── app.py              # FastAPI Web Application & API
│   ├── web/index.html      # Production clipping UI (no rating controls)
│   ├── web/training.html   # Multi-VOD dataset labeling UI
│   ├── Dockerfile          # Container definition
│   ├── docker-compose.yml  # Docker Compose configuration
│   ├── Peakclip.bat        # Windows 1-click batch launcher
│   ├── run.py              # CLI entrypoint
│   ├── requirements.txt    # Python dependencies
│   ├── requirements-ml.txt # Isolated experimental training dependencies
│   ├── train_ranker.py     # Grouped LightGBM experiment (not production)
│   ├── enrich_dataset.py   # Resumable ASR/acoustic/Twitch backfill
│   │
│   ├── src/                # Core pipeline modules
│   │   ├── analyzer.py     # Twitch chat analysis & peak engagement detection
│   │   ├── cutter.py       # Smart segment download & silence/ASR boundary cutting
│   │   ├── speech.py       # Whisper ASR integration & subtitle generation
│   │   ├── pipeline.py     # End-to-end orchestration
│   │   ├── training.py     # Informative 8..10 selection and cached previews
│   │   ├── storage.py      # SQLite labels and reproducible dataset export
│   │   ├── ml_training.py  # Dataset snapshot, LOOV evaluation and report
│   │   ├── ml_features.py  # Versioned numeric + fold-local TF-IDF/SVD features
│   │   ├── twitch_clips.py # Public paginated Twitch Clips snapshots
│   │   ├── config.py       # Paths, binary resolution, and presets
│   │   └── utils.py        # Helpers, sanitized folder naming, run locking
│   │
│   ├── bin/                # Windows binaries (ffmpeg, ffprobe, yt-dlp)
│   ├── bench/              # Reference clips the framing/ASR rungs are accepted against
│   ├── tests/              # Test scripts (py tests/run_all.py runs them all)
│   ├── assets/             # Retention footage for split-screen (git-ignored, ~1 GB)
│   ├── cache/              # Cached raw chat logs for instant re-runs
│   └── output/             # Sliced clips, subtitles, and engagement graphs
│
├── docs/                   # Specs, implementation plans, and archived one-offs
├── .gitignore
└── README.md
```

The application code now lives in `app/`. Existing `phase0/cache` datasets
and checkout-local `phase0/output` previews remain usable automatically.
See [ML integration and development](app/docs/INTEGRATION.md) before migrating data.

---

## 🚀 Quick Start

### 1. Requirements
- Python 3.10+ (tested with Python 3.13)
- `ffmpeg`, `ffprobe`, `yt-dlp` (on Windows, placed in `app/bin/` or added to system `PATH`; on Linux/macOS installed via package manager)

### 2. Installation
```bash
git clone https://github.com/AlexandrGarkaviy/Peakclip.git
cd Peakclip/app
pip install -r requirements.txt
```

---

## 💻 How to Run

### Option A: Web UI (Recommended)
```bash
cd app
python app.py
```
Open [http://localhost:8420](http://localhost:8420) for normal clipping. Open
[http://localhost:8420/training](http://localhost:8420/training) to paste 1–10
VOD links and label 10, 12 or 15 baseline-selected previews from each stream.
Open [http://localhost:8420/compare](http://localhost:8420/compare) to compare
the baseline top-10 with the current experimental LightGBM top-10. Both lists
reuse one shared set of cached 720p previews.

### Option B: Docker
```bash
cd app
docker compose up --build
```
Open [http://localhost:8420](http://localhost:8420). Rendered clips and training previews are automatically saved to `./app/output/` on the host machine.

### Option C: CLI Launcher (Windows)
Double-click `app/Peakclip.bat`, paste your Twitch VOD URL, and choose subtitle settings.

### Option D: Direct CLI Command
```bash
cd app
python run.py "https://www.twitch.tv/videos/VOD_ID" --burn-subs
```

---

## ⚙️ CLI Flags & Options

| Flag | Default | Description |
|------|---------|-------------|
| `--top` | `5` | Number of highlight clips to generate |
| `--candidates` | `20` | Number of chat candidates passed to the reranker |
| `--reranker` | `off` | `off`, deterministic `heuristic`, or local `ollama` |
| `--compare` | `off` | Build a baseline/reranked comparison bundle |
| `--signal-mode` | `auto` | Context mode: `auto`, `early`, or `mature` |
| `--max-duration` | `45` | Maximum clip duration (in seconds) |
| `--ignore-start` | `300` | Skip first $N$ seconds of the stream (ignores start-of-stream noise) |
| `--delay-compensation` | `15` | Offset in seconds to compensate for audience reaction delay |
| `--reaction-weight` | `4` | Weight multiplier for reaction keywords (`ахах`, `LUL`, `KEKW`, etc.) |
| `--burn-subs` | `off` | Hardcode styled subtitles into the video |
| `--no-subs` | `off` | Disable `.srt` subtitle file generation |
| `--no-asr` | `off` | Disable Whisper ASR phrase snapping (fallback to silence detection) |
| `--asr-model` | `base` | Whisper model size (`tiny`, `base`, `small`, `medium`) |
| `--language` | `auto` | Force Whisper transcription language (e.g. `ru`, `en`) |
| `--copy` | `off` | Stream-copy mode (`-c copy`) for instant cutting |
| `--stride` | `15` | Chat sampling stride in seconds |
| `--no-cache` | `off` | Force re-download of chat log instead of using cached data |

---

## 👥 Contributors

- **Alexandr Garkaviy** ([@AlexandrGarkaviy](https://github.com/AlexandrGarkaviy))
- **Deversatorg** ([@Deversatorg](https://github.com/Deversatorg))

---

## 📄 License

This project is licensed under the MIT License.
