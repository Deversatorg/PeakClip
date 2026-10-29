import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest import mock
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import media_timing as timing
import progress
import speech
from candidate_media import CandidateMediaCache, bounded_transcript, _safe_media_error
from boundary_experiment import context_bounds, propose_bounds


def wav(path, duration, samples=None):
    samples = np.zeros(round(duration*16000), dtype=np.int16) if samples is None else samples
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(samples.tobytes())


class TimingTests(unittest.TestCase):
    def test_candidate_cache_rejects_path_components(self):
        with tempfile.TemporaryDirectory() as folder:
            for vod_id in ("../outside", "..", "a/b", r"a\b"):
                with self.subTest(vod_id=vod_id), self.assertRaises(ValueError):
                    CandidateMediaCache("https://example.test", vod_id)
            cache = CandidateMediaCache("https://example.test", "safe-vod",
                                        cache_root=folder)
            for candidate_id in ("../outside", "..", "a/b", r"a\b"):
                with self.subTest(candidate_id=candidate_id), self.assertRaises(ValueError):
                    cache._paths(candidate_id, 10, 50)
            folder_path, _, _ = cache._paths("safe_candidate-1", 10, 50)
            self.assertEqual(Path(folder_path).parent, Path(folder))
            with tempfile.TemporaryDirectory() as external:
                link = Path(folder) / "linked"
                try:
                    link.symlink_to(external, target_is_directory=True)
                except OSError:
                    pass  # Windows without developer-mode symlink permission
                else:
                    with self.assertRaises(ValueError):
                        cache._paths("linked", 10, 50)

    def test_audio_error_diagnostic_never_exposes_signed_urls(self):
        self.assertEqual(_safe_media_error(ValueError(
            "Media duration mismatch: requested 26.000s, got 25.000s")),
            "Media duration mismatch: requested 26.000s, got 25.000s")
        self.assertEqual(_safe_media_error(ValueError(
            "FFmpeg extraction failed (exit 1) https://media.test/?token=secret")),
            "ValueError")

    def test_fifty_seconds_cannot_be_accepted_as_forty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"bad.wav"
            wav(path, 50.021)
            with self.assertRaisesRegex(ValueError, "duration mismatch"):
                timing.timing_record(path, 1640, 1680, "audio")

    def test_receipt_rejects_legacy_changed_and_wrong_bounds(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"a.wav"
            wav(path, 1)
            self.assertIsNone(timing.verified_timing(path, 10, 11))
            record = timing.timing_record(path, 10, 11, "audio")
            timing.save_timing(path, record)
            self.assertIsNotNone(timing.verified_timing(path, 10, 11))
            self.assertIsNone(timing.verified_timing(path, 11, 12))
            with open(path, "ab") as handle:
                handle.write(b"tamper")
            self.assertIsNone(timing.verified_timing(path, 10, 11))

    def test_bad_receipt_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"a.wav"
            wav(path, 1)
            Path(str(path)+".timing.json").write_text("[]")
            self.assertIsNone(timing.verified_timing(path, 10, 11))

    def test_invalid_bounds_never_resolve_network(self):
        for start, end in [(-1, 2), (3, 2), (1, 1), (float("nan"), 2), (1, float("inf"))]:
            runner = mock.Mock()
            with self.assertRaises(ValueError):
                timing.download_exact_media("https://example.test", start, end, "unused", runner=runner)
            runner.assert_not_called()

    def test_ambiguous_stream_is_rejected(self):
        runner = mock.Mock(return_value=mock.Mock(stdout="https://a.test\nhttps://b.test\n"))
        with self.assertRaisesRegex(ValueError, "one HTTP"):
            timing.download_exact_media("https://example.test", 1, 2, "unused", runner=runner)
        self.assertEqual(runner.call_count, 1)

    def test_bad_audio_does_not_reach_asr(self):
        with tempfile.TemporaryDirectory() as folder:
            transcriber = mock.Mock()
            cache = CandidateMediaCache("https://example.test", "123", cache_root=folder,
                downloader=lambda start, end, path: wav(path, end-start+10), transcriber=transcriber)
            result = cache.enrich({"candidate_id": "x", "event_seconds": 20}, bounds=(10, 50))
            self.assertEqual(result["media_status"], "audio_error")
            self.assertEqual(result["media_error_stage"], "output_verify")
            transcriber.assert_not_called()

    def test_audio_failure_reports_stage_without_private_error_text(self):
        with tempfile.TemporaryDirectory() as folder:
            secret = "https://media.test/video?token=secret"
            downloader = mock.Mock(side_effect=ValueError(
                f"stream error at {secret} in /private/media.wav"))
            cache = CandidateMediaCache("https://example.test", "123", cache_root=folder,
                                        downloader=downloader, transcriber=mock.Mock())
            output = StringIO()
            with redirect_stdout(output):
                result = cache.enrich({"candidate_id": "x", "event_seconds": 20},
                                      bounds=(10, 50))
            self.assertEqual(result["media_error_stage"], "download")
            self.assertIn("download", output.getvalue())
            self.assertIn("10.000-50.000", output.getvalue())
            self.assertNotIn("secret", output.getvalue() + repr(result))
            self.assertNotIn("/private/media.wav", output.getvalue() + repr(result))

            preview = Path(folder) / "preview.wav"
            wav(preview, 40)
            timing.save_timing(preview, timing.timing_record(preview, 10, 50, "audio"))
            output = StringIO()
            with mock.patch.object(CandidateMediaCache, "_audio_from_media",
                                   side_effect=OSError("/private/preview.wav")), \
                    redirect_stdout(output):
                result = cache.enrich({"candidate_id": "y", "event_seconds": 20},
                                      media_path=str(preview), bounds=(10, 50))
            self.assertEqual(result["media_error_stage"], "preview_extract")
            self.assertIn("preview_extract", output.getvalue())
            self.assertNotIn("/private/preview.wav", output.getvalue() + repr(result))

    def test_transcription_failure_is_not_no_speech(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = CandidateMediaCache("https://example.test", "123", cache_root=folder,
                downloader=lambda start, end, path: wav(path, end-start),
                transcriber=mock.Mock(side_effect=RuntimeError("ASR failed")))
            result = cache.enrich({"candidate_id": "x", "event_seconds": 20}, bounds=(10, 50))
            self.assertEqual(result["media_status"], "asr_error")

    def test_old_false_silence_cache_retries_asr_without_redownloading_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            downloader = mock.Mock(side_effect=lambda start, end, path: wav(path, end-start))
            transcriber = mock.Mock(return_value=[
                {"start": 0.0, "end": 1.0, "text": "speech", "words": []}])
            cache = CandidateMediaCache("https://example.test", "123", cache_root=folder,
                                        downloader=downloader, transcriber=transcriber)
            candidate = {"candidate_id": "x", "event_seconds": 20}
            first = cache.enrich(candidate, bounds=(10, 50))
            self.assertEqual(first["media_status"], "ok")
            _, _, transcript_path = cache._paths("x", 10, 50)
            with open(transcript_path, encoding="utf-8") as handle:
                stale = json.load(handle)
            stale.update(schema_version=2, segments=[])
            with open(transcript_path, "w", encoding="utf-8") as handle:
                json.dump(stale, handle)

            second = cache.enrich(candidate, bounds=(10, 50))
            self.assertEqual(second["media_status"], "ok")
            self.assertEqual(downloader.call_count, 1)
            self.assertEqual(transcriber.call_count, 2)

    def test_default_asr_runtime_failure_is_not_no_speech(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = CandidateMediaCache(
                "https://example.test", "123", cache_root=folder,
                downloader=lambda start, end, path: wav(path, end-start),
            )
            with mock.patch.object(speech, "is_available", return_value=True), \
                 mock.patch.object(speech, "_extract_audio", side_effect=lambda _src, dst, *a, **kw: dst), \
                 mock.patch.object(speech, "_get_model", side_effect=RuntimeError("ASR inference failed")):
                result = cache.enrich(
                    {"candidate_id": "x", "event_seconds": 20}, bounds=(10, 50))
            self.assertEqual(result["media_status"], "asr_error")

    def test_default_asr_empty_result_remains_no_speech(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = CandidateMediaCache(
                "https://example.test", "123", cache_root=folder,
                downloader=lambda start, end, path: wav(path, end-start),
            )
            model = mock.Mock()
            model.transcribe.return_value = (iter(()), SimpleNamespace(language="en"))

            def extract(_source, path, *_args, **_kwargs):
                wav(path, 40)
                return path

            with mock.patch.object(speech, "is_available", return_value=True), \
                 mock.patch.object(speech, "_extract_audio", side_effect=extract), \
                 mock.patch.object(speech, "_get_model", return_value=model), \
                 mock.patch.object(speech, "_get_batched", return_value=None), \
                 mock.patch.object(speech, "_load_audio", return_value=None):
                result = cache.enrich(
                    {"candidate_id": "x", "event_seconds": 20}, bounds=(10, 50))
            self.assertEqual(result["media_status"], "no_speech")

    def test_candidate_media_propagates_cancelled_download_and_transcription(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate = {"candidate_id": "x", "event_seconds": 20}
            cancelled_download = CandidateMediaCache(
                "https://example.test", "123", cache_root=folder,
                downloader=mock.Mock(side_effect=InterruptedError("cancelled")),
                transcriber=mock.Mock(),
            )
            with self.assertRaises(InterruptedError):
                cancelled_download.enrich(candidate, bounds=(10, 50))

            cancelled_transcription = CandidateMediaCache(
                "https://example.test", "123", cache_root=folder,
                downloader=lambda start, end, path: wav(path, end-start),
                transcriber=mock.Mock(side_effect=InterruptedError("cancelled")),
            )
            with self.assertRaises(InterruptedError):
                cancelled_transcription.enrich(candidate, bounds=(10, 50))

    def test_candidate_media_stops_batch_after_cancel(self):
        calls = []

        def downloader(start, end, path):
            calls.append(path)
            wav(path, end-start)
            progress.request_cancel()

        with tempfile.TemporaryDirectory() as folder:
            cache = CandidateMediaCache(
                "https://example.test", "123", cache_root=folder,
                downloader=downloader, transcriber=lambda path: [],
            )
            try:
                with self.assertRaises(InterruptedError):
                    cache.enrich_all([
                        {"candidate_id": "first", "event_seconds": 20},
                        {"candidate_id": "second", "event_seconds": 40},
                    ])
                self.assertEqual(len(calls), 1)
            finally:
                progress.reset()

    def test_signed_url_is_not_exposed_on_extraction_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            private_url = "https://example.test/video?token=secret"
            runner = mock.Mock(side_effect=subprocess.CalledProcessError(1, ["ffmpeg", private_url]))
            with self.assertRaises(ValueError) as caught:
                timing.cut_exact_media(private_url, 1, 2, Path(folder)/"audio.wav", runner=runner)
            self.assertNotIn("secret", str(caught.exception))

    def test_legacy_preview_without_receipt_is_not_used(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder)/"old.wav"
            wav(old, 40)
            downloader = mock.Mock(side_effect=lambda start, end, path: wav(path, end-start))
            cache = CandidateMediaCache("https://example.test", "123", cache_root=folder,
                                        downloader=downloader, transcriber=lambda path: [])
            result = cache.enrich({"candidate_id": "x", "event_seconds": 20},
                                 media_path=str(old), bounds=(10, 50))
            downloader.assert_called_once()
            self.assertEqual(result["media_status"], "no_speech")

    def test_corrupt_v3_audio_is_regenerated_without_old_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            downloader = mock.Mock(side_effect=lambda start, end, path: wav(path, end-start))
            transcriber = mock.Mock(return_value=[{"start": 1, "end": 2, "text": "new"}])
            cache = CandidateMediaCache("https://example.test", "123", cache_root=folder,
                                        downloader=downloader, transcriber=transcriber)
            item = {"candidate_id": "x", "event_seconds": 20}
            first = cache.enrich(item, bounds=(10, 50))
            with open(first["audio_cache"], "ab") as handle:
                handle.write(b"invalid")
            second = cache.enrich(item, bounds=(10, 50))
            self.assertEqual(downloader.call_count, 2)
            self.assertEqual(second["media_status"], "ok")
            # Regenerated identical audio may safely reuse its hash-bound ASR.
            self.assertEqual(transcriber.call_count, 1)

    def test_transcript_cannot_extend_past_measured_audio(self):
        segments = [{"start": -1, "end": 4, "text": "ok",
                     "words": [{"start": 1, "end": 5, "word": "word"}]},
                    {"start": 40, "end": 50, "text": "outside"}]
        result = bounded_transcript(segments, 3)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]["start"], result[0]["end"]), (0, 3))
        self.assertEqual(result[0]["words"][0]["end"], 3)

    def test_explicit_timing_baseline_survives_media_enrichment(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = CandidateMediaCache(
                "https://example.test", "123", cache_root=folder,
                downloader=lambda start, end, path: wav(path, end-start),
                transcriber=lambda path: [],
            )
            result = cache.enrich({
                "candidate_id": "x", "event_seconds": 25,
                "timing_baseline": {
                    "start": 12.5, "end": 42.5, "source": "frozen-production",
                },
            }, bounds=(10, 50))
        self.assertEqual(result["timing_baseline"], {
            "start": 12.5, "end": 42.5, "source": "frozen-production",
        })


class BoundaryTests(unittest.TestCase):
    def context(self, start=80, end=170, segments=None):
        return {"analysis_window": {"start": start, "end": end},
                "media_timing": {"version": timing.TIMING_VERSION, "kind": "audio", "requested_start": start,
                                 "requested_end": end, "duration": end-start},
                "transcript": segments or []}

    def test_wider_context_is_bounded_at_vod_edges(self):
        self.assertEqual(context_bounds({"event_seconds": 5, "clip_start": 0,
                                         "clip_end": 20, "vod_duration": 25}), (0, 25))
        start, end = context_bounds({"event_seconds": 100, "clip_start": 90, "clip_end": 220})
        self.assertLessEqual(end-start, 90)

    def test_tail_can_move_after_early_peak_but_requires_review(self):
        proposal = propose_bounds({"event_seconds": 100, "clip_start": 100, "clip_end": 150}, self.context())
        self.assertEqual((proposal["start"], proposal["end"]), (116, 156))
        self.assertIn("chat_peak_outside_clip", proposal["risks"])
        self.assertTrue(proposal["requires_review"])

    def test_finish_at_pause_after_tail(self):
        context = self.context(80, 170, [{"start": 50, "end": 64}, {"start": 65, "end": 75}])
        proposal = propose_bounds({"event_seconds": 120, "clip_start": 110, "clip_end": 135}, context)
        self.assertEqual(proposal["end"], 144.3)
        self.assertEqual(proposal["end_basis"], "speech_pause")
        self.assertLessEqual(proposal["end"]-proposal["start"], 40 + 1e-6)

    def test_reference_data_do_not_affect_proposal(self):
        candidate = {"event_seconds": 120, "clip_start": 110, "clip_end": 135}
        first = propose_bounds(candidate, self.context())
        second = propose_bounds(dict(candidate, reference_start=160, relevance=3, candidate_id="changed"), self.context())
        self.assertEqual(first, second)

    def test_unmeasured_context_is_rejected(self):
        context = self.context()
        context["media_timing"]["duration"] = 100
        with self.assertRaises(ValueError):
            propose_bounds({"event_seconds": 100}, context)

    def test_nonfinite_or_non_audio_context_is_rejected(self):
        for change in ({"duration": float("nan")}, {"kind": "video"}):
            context = self.context()
            context["media_timing"].update(change)
            with self.assertRaises(ValueError):
                propose_bounds({"event_seconds": 100}, context)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class RealMediaTests(unittest.TestCase):
    def test_fractional_audio_seek_matches_original_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            source, output = Path(folder)/"source.wav", Path(folder)/"cut.wav"
            samples = np.random.default_rng(41).integers(-10000, 10000, 16000*6, dtype=np.int16)
            wav(source, 6, samples)
            receipt = timing.cut_exact_media(source, 101.234, 103.734, output, source_start=100)
            with wave.open(str(output), "rb") as handle:
                actual = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)
            expected = samples[round(1.234*16000):round(3.734*16000)]
            self.assertEqual(len(actual), len(expected))
            self.assertGreater(np.corrcoef(actual, expected)[0, 1], .999)
            self.assertAlmostEqual(receipt["duration"], 2.5, places=4)
            self.assertIsNotNone(timing.verified_timing(output, 101.234, 103.734, "audio"))

    def test_video_is_transcoded_and_measured(self):
        with tempfile.TemporaryDirectory() as folder:
            source, output = Path(folder)/"source.mp4", Path(folder)/"cut.mp4"
            subprocess.run([timing.FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=160x90:rate=25", "-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=48000", "-t", "5", "-c:v", "libx264",
                            "-g", "100", "-c:a", "aac", str(source)], check=True)
            result = timing.cut_exact_media(source, .537, 2.937, output, kind="video")
            self.assertAlmostEqual(result["duration"], 2.4, delta=timing.VIDEO_TOLERANCE)
            self.assertIsNotNone(timing.verified_timing(output, .537, 2.937, "video"))


if __name__ == "__main__":
    unittest.main()
