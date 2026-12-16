"""离线预检、标注页隔离和 DSH 配置测试。"""
import asyncio
import json
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from integrations import fulltext_preflight as pre
from integrations.fulltext_demo import run_demo


class TestPreflight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name)
        cls.demo = cls.base / "demo"
        cls.output = cls.base / "prepared"
        run_demo(cls.demo)
        cls.tools = asyncio.run(pre.probe_mcp())
        cls.flags = {"node_ok": True, "npm_found": True, "node_version": "v24.21.0",
                     **pre.credential_flags({}, {})}
        cls.summary = pre.generate(cls.output, cls.demo, cls.tools, cls.flags)

    def test_registration_and_conditions(self):
        self.assertEqual(self.tools["fulltext"], 7)
        self.assertEqual(self.tools["labels"], 6)
        self.assertEqual(len(self.tools["conditions"]), 3)
        with self.assertRaises(ValueError):
            pre.check_tools(pre.REVIEW_TOOLS)

    def test_smoke_budget(self):
        config = pre.load(self.output / "smoke.json")
        self.assertEqual([config[k] for k in ("representative_limit", "citation_limit",
                                               "min_citation_candidates")], [1, 1, 1])
        self.assertEqual(config["citation_screening"]["honor_verification_limit"], 0)
        original = {**config, "representative_limit": 10, "api_key": "private-test-value"}
        original["hints"]["token"] = "private-test-value"
        clean = pre.smoke_config(original)
        self.assertNotIn("private-test-value", str(clean))
        self.assertEqual(original["representative_limit"], 10)

    def test_presence_only(self):
        env = {"DEEPSEEK_API_KEY": "private-test-value"}
        file = {"OPENALEX_API_KEY": "another-private-value"}
        flags = pre.credential_flags(env, file)
        self.assertEqual(flags, {"deepseek_env": True, "openalex_env_or_file": True})
        self.assertNotIn("private", json.dumps(flags))
        self.assertFalse(pre.credential_flags({"OPENALEX_API_KEY": ""}, file)["openalex_env_or_file"])
        self.assertFalse(pre.credential_flags({}, env)["deepseek_env"])

    def test_pilot_only(self):
        self.assertEqual(self.summary["formal_cases"], 0)
        self.assertFalse(self.summary["dsh_started"])
        self.assertEqual(self.summary["model_calls"], 0)
        self.assertEqual(self.summary["missing_local_settings"], ["deepseek_env", "openalex_env_or_file"])
        for name in ("cases.jsonl", "annotations_A.jsonl", "annotations_B.jsonl", "adjudicated.jsonl"):
            self.assertFalse(list(self.output.rglob(name)))

    def test_blind_pages(self):
        for person in "AB":
            folder = self.output / "practice"
            page = (folder / f"practice_{person}.html").read_text(encoding="utf-8")
            data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>',
                                        page, re.S)[1])
            self.assertEqual(data["person"], person)
            case, = data["cases"]
            self.assertEqual(case["source_kind"], "pilot")
            self.assertTrue(case["case_id"].startswith("PILOT-"))
            self.assertFalse({"labels", "classification", "occurrences", "decision_trace",
                              "citation_context"}.intersection(case))
            self.assertIn("practice_annotations_", page)
            self.assertIn('source_kind:"pilot",is_pilot:true', page)
            pdf = folder / case["fulltext"]["local_file"]
            self.assertEqual(sha256(pdf.read_bytes()).hexdigest(), case["fulltext"]["sha256"])

    def test_unexpanded_context(self):
        meta = pre.load(self.output / "pilot_context.json")
        context = meta["initial_context"]
        self.assertEqual(meta["initial_context_sha256"], sha256(context.encode()).hexdigest())
        passages = json.loads(context)["passages"]
        self.assertEqual(sorted(p["page"] for p in passages), [2, 3])
        for p in passages:
            self.assertIn(p["excerpt"], p["context"])
            self.assertLessEqual(len(p["context"]) - len(p["excerpt"]), 560)
            self.assertEqual(set(p), {"page", "marker", "context", "excerpt"})

    def test_no_overwrite(self):
        with self.assertRaises(ValueError):
            pre.generate(self.output, self.demo, self.tools, self.flags)

    def test_practice_rejects_wrong_pdf(self):
        case, context, _ = pre.sample_material(self.demo)
        wrong = self.base / "wrong.pdf"
        wrong.write_bytes(b"not the source")
        with self.assertRaises(ValueError):
            pre.write_practice(self.base / "mismatch", case, context, wrong)


if __name__ == "__main__":
    unittest.main()
