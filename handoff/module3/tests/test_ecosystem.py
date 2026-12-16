"""离线验证生态调查和模块四的交接。"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from handoff.module3 import ecosystem as eco


class TestEcosystem(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "output"
        self.group = eco.load(eco.PILOT)
        self.listings = list(eco.rows(eco.LISTINGS))
        self.leads = list(eco.rows(eco.LEADS))

    def test_separate_leads(self):
        good, waiting = eco.collect(self.group, self.listings, self.leads)
        self.assertEqual((len(good), len(waiting)), (2, 1))
        self.assertTrue(all(r["evidence_type"] == "listing" for r in good))
        self.assertEqual(waiting[0]["review_status"], "needs_review")

    def test_no_double_count(self):
        first = self.listings[0]
        other = dict(first, resource_url=first["resource_url"] + "/tree/master")
        good, _ = eco.collect(self.group, [first, other], [])
        self.assertEqual(len(good), 1)
        with self.assertRaises(ValueError):
            eco.collect(self.group, [first, dict(other, connection_basis="其他材料")], [])

    def test_wrong_scope_or_invalid_fields(self):
        for change in ({"target_work_id": "W1"}, {"target_title": "other"},
                       {"source_kind": "formal"}, {"run_id": "a" * 32},
                       {"evidence_excerpt": "wrong"}, {"source_url": "javascript:void(0)"},
                       {"resource_url": "https://name@example.org"}, {"checked_at": "2026-02-30"},
                       {"external_user_or_project": ""}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                eco.collect(self.group, [{**self.listings[0], **change}], [])

    def test_lead_cannot_be_promoted(self):
        with self.assertRaises(ValueError):
            eco.collect(self.group, self.leads, [])
        for change in ({"citing_work_id": "W1"}, {"citing_title": "different"},
                       {"review_status": "accepted"}, {"gap": ""}, {"model_url": "file:///test"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                eco.collect(self.group, [], [{**self.leads[0], **change}])

    def test_no_successful_demo(self):
        (self.root / "failed").mkdir()
        with self.assertRaisesRegex(ValueError, "未找到"):
            eco.latest_demo(self.root)

    def test_selection_without_pilot(self):
        run = self.root / ("a" * 32)
        (run / "result").mkdir(parents=True)
        eco.save(run / "status.json", {"status": "complete"})
        eco.save(run / "result/04_selected_works.json", {"works": [
            {"openalex_id": "https://openalex.org/W10", "title": "A <script>B</script>"},
            {"openalex_id": "W20", "title": "Second"}]})
        self.assertEqual(eco.selected_queue(run, self.output), 2)
        page = (self.output / "research_queue.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", page)
        self.assertNotIn("ConvLab", page)
        self.assertFalse((self.output / "ecosystem_evidence.jsonl").exists())
        with self.assertRaises(FileExistsError):
            eco.selected_queue(run, self.output)
        eco.save(run / "status.json", {"status": "complete", "source_kind": "pilot"})
        with self.assertRaises(ValueError):
            eco.selected_queue(run, self.root / "invalid")

    def test_report_from_fresh_demo(self):
        from integrations.fulltext_demo import run_demo
        demo = self.root / "demo"
        run_demo(demo)
        source = demo / "module3/citation_evidence.jsonl"
        before = source.read_bytes()
        with patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected HTTP")):
            summary = eco.run_pilot(demo, self.output)
        self.assertEqual(before, source.read_bytes())
        self.assertEqual((summary["formal_records"], summary["pdf_matches"]), (0, 2))
        report = eco.load(self.output / "report/evidence.json")
        self.assertEqual(len(report["ecosystem"]), 2)
        self.assertTrue(all(item["pilot_preview"] for item in report["ecosystem"]))
        self.assertNotIn("ConvLab", str(report["ecosystem"]))
        with self.assertRaisesRegex(ValueError, "已存在"):
            eco.run_pilot(demo, self.output)


if __name__ == "__main__":
    unittest.main()
