"""Archive correlation uses recorded media time, ownership and stable clip windows."""
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "src")]

from jobs import stream_archive
from stream.hls import parse_media_playlist
from test_stream_store import StreamPostgresTestCase


def clip(event, start, end):
    return {"clip_version": {"moment": {"event_seconds": event},
                             "render_window": {"start": start, "end": end}}}


class MatchTests(unittest.TestCase):
    def test_timestamps_use_archive_start_and_match_one_to_one(self):
        live = [clip(30, 26, 34), clip(50, 45, 55), clip(220, 198, 240)]
        vod = [clip(112, 112, 118), clip(112, 110, 115), clip(128, 127, 132),
               clip(326, 310, 328), clip(500, 495, 515), {}]
        self.assertEqual(stream_archive.match_clips(live, vod, 1080, 1000), {1, 2, 3})
        # A split recording may start after the live capture origin.
        self.assertEqual(stream_archive.match_clips(live, [clip(25, 24, 26)], 1000, 1005), {0})

    def test_playlist_clock_requires_a_complete_continuous_archive(self):
        text = ("#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXT-X-MEDIA-SEQUENCE:0\n"
                "#EXT-X-PROGRAM-DATE-TIME:2026-01-01T00:00:00Z\n#EXTINF:5,\nfirst.ts\n"
                "#EXTINF:5,\nsecond.ts\n#EXT-X-ENDLIST\n")
        base = "https://vod.ttvnw.net/index.m3u8"

        def start(value):
            return stream_archive.first_media_time(parse_media_playlist(value, base))

        self.assertEqual(start(text), 1767225600)
        self.assertIsNone(start(text.replace("#EXT-X-ENDLIST", "")))
        self.assertIsNone(start(text.replace("#EXTINF:5,\nsecond", "#EXT-X-DISCONTINUITY\n#EXTINF:5,\nsecond")))
        self.assertIsNone(start(text.replace("SEQUENCE:0", "SEQUENCE:5")))


class ArchiveStoreTests(StreamPostgresTestCase):
    def test_archive_scope_and_missing_clock(self):
        stream_id = self.make_job()
        vod_id = uuid.uuid4()
        url = "https://www.twitch.tv/videos/123"
        with self.factory.begin() as db:
            stream = db.get(self.Job, stream_id)
            stream.status = "done"
            stream.facts = {"stream": {"archive_url": url, "capture_origin_at": 1100}}
            stream.result = {"clips": [clip(30, 26, 34)]}
            owner = stream.user_id
            db.add(self.Job(id=vod_id, user_id=owner, kind="run", platform="twitch",
                            status="running", source_url=url))
            self.assertIsNone(stream_archive.source_job(db, stream_id, uuid.uuid4(), "twitch", url))
            self.assertIsNone(stream_archive.source_job(db, stream_id, owner, "twitch", url + "4"))
            self.assertIsNotNone(stream_archive.source_job(db, stream_id, owner, "twitch", url))
        request = SimpleNamespace(source_stream_job_id=stream_id, url=url, platform="twitch")
        clips = [clip(126, 120, 130), clip(400, 390, 420)]
        with patch("db.session_factory", return_value=self.factory):
            with patch.object(stream_archive, "_archive_start", return_value=None):
                stream_archive.mark_archive_clips(vod_id, request, clips)
                self.assertTrue(all("already_from_live" not in entry for entry in clips))
            with patch.object(stream_archive, "_archive_start", return_value=1000):
                stream_archive.mark_archive_clips(vod_id, request, clips)
        self.assertTrue(clips[0]["already_from_live"])
        self.assertNotIn("already_from_live", clips[1])


if __name__ == "__main__":
    unittest.main()
