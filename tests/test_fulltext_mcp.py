"""合成临时检索轮次并使用真实 AgentGraph PDF。全程离线，不依赖 DeepSeek 密钥。"""
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.server.fastmcp import FastMCP
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from mcp.client.stdio import stdio_client

from handoff.module3.mcp_review import dispatch
from integrations.fulltext_mcp import REVIEW_TOOLS, create_server, register

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "handoff/pilot"
RID = "a" * 32
TASK = "W2882101086-W2946824041"


def put(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def fixture(test):
    tmp = TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    test.runs = Path(tmp.name)
    run = test.runs / RID
    test.run_dir = run
    result = run / "result"
    result.mkdir(parents=True)
    (run / "pdf").mkdir()
    put(run / "status.json", {"status": "complete"})
    put(result / "01_identity.json", {"identity": {"display_name": "Lu Chen", "openalex_id": "A5100605093"}})
    group = json.loads((PILOT / "openalex_retrieval.json").read_text(encoding="utf-8-sig"))
    group["fulltext_handoff"] = [{"citing_work_id": "W2946824041"}]
    put(result / "05_citing_candidates.json", [group])
    put(result / "04_selected_works.json", {"works": [
        {"openalex_id": group["target_work_id"], "title": group["target_title"]}]})
    shutil.copyfile(next(PILOT.glob("*1905.11259*.pdf")), run / "pdf/W2946824041.pdf")


def answer(context):
    return dict(task_id=TASK, evidence_key=context["evidence_key"], expected_sha256=context["sha256"],
                quote=context["excerpt"], attribution="uncertain", labels=[],
                reason="多篇论文共同列举，没有单独归因。", needs_followup=True)


class TestReview(unittest.TestCase):
    def setUp(self):
        fixture(self)
        net = patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected HTTP"))
        net.start()
        self.addCleanup(net.stop)

    def call(self, op, **kwargs):
        return dispatch(self.runs, RID, op, **kwargs)

    def context(self):
        result = self.call("locate", task_id=TASK)
        key = result["occurrences"][0]["evidence_key"]
        return self.call("read", task_id=TASK, evidence_key=key, radius=280)

    def test_unknown_run_and_task(self):
        with self.assertRaises(ValueError):
            dispatch(self.runs, "../other", "tasks", offset=0, limit=1)
        with self.assertRaises(ValueError):
            self.call("locate", task_id="W1-W2")

    def test_unfinished_retrieval(self):
        put(self.run_dir / "status.json", {"status": "review_needed"})
        with self.assertRaises(ValueError):
            self.call("tasks", offset=0, limit=1)

    def test_queue_changed(self):
        self.call("tasks", offset=0, limit=1)
        put(self.run_dir / "result/05_citing_candidates.json", [])
        with self.assertRaisesRegex(ValueError, "上游交接"):
            self.call("tasks", offset=0, limit=1)

    def test_unvisited_tasks_remain_partial(self):
        result = self.call("finish", reason="测试提前收尾")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["unprocessed_pairs"], 1)
        self.assertEqual(Path(result["evidence_path"]).read_bytes(), b"")

    def test_missing_pdf(self):
        (self.run_dir / "pdf/W2946824041.pdf").unlink()
        result = self.call("locate", task_id=TASK)
        self.assertEqual(result["fulltext"]["status"], "unavailable")
        self.assertEqual(self.call("finish", reason="无全文")["pairs_without_hits"], 1)

    def test_read_first(self):
        located = self.call("locate", task_id=TASK)
        args = answer({"evidence_key": located["occurrences"][0]["evidence_key"],
                       "sha256": located["fulltext"]["sha256"], "excerpt": "not a quote"})
        with self.assertRaisesRegex(ValueError, "先读取"):
            self.call("record", **args)

    def test_wrong_quote_and_fingerprint(self):
        args = answer(self.context())
        for changes in ({"quote": "fabricated [20]"}, {"expected_sha256": "0" * 64},
                        {"labels": ["made_up"]}, {"reason": " "}):
            with self.assertRaises(ValueError):
                self.call("record", **{**args, **changes})

    def test_archived_pdf_changed(self):
        args = answer(self.context())
        next((self.run_dir / "module3_mcp").glob("*.pdf")).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "指纹"):
            self.call("record", **args)

    def test_idempotent_and_no_overwrite(self):
        args = answer(self.context())
        first = self.call("record", **args)
        self.assertFalse(first["duplicate"])
        self.assertTrue(self.call("record", **args)["duplicate"])
        with self.assertRaisesRegex(ValueError, "禁止覆盖"):
            self.call("record", **{**args, "reason": "更换判读"})
        with self.assertRaisesRegex(ValueError, "禁止换版"):
            self.call("review", task_id=TASK, reason="切换版本", max_versions=1)

    def test_single_citation_can_be_accepted(self):
        # 独立的合成 PDF，覆盖可单独归因的场景。测试结果不会进入真实项目。
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 10 Tf 40 700 Td (We use the method in [1].) Tj 0 -20 Td "
                        b"(References) Tj 0 -20 Td ([1] Structured Dialogue Policy with Graph Neural Networks.) Tj ET")
        page[NameObject("/Contents")] = stream
        with (self.run_dir / "pdf/W2946824041.pdf").open("wb") as dest:
            writer.write(dest)
        args = answer(self.context())
        args.update(labels=["method_adoption"], attribution="supported",
                    reason="句中明确写明采用对应方法", needs_followup=False)
        result = self.call("record", **args)
        self.assertEqual(result["status"], "accepted")
        export = self.call("finish", reason="该测试只有一处引文")
        self.assertEqual((export["accepted"], export["status"]), (1, "complete"))

    def test_grouped_remains_ambiguous(self):
        args = answer(self.context())
        args.update(labels=["method_adoption"], attribution="supported", needs_followup=False)
        result = self.call("record", **args)
        self.assertEqual(result["labels"], [])
        self.assertEqual(result["status"], "needs_review")
        snapshot = self.call("finish", reason="仍缺另一处判读")
        self.assertEqual(snapshot["pending_occurrences"], 1)
        self.assertEqual(snapshot["status"], "partial")

    def test_review_invalidates_prior_read(self):
        args = answer(self.context())
        self.call("review", task_id=TASK, reason="合引需要扩读", max_versions=0)
        with self.assertRaisesRegex(ValueError, "先读取"):
            self.call("record", **args)
        with self.assertRaisesRegex(ValueError, "已执行"):
            self.call("review", task_id=TASK, reason="再次补查", max_versions=0)


