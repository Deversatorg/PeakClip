"""Append-only clip recipes and version-specific feedback, separate from ML labels."""
import json
import math
from datetime import datetime, timezone
from clip_contract import SCHEMA_VERSION, window


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class ClipVersionStore:
    def migrate_clip_versions(self, db):
        db.executescript('''
            CREATE TABLE IF NOT EXISTS clip_versions (
                run_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                version_id TEXT NOT NULL,
                parent_version_id TEXT,
                version_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (run_id, candidate_id, version_id),
                FOREIGN KEY (run_id, candidate_id) REFERENCES candidates(run_id, candidate_id),
                FOREIGN KEY (run_id, candidate_id, parent_version_id)
                    REFERENCES clip_versions(run_id, candidate_id, version_id)
            );
            CREATE TABLE IF NOT EXISTS clip_version_ratings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                version_id TEXT NOT NULL,
                reviewer_id TEXT NOT NULL,
                relevance INTEGER CHECK (relevance BETWEEN 0 AND 3),
                review_status TEXT NOT NULL CHECK (review_status IN ('graded','invalid','cleared')),
                issues_json TEXT NOT NULL,
                note TEXT NOT NULL,
                created_at TEXT NOT NULL,
                CHECK ((review_status='graded' AND relevance IS NOT NULL)
                    OR (review_status!='graded' AND relevance IS NULL)),
                FOREIGN KEY (run_id, candidate_id, version_id)
                    REFERENCES clip_versions(run_id, candidate_id, version_id)
            );
            CREATE INDEX IF NOT EXISTS idx_clip_ratings_version
                ON clip_version_ratings(run_id, candidate_id, version_id, reviewer_id, id);
        ''')

    def save_clip_version(self, run_id, record):
        """Idempotent for the exact same recipe; never silently replace a version."""
        version = record.get('clip_version')
        if version is None:
            return None  # Historical records have no provable version binding.
        if version.get('schema_version') != SCHEMA_VERSION:
            raise ValueError('Unsupported clip version schema')
        cid = record['candidate_id']
        identity = version['moment']
        if identity['candidate_id'] != cid:
            raise ValueError('Version belongs to a different candidate')
        for field in ('requested_window', 'render_window'):
            window(**version[field])
        event = float(identity['event_seconds'])
        if not math.isfinite(event) or event < 0:
            raise ValueError('Invalid event time')
        vid = version['version_id']
        if not isinstance(vid, str) or not vid:
            raise ValueError('Missing version_id')
        payload = encoded(version)
        with self.connect() as db:
            candidate = db.execute('''SELECT c.features_json, r.vod_id FROM candidates c
                JOIN candidate_runs r USING(run_id) WHERE c.run_id=? AND c.candidate_id=?''',
                (run_id, cid)).fetchone()
            if candidate is None:
                raise ValueError('Unknown run/candidate')
            if str(identity['source_id']) != candidate['vod_id']:
                raise ValueError('Version belongs to a different source')
            expected_event = json.loads(candidate['features_json']).get('event_seconds')
            if expected_event is not None and abs(float(expected_event) - event) > 1e-6:
                raise ValueError('Version belongs to a different event')
            old = db.execute('SELECT version_json FROM clip_versions WHERE run_id=? AND candidate_id=? AND version_id=?',
                             (run_id, cid, vid)).fetchone()
            if old:
                if old['version_json'] != payload:
                    raise ValueError('An existing clip version is immutable')
                return vid
            parent = version.get('parent_version_id')
            if parent:
                row = db.execute('SELECT version_json FROM clip_versions WHERE run_id=? AND candidate_id=? AND version_id=?',
                                 (run_id, cid, parent)).fetchone()
                if row is None or json.loads(row['version_json'])['moment'] != identity:
                    raise ValueError('Parent must be an existing version of the same event')
            db.execute('INSERT INTO clip_versions VALUES (?, ?, ?, ?, ?, ?)',
                       (run_id, cid, vid, parent, payload, datetime.now(timezone.utc).isoformat()))
        return vid

    def clip_versions(self, run_id, candidate_id):
        with self.connect() as db:
            rows = db.execute('SELECT version_json FROM clip_versions WHERE run_id=? AND candidate_id=? ORDER BY created_at, version_id',
                              (run_id, candidate_id)).fetchall()
        return [json.loads(row['version_json']) for row in rows]

    def rate_clip_version(self, run_id, candidate_id, version_id, *, reviewer_id,
                          relevance=None, review_status='graded', issue_tags=(), note=''):
        """Author must come from the caller's trusted identity, not a candidate."""
        if not isinstance(reviewer_id, str) or not reviewer_id.strip() or len(reviewer_id) > 200:
            raise ValueError('reviewer_id is required')
        if review_status not in {'graded', 'invalid', 'cleared'}:
            raise ValueError('Invalid review status')
        if review_status == 'graded':
            if type(relevance) is not int or relevance not in range(4):
                raise ValueError('A grade must be an integer from 0 to 3')
        elif relevance is not None:
            raise ValueError('Invalid/cleared is not a numeric grade')
        if not isinstance(issue_tags, (list, tuple)) or any(
                not isinstance(tag, str) or len(tag) > 100 for tag in issue_tags):
            raise ValueError('Invalid issue tags')
        if not isinstance(note, str) or len(note) > 2000:
            raise ValueError('Invalid note')
        with self.connect() as db:
            if not db.execute('SELECT 1 FROM clip_versions WHERE run_id=? AND candidate_id=? AND version_id=?',
                              (run_id, candidate_id, version_id)).fetchone():
                raise ValueError('Unknown clip version; never infer the latest version')
            cursor = db.execute('''INSERT INTO clip_version_ratings
                (run_id,candidate_id,version_id,reviewer_id,relevance,review_status,issues_json,note,created_at)
                VALUES (?,?,?,?,?,?,?,?,?)''', (run_id, candidate_id, version_id, reviewer_id,
                relevance, review_status, encoded(list(issue_tags)), note, datetime.now(timezone.utc).isoformat()))
            return cursor.lastrowid

    def clip_rating_history(self, run_id, candidate_id, version_id):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM clip_version_ratings WHERE run_id=? AND candidate_id=? AND version_id=? ORDER BY id',
                              (run_id, candidate_id, version_id)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item['issue_tags'] = json.loads(item.pop('issues_json'))
            result.append(item)
        return result
