# Continue development in ml

The integration combines main at d4ca2e9 with ml at 6c24bed and the local
ML/training and timing-boundaries work present on 2026-09-09. History is preserved
with a merge, so later main updates can be merged into ml without replaying old
commits. main itself is not advanced by this integration.

## Preserved work

- Active training, four-level annotations, chat recall audits, contextual ranking,
  blind comparison, graded v3 validation and the frozen test gate.
- Verified preview/audio timestamps, timing traces and boundary experiments.
- Main's app/ layout, YouTube highlights/sequential slicing, GPU ASR fallback,
  multilingual UI, titles/subtitles, framing, prefetch and encoding/timing tools.

The timing proposal remains an experiment with its existing acceptance gates;
merging the code does not promote a model or approve a timing experiment.

## Start locally

From the repository checkout, using Python 3.12+:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r app/requirements-ml.txt -r app/requirements-asr.txt
.\.venv\Scripts\python.exe app/app.py
```

FFmpeg and FFprobe must be on PATH or in app/bin. The UI is the React app in
frontend/ — build it once with `npm install && npm run build` there (Docker does
this itself). It exposes /training and /compare. Normal clipping still supports
both Twitch and YouTube.

For Docker, run only one web service at a time (all bind port 8420):

```powershell
cd app
docker compose --profile ml up --build peakclip-ml
# Or the semantic profile, with Ollama:
docker compose --profile semantic up --build peakclip-semantic ollama
```

The normal compose service retains main's automatic Ollama model bootstrap.
The semantic profile uses the existing locally configured Ollama models.

## Existing data stays in place

Source files move to app; data is not copied, deleted, or retrained by the merge.
All chat scans and ML modules use the shared CACHE_DIR from config.py.
For a checkout (including nested .worktrees), an existing primary-checkout
phase0/cache is preferred. Otherwise primary-checkout app/cache is used.
PEAKCLIP_CACHE_DIR explicitly overrides this choice. Existing checkout-local
phase0/output remains the output directory when present; PEAKCLIP_OUTPUT_DIR
can override it. A fresh clone uses app/cache and app/output.

Docker mounts do not use the host Python resolver. Point PEAKCLIP_CACHE_HOST_DIR
at the existing cache before starting Docker, for example:

```powershell
$env:PEAKCLIP_CACHE_HOST_DIR = 'C:/projects/PeakClip/phase0/cache'
```

Do not merge/move SQLite caches by copying a database over another database.
The consolidation script offers a dry run and an explicit --apply option.
Existing model artifacts, annotations and preview receipts are not in Git.

## Verify

Install pytest and httpx in the environment, then run from the checkout root:

```powershell
$env:MPLBACKEND = 'Agg'
$env:PYTHONIOENCODING = 'utf-8'
$env:PEAKCLIP_CACHE_DIR = "$PWD/.test-cache/verification"
.\.venv\Scripts\python.exe app/tests/run_all.py
node --test app/tests/test_training_preview.cjs
Remove-Item Env:PEAKCLIP_CACHE_DIR
```

The script runner executes both main's script tests and ML's unittest files.
The integration regression suite checks ASR response unpacking, persistent cache
selection, candidate identity, YouTube option forwarding, and HTTP pages/assets.
Tests use synthetic data and mocks: they are not a new VOD/model-quality benchmark.
UI appearance is reviewed manually, per the repository's CLAUDE.md.

## Merge strategy

Use a merge commit for the PR into ml, not squash or rebase: the main parent must
remain in the ancestry so future main-to-ml updates see the correct merge base.
Keep developing on ml. Periodically merge origin/main into a short integration
branch based on ml, verify both test sets, and merge its PR back into ml.