class TestProtocol(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture(self)

    async def test_additive_registration(self):
        server = FastMCP("fixture")

        @server.tool()
        def existing_tool() -> str:
            return "ok"

        register(server, self.runs)
        self.assertEqual({t.name for t in await server.list_tools()}, REVIEW_TOOLS | {"existing_tool"})

    @unittest.skipUnless((ROOT / "scholar_profile_v2").is_dir(), "需要合并后的检索模块")
    async def test_combined_registration(self):
        names = {t.name for t in await create_server().list_tools()}
        self.assertTrue(REVIEW_TOOLS | {"resolve_identity", "finish_scholar_retrieval"} <= names)

    async def test_real_stdio_protocol(self):
        command = ("from integrations.fulltext_mcp import create_server; import sys; "
                   "create_server(standalone=True, runs=sys.argv[1]).run(transport='stdio')")
        params = StdioServerParameters(command=sys.executable, cwd=str(ROOT),
            args=["-B", "-u", "-c", command, str(self.runs)],
            env={"PYTHONUTF8": "1", "PYTHONPATH": os.environ.get("PYTHONPATH", "")})
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                self.assertEqual({t.name for t in (await session.list_tools()).tools}, REVIEW_TOOLS)

                async def invoke(name, **values):
                    result = await session.call_tool(name, {"run_id": RID, **values})
                    self.assertFalse(result.isError, str(result.content)[:350])
                    return result.structuredContent or json.loads(result.content[0].text)

                page = await invoke("list_fulltext_tasks")
                self.assertEqual(page["tasks"][0]["task_id"], TASK)
                fetch = await invoke("fetch_fulltext", task_id=TASK)
                self.assertEqual(fetch["fulltext"]["page_count"], 14)
                original = await invoke("locate_citation", task_id=TASK)
                self.assertEqual(len(original["occurrences"]), 2)
                review = await invoke("review_citation", task_id=TASK, reason="两处均为合引，核对扩展上下文")
                self.assertEqual(review["followup"]["stop_code"], "grouped_review")
                for hit in review["occurrences"]:
                    ctx = await invoke("read_citation_context", task_id=TASK,
                                       evidence_key=hit["evidence_key"], radius=800)
                    self.assertTrue(ctx["grouped"])
                    self.assertIn(ctx["page"], [2, 3])
                    saved = await invoke("record_citation_evidence", **answer(ctx))
                    self.assertEqual(saved["status"], "needs_review")
                export = await invoke("finish_fulltext_review", reason="两处合引均保留人工核验")
                self.assertEqual((export["status"], export["needs_review"]), ("review_needed", 2))
                folder = Path(export["export_dir"])
                calls = (folder / "tool_calls.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(calls), 9)
                row = json.loads((folder / "citation_evidence.jsonl").read_text(encoding="utf-8"))
                self.assertEqual(row["run_id"], RID)
                self.assertTrue((folder / row["fulltext"]["local_file"]).is_file())
                self.assertTrue(any(s["policy"] == "mcp_request" for s in row["decision_trace"]))
                self.assertEqual(len((folder / "followup_contexts.jsonl").read_text(encoding="utf-8").splitlines()), 2)

