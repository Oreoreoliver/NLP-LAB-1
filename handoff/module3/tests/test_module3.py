import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from main import PILOT, analyze, pilot_scholar_id
from citation_locator import locate
from input_loader import load_pairs
from pdf_parser import clean_text, parse_pdf


class TestModule3(unittest.TestCase):
    def test_real_pdf(self):
        pair, = load_pairs(PILOT)
        self.assertEqual(pilot_scholar_id(), "A5100605093")
        row = analyze(pair, PILOT.parent, pilot_scholar_id(), True)
        self.assertIsNone(row["citation_relation"])
        pages, _ = parse_pdf(PILOT.parent / row["fulltext"]["local_file"])
        self.assertEqual(len(pages), 14)
        self.assertEqual(row["reference_match"]["locator"]["page"], 13)
        self.assertEqual(row["reference_match"]["marker"], "[20]")
        self.assertEqual(row["author_overlap"], ["Lu Chen"])
        hits = row["occurrences"]
        self.assertEqual([x["locator"]["page"] for x in hits], [2, 3])
        self.assertEqual(hits[0]["marker"], "[19], [20]")
        self.assertEqual(len({x["evidence_key"] for x in hits}), 2)
        for hit in hits:
            self.assertIn(hit["excerpt"], clean_text(pages[hit["locator"]["page"]-1]))
            self.assertIn(hit["marker"], hit["excerpt"])
            self.assertEqual(hit["labels"], [])
        self.assertEqual(row["citation_context"]["status"], "grouped_attribution_ambiguous")

    def test_changed_number_and_range(self):
        text = "See [5]–[9] and [7].\nReferences\n[7] A. Test, A new method.\n[8] Other."
        ref, hits, _ = locate([text], "A new method", "p")
        self.assertEqual(ref["marker"], "[7]")
        self.assertEqual([h["marker"] for h in hits], ["[5]–[9]", "[7]"])

    def test_bibliography_only(self):
        self.assertEqual(locate(["Only [12].\nReferences\n[2] My title"], "My title", "p")[2],
                         "citation_not_located")

    def test_author_year_and_grouped_citations(self):
        body = ("Park et al. (2021) introduced this method. See (Park et al., 2021; Yu et al., 2022). "
                "Follow (Park et al. 2021, 2023). See Park et al. (2021) and Park et al. (2022).")
        refs = "References\nMin Park, Lin Gu, and Sam Liu.\n2021. A new meth-\nod. In ACL."
        ref, hits, status = locate([body, refs], "A new method", "p")
        self.assertEqual(ref["locator"]["page"], 2)
        self.assertEqual(ref["marker"], "Park et al. 2021")
        self.assertEqual(status, "not_checked")
        self.assertEqual([hit["attribution_status"] for hit in hits],
                         ["pending_review"] + ["grouped_attribution_ambiguous"] * 3)
        for hit in hits:
            self.assertTrue(body.startswith(hit["marker"], hit["locator"]["offset"]))
            self.assertIn(hit["marker"], hit["excerpt"])

    def test_author_year_requires_unambiguous_marker_and_body_hit(self):
        refs = "\nReferences\nMin Park, Lin Gu, and Sam Liu. 2021. A new method."
        self.assertEqual(locate(["Park et al. (2021a)." + refs], "A new method", "p")[2],
                         "citation_not_located")
        refs += "\nJin Park, Lin Gu, and Mei Chi. 2021. A different title."
        self.assertEqual(locate(["Park et al. (2021)." + refs], "A new method", "p")[2],
                         "reference_not_matched")

    def test_abbreviated_years_match_only_listed_suffixes(self):
        body = "See (Chen et al., 2018a,b, 2019) and (Chen et al. 2018c,b)."
        refs = "References\nChen, L.; Tan, B.; Long, S.; and Yu, K. 2018b. My title."
        _, hits, status = locate([body, refs], "My title", "p")
        self.assertEqual([hit["marker"] for hit in hits],
                         ["Chen et al., 2018a,b", "Chen et al. 2018c,b"])
        self.assertEqual(status, "grouped_attribution_ambiguous")
        self.assertEqual(locate([body, refs.replace("2018b", "2018d")], "My title", "p")[2],
                         "citation_not_located")

    def test_initials_with_parenthesized_year(self):
        refs = "Bibliography\nChen, L., Tan, B., Long, S., and Yu, K. (2018). My title."
        ref, hits, _ = locate(["Chen et al. (2018) used graphs.", refs], "My title", "p")
        self.assertEqual(ref["marker"], "Chen et al. 2018")
        self.assertEqual(hits[0]["marker"], "Chen et al. (2018)")

    def test_no_reference(self):
        self.assertEqual(locate(["Body [6]."], "Unknown", "p")[2], "reference_not_matched")

    def test_missing_or_unreadable_pdf(self):
        pair, = load_pairs(PILOT)
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(analyze(pair, folder, None, True)["fulltext"]["status"], "unavailable")
            (Path(folder) / "W2946824041.pdf").write_bytes(b"%PDF-1.4\n%%EOF")
            self.assertEqual(analyze(pair, folder, None, True)["fulltext"]["status"], "unreadable")

    def test_handoff(self):
        detail = {"citing_work_id": "W2", "title": "Paper"}
        group = {"target_work_id": "W1", "target_title": "Original",
                 "candidates": [{"citing_work_id": "W4"}],
                 "important_scholar_citations": [detail],
                 "fulltext_handoff": [detail, {"citing_work_id": "https://openalex.org/W2"}]}
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "input.json"
            src.write_text(json.dumps([group, dict(group, target_work_id="W3")]), encoding="utf8")
            rows = list(load_pairs(src))
            self.assertEqual(len(rows), 2)
            self.assertEqual([r["paper"]["title"] for r in rows], ["Paper", "Paper"])
            self.assertNotEqual(rows[0]["target_work_id"], rows[1]["target_work_id"])


if __name__ == "__main__":
    unittest.main()
