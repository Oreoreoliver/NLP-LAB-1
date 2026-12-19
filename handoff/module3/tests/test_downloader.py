"""网络响应由本地样例模拟。整套测试不发送 HTTP 请求。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from handoff.module3 import downloader, pipeline
from handoff.module3.input_loader import load_pairs
from handoff.module3.main import PILOT, pilot_scholar_id

ARXIV = "https://arxiv.org/pdf/1905.11259"
ACL = "https://aclanthology.org/P19-1001.pdf"


class Response:
    def __init__(self, body=b"", code=200, **headers):
        self.body, self.status_code, self.headers = body, code, headers

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, chunk_size):
        for start in range(0, len(self.body), chunk_size):
            yield self.body[start:start + chunk_size]


class TestDownloader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pdf = next(PILOT.parent.glob("*1905.11259*.pdf")).read_bytes()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.cache = self.folder / "cache"
        self.client = downloader.PdfDownloader(self.cache)
        self.pair, = load_pairs(PILOT)
        network = patch.object(downloader.requests, "get")
        self.get = network.start()
        self.addCleanup(network.stop)

    def analyze(self, folder=None):
        return pipeline.analyze_pair(self.pair, folder or self.folder, pilot_scholar_id(),
                                     True, self.client)

    def test_local_first(self):
        row, directory = self.analyze(PILOT.parent)
        self.assertEqual(row["fulltext"]["source"], "local")
        self.assertEqual(directory, PILOT.parent)
        self.get.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_default_stays_offline(self):
        row, _ = pipeline.analyze_pair(self.pair, self.folder, None, True)
        self.assertEqual(row["fulltext"]["status"], "unavailable")
        self.get.assert_not_called()

    def test_normalize_and_deduplicate(self):
        locations = [{"landing_page_url": "http://arxiv.org/abs/1905.11259"},
                     {"pdf_url": ARXIV + ".pdf"}, {"pdf_url": ACL, "is_oa": False},
                     {"landing_page_url": "https://openreview.net/forum?id=abc-7&token=x"}]
        self.assertEqual([u for u, _ in downloader.candidates({"locations": locations})],
                         [ARXIV, "https://openreview.net/pdf?id=abc-7"])
        self.assertEqual(downloader.public_url(ACL[:-4] + "/"), ACL)

    def test_publisher_pdf_links(self):
        pdf = "https://mdpi-res.com/d_attachment/applsci/applsci-12-00369/article_deploy/applsci-12-00369.pdf"
        self.assertEqual(downloader.public_url("https://www.mdpi.com/2076-3417/12/1/369/pdf?version=1"), pdf)
        self.assertEqual(downloader.public_url(pdf), pdf)
        self.assertIsNone(downloader.public_url("https://www.mdpi.com/1234-5678/12/1/369/pdf"))
        vldb = "https://www.vldb.org/pvldb/vol17/p2750-fan.pdf"
        self.assertEqual(downloader.public_url(vldb), vldb)

    def test_unsupported_links_do_not_send_requests(self):
        self.pair["paper"]["locations"] = [
            {"pdf_url": url} for url in ["file:///bad.pdf", "https://arxiv.org.example.org/a.pdf",
                                         "https://user@arxiv.org/pdf/1905.11259", "http://127.0.0.1/a.pdf"]]
        row, _ = self.analyze()
        self.assertEqual(row["fulltext"]["status"], "unavailable")
        self.get.assert_not_called()

    def test_redirect_checked_before_request(self):
        self.get.return_value = Response(code=302, Location="https://unknown.example/test.pdf")
        path, source = self.client.fetch(self.pair)
        self.assertIsNone(path)
        self.assertIn("跳转", source["attempts"][0]["error"])
        self.assertFalse(self.get.call_args.kwargs["allow_redirects"])
        self.get.assert_called_once()

    def test_html_then_valid_pdf_and_cache_hit(self):
        self.pair["paper"]["locations"].insert(0, {"pdf_url": ACL})
        self.get.side_effect = [Response(b"<html>Not a paper</html>"), Response(self.pdf)]
        row, directory = self.analyze()
        info = row["fulltext"]
        self.assertEqual(info["source"], "download")
        self.assertEqual(info["final_url"], ARXIV)
        self.assertIn("文件头", info["attempts"][0]["error"])
        self.assertEqual([h["locator"]["page"] for h in row["occurrences"]], [2, 3])
        self.assertEqual((directory / info["local_file"]).read_bytes(), self.pdf)
        self.client = downloader.PdfDownloader(self.cache)
        cached, _ = self.analyze()
        self.assertEqual(cached["fulltext"]["source"], "cache")
        self.assertEqual(cached["fulltext"]["sha256"], info["sha256"])
        self.assertEqual(self.get.call_count, 2)

    def test_cache_corruption_is_repaired(self):
        self.get.return_value = Response(self.pdf)
        pdf, _ = self.client.fetch(self.pair)
        pdf.write_bytes(b"corrupt")
        restored, meta = downloader.PdfDownloader(self.cache).fetch(self.pair)
        self.assertEqual(restored.read_bytes(), self.pdf)
        self.assertEqual(meta["attempts"][0]["source"], "cache")
        self.assertEqual(self.get.call_count, 2)

    def test_bad_local_file_is_never_overwritten(self):
        local = self.folder / "W2946824041.pdf"
        local.write_bytes(b"broken")
        self.get.return_value = Response(self.pdf)
        row, directory = self.analyze()
        self.assertEqual(row["fulltext"]["status"], "parsed")
        self.assertIn("local_error", row["fulltext"])
        self.assertNotEqual(directory, local.parent)
        self.assertEqual(local.read_bytes(), b"broken")

    def test_stream_limit_without_content_length(self):
        self.get.return_value = Response(b"%PDF-" + b"x" * 20)
        with patch.object(downloader, "MAX_BYTES", 10):
            path, source = self.client.fetch(self.pair)
        self.assertIsNone(path)
        self.assertIn("超过", source["attempts"][0]["error"])
        self.assertFalse(list(self.cache.rglob("*.pdf")))

    def test_pdf_header_alone_does_not_pass(self):
        self.get.return_value = Response(b"%PDF-1.4\nbroken\n")
        path, info = self.client.fetch(self.pair)
        self.assertIsNone(path)
        self.assertIn("损坏", info["attempts"][0]["error"])
        self.assertFalse(list(self.cache.rglob("source.json")))

    def test_timeout_and_http_error(self):
        self.pair["paper"]["locations"].append({"pdf_url": ACL})
        self.get.side_effect = [downloader.requests.Timeout("sensitive-query"), Response(code=404)]
        row, _ = self.analyze()
        self.assertEqual(row["fulltext"]["status"], "unavailable")
        self.assertEqual([a["error"] for a in row["fulltext"]["attempts"]], ["Timeout", "HTTP 404"])
        self.assertNotIn("sensitive-query", json.dumps(row))

    def test_wrong_arxiv_version_is_rejected(self):
        self.pair["paper"]["locations"] = [{"pdf_url": ARXIV + "v99"}]
        self.get.return_value = Response(self.pdf)
        path, info = self.client.fetch(self.pair)
        self.assertIsNone(path)
        self.assertIn("不一致", info["attempts"][0]["error"])

    def test_pipeline_copies_downloaded_pdf_into_report_run(self):
        self.get.return_value = Response(self.pdf)
        dest = self.folder / "output"
        argv = ["pipeline", "--download", "--pdf-dir", str(self.folder),
                "--cache-dir", str(self.cache), "--output-dir", str(dest)]
        with patch("sys.argv", argv), patch("builtins.print"):
            pipeline.main()
        row = json.loads((dest / "module3/citation_evidence.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(row["fulltext"]["source"], "download")
        self.assertEqual(row["source_kind"], "pilot")
        self.assertEqual((dest / "module3" / row["fulltext"]["local_file"]).read_bytes(), self.pdf)
        self.assertEqual(len((dest / "module3/contexts.jsonl").read_text(encoding="utf-8").splitlines()), 2)
        self.assertTrue((dest / "report/dashboard/index.html").exists())
