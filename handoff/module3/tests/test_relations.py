"""新版检索交接、旧数据兼容和报告回归测试。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from input_loader import load_pairs
from main import ROOT, analyze


class TestRelations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.source = self.folder / "05_citing_candidates.json"
        self.relations = self.folder / "11_citation_relations.json"
        paper = {"citing_work_id": "W2", "title": "Citing paper",
                 "authors": [{"id": "https://openalex.org/A9", "name": "Author"}]}
        self.group = {"target_work_id": "W1", "target_title": "Original", "candidates": [paper],
                      "fulltext_handoff": [{"citing_work_id": "W2"}]}
        self.source.write_text(json.dumps([self.group]), encoding="utf-8")
        self.relation = {"target_work_id": "https://openalex.org/W1", "citing_work_id": "w2",
                         "target_author_present": False, "original_coauthor_present": True,
                         "shared_author_identifiers": ["a9"], "needs_version_check": True,
                         "possible_other_versions": ["W10"]}

    def test_same_citer_different_target(self):
        self.source.write_text(json.dumps([self.group, dict(self.group, target_work_id="W3")]), encoding="utf-8")
        other = dict(self.relation, target_work_id="W3", original_coauthor_present=False,
                     needs_version_check=False, possible_other_versions=[], shared_author_identifiers=[])
        self.relations.write_text(json.dumps([other, self.relation]), encoding="utf-8-sig")
        first, second = [analyze(p, self.folder, "A1", False) for p in load_pairs(self.source)]
        self.assertEqual(first["author_overlap"], [])
        self.assertTrue(first["citation_relation"]["original_coauthor_present"])
        self.assertEqual(first["citation_relation"]["possible_other_versions"], ["W10"])
        self.assertFalse(second["citation_relation"]["original_coauthor_present"])
        self.assertFalse(second["citation_relation"]["needs_version_check"])
        self.assertEqual(second["fulltext"]["status"], "unavailable")

    def test_absent_or_unmatched_relations_keep_legacy_check(self):
        for records in (None, [dict(self.relation, target_work_id="W8")]):
            if records is not None:
                self.relations.write_text(json.dumps(records), encoding="utf-8")
            pair, = load_pairs(self.source)
            self.assertIsNone(pair["citation_relation"])
            self.assertEqual(analyze(pair, self.folder, "A9", False)["author_overlap"], ["Author"])

    def test_nonstandard_input_ignores_sibling_relations(self):
        source = self.source.rename(self.folder / "pilot.json")
        self.relations.write_text(json.dumps([self.relation]), encoding="utf-8")
        pair, = load_pairs(source)
        self.assertIsNone(pair["citation_relation"])

    def test_identity_match_without_display_name(self):
        relation = dict(self.relation, target_author_present=True, original_coauthor_present=False)
        self.relations.write_text(json.dumps([relation]), encoding="utf-8")
        pair, = load_pairs(self.source)
        row = analyze(pair, self.folder, "A123", False)
        self.assertTrue(row["citation_relation"]["target_author_present"])
        self.assertIsNone(row["author_overlap"])

    def test_invalid_and_conflicting_relations(self):
        for records in ([dict(self.relation, target_author_present="false")],
                        [self.relation, dict(self.relation, target_author_present=True)]):
            self.relations.write_text(json.dumps(records), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "11_citation_relations"):
                list(load_pairs(self.source))

    def test_standalone_pipeline_carries_coauthor_into_report(self):
        self.relations.write_text(json.dumps([self.relation]), encoding="utf-8")
        output = self.folder / "output"
        subprocess.run([sys.executable, "-B", "-m", "handoff.module3.pipeline", "--input",
                        str(self.source), "--output-dir", str(output)], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL, timeout=45)
        restored, = load_pairs(output / self.source.name)
        self.assertTrue(restored["citation_relation"]["original_coauthor_present"])
        report = output / "report"
        row = json.loads((report / "ledger.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(row["overlap_labels"], ["原作合作者"])
        self.assertEqual(row["citation_relations"][0]["shared_author_identifiers"], ["a9"])
        self.assertIn("有疑似版本关联待复核", (report / "report.html").read_text(encoding="utf-8"))
        dashboard = report / "dashboard/data/dashboard-data.js"
        self.assertIn("原作合作者", dashboard.read_text(encoding="utf-8"))
