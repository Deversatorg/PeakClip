"""Contracts are additive; final windows bypass editorial snapping, not framing."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from contextlib import ExitStack

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import cutter
import training
from clip_contract import window, moment, with_final_window, final_window, clip_version


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.candidate = {'candidate_id': 'c1', 'time': '0:01:00',
                          'event_seconds': 60, 'clip_start': 45, 'clip_end': 80,
                          'acoustic': {'rms': .3}, 'timing_proposal': {'start': 1, 'end': 2}}

    def test_adapter_does_not_mutate_model_input(self):
        original = copy.deepcopy(self.candidate)
        edited = with_final_window(self.candidate, 48, 70)
        edited['acoustic']['rms'] = 9
        self.assertEqual(self.candidate, original)
        self.assertEqual(moment(self.candidate, 'https://twitch.tv/videos/123')['source_id'], '123')

    def test_model_features_are_identical_after_adaptation(self):
        import numpy as np
        from ml_features import ContextPreprocessor, feature_names, row_text
        preprocessor = ContextPreprocessor(feature_names('media', 'early'))
        adapted = with_final_window(self.candidate, 48, 70)
        np.testing.assert_equal(preprocessor._numeric([self.candidate]), preprocessor._numeric([adapted]))
        self.assertEqual(row_text(self.candidate), row_text(adapted))

    def test_invalid_bounds_fail(self):
        for start, end in [(-1, 2), (2, 2), (4, 3), (0, float('inf')), (float('nan'), 2), (False, 2)]:
            with self.assertRaises(ValueError):
                window(start, end)
        with self.assertRaises(ValueError):
            final_window(with_final_window(self.candidate, 0, 100), 40)

    def test_legacy_proposal_is_not_activated(self):
        self.assertIsNone(final_window(self.candidate, 40))
        legacy = cutter._normalize_moment(self.candidate)
        self.assertEqual(cutter._target_window(legacy, 60, 'highlights', 40, None),
                         (45 - cutter.SETUP_LEAD, 80))

    def test_training_and_export_share_explicit_bounds(self):
        edited = with_final_window(self.candidate, 48.125, 70.5)
        expected = training.preview_bounds(edited, 40)
        normalized = cutter._normalize_moment(edited)
        self.assertEqual(cutter._target_window(normalized, 60, 'highlights', 40, None), expected)
        self.assertEqual(cutter._target_window(normalized, 60, 'sequential', 40, 90), expected)

    def test_version_identity_and_verification(self):
        def version(c=self.candidate, settings=None):
            return clip_version(c, 'https://twitch.tv/videos/123', window(48, 70),
                                window(48, 70), boundary_source='manual', settings=settings or {})
        first = version()
        self.assertEqual(first, version())
        self.assertNotEqual(first['version_id'], version(settings={'resolution': '720p'})['version_id'])
        child = version(with_final_window(self.candidate, 48, 70, parent_version_id=first['version_id']))
        self.assertEqual(child['parent_version_id'], first['version_id'])
        self.assertEqual(first['verification'], 'unverified')
        self.assertIsNone(first['measured_duration'])

    def test_copy_export_rejects_final_window_before_download(self):
        with patch.object(cutter, '_run_download') as download:
            with self.assertRaises(ValueError):
                cutter.create_clips('url', [with_final_window(self.candidate, 48, 70)], re_encode=False)
            download.assert_not_called()

    def test_final_window_reaches_encoder_and_vertical_unchanged(self):
        edited = with_final_window(self.candidate, 48.125, 70.5)
        commands = []
        result = type('Result', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()

        def fake_ffmpeg(cmd, **kw):
            # Выходы прохода «появляются» — дальше их копируют как готовые файлы.
            commands.append(cmd)
            for i, arg in enumerate(cmd):
                if arg == '+faststart':
                    open(os.path.join(kw.get('cwd') or '.', cmd[i + 1]), 'wb').close()
            return result
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            stack.enter_context(patch.object(cutter, 'YT_DLP', sys.executable))
            stack.enter_context(patch.object(cutter, 'PREFETCH_NEXT_BUFFER', False))
            stack.enter_context(patch.object(cutter, '_run_download'))
            stack.enter_context(patch.object(cutter.subprocess, 'run', side_effect=fake_ffmpeg))
            stack.enter_context(patch.object(cutter, '_verified_clip_duration', return_value=22.375))
            stack.enter_context(patch.object(cutter.speech, 'is_available', return_value=True))
            stack.enter_context(patch.object(cutter.speech, 'preload'))
            stack.enter_context(patch.object(cutter.speech, 'get_speech_segments', return_value=([{'start': 0, 'end': 200, 'text': 'speech'}], 'ru', 1.0)))
            snap = stack.enter_context(patch.object(cutter.speech, 'snap_to_phrases', side_effect=AssertionError('Must not snap')))
            silence = stack.enter_context(patch.object(cutter, 'measure_silences', side_effect=AssertionError('Must not snap')))
            # Слова для субтитров берутся тем же окном, что режется клип
            # (план 2026-10-07: субтитры — из words.json, а не вшитые при нарезке).
            captions = stack.enter_context(patch.object(cutter.subs, 'clip_words',
                                                        wraps=cutter.subs.clip_words))
            stack.enter_context(patch.object(cutter.vertical, 'probe_geometry', return_value=None))
            vertical = stack.enter_context(patch.object(cutter.vertical, 'render_vertical_from_source', return_value={
                'fallback_from': [], 'mode_used': 'blur', 'out_path': None}))
            records = cutter.create_clips('https://twitch.tv/videos/123', [edited], 40,
                                         output_dir=tmp, re_encode=True, use_asr=True,
                                         subtitles=True, auto_title=False, vertical_mode='blur')
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]['clip_version']['render_window'], window(48.125, 70.5))
            with open(os.path.join(tmp, records[0]['version_manifest']), encoding='utf-8') as handle:
                self.assertEqual(json.load(handle), records[0]['clip_version'])
            snap.assert_not_called()
            silence.assert_not_called()
            args = vertical.call_args.args
            self.assertAlmostEqual(args[3] - args[2], 22.375)
            self.assertEqual(captions.call_args.args[1:3], args[2:4])
            cmd = next(cmd for cmd in commands if '-ss' in cmd and '-t' in cmd)
            self.assertAlmostEqual(float(cmd[cmd.index('-ss') + 1]), args[2])
            self.assertAlmostEqual(float(cmd[cmd.index('-t') + 1]), 22.375)

    def test_training_receipt_and_manifest(self):
        candidate = with_final_window(self.candidate, 48.125, 70.5)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                training, 'verified_timing', return_value={'duration': 22.375}):
            record = training.create_training_previews('https://twitch.tv/videos/123', [candidate], tmp)[0]
            self.assertEqual(record['clip_version']['render_window'], window(48.125, 70.5))
            self.assertEqual(record['clip_version']['verification'], 'media_receipt')
            self.assertEqual(record['clip_version']['measured_duration'], 22.375)
            with open(os.path.join(tmp, record['version_manifest']), encoding='utf-8') as handle:
                self.assertEqual(json.load(handle), record['clip_version'])


if __name__ == '__main__':
    unittest.main()
