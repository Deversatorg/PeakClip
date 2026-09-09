"""Independent references, frozen replay and conservative recall accounting."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chat_recall_audit import (PARAMETERS, evaluate_audit, evaluate_reference, freeze_models,
                               local_diagnostics, recommendation, reference_groups, replay_chat,
                               sha256, summarize, validate_references)
from chat_recall_sources import (collect_listing_links, collect_vod, review_markdown, shortlist,
                                 write_json, write_jsonl, write_review_packet)


def reference(**overrides):
    row = {"reference_id": "ref-1", "broadcaster": "buster", "cohort": "independent",
           "vod_id": "123", "source_url": "https://www.twitch.tv/buster/clip/Example",
           "event_id": None, "event_seconds": 1000, "required_start": 990, "required_end": 1040,
           "relevance": 3, "confirmed_by_user": True, "mapping_confirmed": True,
           "vod_available": True, "match_review": None}
    row.update(overrides)
    return row


def match(ids, reason=None):
    return {"reviewed": True, "reviewed_by": "assistant", "candidate_ids": ids,
            "reason": reason, "note": "Compared source event and candidate in the VOD"}


def analysis():
    candidates = [{"candidate_id": f"c{i}", "clip_start": 995 + i * 100,
                   "clip_end": 1030 + i * 100, "event_seconds": 1000 + i * 100}
                  for i in range(120)]
    enriched = [dict(c, audit_preview={"start": c["clip_start"] - 8,
                                      "end": c["clip_end"] + 3, "status": "verified_features"})
                for c in candidates[:40]]
    windows = [{"start": i, "end": i + 15, "coverage": 1, "ranking": 0,
                "suppressed_by": []} for i in range(0, 14000, 15)]
    rankings = {m: {"status": "ok", "candidate_ids": [c["candidate_id"] for c in candidates[:40]]}
                for m in ("chat", "active", "staged_v3")}
    return {"status": "ok", "duration": 14000, "parameters": dict(PARAMETERS, ignore_start=0),
            "candidates": candidates, "enriched_40": enriched, "rankings": rankings, "windows": windows}


class ReferenceTests(unittest.TestCase):
    def test_zero_is_valid_but_missing_time_is_not_zero(self):
        zero = reference(event_seconds=0, required_start=0, required_end=10)
        validate_references([zero])
        pending = reference(event_seconds=None, required_start=None, required_end=None, mapping_confirmed=False)
        self.assertEqual(evaluate_reference(pending, analysis())["status"], "unknown")
        with self.assertRaises(ValueError):
            validate_references([dict(pending, mapping_confirmed=True)])

    def test_grades_and_validation(self):
        for grade in (0, 1, 2, 3, "invalid", None):
            validate_references([reference(relevance=grade)])
        for grade in (True, "3", 0.5, 10):
            with self.assertRaises(ValueError):
                validate_references([reference(relevance=grade)])
        for override in ({"event_seconds": float("nan")}, {"source_url": "javascript:alert(1)"},
                         {"vod_id": "../../outside"}, {"broadcaster": "other"},
                         {"required_end": 980}, {"event_seconds": 2000}):
            with self.assertRaises(ValueError):
                validate_references([reference(**override)])

    def test_dedup_same_event_but_not_neighbor(self):
        rows = [reference(), reference(reference_id="copy"),
                reference(reference_id="neighbor", event_seconds=1005)]
        unique, duplicates = reference_groups(rows)
        self.assertEqual(len(unique), 2)
        self.assertEqual(duplicates, {"copy": "ref-1"})
        with self.assertRaises(ValueError):
            reference_groups([reference(), reference(reference_id="copy", relevance=2)])

    def test_regression_never_merges_with_independent(self):
        unique, _ = reference_groups([reference(), reference(reference_id="control", cohort="regression")])
        self.assertEqual(len(unique), 2)


class EvaluationTests(unittest.TestCase):
    def test_temporal_overlap_is_provisional(self):
        result = evaluate_reference(reference(), analysis())
        self.assertEqual(result["proposed_candidate_ids"], ["c0"])
        self.assertEqual(result["status"], "needs_match_review")
        self.assertIsNone(result["hits"]["40"])

    def test_found_region_bad_bounds_are_separate(self):
        result = evaluate_reference(reference(match_review=match(["c0"])), analysis())
        self.assertTrue(result["hits"]["40"])
        self.assertFalse(result["bounds_ok"])
        self.assertIn("context_cut", result["causes"])

    def test_full_bounds_not_twelve_second_preview(self):
        data = analysis()
        data["enriched_40"][0]["audit_preview"].update(start=980, end=1045)
        result = evaluate_reference(reference(match_review=match(["c0"])), data)
        self.assertTrue(result["bounds_ok"])

    def test_unknown_media_not_bad_boundaries(self):
        data = analysis()
        data["enriched_40"][0]["audit_preview"]["status"] = "rough_only"
        self.assertIsNone(evaluate_reference(reference(match_review=match(["c0"])), data)["bounds_ok"])

    def test_expanded_pool_and_ranking(self):
        result = evaluate_reference(reference(match_review=match(["c49"])), analysis())
        self.assertFalse(result["hits"]["40"])
        self.assertTrue(result["hits"]["80"])
        self.assertIn("below_40_limit", result["causes"])
        data = analysis()
        data["rankings"]["active"]["candidate_ids"].reverse()
        result = evaluate_reference(reference(match_review=match(["c0"])), data)
        self.assertTrue(result["retained_top10"]["chat"])
        self.assertFalse(result["retained_top10"]["active"])

    def test_no_silent_model_fallback(self):
        data = analysis()
        data["rankings"]["active"] = {"status": "unavailable"}
        result = evaluate_reference(reference(match_review=match(["c0"])), data)
        self.assertIsNone(result["retained_top10"]["active"])

    def test_reviewed_miss_requires_sufficient_chat(self):
        row = reference(match_review=match([], "no_chat_signal"))
        data = analysis()
        self.assertFalse(evaluate_reference(row, data)["hits"]["120"])
        data["windows"][67]["coverage"] = 0.5
        result = evaluate_reference(row, data)
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["hits"]["120"])
        self.assertIn("insufficient_data", result["causes"])

    def test_unavailable_vod_or_chat_is_unknown(self):
        for row, data in ((reference(vod_available=False), analysis()),
                          (reference(), {"status": "unknown"})):
            self.assertEqual(evaluate_reference(row, data)["status"], "unknown")

    def test_filter_is_not_no_chat_signal(self):
        row = reference(event_seconds=100, required_start=90, required_end=110,
                        match_review=match([], "no_chat_signal"))
        data = analysis()
        data["parameters"]["ignore_start"] = 300
        result = evaluate_reference(row, data)
        self.assertIn("settings", result["causes"])
        self.assertNotIn("no_chat_signal", result["causes"])

    def test_unknown_is_kept_in_denominator(self):
        results = [evaluate_reference(reference(), analysis()),
                   evaluate_reference(reference(match_review=match(["c0"])), analysis())]
        self.assertEqual(summarize(results)["pools"]["40"],
                         {"found": 1, "missed": 0, "unknown": 1, "total": 2})

    def test_wrong_pool_review_refused(self):
        with self.assertRaises(ValueError):
            evaluate_reference(reference(match_review=match(["foreign"])), analysis())

    def test_small_set_cannot_recommend_architecture(self):
        rows = [reference()]
        results = [evaluate_reference(reference(match_review=match([], "no_chat_signal")), analysis())]
        self.assertEqual(recommendation(rows, results), "incomplete_reference_set")

    def test_decision_thresholds(self):
        rows = [reference(reference_id=str(i), vod_id=str(100 + i // 6)) for i in range(30)]
        results = [evaluate_reference(dict(row, match_review=match(["c0"])), analysis()) for row in rows]
        self.assertEqual(recommendation(rows, results), "prioritize_ranking_and_bounds")
        for i in (0, 1, 8):
            results[i] = evaluate_reference(dict(rows[i], match_review=match([], "no_chat_signal")), analysis())
        self.assertEqual(recommendation(rows, results), "small_independent_search_experiment")
        results[8]["status"] = "unknown"
        self.assertEqual(recommendation(rows, results), "resolve_unknown_cases")


class ReplayAndArtifactTests(unittest.TestCase):
    def test_real_selector_parity_and_no_network_or_cache_writes(self):
        import analyzer
        raw = []
        for sec in range(0, 3600, 15):
            for user in range(25 if sec % 150 == 0 else 2):
                raw.append({"t": sec + 1, "uid": str(user), "text": "KEKW KEKW" if user > 1 else "hello"})
        chat = {"messages": raw, "intervals": [[0, 3600]]}
        before = copy.deepcopy(chat)
        with tempfile.TemporaryDirectory() as directory, patch.object(analyzer.requests, "Session", side_effect=AssertionError("network")):
            result = replay_chat("123", chat, {"title": "test", "duration": 3600}, directory,
                                 dict(PARAMETERS, ignore_start=0))
            self.assertEqual(result["status"], "ok")
            self.assertTrue(result["prefix_40_verified"])
            self.assertGreater(len(result["candidates"]), 10)
            self.assertEqual(chat, before)
            self.assertTrue(any(w["suppressed_by"] for w in result["windows"]) or len(result["candidates"]) > 20)
        self.assertEqual(replay_chat("123", {"messages": []}, {"duration": 100},
                                     tempfile.gettempdir())["status"], "unknown")

    def test_models_copied_without_registry_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "cache" / "ml").mkdir(parents=True)
            (root / "cache" / "ml" / "model.txt").write_text("test")
            registry = root / "cache" / "ml" / "model_registry.json"
            write_json(registry, {"models": {"early": {"model_path": "model.txt", "active_experiment_id": "frozen"}}})
            digest = sha256(registry)
            status = freeze_models(root / "cache", root / "models")
            self.assertEqual(status["active"]["experiment_id"], "frozen")
            self.assertEqual(sha256(registry), digest)
            self.assertEqual((root / "models" / "active" / "model.txt").read_text(), "test")

    def test_intermediate_report_and_immutable_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepared = root / "prepared"
            prepared.mkdir()
            write_json(prepared / "immutable.json", {"test": 1})
            write_json(prepared / "manifest.json", {"files": {"immutable.json": sha256(prepared / "immutable.json")}})
            refs = root / "refs.jsonl"
            write_jsonl(refs, [reference(confirmed_by_user=False),
                              reference(reference_id="control", cohort="regression", event_seconds=1001)])
            report = evaluate_audit(refs, prepared, root / "report")
            self.assertEqual(report["summary"]["references"], 0)
            self.assertEqual(len(report["regressions"]), 1)
            self.assertTrue((root / "report" / "REPORT_RU.md").exists())
            with self.assertRaises(FileExistsError):
                evaluate_audit(refs, prepared, root / "report")
            write_json(prepared / "immutable.json", {"test": 2})
            with self.assertRaises(ValueError):
                evaluate_audit(refs, prepared, root / "other")


class CollectionTests(unittest.TestCase):
    @staticmethod
    def response(body):
        result = Mock()
        result.json.return_value = body
        return result

    def test_unknown_offset_zero_partial_and_no_automatic_grade(self):
        nodes = [{"slug": "unknown", "durationSeconds": 20, "viewCount": 999},
                 {"slug": "valid-zero", "videoOffsetSeconds": 0, "durationSeconds": 20, "viewCount": 5}]
        body = {"data": {"video": {"owner": {"login": "buster"}, "lengthSeconds": 100,
                                    "clips": {"edges": [{"cursor": "next", "node": n} for n in nodes],
                                              "pageInfo": {"hasNextPage": True}}}}}
        session = Mock()
        session.post.side_effect = [self.response(body), self.response({"errors": [{"message": "denied"}]})]
        with tempfile.TemporaryDirectory() as directory:
            snapshot = collect_vod("123", Path(directory) / "source", session=session)
        self.assertFalse(snapshot["complete"])
        self.assertEqual(snapshot["status"], "partial")
        self.assertIsNone(snapshot["clips"][0]["source_start"])
        rows = shortlist([snapshot])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_start"], 0)
        self.assertIsNone(rows[0]["event_seconds"])
        self.assertIsNone(rows[0]["relevance"])
        self.assertFalse(rows[0]["confirmed_by_user"])
        packet = review_markdown(rows, [snapshot])
        self.assertIn("partial", packet)
        self.assertNotIn("candidate_rank", packet)

    def test_unavailable_or_other_streamer(self):
        for video in (None, {"owner": {"login": "other"}}):
            session = Mock()
            session.post.return_value = self.response({"data": {"video": video}})
            with tempfile.TemporaryDirectory() as directory:
                snapshot = collect_vod("123", Path(directory) / "source", session=session)
            self.assertEqual(snapshot["status"], "error")
            self.assertEqual(shortlist([snapshot]), [])

    def test_public_catalog_links_and_unresolved_mapping(self):
        session = Mock()
        session.get.return_value.text = ('<a href="https://twitch.tv/twitch/clip/good">good</a>'
                                        '<a href="https://twitch.tv/twitch/clip/unknown">unknown</a>')
        known = {"slug": "good", "videoOffsetSeconds": 5000, "durationSeconds": 30,
                 "broadcaster": {"login": "buster"}, "video": {"id": "123", "lengthSeconds": 9000}}
        unknown = dict(known, slug="unknown", video=None)
        session.post.side_effect = [self.response({"data": {"clip": clip}}) for clip in (known, unknown)]
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "catalog"
            snapshots = collect_listing_links(["https://streammetrix.com/channels/tw/buster"], target, session)
            self.assertEqual(snapshots[0]["clips"][0]["source_start"], 5000)
            self.assertFalse(snapshots[0]["complete"])
            self.assertEqual(len(json.loads((target / "unresolved.json").read_text())), 1)
            rows = shortlist(snapshots)
            write_review_packet(target, rows, snapshots)
            self.assertTrue((target / "START_HERE_RU.md").exists())

    def test_review_packet_prioritizes_without_assigning_labels(self):
        rows = [dict(reference(reference_id=str(i)), title=str(i), source_start=100,
                     source_end=130, category="game", view_count=i, relevance=None,
                     confirmed_by_user=False) for i in range(40)]
        snapshots = [{"vod_id": "123", "title": "test", "status": "partial", "clips": []}]
        with tempfile.TemporaryDirectory() as directory:
            write_review_packet(directory, rows, snapshots)
            packet = (Path(directory) / "START_HERE_RU.md").read_text(encoding="utf-8")
            self.assertIn("30 предложений; ещё 10 в резерве", packet)
            self.assertNotIn("**0**", packet)
            self.assertIn("**39**", packet)
            self.assertTrue(all(r["relevance"] is None for r in rows))

    def test_catalog_rejects_unrelated_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                collect_listing_links(["http://localhost/private"], Path(directory) / "catalog")


if __name__ == "__main__":
    unittest.main()
