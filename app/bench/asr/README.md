# ASR accuracy bench

Scores the current Whisper settings against clips whose real transcript is
known, so a change (bigger model, audio preprocessing, VAD tuning, vocabulary
biasing) can be judged by a number instead of a vibe. Same discipline as the
vertical-format ladder's `--bench`: nothing ships as "better" without proof.

## Why this needs you specifically

Nobody in this loop can verify Russian speech by ear except you — there is no
audio playback available to Claude, and grading the model against its own
output would be circular. So the workflow has a hard gate built into the
tool itself:

1. Run `py src/speech.py bench/asr`.
2. Any clip with no reference yet gets a **`.txt.draft`** written next to it —
   pre-filled with the model's own guess, so there's less to type, but it is
   **not treated as a real reference** and does not get scored.
3. **Listen to the clip.** Fix the draft text to what was actually said.
4. Rename it from `<name>.txt.draft` to `<name>.txt`.
5. Run the bench again — now that clip is scored.

A `.txt.draft` is silently skipped forever until you do step 3-4. This is
deliberate: it is the only thing standing between "the bench measures
accuracy" and "the bench measures how well Whisper agrees with itself."

## Currently seeded, both awaiting review

- `01_talkshow_three_voices.mp4` — three-person talk show, overlapping speech,
  crosstalk. The hard case for diarization-free ASR.
- `02_gaming_reaction.mp4` — game audio/music mixed with a single voice. The
  hard case for background noise.

Deliberately different failure modes — a bench with only one kind of clip
would only ever tell you about that one kind.

## Running it

```
py src/speech.py bench/asr                          # default model (small)
py src/speech.py bench/asr --asr-model base          # compare against base
py src/speech.py bench/asr --language ru             # skip auto-detect
```

Writes `bench/asr/results.csv` (overwritten each run — one comparable
snapshot, not a growing log) and prints the aggregate WER.

## Reading a result

WER (word error rate) = edit distance between the reference and what Whisper
produced, divided by the reference's word count. 0% is perfect. It **can
exceed 100%** — that is correct, not a bug: if Whisper hallucinates a whole
sentence over a silent passage that had no reference speech at all, that
must score as very bad, not get clamped into a tidy 0-100% range.

Case and punctuation differences are not counted as errors (both sides are
normalized first) — only actual word substitutions, deletions, and
insertions matter here.

## Adding more clips

Drop a short (10-30s) clip with clear-ish speech into this folder as
`<name>.mp4` (or `.wav`/`.m4a`/`.mkv`/`.webm`) and run the bench — it will
seed the draft for you. Clips already in `output/` from real runs work fine;
no need to download anything new.
