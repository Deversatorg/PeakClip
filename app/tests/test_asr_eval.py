"""Regression tests for ASR accuracy scoring (word error rate).

Pure functions only — no audio, no faster-whisper, no network. This is the
half of the Step 0.5 bench that can be tested without a human's ears: the WER
math itself. The other half — whether a reference .txt is actually correct —
needs a person to listen, which is why bench() only scores plain .txt files
and skips .txt.draft ones (see src/speech.py and bench/asr/README.md).

    py tests/test_asr_eval.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - forces UTF-8 stdout, so Cyrillic in a failure message prints
import speech

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, expected {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def wer(ref, hyp):
    return speech.word_error_rate(ref, hyp)


print("normalization: WER should not care about case, punctuation, spacing")
check("lowercases", speech._normalize_for_wer("ПРИВЕТ"), "привет")
check("strips punctuation", speech._normalize_for_wer("Привет, мир!"), "привет мир")
check("collapses whitespace", speech._normalize_for_wer("привет   мир\n"), "привет мир")
check("keeps Cyrillic letters intact", speech._normalize_for_wer("Ёлки-палки"), "ёлки палки")

print("word error rate: identical text is a perfect score")
r = wer("кошка сидит на окне", "кошка сидит на окне")
check("wer", r["wer"], 0.0)
check("no edits", (r["substitutions"], r["deletions"], r["insertions"]), (0, 0, 0))

print("word error rate: case and punctuation differences are not errors")
r = wer("Привет, мир!", "привет мир")
check("wer ignores case/punctuation", r["wer"], 0.0)

print("word error rate: one substitution")
r = wer("кошка сидит на окне", "кошка сидит в окне")
check("wer = 1/4", r["wer"], 0.25)
check("counted as a substitution", (r["substitutions"], r["deletions"], r["insertions"]), (1, 0, 0))

print("word error rate: one insertion (Whisper added a word that wasn't said)")
r = wer("привет мир", "привет большой мир")
check("wer = 1/2", r["wer"], 0.5)
check("counted as an insertion", (r["substitutions"], r["deletions"], r["insertions"]), (0, 0, 1))

print("word error rate: one deletion (Whisper dropped a word)")
r = wer("привет большой мир", "привет мир")
check_true("wer = 1/3", abs(r["wer"] - 1 / 3) < 1e-9, f"(got {r['wer']})")
check("counted as a deletion", (r["substitutions"], r["deletions"], r["insertions"]), (0, 1, 0))

print("word error rate: can exceed 1.0 — a real failure mode, not a bug")
# Measured on a real clip: base-model hallucinated a nonsense fragment ("плее")
# during a noisy passage that had no reference speech at all. That must show
# up as a very bad score, not be silently clamped to a tidy 0-1 range.
r = wer("да", "да, я думаю что тут происходит что-то странное совсем")
check_true("wer > 1.0 when hallucinated words dwarf the reference",
           r["wer"] > 1.0, f"(got {r['wer']})")

print("word error rate: empty reference is a defined edge case, not a crash")
check("empty vs empty", wer("", "")["wer"], 0.0)
check_true("empty ref, nonempty hyp -> maximum error",
           wer("", "нет тут ничего не было")["wer"] == 1.0)

print("word error rate: totally different text is close to 1.0")
r = wer("кошка сидит на окне", "самолёт летит высоко")
check_true("high wer for unrelated text", r["wer"] >= 0.75, f"(got {r['wer']})")

print("audio preprocessing presets: what Step 1 will A/B against the bench")
check("raw applies no filter", speech.build_audio_filter("raw"), None)
check("unset preset also means raw", speech.build_audio_filter(None), None)

clean = speech.build_audio_filter("clean")
check_true("clean cuts sub-speech rumble", "highpass=f=120" in clean, f"(got {clean!r})")
check_true("clean evens out loudness", "dynaudnorm" in clean, f"(got {clean!r})")
check_true("clean does NOT denoise — that lever is separate and unvalidated",
           "afftdn" not in clean, f"(got {clean!r})")

full = speech.build_audio_filter("clean+denoise")
check_true("clean+denoise keeps the clean chain", "highpass=f=120" in full and "dynaudnorm" in full)
check_true("clean+denoise adds denoising", "afftdn" in full, f"(got {full!r})")

# Order matters: strip the obviously-non-speech band and denoise BEFORE
# normalizing levels, or normalization amplifies noise floor left behind by
# the earlier stages instead of the speech those stages were meant to reveal.
hp_i, dn_i = full.index("highpass"), full.index("dynaudnorm")
nr_i = full.index("afftdn")
check_true("highpass runs before denoise", hp_i < nr_i, f"(got {full!r})")
check_true("denoise runs before loudness normalization", nr_i < dn_i, f"(got {full!r})")

try:
    speech.build_audio_filter("bogus")
    check_true("unknown preset is rejected", False, "(no exception raised)")
except ValueError:
    check_true("unknown preset is rejected", True)

print("hallucination signals that need no reference transcript at all")
# These don't require a human to have listened to anything — they flag
# patterns that are essentially always wrong regardless of what was actually
# said, so they're usable the moment a clip exists, not after it's reviewed.

check("clean Cyrillic text has no foreign-script contamination",
      speech.foreign_script_ratio("кошка сидит на окне"), 0.0)
check_true("a stray CJK character is caught",
           speech.foreign_script_ratio("ну тихо,孩子 что это такое") > 0,
           "(the actual artifact found on a real clean-preset run)")
check("empty text has no ratio to speak of", speech.foreign_script_ratio(""), 0.0)
check_true("occasional Latin (brand names, loanwords) is not flagged",
           speech.foreign_script_ratio("это же PogChamp момент") == 0.0)

check_true("plain speech has no repetition artifact",
           speech.repetition_ratio("он ему поверил и там зацепил") < 0.3)
check_true("a stutter-loop is caught",
           speech.repetition_ratio("бля ля ля ля ля ля ля ля") > 0.5,
           "(the actual artifact found on a real raw-preset run)")
check("empty text has no repetition to speak of", speech.repetition_ratio(""), 0.0)

print("average word confidence: what Whisper itself thinks of its own output")
check("no words -> nothing to average", speech._avg_confidence([]), None)
segs = [{"words": [{"probability": 0.9}, {"probability": 0.7}]},
        {"words": [{"probability": 0.5}]}]
check_true("averages across all segments' words",
           abs(speech._avg_confidence(segs) - 0.7) < 1e-9,
           f"(got {speech._avg_confidence(segs)})")

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
