import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from main import PILOT, analyze
from citation_locator import locate
from input_loader import load_pairs
from pdf_parser import clean_text, parse_pdf


class TestModule3(unittest.TestCase):
    def test_real_pdf(self):
        pair, = load_pairs(PILOT)
        row = analyze(pair, PILOT.parent, "A5100605093", True)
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
