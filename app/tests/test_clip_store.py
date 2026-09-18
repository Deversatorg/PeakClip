"""Version persistence must never overwrite another cut's rating or legacy truth."""
import copy
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

import local_mode; local_mode.enable()


from clip_contract import clip_version, window, with_final_window
from storage import PeakclipStore


class VersionStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'test.sqlite3')
        self.store = PeakclipStore(self.path)
        self.candidate = {'candidate_id': 'c1', 'event_seconds': 60, 'time': '0:01:00'}
        self.store.start_run('r1', 'j1', '123', {}, 'test')
        self.store.save_candidates('r1', [self.candidate], ['c1'], [])
        self.version = self.make_version()
        self.store.save_clip_version('r1', {'candidate_id': 'c1', 'clip_version': self.version})

    def make_version(self, start=45, parent=None):
        candidate = with_final_window(self.candidate, start, 80, parent_version_id=parent)
        return clip_version(candidate, 'https://twitch.tv/videos/123', window(start, 80),
                            window(start, 80), boundary_source='manual', settings={})

    def rate(self, version=None, **kwargs):
        return self.store.rate_clip_version('r1', 'c1', version or self.version['version_id'],
                                            reviewer_id='editor1', **kwargs)

    def test_reopen_preserves_both_versions_and_exact_rating(self):
        self.rate(relevance=3)
        child = self.make_version(50, self.version['version_id'])
        self.store.save_clip_version('r1', {'candidate_id': 'c1', 'clip_version': child})
        reopened = PeakclipStore(self.path)
        self.assertEqual(len(reopened.clip_versions('r1', 'c1')), 2)
        self.assertEqual(reopened.clip_rating_history('r1', 'c1', self.version['version_id'])[0]['relevance'], 3)
        self.assertEqual(reopened.clip_rating_history('r1', 'c1', child['version_id']), [])

    def test_original_immutable_and_retry_idempotent(self):
        record = {'candidate_id': 'c1', 'clip_version': self.version}
        self.store.save_clip_version('r1', record)
        self.assertEqual(len(self.store.clip_versions('r1', 'c1')), 1)
        changed = copy.deepcopy(record)
        changed['clip_version']['render_window']['start'] += 1
        with self.assertRaises(ValueError):
            self.store.save_clip_version('r1', changed)

    def test_candidate_update_does_not_delete_versions(self):
        self.rate(relevance=0)
        self.store.save_candidates('r1', [self.candidate], ['c1'], [])
        self.assertEqual(len(self.store.clip_versions('r1', 'c1')), 1)
        self.assertEqual(len(self.store.clip_rating_history('r1', 'c1', self.version['version_id'])), 1)

    def test_restarting_run_keeps_versions_and_scores(self):
        self.rate(relevance=2)
        self.store.start_run('r1', 'j2', '123', {}, 'test')
        self.assertEqual(len(self.store.clip_versions('r1', 'c1')), 1)
        self.assertEqual(len(self.store.clip_rating_history('r1', 'c1', self.version['version_id'])), 1)
        with self.assertRaises(ValueError):
            self.store.start_run('r1', 'j2', '999', {}, 'test')

    def test_reviewer_histories_do_not_overwrite_each_other(self):
        self.rate(relevance=2)
        self.store.rate_clip_version('r1', 'c1', self.version['version_id'], reviewer_id='editor2', relevance=0)
        rows = self.store.clip_rating_history('r1', 'c1', self.version['version_id'])
        self.assertEqual([(r['reviewer_id'], r['relevance']) for r in rows], [('editor1', 2), ('editor2', 0)])

    def test_migration_from_database_without_version_tables(self):
        with self.store.connect() as db:
            db.execute('DROP TABLE clip_version_ratings')
            db.execute('DROP TABLE clip_versions')
            db.execute('DELETE FROM schema_migrations WHERE version=6')
        self.store.save_training_labels('r1', [{'candidate_id': 'c1', 'verdict': 'approve'}])
        before = self.store.training_labels('r1')
        migrated = PeakclipStore(self.path)
        self.assertEqual(migrated.training_labels('r1'), before)
        self.assertEqual(migrated.clip_versions('r1', 'c1'), [])

    def test_ratings_are_append_only_and_separate(self):
        self.rate(relevance=0)
        self.rate(review_status='invalid', issue_tags=['no_audio'])
        self.rate(review_status='cleared')
        rows = self.store.clip_rating_history('r1', 'c1', self.version['version_id'])
        self.assertEqual([r['relevance'] for r in rows], [0, None, None])
        self.assertEqual(rows[1]['issue_tags'], ['no_audio'])
        self.assertEqual(self.store.annotations(), [])
        self.assertEqual(self.store.training_labels('r1'), [])

    def test_invalid_scores_and_unknown_version(self):
        for value in [True, '3', 4, -1, 2.5, None]:
            with self.assertRaises(ValueError):
                self.rate(relevance=value)
        with self.assertRaises(ValueError):
            self.rate(review_status='invalid', relevance=0)
        with self.assertRaises(ValueError):
            self.rate(version='unknown', relevance=3)

    def test_wrong_candidate_source_parent(self):
        for field, value in [('candidate_id', 'other'), ('source_id', '999')]:
            bad = copy.deepcopy(self.version)
            bad['moment'][field] = value
            with self.assertRaises(ValueError):
                self.store.save_clip_version('r1', {'candidate_id': 'c1', 'clip_version': bad})
        with self.assertRaises(ValueError):
            self.store.save_clip_version('r1', {'candidate_id': 'c1', 'clip_version': self.make_version(50, 'missing')})

    def test_legacy_labels_unchanged_by_reopening(self):
        self.store.save_training_labels('r1', [{'candidate_id': 'c1', 'verdict': 'approve'}])
        before = self.store.training_labels('r1')
        reopened = PeakclipStore(self.path)
        self.assertEqual(reopened.training_labels('r1'), before)
        self.assertEqual(reopened.clip_rating_history('r1', 'c1', self.version['version_id']), [])

    def test_local_api_explicit_version_and_history(self):
        import app as webapp
        from fastapi.testclient import TestClient
        prefix = f'/api/runs/r1/candidates/c1/versions/{self.version["version_id"]}/ratings'
        with patch('api.state._store', self.store), TestClient(webapp.app) as client:
            self.assertEqual(client.post(prefix, json={'relevance': 2}).status_code, 200)
            self.assertEqual(client.get(prefix).json()['ratings'][0]['relevance'], 2)
            self.assertEqual(client.post(prefix, json={'relevance': True}).status_code, 422)
            self.assertEqual(client.post(prefix, json={'relevance': 2, 'reviewer_id': 'spoofed'}).status_code, 422)
            self.assertEqual(client.get('/api/runs/other/candidates/c1/versions').status_code, 404)
            with patch.object(self.store, 'review_session', return_value={'display_order': ['c1']}):
                self.assertEqual(client.get(prefix).status_code, 409)


if __name__ == '__main__':
    unittest.main()
