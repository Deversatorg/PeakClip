"""Offline start-time check against the previously saved 100-second audit WAVs.

Duration receipts cannot prove where a cut starts. This separate check matches
its audio to a frozen reference. It does not select or tune clip boundaries.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

import numpy as np
from scipy.signal import fftconvolve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from media_timing import FFMPEG, file_sha256, verified_timing

# Starts of the saved WAV files, not asserted public-clip start timestamps.
REFERENCE_ORIGINS = {"031": 10542, "043": 450, "045": 1609, "049": 1024}
RATE = 8000


def read_wav(path):
    with wave.open(str(path), "rb") as handle:
        if (handle.getframerate(), handle.getnchannels(), handle.getsampwidth()) != (RATE, 1, 2):
            raise ValueError("Expected mono PCM16 at 8000 Hz")
        return np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16).astype(np.float64)


def align(reference, sample):
    if len(sample) > len(reference) or len(sample) < RATE:
        raise ValueError("Sample must fit entirely in the reference and last at least one second")
    sample = sample - sample.mean()
    energy = float(sample @ sample)
    if energy < 1:
        raise ValueError("Cannot align silence")
    cumulative = np.concatenate(([0.0], np.cumsum(reference)))
    squared = np.concatenate(([0.0], np.cumsum(reference * reference)))
    sums = cumulative[len(sample):] - cumulative[:-len(sample)]
    variances = squared[len(sample):] - squared[:-len(sample)] - sums*sums/len(sample)
    correlation = fftconvolve(reference, sample[::-1], mode="valid")
    normalized = correlation / np.sqrt(np.maximum(1, variances * energy))
    index = int(np.argmax(normalized))
    return index / RATE, float(normalized[index])


def run(args):
    root, alignment = Path(args.experiment_root), Path(args.alignment_root)
    output = root/"timing-verification.json"
    if output.exists() and not args.no_save:
        raise FileExistsError("Timing verification already exists; preserve previous results")
    manifest_path = root/"results.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rows = []
    for case in manifest["cases"]:
        cid = case["case_id"]
        if cid not in REFERENCE_ORIGINS or case["status"] != "ready_for_review":
            rows.append({"case_id": cid, "status": "unverified", "reason": "no saved reference or no rendered clip"})
            continue
        reference_path = alignment/f"{cid}_vod.wav"
        reference = read_wav(reference_path)
        for variant, item in case["variants"].items():
            media = root/item["file"]
            row = {"case_id": cid, "variant": variant,
                   "reference_origin": REFERENCE_ORIGINS[cid],
                   "reference_sha256": file_sha256(reference_path), "media_sha256": file_sha256(media)}
            try:
                if not verified_timing(media, *item["requested_bounds"], "video"):
                    raise ValueError("Missing or invalid exact timing receipt")
                with tempfile.TemporaryDirectory(prefix="alignment-") as tmp:
                    audio = Path(tmp)/"sample.wav"
                    subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-i", str(media),
                                    "-vn", "-ac", "1", "-ar", str(RATE), "-af",
                                    "highpass=f=100,lowpass=f=3800", "-c:a", "pcm_s16le", str(audio)],
                                   check=True, capture_output=True)
                    offset, similarity = align(reference, read_wav(audio))
                actual = REFERENCE_ORIGINS[cid] + offset
                error = actual - item["requested_bounds"][0]
                row.update(matched_start=round(actual, 6), offset_error=round(error, 6),
                           similarity=round(similarity, 6),
                           status="verified" if similarity >= .9 and abs(error) <= .15 else "needs_review")
            except Exception as exc:
                row.update(status="unverified", error_type=type(exc).__name__)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
    payload = {"method": "normalized audio cross-correlation; similarity >= 0.9, start error <= 150 ms",
               "scope": "known four cases only; audio alignment does not prove video lip-sync or semantic quality",
               "experiment_manifest_sha256": file_sha256(manifest_path), "results": rows}
    if not args.no_save:
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment-root", required=True)
    parser.add_argument("--alignment-root", required=True)
    parser.add_argument("--no-save", action="store_true", help="Inspect a still-running experiment without writing a final receipt")
    run(parser.parse_args())
