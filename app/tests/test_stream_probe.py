"""Check bounded HLS interpretation and timing comparison without network I/O."""

import hashlib
import hmac
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from stream_calibrate import discontinuity_stats, pair_messages
from stream_probe import AdMeasurement, ProbeError, checked_url, media_playlist, variants
from stream_replay import match_count


class StreamProbeTests(unittest.TestCase):
    def test_variant_codec_argument_keeps_both_codecs(self):
        result = list(variants(
            '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=8200000,RESOLUTION=1920x1080,'
            'FRAME-RATE=59.940,CODECS="avc1.64002A,mp4a.40.2"\nindex.m3u8\n',
            "https://usher.ttvnw.net/master.m3u8",
        ))
        self.assertEqual(result[0]["codecs"], "avc1.64002A,mp4a.40.2")
        self.assertEqual(result[0]["bitrate"], 8_200_000)
        self.assertEqual(result[0]["fps"], 59.94)
        self.assertEqual(result[0]["url"], "https://usher.ttvnw.net/index.m3u8")

    def test_playlist_pdt_is_extrapolated_only_within_continuity(self):
        source = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:99\n#EXT-X-TARGETDURATION:4\n"
        source += '#EXT-X-MAP:URI="init.mp4"\n#EXT-X-PROGRAM-DATE-TIME:2026-11-19T12:00:00Z\n'
        source += '#EXT-X-DATERANGE:ID="ad1",CLASS="twitch-stitched-ad"\n'
        source += "#EXTINF:4,\na.m4s\n#EXTINF:4,\nb.m4s\n#EXT-X-DISCONTINUITY\n"
        source += "#EXTINF:4,\nc.m4s\n#EXT-X-ENDLIST\n"
        parsed = media_playlist(source, "https://usher.ttvnw.net/index.m3u8")
        a, b, c = parsed["segments"]
        self.assertEqual((a["seq"], b["seq"], c["seq"]), (99, 100, 101))
        self.assertEqual(b["pdt"] - a["pdt"], 4)
        self.assertIsNone(c["pdt"])
        self.assertTrue(c["discontinuity"])
        self.assertTrue(parsed["end"])
        self.assertEqual(parsed["ad_ranges"], 1)
        self.assertEqual(c["init"], "https://usher.ttvnw.net/init.mp4")

    def test_hls_encryption_and_ranges_are_explicitly_unsupported(self):
        result = media_playlist('#EXTM3U\n#EXT-X-MAP:URI="i",BYTERANGE="128@0"\n'
                                '#EXT-X-KEY:METHOD=AES-128,URI="key"\n'
                                '#EXTINF:4,\n#EXT-X-BYTERANGE:1024@128\nmedia\n',
                                "https://usher.ttvnw.net/index.m3u8")
        self.assertEqual(result["unsupported"], {"map_byterange", "encrypted", "byterange"})

    def test_ad_overlap_uses_union_and_compares_title_independently(self):
        source = '#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-11-19T12:00:00Z\n'
        source += '#EXT-X-DATERANGE:ID="a",CLASS="twitch-stitched-ad",'
        source += 'START-DATE="2026-11-19T12:00:01Z",DURATION=4\n'
        source += '#EXT-X-DATERANGE:ID="b",CLASS="twitch-stitched-ad",'
        source += 'START-DATE="2026-11-19T12:00:03Z",DURATION=3\n'
        source += "#EXTINF:4,Amazon ad\na.ts\n#EXTINF:4,live\nb.ts\n"
        source += "#EXTINF:4,advertisement\nc.ts\n#EXT-X-DISCONTINUITY\n#EXTINF:4,\nd.ts\n"
        playlist = media_playlist(source, "https://usher.ttvnw.net/index.m3u8")
        measurement = AdMeasurement()
        measurement.update(playlist["ad_tags"])
        measurement.update(playlist["ad_tags"])  # tags reappear as the playlist slides
        for segment in playlist["segments"]:
            measurement.record(segment)
        result = measurement.summary()
        self.assertEqual(result["closed_ranges"], 2)
        self.assertEqual(result["daterange_overlap_seconds"], 5)
        self.assertEqual(result["extinf_marked_seconds"], 8)
        self.assertEqual(result["segment_counts"], {
            "both": 1, "daterange_only": 1, "extinf_only": 1, "neither": 0, "unknown_pdt": 1,
        })

    def test_planned_ad_duration_requires_an_observed_end(self):
        measurement = AdMeasurement()
        stamp = "2026-11-19T12:00:00Z"
        measurement.update([{"ID": "ad", "START-DATE": stamp, "PLANNED-DURATION": "20"}])
        self.assertEqual(measurement.summary()["unresolved_ranges"], 1)
        measurement.update([{"ID": "ad", "END-DATE": "2026-11-19T12:00:15Z"}])
        self.assertEqual(measurement.summary()["closed_ranges"], 1)

    def test_nested_hls_hosts_are_restricted(self):
        self.assertEqual(checked_url("https://usher.ttvnw.net/a", ("ttvnw.net",)),
                         "https://usher.ttvnw.net/a")
        for url in ("https://ttvnw.net.example/a", "http://usher.ttvnw.net/a",
                    "https://usher.ttvnw.net:444/a", "https://u@usher.ttvnw.net/a"):
            with self.subTest(url=url), self.assertRaises(ProbeError):
                checked_url(url, ("ttvnw.net",))

    def test_clock_comparison_does_not_bridge_generation_or_discontinuity(self):
        segments = [(0, 99, 0, 4, False), (0, 100, 4.01, 4, False),
                    (0, 101, 10, 4, True), (1, 102, 14, 4, False)]
        result = discontinuity_stats(segments)
        self.assertEqual(result["adjacent_pairs"], 1)
        self.assertEqual(result["clock_discontinuity_s"]["p50"], 0.01)

    def test_archive_pairing_prefers_ids_and_rejects_ambiguous_time(self):
        key = b"test"
        digest = hmac.new(key, b"archive-match", hashlib.sha256).hexdigest()[:32]
        trace = {"hash_key": key.hex(), "chat": [
            (digest, 10.0, 1), ("unique", 11.0, 1),
            ("ambiguous-1", 12.0, 1), ("ambiguous-2", 12.01, 1),
        ]}
        rows = {"a": {"id": "archive-match", "createdAt": "1970-01-01T00:00:12Z"},
                "b": {"id": "b", "createdAt": "1970-01-01T00:00:11Z"},
                "c": {"id": "c", "createdAt": "1970-01-01T00:00:12Z"}}
        self.assertEqual([via for _, _, via in pair_messages(trace, rows)], ["id", "timestamp"])

    def test_wide_reference_window_matches_at_most_one_live_moment(self):
        def moment(event, start, end):
            return {"event_seconds": event, "clip_start": start, "clip_end": end}
        self.assertEqual(match_count([moment(20, 15, 25), moment(45, 40, 50)],
                                     [moment(30, 0, 60)]), 1)


if __name__ == "__main__":
    unittest.main()
