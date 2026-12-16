"""Stage 5.2 工具接口。使用仓库内置 PDF 和临时目录，不访问外网。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from handoff.module3 import fulltext_tools as ft
from handoff.module3.classify import prepare

TASK = "W2882101086-W2946824041"
FIRST = TASK + "-001"


class TestFulltextTools(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        net = patch("requests.sessions.Session.request", side_effect=AssertionError("意外联网"))
        self.network = net.start()
        self.addCleanup(net.stop)

    def make_run(self):
        run = self.root / "sample-run"
        result = run / "result"
        result.mkdir(parents=True)
        groups = [{"target_work_id": target, "target_title": "Title " + target,
                   "candidates": [{"citing_work_id": "W2", "title": "Follow-up",
                                   "authors": [{"id": "A9", "name": "Author"}]},
                                  {"citing_work_id": "W7"}],
                   "fulltext_handoff": [{"citing_work_id": "W2"}]}
                  for target in ["W1", "W3"]]
        relations = [{"target_work_id": "W1", "citing_work_id": "W2", "target_author_present": True,
                      "original_coauthor_present": False, "needs_version_check": True}]
        for file, data in [("01_identity", {"identity": {"openalex_id": "A9"}}),
                           ("05_citing_candidates", groups), ("11_citation_relations", relations)]:
            (result / (file + ".json")).write_text(json.dumps(data), encoding="utf-8")
        return run

    def test_list_never_opens_pdf_or_downloads(self):
        with patch.object(ft, "load_fulltext", side_effect=AssertionError("不应读取全文")):
            result = ft.FulltextTools(download=True, cache_dir=self.root).list_fulltext_tasks()
        self.assertTrue(result["pilot"])
        self.assertEqual(result["tasks"][0]["task_id"], TASK)
        self.assertIsNone(result["next_offset"])
        self.network.assert_not_called()

    def test_dsh_scope_and_pagination(self):
        tools = ft.FulltextTools(dsh_run=self.make_run())
        first = tools.list_fulltext_tasks(limit=1)
        self.assertEqual((first["total"], first["next_offset"]), (2, 1))
        self.assertTrue(first["tasks"][0]["needs_version_check"])
        second = tools.list_fulltext_tasks(offset=1)
        self.assertEqual(second["tasks"][0]["task_id"], "W3-W2")
        self.assertIsNone(second["tasks"][0]["needs_version_check"])
        self.assertIsNone(second["next_offset"])
        row = tools.locate_citation("W1-W2")
        self.assertEqual(row["run_id"], "sample-run")
        self.assertEqual(row["author_overlap"], ["Author"])
        with self.assertRaises(ValueError):
            tools.fetch_fulltext("W1-W7")

    def test_reject_mixed_inputs(self):
        run = self.make_run()
        for options in [{"input_path": ft.PILOT}, {"scholar_id": "A1"}]:
            with self.assertRaises(ValueError):
                ft.FulltextTools(dsh_run=run, **options)

    def test_empty_queue_does_not_expand_to_all_candidates(self):
        src = self.root / "input.json"
        src.write_text(json.dumps({"target_work_id": "W1", "target_title": "Original",
                                   "candidates": [{"citing_work_id": "W2"}],
                                   "fulltext_handoff": []}), encoding="utf-8")
        tools = ft.FulltextTools(src)
        self.assertEqual(tools.list_fulltext_tasks()["total"], 0)
        self.assertEqual(list(tools.iter_evidence()), [])

    def test_invalid_ranges_and_keys(self):
        tools = ft.FulltextTools()
        for offset, limit in [(-1, 5), (0, 0), (0, 101)]:
            with self.assertRaises(ValueError):
                tools.list_fulltext_tasks(offset, limit)
        for value in [-1, 2001, 0.5, True]:
            with self.assertRaises(ValueError):
                tools.read_citation_context(TASK, FIRST, radius=value)
        with self.assertRaisesRegex(ValueError, "不匹配"):
            tools.read_citation_context(TASK, "W1-W2-001")
        with self.assertRaisesRegex(ValueError, "没有指定"):
            tools.read_citation_context(TASK, TASK + "-999")

    def test_fetch_does_not_locate_or_expose_page_text(self):
        with patch.object(ft, "locate_in_text", side_effect=AssertionError("fetch 不进行定位")):
            result = ft.FulltextTools().fetch_fulltext(TASK)
        self.assertEqual(result["fulltext"]["page_count"], 14)
        self.assertEqual(result["fulltext"]["source"], "local")
        self.assertNotIn("pages", result)
        json.dumps(result)

    def test_missing_pdf_preserves_task(self):
        tools = ft.FulltextTools(pdf_dir=self.root)
        row = tools.locate_citation(TASK)
        self.assertEqual(row["fulltext"]["status"], "unavailable")
        self.assertEqual(row["occurrences"], [])
        with self.assertRaisesRegex(ValueError, "PDF"):
            tools.read_citation_context(TASK, FIRST)

    def test_verified_context_matches_classifier(self):
        tools = ft.FulltextTools()
        row = tools.locate_citation(TASK)
        self.assertEqual([h["locator"]["page"] for h in row["occurrences"]], [2, 3])
        self.assertEqual(row["reference_match"]["locator"]["page"], 13)
        expected = prepare([row], ft.PILOT.parent)[FIRST]
        actual = tools.read_citation_context(TASK, FIRST, expected_sha256=row["fulltext"]["sha256"])
        self.assertEqual(expected, {k: actual[k] for k in expected})
        self.assertTrue(actual["grouped"])
        self.assertEqual(row["occurrences"][0]["labels"], [])
        self.assertEqual(actual["source_kind"], "pilot")

    def test_context_expansion_stays_on_same_evidence(self):
        tools = ft.FulltextTools()
        narrow = tools.read_citation_context(TASK, FIRST, radius=0)
        wide = tools.read_citation_context(TASK, FIRST, radius=500)
        self.assertEqual(narrow["context"], narrow["excerpt"])
        self.assertIn(narrow["excerpt"], wide["context"])
        self.assertGreater(len(wide["context"]), len(narrow["context"]))
        self.assertEqual(narrow["sha256"], wide["sha256"])
        self.assertEqual(narrow["page"], wide["page"])

    def test_expected_digest_mismatch(self):
        with self.assertRaisesRegex(ValueError, "指纹"):
            ft.FulltextTools().read_citation_context(TASK, FIRST, expected_sha256="0" * 64)

    def test_changed_pdf_within_one_session(self):
        path = self.root / "W2946824041.pdf"
        path.write_bytes(next(ft.PILOT.parent.glob("*1905.11259*.pdf")).read_bytes())
        tools = ft.FulltextTools(pdf_dir=self.root)
        tools.fetch_fulltext(TASK)
        with path.open("ab") as stream:
            stream.write(b"\n% changed\n")
        with self.assertRaisesRegex(ValueError, "指纹"):
            tools.locate_citation(TASK)

    def test_batch_and_single_task_agree(self):
        tools = ft.FulltextTools()
        (batch, directory), = tools.iter_evidence()
        single = tools.locate_citation(TASK)
        self.assertEqual(directory, ft.PILOT.parent)
        for field in ("occurrences", "reference_match", "citation_context", "decision_trace", "author_overlap"):
            self.assertEqual(batch[field], single[field])
        self.assertEqual(batch["fulltext"]["sha256"], single["fulltext"]["sha256"])


if __name__ == "__main__":
    unittest.main()
