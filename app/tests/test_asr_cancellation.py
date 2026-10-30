"""A user cancellation must not become a silent ASR fallback."""

import os
import sys
import unittest
from concurrent.futures import Future
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src"))

import cutter
import progress
import speech


class AsrCancellationTests(unittest.TestCase):
    def tearDown(self):
        progress.reset()

    def test_cancelled_audio_extraction_propagates(self):
        with mock.patch.object(speech, "is_available", return_value=True), \
             mock.patch.object(speech, "_extract_audio", side_effect=InterruptedError("cancelled")):
            with self.assertRaises(InterruptedError):
                speech.get_speech_segments("source.mp4")

    def test_cancelled_transcription_propagates(self):
        class Model:
            def transcribe(self, *args, **kwargs):
                progress.request_cancel()
                return iter(()), mock.Mock(language="ru", language_probability=1.0)

        with mock.patch.object(speech, "is_available", return_value=True), \
             mock.patch.object(speech, "_extract_audio"), \
             mock.patch.object(speech, "_get_model", return_value=Model()), \
             mock.patch.object(speech, "_get_batched", return_value=None), \
             mock.patch.object(speech, "_load_audio", return_value=None):
            with self.assertRaises(InterruptedError):
                speech.get_speech_segments("source.mp4", language="ru")

    def test_background_transcription_does_not_retry_after_cancel(self):
        future = Future()
        future.set_exception(InterruptedError("cancelled"))
        ahead = cutter._AsrAhead(enabled=False)
        ahead.pending = ("candidate-key", future)
        with self.assertRaises(InterruptedError):
            ahead.take("candidate-key")


if __name__ == "__main__":
    unittest.main()
