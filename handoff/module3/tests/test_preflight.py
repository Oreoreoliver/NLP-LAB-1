import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from handoff.module3.preflight import prepare_groups
from handoff.module3.input_loader import load_pairs


class PreflightTests(unittest.TestCase):
    def test_located_local_evidence_moves_a_candidate_into_the_priority_queue(self):
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp) / "run"
            result = run / "result"
            result.mkdir(parents=True)
            group = {
                "target_work_id": "https://openalex.org/W10", "target_title": "Target",
                "requested_limit": 1,
                "candidates": [
                    {"citing_work_id": "W20", "title": "First", "screening": {"rank": 1}},
                    {"citing_work_id": "W21", "title": "Second", "screening": {"rank": 2}},
                ],
                "outside_budget": [], "important_scholar_citations": [],
                "fulltext_handoff": [{"citing_work_id": "W20"}],
            }
            (result / "05_citing_candidates.json").write_text(json.dumps([group]), encoding="utf-8")
            (result / "01_identity.json").write_text(json.dumps({"identity": {"openalex_id": "A1"}}),
                                                       encoding="utf-8")

            def analyze(pair, _folder, _scholar, _pilot):
                located = pair["citing_work_id"].endswith("21")
                return {
                    "citation_relation": None,
                    "fulltext": {"status": "parsed" if located else "unavailable"},
                    "reference_match": {"status": "matched" if located else "not_checked"},
                    "occurrences": [{"marker": "[3]"}] if located else [],
                }

            with patch("handoff.module3.preflight.analyze", side_effect=analyze):
                groups, summary = prepare_groups(run, Path(temp) / "pdfs")
            preflight_input = Path(temp) / "05_citing_candidates.json"
            preflight_input.write_text(json.dumps(groups), encoding="utf-8")
            pairs = list(load_pairs(preflight_input))

        handoff = groups[0]["fulltext_handoff"]
        self.assertEqual([row["citing_work_id"] for row in handoff], ["W21"])
        self.assertTrue(handoff[0]["fulltext_priority"])
        self.assertEqual(handoff[0]["preflight"]["readiness"], "grouped_citation_located")
        self.assertEqual(summary[0]["selected_count"], 1)
        self.assertEqual(summary[0]["unavailable_or_unreadable"], 1)
        self.assertEqual(pairs[0]["paper"]["title"], "Second")
        self.assertEqual(len(pairs), 1)
        self.assertEqual(group["fulltext_handoff"], [{"citing_work_id": "W20"}])

    def test_unreadable_honored_citations_are_deferred_from_the_review_queue(self):
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp) / "run"
            result = run / "result"
            result.mkdir(parents=True)
            group = {
                "target_work_id": "W10", "target_title": "Target", "requested_limit": 1,
                "candidates": [{"citing_work_id": "W20", "title": "First"}],
                "outside_budget": [{"citing_work_id": "W21", "title": "Honored"}],
                "important_scholar_citations": [{"citing_work_id": "https://openalex.org/W21", "title": "Honored"}],
            }
            (result / "05_citing_candidates.json").write_text(json.dumps([group]), encoding="utf-8")
            (result / "01_identity.json").write_text(json.dumps({"identity": {}}), encoding="utf-8")
            with patch("handoff.module3.preflight.analyze", return_value={
                "citation_relation": None, "fulltext": {"status": "unavailable"},
                "reference_match": {"status": "not_checked"}, "occurrences": [],
            }):
                groups, _ = prepare_groups(run, Path(temp) / "pdfs")

        self.assertEqual(groups[0]["fulltext_handoff"], [])
        deferred = groups[0]["preflight_deferred_handoff"]
        self.assertEqual({row["citing_work_id"] for row in deferred}, {"W20", "W21"})
        honored = next(row for row in deferred if row["citing_work_id"] == "W21")
        self.assertTrue(honored["important_scholar_citation"])
        self.assertEqual(honored["preflight"]["readiness"], "unavailable")


if __name__ == "__main__":
    unittest.main()
