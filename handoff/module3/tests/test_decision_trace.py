"""Stage 5.3 使用真实样例、局部 PDF 和合成队列，所有测试离线运行。"""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from handoff.module3 import decision_trace as dt
from handoff.module3 import pipeline
from handoff.module3.fulltext_tools import FulltextTools, PILOT
from handoff.module3.classifier import verify_source

TASK = "W2882101086-W2946824041"
PDF = next(PILOT.parent.glob("*1905.11259*.pdf"))
TITLE = json.loads(PILOT.read_text(encoding="utf-8-sig"))["target_title"]


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class TestDecisionTrace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "05_citing_candidates.json"
        net = patch("requests.sessions.Session.request", side_effect=AssertionError("意外联网"))
        self.network = net.start()
        self.addCleanup(net.stop)

    def queue(self, versions=(), locations=()):
        paper = {"citing_work_id": "W2", "title": "AgentGraph", "locations": locations,
                 "version_work_ids": ["W2", *versions]}
        self.src.write_text(json.dumps([{"target_work_id": "W1", "target_title": TITLE,
                                         "candidates": [paper], "fulltext_handoff": [paper]}]),
                            encoding="utf-8")
        return FulltextTools(self.src)

    def partial(self):
        with PDF.open("rb") as stream:
            writer = PdfWriter()
            writer.add_page(PdfReader(stream).pages[0])
            with (self.root / "W2.pdf").open("wb") as dest:
                writer.write(dest)

    def test_real_grouped_stops_without_inventing_labels(self):
        result = FulltextTools().review_citation(TASK)
        row = result["evidence"]
        self.assertEqual(row["followup"]["stop_code"], "grouped_review")
        self.assertEqual([t["code"] for t in row["decision_trace"]],
                         ["expand_context", "expand_context", "stop"])
        self.assertTrue(all(not h["labels"] for h in row["occurrences"]))
        for step in row["decision_trace"]:
            self.assertTrue(all(step[k] for k in ("trigger", "action", "reason", "result")))
            self.assertEqual(step["policy"], "rule_based_v1")
        self.assertEqual([c["page"] for c in result["followup_contexts"]], [2, 3])
        for item in result["followup_contexts"]:
            self.assertGreater(item["added_chars"], 0)
            self.assertIn(item["excerpt"], item["context"])
            self.assertTrue(item["grouped"])

    def test_missing_pdf_stops(self):
        row = self.queue().review_citation("W1-W2")["evidence"]
        self.assertEqual(row["followup"]["stop_code"], "missing_fulltext")
        self.assertEqual(row["followup"]["versions_checked"], 0)
        self.assertEqual(row["occurrences"], [])
        self.network.assert_not_called()

    def test_same_work_alternate_rescues_missing_file(self):
        shutil.copyfile(PDF, self.root / "W8.pdf")
        result = self.queue(["https://openalex.org/W8"]).review_citation("W1-W2")
        row = result["evidence"]
        self.assertEqual(row["fulltext"]["local_file"], "W8.pdf")
        self.assertEqual(row["citing_work_id"], "https://openalex.org/W2")
        self.assertEqual(row["decision_trace"][0]["code"], "switch_version")
        self.assertEqual(len(verify_source(row, self.root)), 2)

    def test_corrupt_alternative_does_not_abort_batch(self):
        (self.root / "W8.pdf").write_bytes(b"bad pdf")
        row = self.queue(["W8"]).review_citation("W1-W2")["evidence"]
        self.assertEqual(row["decision_trace"][0]["code"], "check_version")
        self.assertEqual(row["followup"]["stop_code"], "missing_fulltext")

    def test_possible_versions_only_do_not_authorize_switch(self):
        shutil.copyfile(PDF, self.root / "W8.pdf")
        hints = [{"target_work_id": "W1", "citing_work_id": "W2",
                  "possible_other_versions": ["W8"], "needs_version_check": True}]
        (self.root / "11_citation_relations.json").write_text(json.dumps(hints), encoding="utf-8")
        row = self.queue().review_citation("W1-W2")["evidence"]
        self.assertEqual(row["decision_trace"][0]["code"], "version_hint")
        self.assertEqual(row["followup"]["versions_checked"], 0)
        self.assertEqual(row["fulltext"]["status"], "unavailable")

    def test_budget_and_duplicate_pdf(self):
        self.partial()
        shutil.copyfile(self.root / "W2.pdf", self.root / "W7.pdf")
        shutil.copyfile(PDF, self.root / "W8.pdf")
        tools = self.queue(["W7", "W8"])
        row = tools.review_citation("W1-W2", max_versions=1)["evidence"]
        self.assertEqual(row["followup"]["versions_checked"], 1)
        self.assertEqual(row["followup"]["stop_code"], "reference_unmatched")
        self.assertIn("相同 PDF", row["decision_trace"][1]["result"])
        self.assertIn("上限", row["decision_trace"][-1]["reason"])
        limited = tools.review_citation("W1-W2", max_versions=0)["evidence"]
        self.assertEqual(limited["followup"]["versions_checked"], 0)
        for bad in [-1, True, 5]:
            with self.assertRaises(ValueError):
                tools.review_citation("W1-W2", max_versions=bad)

    def test_same_arxiv_family_and_no_baseline_changes(self):
        self.partial()
        initial = (self.root / "W2.pdf").read_bytes()
        shutil.copyfile(PDF, self.root / PDF.name)
        tools = self.queue(locations=[{"landing_page_url": "https://arxiv.org/abs/1905.11259"}])
        row = tools.review_citation("W1-W2")["evidence"]
        self.assertEqual(row["decision_trace"][0]["code"], "search_title")
        self.assertEqual(row["decision_trace"][1]["code"], "switch_version")
        self.assertEqual(row["fulltext"]["local_file"], PDF.name)
        self.assertEqual(row["followup"]["initial_sha256"], sha256(initial).hexdigest())
        self.assertEqual(tools.locate_citation("W1-W2")["occurrences"], [])
        self.assertEqual((self.root / "W2.pdf").read_bytes(), initial)

    def test_arxiv_version_mismatch_is_not_adopted(self):
        self.partial()
        shutil.copyfile(PDF, self.root / "1905.11259v99.pdf")
        tools = self.queue(locations=[{"pdf_url": "https://arxiv.org/pdf/1905.11259"}])
        row = tools.review_citation("W1-W2")["evidence"]
        self.assertEqual(row["fulltext"]["local_file"], "W2.pdf")
        self.assertIn("不一致", row["decision_trace"][1]["result"])

    def test_reference_only_title_probe_cannot_create_evidence(self):
        row = {"target_work_id": "W1", "target_title": TITLE, "citing_work_id": "W2",
               "source_kind": "offline", "decision_trace": [], "occurrences": [],
               "fulltext": {"status": "parsed", "sha256": "sample", "local_file": "W2.pdf"},
               "reference_match": {"status": "matched"}}
        pages = ["Introduction", "References\n[1] " + TITLE]
        with patch.object(dt, "parse_pdf", return_value=(pages, {"sha256": "sample"})):
            result, _, _ = dt.follow_up({"paper": {}, "citing_work_id": "W2"}, row, self.root, self.root)
        self.assertEqual(result["decision_trace"][0]["pages"], [])
        self.assertEqual(result["followup"]["stop_code"], "citation_not_located")
        self.assertEqual(result["occurrences"], [])

    def test_remote_alternate_uses_separate_cache(self):
        self.partial()
        self.queue(locations=[{"pdf_url": "https://arxiv.org/pdf/1905.11259"}])
        cache = self.root / "cache"
        tools = FulltextTools(self.src, download=True, cache_dir=cache)
        with patch.object(dt.PdfDownloader, "fetch", autospec=True,
                          return_value=(PDF, {"source": "download", "url": "https://arxiv.org/pdf/1905.11259",
                                             "sha256": sha256(PDF.read_bytes()).hexdigest()})) as fetch:
            result = tools.review_citation("W1-W2")
        self.assertTrue(fetch.call_args.args[0].cache_dir.is_relative_to(cache / "versions"))
        self.assertEqual(result["evidence"]["followup"]["versions_checked"], 1)
        self.assertEqual(len(result["followup_contexts"]), 2)

    def test_single_marker_does_not_trigger_expansion(self):
        row = {"target_work_id": "W1", "citing_work_id": "W2", "source_kind": "offline",
               "decision_trace": [], "occurrences": [{"attribution_status": "pending_review"}],
               "fulltext": {"status": "parsed", "sha256": "sample"}}
        result, _, contexts = dt.follow_up({}, row, self.root, self.root)
        self.assertEqual(result["followup"]["stop_code"], "ready_for_classification")
        self.assertEqual(contexts, [])
        self.assertEqual(row["decision_trace"], [])

    def test_dsh_identity_in_trace(self):
        self.queue()
        run = self.root / "test-run"
        result = run / "result"
        result.mkdir(parents=True)
        shutil.copyfile(self.src, result / self.src.name)
        (result / "01_identity.json").write_text('{"identity":{"openalex_id":"A1"}}', encoding="utf-8")
        row = FulltextTools(dsh_run=run).review_citation("W1-W2")["evidence"]
        self.assertEqual(row["decision_trace"][-1]["run_id"], "test-run")

    def test_pipeline_trace_and_baseline(self):
        for flag in (False, True):
            dest = self.root / str(flag)
            args = ["pipeline", "--output-dir", str(dest)] + (["--follow-up"] if flag else [])
            with patch("sys.argv", args), patch("builtins.print"):
                pipeline.main()
            folder = dest / "module3"
            row, = records(folder / "citation_evidence.jsonl")
            if flag:
                self.assertEqual(records(folder / "decision_trace.jsonl"), row["decision_trace"])
                self.assertEqual(records(dest / "report/decision_trace.jsonl"), row["decision_trace"])
                self.assertEqual(len(records(folder / "followup_contexts.jsonl")), 2)
                self.assertIn("停止本轮规则补查", (dest / "report/report.html").read_text(encoding="utf-8"))
            else:
                self.assertNotIn("followup", row)
                self.assertFalse((folder / "followup_contexts.jsonl").exists())
        self.assertEqual(records(self.root / "True/module3/contexts.jsonl"),
                         records(self.root / "False/module3/contexts.jsonl"))


if __name__ == "__main__":
    unittest.main()
