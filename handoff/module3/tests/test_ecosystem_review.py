"""6.3 复核缓存、绑定选篇和模块四格式。外部请求均由离线样本替代。"""
import base64
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from handoff.module3 import ecosystem_review as review
from handoff.module4.build_report import _ecosystem_records

REV = "c" * 40


def encode(value):
    return json.dumps(value).encode()


def github_doc(text, path="README.md"):
    return encode({"path": path, "encoding": "base64",
                   "content": base64.b64encode(text.encode()).decode()})


def fake_scan(url):
    path = urlsplit(url).path
    if path == "/search/repositories":
        return b'{"items":[]}'
    if path in ("/api/models", "/api/datasets"):
        return b"[]"
    if "/contents/" in path:
        text = (review.load(review.eco.PILOT)["target_title"] if "ConvLab" not in path else
                next(review.eco.rows(review.eco.LEADS))["evidence_excerpt"])
        return github_doc(text, path.split("/contents/")[1])
    if "/raw/" in path:
        return b"DDPT"
    raise AssertionError(url)


def github(url):
    if url.endswith("/git/ref/heads/main"):
        return encode({"object": {"sha": REV, "type": "commit"}})
    if url.endswith("/contents/README.md?ref=" + REV):
        return github_doc("Training\nWe implemented the multi-label classification model based on the original "
                          "[Lgesql code base](https://github.com/X-LANCE/text2sql-lgesql) "
                          "(just replace the decoding part with a simple classification model).")
    raise AssertionError(url)


class TestReviewCases(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scan = self.root / "scan"
        self.output = self.root / "out"
        self.run_dir = self.root / ("a" * 32)
        self.record = review.case_record()
        net = patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected HTTP"))
        net.start()
        self.addCleanup(net.stop)

    def sample(self):
        review.search.run(self.scan, online=True, limit=2, fetch=fake_scan)

    def selection(self, key=None, scholar=None, doi=None):
        data = self.run_dir / "result"
        data.mkdir(parents=True, exist_ok=True)
        target = key or self.record["target_work_id"]
        review.save(self.run_dir / "status.json", {"status": "complete"})
        review.save(data / "01_identity.json", {"identity": {"display_name": "Lu Chen",
                    "openalex_id": scholar or self.record["identity_check"]["configured_id"]}})
        review.save(data / "04_selected_works.json", {"works": [{"openalex_id": target,
                    "title": self.record["target_title"], "doi": doi or self.record["doi"]}]})
        review.save(data / "05_citing_candidates.json", [{"target_work_id": target}])

    def test_different_paper_and_not_formal(self):
        self.sample()
        result = review.run_review(self.output, scan=self.scan)
        self.assertEqual((result["audited"], result["formal_records"]), (4, 0))
        self.assertNotEqual(result["case_target"], review.eco.wid(review.load(review.eco.PILOT)["target_work_id"]))
        self.assertFalse((self.output / "ecosystem_evidence.jsonl").exists())
        cases = _ecosystem_records(self.output / result["case_file"], None)
        self.assertTrue(cases[0]["exclusion_reason"])
        self.assertTrue((self.output / "case.html").is_file())

    def test_corrupt_blob(self):
        self.sample()
        first = next(review.eco.rows(self.scan / "requests.jsonl"))
        (self.scan / "archive" / (first["sha256"] + ".bin")).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            review.audit(self.scan)

    def test_modified_quote(self):
        self.sample()
        path = self.scan / "candidates.jsonl"
        rows = list(review.eco.rows(path))
        rows[0]["evidence_excerpt"] = "invented"
        review.lines(path, rows)
        with self.assertRaisesRegex(ValueError, "候选原文"):
            review.audit(self.scan)

    def test_offline_rejected(self):
        review.search.run(self.scan)
        with self.assertRaises(ValueError):
            review.audit(self.scan)

    def test_wrong_link(self):
        def wrong(url):
            return github(url) if "/git/ref/" in url else github_doc(
                "We implemented the multi-label classification model based on the original "
                "[Lgesql code base](https://github.com/other/other) "
                "(just replace the decoding part with a simple classification model).")
        with self.assertRaisesRegex(ValueError, "源码链接"):
            review.pin_case(self.record, self.root, wrong)

    def test_commit_is_not_formal_selection(self):
        self.sample()
        result = review.run_review(self.output, scan=self.scan, online=True, fetch=github)
        self.assertEqual((result["verification"], result["formal_records"]), ("commit_verified", 0))
        row = next(review.eco.rows(self.output / result["case_file"]))
        self.assertIn(REV + "/README.md#L2", row["source_url"])
        self.assertTrue((self.output / "archive" / (row["sha256"] + ".bin")).is_file())

    def test_wrong_work_scholar_or_doi(self):
        record = review.pin_case(self.record, self.root, github)
        for args in ({"key": "W1"}, {"scholar": "A1"}, {"doi": "10.1111/wrong"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.selection(**args)
                review.bind_to_run(record, self.run_dir)

    def test_no_promotion_of_saved_excerpt(self):
        self.selection()
        with self.assertRaises(ValueError):
            review.bind_to_run(self.record, self.run_dir)

    def test_formal_module4_contract(self):
        self.selection()
        result = review.run_review(self.output, online=True, dsh_run=self.run_dir, fetch=github)
        self.assertEqual((result["formal_records"], result["audited"]), (1, 0))
        accepted = _ecosystem_records(self.output / "ecosystem_evidence.jsonl", None)
        self.assertIsNone(accepted[0]["exclusion_reason"])
        self.assertEqual(accepted[0]["run_id"], self.run_dir.name)
        self.assertEqual(accepted[0]["target_work_id"], self.record["target_work_id"])

    def test_no_merge_or_overwrite(self):
        with self.assertRaises(ValueError):
            review.run_review(self.output, scan=self.scan, online=True, dsh_run=self.run_dir, fetch=github)
        self.output.mkdir()
        with self.assertRaises(ValueError):
            review.run_review(self.output, scan=self.scan)


if __name__ == "__main__":
    unittest.main()
