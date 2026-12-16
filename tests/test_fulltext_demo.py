"""运行一次联合服务，复用同一份临时报告检查异常分支。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from integrations.fulltext_demo import load, save, run_demo, verify


class TestFulltextDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.output = Path(tmp.name) / "pilot"
        cls.result = run_demo(cls.output)

    def test_combined_pilot(self):
        result = self.result
        self.assertEqual((result["mcp_calls"], result["model_calls"]), (10, 0))
        self.assertEqual((result["pdf_matches"], result["needs_review"]), (2, 2))
        self.assertEqual((result["accepted"], result["formal_pairs"]), (0, 0))
        self.assertEqual(load(self.output / "acceptance.json"), result)
        self.assertEqual(load(self.output / "session.json")["calls"][0], "get_retrieval_summary")

    def test_no_overwrite(self):
        with self.assertRaises(FileExistsError):
            run_demo(self.output)
        self.assertEqual(load(self.output / "acceptance.json"), self.result)

    def test_pilot_counted_as_formal(self):
        path = self.output / "report/coverage.json"
        self.addCleanup(path.write_bytes, path.read_bytes())
        coverage = load(path)
        coverage["fulltext_attempted"]["denominator"] = 1
        save(path, coverage)
        with self.assertRaisesRegex(ValueError, "混入正式统计"):
            verify(self.output)

    def test_missing_decisions(self):
        path = self.output / "report/decision_trace.jsonl"
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "决策不一致"):
            verify(self.output)

    def test_broken_page_link(self):
        path = self.output / "report/report.html"
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(path.read_bytes().replace(b"#page=2", b"#page=1"))
        with self.assertRaisesRegex(ValueError, "原文页链接"):
            verify(self.output)

