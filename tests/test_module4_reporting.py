import json
import tempfile
import unittest
from pathlib import Path

from handoff.module4.build_report import build


def record(citing_id, *, fulltext="parsed", context="reviewed", occurrences=None):
    return {
        "target_work_id": "W-target",
        "target_title": "Target work",
        "citing_work_id": citing_id,
        "citing_title": f"Citing {citing_id}",
        "fulltext": {"status": fulltext},
        "reference_match": {"status": "matched" if fulltext == "parsed" else "unavailable"},
        "citation_context": {"status": context},
        "occurrences": occurrences or [],
    }


class ModuleFourReportingTests(unittest.TestCase):
    def test_multiple_occurrences_get_stable_ids_and_pair_level_counts(self):
        first = record("W1", occurrences=[
            {"evidence_key": "first", "excerpt": "Method adopted", "labels": ["method_adoption"]},
            {"evidence_key": "second", "excerpt": "Background mention", "labels": ["background_mention"]},
        ])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text(json.dumps(first) + "\n", encoding="utf-8")
            output = root / "out"
            coverage = build(source, output)
            ledger = [json.loads(line) for line in (output / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]

            self.assertEqual(len(ledger[0]["occurrences"]), 2)
            ids = [item["evidence_id"] for item in ledger[0]["occurrences"]]
            self.assertEqual(ids, list(dict.fromkeys(ids)))
            self.assertEqual(coverage["confirmed_labels"]["method_adoption"], {"count": 1, "denominator": 1})
            self.assertEqual(coverage["confirmed_labels"]["background_mention"], {"count": 1, "denominator": 1})
            self.assertEqual(coverage["retrieval_candidates"]["denominator"], None)

    def test_unknown_and_grouped_attribution_keep_distinct_status_counts(self):
        rows = [
            record("W-unlocated", fulltext="parsed", context="citation_not_located"),
            record("W-ambiguous", context="grouped_attribution_ambiguous", occurrences=[
                {"evidence_key": "grouped", "marker": "[12-15]", "excerpt": "grouped citation", "labels": []},
            ]),
            record("W-background", occurrences=[
                {"evidence_key": "background", "excerpt": "background", "labels": ["background_mention"]},
            ]),
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            coverage = build(source, root / "out")

            self.assertEqual(coverage["body_context_located"], {"count": 2, "denominator": 3})
            self.assertEqual(coverage["grouped_attribution_ambiguous"], {"count": 1, "denominator": 2})
            self.assertEqual(coverage["usage_unknown"], {"count": 2, "denominator": 3})

    def test_pilot_is_rendered_but_excluded_from_formal_coverage(self):
        pilot_path = Path(__file__).parents[1] / "handoff" / "pilot" / "citation_context_pilot.json"
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "out"
            coverage = build(pilot_path, output)
            report = (output / "report.html").read_text(encoding="utf-8")
            ledger_row = json.loads((output / "ledger.jsonl").read_text(encoding="utf-8"))

            self.assertEqual(coverage["pilot_records_excluded"], 1)
            self.assertEqual(coverage["fulltext_attempted"]["count"], 0)
            self.assertEqual(ledger_row["source_kind"], "pilot")
            self.assertIn("不计入正式覆盖统计", report)
            self.assertIn(ledger_row["occurrences"][0]["evidence_id"], report)


if __name__ == "__main__":
    unittest.main()
