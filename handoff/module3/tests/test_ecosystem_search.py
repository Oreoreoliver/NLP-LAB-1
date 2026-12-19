"""所有网络场景均为模拟。联合验证 6.1 输入与 6.2 证据归档。"""
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from handoff.module3 import ecosystem_search as app
from handoff.module3 import ecosystem_sources as api

TITLE = "Example Graph Dialogue"
RID = "b" * 32


def encoded(obj):
    return json.dumps(obj).encode()


def fake(url):
    path = urlsplit(url).path
    if path == "/search/repositories":
        return encoded({"items": [{"full_name": "team/graph"}, {"full_name": "TEAM/Graph"},
                                  {"full_name": "fork/graph", "fork": True}]})
    if path == "/api/models":
        return encoded([{"id": "team/graph", "sha": "a" * 40}])
    if path == "/api/datasets":
        return encoded([{"id": "team/graph"}])
    if path == "/repos/team/graph/readme":
        body = ("# Intro\nImplementation of " + TITLE + "\n<script>alert(1)</script>").encode()
        return encoded({"encoding": "base64", "content": b64encode(body).decode(),
                        "html_url": "https://github.com/team/graph/blob/main/README.md"})
    if path == "/team/graph/raw/" + "a" * 40 + "/README.md":
        return ("Fine-tuned on " + TITLE + " <script>bad()</script>").encode()
    if path == "/datasets/team/graph/raw/main/README.md":
        return b"No exact title found."
    raise AssertionError(url)


