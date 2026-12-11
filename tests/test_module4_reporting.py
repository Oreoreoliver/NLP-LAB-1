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
            {"evidence_key": "first", "locator": {"page": 2}, "excerpt": "Method adopted", "labels": ["method_adoption"]},
            {"evidence_key": "second", "location": "Section 3", "excerpt": "Also discussed as background", "attribution": None,
             "labels": ["method_adoption", "background_mention"]},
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

    def test_coverage_and_report_share_confirmation_rules(self):
        occurrence = {
            "excerpt": "Extension described in the paper",
            "locator": {"page": 3},
            "attribution": {"status": "attributed"},
            "labels": ["extension", "unsupported_label"],
        }
        cases = {
            "verified": ({}, {}),
            "unparsed": ({"fulltext": {"status": "unreadable"}}, {}),
            "unmatched": ({"reference_match": {"status": "not_matched"}}, {}),
            "unreviewed": ({"citation_context": {"status": "citation_not_located"}}, {}),
            "grouped": ({"citation_context": {"status": "grouped_attribution_ambiguous"}}, {}),
            "ambiguous": ({}, {"attribution_status": "ambiguous"}),
            "not-attributable": ({}, {"attribution": {"status": "not_attributable"}}),
            "blank-excerpt": ({}, {"excerpt": " \t "}),
            "missing-locator": ({}, {"locator": None}),
            "blank-locator": ({}, {"locator": {"page": None, "section": " \t "}}),
            "pilot": ({"source_kind": "pilot"}, {}),
        }
        rows = [
            {
                **record(name, occurrences=[{**occurrence, **details}]),
                "reference_match": {"status": "found"},
                **statuses,
            }
            for name, (statuses, details) in cases.items()
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            output = root / "out"
            coverage = build(source, output)
            ledger = [json.loads(line) for line in (output / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
            report = (output / "report.html").read_text(encoding="utf-8")

        self.assertEqual(coverage["confirmed_labels"]["extension"], {"count": 1, "denominator": 7})
        self.assertNotIn("unsupported_label", coverage["confirmed_labels"])
        self.assertNotIn("unsupported_label", report)
        self.assertEqual(len(ledger), len(cases))
        self.assertEqual(coverage["usage_unknown"], {"count": len(cases) - 2, "denominator": len(cases) - 1})
        for row in ledger:
            with self.subTest(citing_work_id=row["citing_work_id"]):
                item, = row["occurrences"]
                self.assertEqual(item["labels"], occurrence["labels"])
                evidence_header = f"<strong>{item['evidence_id']}</strong>"
                self.assertIn(evidence_header, report)
                entry = report.split(evidence_header, 1)[1].split("</li>", 1)[0]
                if row["citing_work_id"] in ("verified", "pilot"):
                    self.assertIn("<span>extension</span>", entry)
                elif row["citing_work_id"] == "ambiguous":
                    self.assertIn("<span>成组歧义，未确认目标论文贡献</span>", entry)
                else:
                    self.assertIn("<span>用途未确认</span>", entry)

    def test_unknown_and_grouped_attribution_keep_distinct_status_counts(self):
        rows = [
            record("W-unlocated", fulltext="parsed", context="citation_not_located"),
            record("W-ambiguous", context="grouped_attribution_ambiguous", occurrences=[
                {"evidence_key": "grouped", "marker": "[12-15]", "excerpt": "grouped citation", "labels": []},
            ]),
            record("W-background", occurrences=[
                {"evidence_key": "background", "excerpt": "background", "locator": {"page": 3}, "labels": ["background_mention"]},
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
            self.assertEqual(ledger_row["author_overlap"], ["Lu Chen"])
            self.assertEqual(ledger_row["reference_match"]["citation_marker"], "[20]")
            self.assertEqual(ledger_row["reference_match"]["page"], 13)
            self.assertIn("不计入正式覆盖统计", report)
            self.assertIn(ledger_row["occurrences"][0]["evidence_id"], report)
            self.assertEqual(coverage["ecosystem_impact"], {
                "input_provided": False,
                "record_count": 0,
                "representative_work_count": 0,
            })
            self.assertEqual((output / "ecosystem_evidence.jsonl").read_text(encoding="utf-8"), "")
            self.assertNotIn("论文之外的影响证据", report)

    def test_report_records_formal_scope_and_dsh_queue_source(self):
        row = record("W1")
        row["fulltext"]["checked_at"] = "2026-12-11"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "citation_evidence.jsonl"
            source.write_text(json.dumps(row) + "\n", encoding="utf-8")
            retrieval = root / "05_citing_candidates.json"
            retrieval.write_text(json.dumps([{
                "target_work_id": "W-target",
                "candidates": [{"citing_work_id": "W1"}],
                "fulltext_handoff": [{"citing_work_id": "W1"}],
            }]), encoding="utf-8")
            selected = root / "04_selected_works.json"
            selected.write_text(json.dumps({"works": [{
                "openalex_id": "W-target",
                "selection_reasons": ["career_coverage=mid-career"],
                "model_selection_reason": "Representative method paper",
            }]}), encoding="utf-8")

            coverage = build(source, root / "out", retrieval_input=retrieval, selected_input=selected)
            report = (root / "out" / "report.html").read_text(encoding="utf-8")

        self.assertEqual(coverage["provenance"], {
            "evidence_input": "citation_evidence.jsonl",
            "retrieval_input": "05_citing_candidates.json",
            "selected_works_input": "04_selected_works.json",
            "formal_filter": "source_kind != pilot",
            "formal_pair_count": 1,
            "representative_work_ids": ["W-target"],
            "fulltext_checked_at": ["2026-12-11"],
        })
        self.assertIn("全文检查时间：2026-12-11", report)
        self.assertIn("筛选规则：source_kind != pilot", report)
        self.assertIn("代表作选篇理由：career_coverage=mid-career", report)
        self.assertIn("模型选择理由：Representative method paper", report)

    def test_ecosystem_records_are_stable_preserved_escaped_and_counted(self):
        records = [
            {
                "target_work_id": "W1",
                "target_title": "Target <one>",
                "resource_type": "code",
                "resource_url": 'https://example.org/repo?q=<script>&x="1"',
                "external_user_or_project": "Project <b>Alpha</b>",
                "connection_basis": "README links to the paper",
                "evidence_excerpt": "<script>alert(1)</script>",
                "checked_at": "2026-12-11",
                "allowed_conclusion": "Project reports reuse of the released code",
                "source_url": "https://example.org/docs?ref=paper&view=full",
                "stars": 1200,
            },
            {
                "target_work_id": "W1",
                "resource_type": "dataset",
                "resource_url": "https://example.org/data",
                "external_user_or_project": "Project Beta",
                "connection_basis": "Dataset metadata cites the paper",
                "evidence_excerpt": "The dataset record names the paper",
                "checked_at": "2026-12-10",
                "allowed_conclusion": "The dataset record cites the paper",
            },
            {
                "target_work_id": "W2",
                "resource_type": "model",
                "resource_url": "https://example.org/model",
                "external_user_or_project": "Project Gamma",
                "connection_basis": "Model card identifies the work",
                "evidence_excerpt": "Model card citation",
                "checked_at": "2026-12-09",
                "allowed_conclusion": "The model card cites the work",
            },
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / "ecosystem.jsonl"
            reversed_input = root / "ecosystem-reversed.jsonl"
            original.write_text("".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")
            reversed_input.write_text("".join(json.dumps(row) + "\n" for row in reversed(records)), encoding="utf-8")
            citation_input = root / "citation.jsonl"
            citation_input.write_text(json.dumps(record("W-citing")) + "\n", encoding="utf-8")

            output_a = root / "out-a"
            output_b = root / "out-b"
            coverage = build(citation_input, output_a, ecosystem_input=original)
            build(citation_input, output_b, ecosystem_input=reversed_input)
            ecosystem_rows = [
                json.loads(line)
                for line in (output_a / "ecosystem_evidence.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            reverse_rows = [
                json.loads(line)
                for line in (output_b / "ecosystem_evidence.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            report = (output_a / "report.html").read_text(encoding="utf-8")

        self.assertEqual(coverage["ecosystem_impact"], {
            "input_provided": True,
            "record_count": 3,
            "representative_work_count": 2,
        })
        self.assertEqual(
            {row["resource_url"]: row["ecosystem_evidence_id"] for row in ecosystem_rows},
            {row["resource_url"]: row["ecosystem_evidence_id"] for row in reverse_rows},
        )
        self.assertEqual(ecosystem_rows[0]["stars"], 1200)
        self.assertIn("&lt;script&gt;", report)
        self.assertIn("&amp;", report)
        self.assertNotIn("<script>alert(1)</script>", report)
        self.assertTrue(all("allowed_conclusion" in row for row in ecosystem_rows))
        self.assertIn("Project reports reuse of the released code", report)
        self.assertNotIn("1200 stars", report)


if __name__ == "__main__":
    unittest.main()