class TestSearch(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "scan"
        self.selection = self.root / "selection.json"
        app.save(self.selection, {"status": "research_only", "run_id": RID, "works": {"W1": TITLE}})
        self.network = patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected HTTP"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def scan(self, fetch=fake):
        return app.run(self.out, online=True, selection=self.selection, target="W1", fetch=fetch)

    def test_offline_seed(self):
        summary = app.run(self.out)
        self.assertEqual(summary["signals"], {"listing": 2, "indirect": 1})
        self.assertEqual((summary["requests"], summary["formal_records"]), (0, 0))
        rows = list(app.eco.rows(self.out / "candidates.jsonl"))
        self.assertTrue(all(r["material"] == "saved_excerpt" for r in rows))
        self.assertTrue(all("first_line" not in h for r in rows for h in r["hits"]))
        self.assertFalse((self.out / "ecosystem_evidence.jsonl").exists())

    def test_all_providers_and_deduplication(self):
        result = self.scan()
        self.assertEqual(result["signals"], {"implementation": 1, "reuse": 1, "unlinked": 1})
        self.assertEqual((result["requests"], result["projects"], result["formal_records"]), (6, 3, 0))
        rows = list(app.eco.rows(self.out / "candidates.jsonl"))
        self.assertTrue(all(r["run_id"] == RID and r["review_status"] == "needs_review" for r in rows))
        self.assertTrue(rows[0]["source_url"].endswith("#L2"))
        self.assertIn("a" * 40, rows[1]["source_url"])
        for row in rows:
            raw = (self.out / "archive" / (row["sha256"] + ".bin")).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), row["sha256"])
            for hit in row["hits"]:
                self.assertIn(hit["excerpt"], raw.decode())
        page = (self.out / "review.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_title_spans_two_lines(self):
        hit = app.locate("Intro\n**Example Graph\nDialogue**\n", TITLE)[0]
        self.assertEqual((hit["first_line"], hit["last_line"]), (2, 3))
        self.assertIn("Graph\nDialogue", hit["excerpt"])
        self.assertFalse(app.locate("Example Graph Dialogues", TITLE))

    def test_no_automatic_adoption(self):
        for cue, expected in (("We do not implement ", "mention"),
                              ("Deployed ", "application"), ("See ", "mention")):
            self.assertEqual(app.locate(cue + TITLE, TITLE)[0]["signal"], expected)

    def test_rate_limit_and_other_provider(self):
        def limited(url):
            if url.startswith(api.HF + "/api/models?"):
                raise ValueError("HTTP 429")
            self.assertNotIn("/api/datasets", url)
            return fake(url)
        result = self.scan(limited)
        self.assertEqual((result["status"], result["errors"], result["requests"]), ("partial", 2, 3))
        self.assertEqual(result["signals"], {"implementation": 1})
        self.assertIn("skipped", (self.out / "requests.jsonl").read_text(encoding="utf-8"))

    def test_public_readme_when_content_api_is_limited(self):
        def limited(url):
            if "/search/repositories" in url:
                return encoded({"items": [{"full_name": "team/graph", "default_branch": "master"}]})
            if url.endswith("/repos/team/graph/readme"):
                raise ValueError("HTTP 403")
            if url == "https://raw.githubusercontent.com/team/graph/master/README.md":
                return TITLE.encode()
            return fake(url)
        self.assertEqual(self.scan(limited)["errors"], 0)
        row = next(iter(app.eco.rows(self.out / "candidates.jsonl")))
        self.assertEqual(row["source_url"], "https://github.com/team/graph/blob/master/README.md#L1")
        self.assertEqual(row["evidence_excerpt"], TITLE)

    def test_failure_is_not_no_results(self):
        result = self.scan(lambda url: b"not JSON")
        self.assertEqual((result["status"], result["errors"]), ("failed", 3))

    def test_missing_card(self):
        def missing(url):
            if "/raw/" in url:
                raise ValueError("HTTP 404")
            return fake(url)
        result = self.scan(missing)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["signals"]["failed"], 2)

    def test_empty_search_is_complete(self):
        result = self.scan(lambda url: b'{"items":[]}' if "github" in url else b"[]")
        self.assertEqual((result["status"], result["projects"], result["errors"]), ("complete", 0, 0))

    def test_refuse_nonselected_or_mixed_input(self):
        with self.assertRaises(ValueError):
            app.run(self.out, online=True, selection=self.selection, target="W2", fetch=fake)
        with self.assertRaises(ValueError):
            app.run(self.out, selection=self.selection, target="W1")
        self.assertFalse(self.out.exists())

    def test_paths_and_hosts(self):
        for value in ("../../temp", "../x", "abc/http:bad", "team/a?ref=bad"):
            with self.assertRaises(ValueError):
                api.resource("github", value)
        with self.assertRaises(ValueError):
            api.get_bytes("https://api.github.com.example.org/readme")
        with self.assertRaises(ValueError):
            api.seed_project({"source_url": "https://github.com/org/repo/blob/main/README.md",
                              "resource_url": "https://github.com/other/repo"})

    def test_transport_limit_and_redirect(self):
        with patch.object(api.requests, "Session") as factory:
            session = factory.return_value.__enter__.return_value
            response = MagicMock()
            session.get.return_value.__enter__.return_value = response
            response.status_code = 302
            with self.assertRaisesRegex(ValueError, "302"):
                api.get_bytes(api.HF + "/api/models")
            self.assertFalse(session.get.call_args.kwargs["allow_redirects"])
            self.assertFalse(session.trust_env)
            response.status_code = 200
            response.iter_content.return_value = [b"z" * (api.MAX_BYTES + 1)]
            with self.assertRaisesRegex(ValueError, "MiB"):
                api.get_bytes(api.GH + "/search/repositories")

    def test_pilot_linked_model_does_not_inherit_citation(self):
        def known(url):
            if "/search/repositories" in url:
                return b'{"items":[]}'
            if "/api/" in url:
                return b'[]'
            if "/contents/" in url:
                return encoded({"encoding": "base64", "content": b64encode(b"other work").decode(),
                                "path": urlsplit(url).path.split("/contents/")[1]})
            if "/ConvLab/ddpt-policy-sgd/raw/main/README.md" in url:
                return b"# DDPT"
            raise AssertionError(url)
        summary = app.run(self.out, online=True, fetch=known)
        self.assertEqual(summary["projects"], 4)
        linked = [r for r in app.eco.rows(self.out / "candidates.jsonl") if r["origin"] == "linked_model"]
        self.assertEqual(len(linked), 1)
        self.assertEqual(linked[0]["signal"], "unlinked")
        self.assertNotIn("citing_work_id", linked[0])

    def test_no_overwrite(self):
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            self.scan()

    def test_pinned_seed_document(self):
        info, projects = app.scope(None, None)
        project = projects[0]
        def pinned(url):
            self.assertIn("/contents/README.md?ref=" + project["revision"], url)
            return encoded({"encoding": "base64", "content": b64encode(info["target_title"].encode()).decode(),
                            "path": "README.md"})
        item = app.inspect(project, info, api.Sources(self.root, pinned), True)
        self.assertEqual(item["signal"], "listing")
        self.assertIn(project["revision"], item["source_url"])


if __name__ == "__main__":
    unittest.main()
