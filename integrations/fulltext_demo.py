"""离线回放一组 pilot，经联合 MCP 生成正文证据、报告和星图。"""
import argparse
import asyncio
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handoff.module3.classifier import check
from handoff.module3.input_loader import short_id
from handoff.module3.main import PILOT, pilot_scholar_id
from handoff.module3.mcp_review import load, save, lines, checked_pdf
from handoff.module4.build_report import build
from integrations.fulltext_mcp import ROOT, REVIEW_TOOLS

# 仅在独立子进程中重定向上游摘要的相对路径和两个模块的运行目录。
SERVER = """
from pathlib import Path
import sys
from integrations import dsh_mcp
from integrations.fulltext_mcp import create_server
dsh_mcp.ROOT = Path(sys.argv[1])
dsh_mcp.RUNS = dsh_mcp.ROOT / 'runs'
create_server().run(transport='stdio')
"""


def read_rows(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]


def stage_pilot(base):
    meta = load(PILOT.with_name("citation_context_pilot.json"))
    group = load(PILOT)
    check(short_id(meta["target_work_id"]) == short_id(group["target_work_id"]), "样例目标论文冲突")
    pdf = checked_pdf(PILOT.parent, meta["fulltext"])
    run = base / "runs" / uuid4().hex
    result = run / "result"
    result.mkdir(parents=True)
    (run / "pdf").mkdir()
    citing = short_id(meta["citing_work_id"])
    group["fulltext_handoff"] = [{"citing_work_id": citing}]
    save(run / "status.json", {"status": "complete", "source_kind": "pilot"})
    save(result / "01_identity.json", {"identity": {
        "display_name": "Lu Chen", "openalex_id": pilot_scholar_id()}})
    save(result / "04_selected_works.json", {"works": [
        {"openalex_id": group["target_work_id"], "title": group["target_title"]}]})
    save(result / "05_citing_candidates.json", [group])
    shutil.copyfile(pdf, run / "pdf" / (citing + ".pdf"))
    return run, meta


async def replay(base, run, meta):
    params = StdioServerParameters(command=sys.executable, cwd=str(ROOT),
        args=["-B", "-u", "-c", SERVER, str(base)], env={"PYTHONUTF8": "1"})
    calls = []
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            check(REVIEW_TOOLS | {"get_retrieval_summary", "finish_scholar_retrieval"} <= names,
                  "缺少联合 MCP 工具")

            async def call(name, **args):
                res = await session.call_tool(name, {"run_id": run.name, **args})
                check(not res.isError, f"{name} 失败 {str(res.content)[:450]}")
                data = res.structuredContent or json.loads(res.content[0].text)
                check(data["run_id"] == run.name, "工具返回了其他轮次")
                calls.append(name)
                return data

            upstream = await call("get_retrieval_summary")
            page = await call("list_fulltext_tasks")
            check(upstream["status"] == "complete" and len(upstream["representatives"]) == 1
                  and upstream["representatives"][0]["fulltext_handoff"] == page["total"] == 1,
                  "上游交接数量与模块三队列不一致")
            task = page["tasks"][0]["task_id"]
            check(task == short_id(meta["target_work_id"]) + "-" + short_id(meta["citing_work_id"]),
                  "论文对与样例不一致")
            info = (await call("fetch_fulltext", task_id=task))["fulltext"]
            check(info["sha256"] == meta["fulltext"]["sha256"], "样例 PDF 版本不一致")
            found = await call("locate_citation", task_id=task)
            hits = found["occurrences"]
            check(len(hits) == 2 and all(h["attribution_status"] == "grouped_attribution_ambiguous"
                                         for h in hits), "预期的两处合引发生变化，停止自动回放")
            review = await call("review_citation", task_id=task,
                                reason="样例中两处引文均为合引，扩读同页原文核对归属。")
            check(review["followup"]["stop_code"] == "grouped_review", "补查停止原因异常")
            for hit in review["occurrences"]:
                key = hit["evidence_key"]
                ctx = await call("read_citation_context", task_id=task, evidence_key=key, radius=800)
                check(ctx["grouped"] and ctx["sha256"] == info["sha256"], "合引或版本已变化")
                submission = await call("record_citation_evidence", task_id=task, evidence_key=key,
                    expected_sha256=ctx["sha256"], quote=ctx["excerpt"], attribution="uncertain",
                    labels=[], reason="离线样例保留合引歧义，需人工复核。", needs_followup=True)
                check(submission["status"] == "needs_review", "合引被错误确认")
            export = await call("finish_fulltext_review", reason="试跑结束，未确认单篇贡献。")
    source = Path(export["export_dir"]).resolve()
    check(source.parent == (run / "module3_mcp/exports").resolve(), "导出目录与试跑轮次不一致")
    return source, {"tools": sorted(names), "calls": calls, "upstream": upstream}


def publish_pilot(source, meta, session, output):
    """原始快照只在临时目录存在。持久化前为证据及其内部决策统一标记试跑。"""
    folder = output / "module3"
    folder.mkdir()
    summary = load(source / "summary.json")
    rid = summary["run_id"]
    check(rid == session["upstream"]["run_id"], "快照与上游轮次不一致")
    tag = {"source_kind": "pilot", "pilot_id": meta["pilot_id"], "driver": "offline_replay"}
    save(folder / "summary.json", {**summary, **tag})
    save(output / "session.json", {**session, **tag})
    for name in ("citation_evidence", "decision_trace", "followup_contexts", "tool_calls"):
        path = source / (name + ".jsonl")
        records = read_rows(path)
        for row in records:
            check(row["run_id"] == rid, "混入其他轮次的数据")
            row.update(tag)
            if name == "citation_evidence":
                pdf = checked_pdf(source, row["fulltext"])
                shutil.copyfile(pdf, folder / pdf.name)
                for step in row["decision_trace"]:
                    step.update(tag)
        lines(folder / path.name, records)
    # 证据行已内嵌完整轨迹，不重复传入外部决策文件。
    build(folder / "citation_evidence.jsonl", output / "report",
          pilot_retrieval_input=PILOT, with_dashboard=True, include_pdfs=True)


def verify(output):
    folder, report = output / "module3", output / "report"
    summary = load(folder / "summary.json")
    session = load(output / "session.json")
    check(summary["source_kind"] == "pilot" and summary["status"] == "review_needed"
          and summary["needs_review"] == 2 and summary["accepted"] == 0, "核查状态异常")
    logs = read_rows(folder / "tool_calls.jsonl")
    check([item["operation"] for item in logs] ==
          ["tasks", "fetch", "locate", "review", "read", "record", "read", "record", "finish"]
          and all(item["download"] is False for item in logs), "调用日志缺失或开启了下载")
    coverage = load(report / "coverage.json")
    check(coverage["pilot_records_excluded"] == 1 and coverage["fulltext_attempted"]["denominator"] == 0,
          "试跑数据混入正式统计")
    evidence = load(report / "evidence.json")
    check(evidence["run_id"] is None and len(evidence["papers"]) == 1, "报告轮次异常")
    paper = evidence["papers"][0]
    hits = paper["occurrences"]
    keys = {h["evidence_key"] for h in hits}
    check(paper["source_kind"] == "pilot" and len(hits) == len(keys) == 2
          and sorted(h["pdf_page"] for h in hits) == [2, 3], "报告引文数量或位置异常")
    contexts = read_rows(folder / "followup_contexts.jsonl")
    check(len(contexts) == 2 and {c["evidence_key"] for c in contexts if c["added_chars"] > 0} == keys,
          "扩读记录不完整")
    trace = read_rows(report / "decision_trace.jsonl")
    check(trace == read_rows(folder / "decision_trace.jsonl"), "报告与工具导出决策不一致")
    check({s.get("evidence_key") for s in trace if s.get("code") == "expand_context"} == keys
          and any(s.get("stop_code") == "grouped_review" for s in trace)
          and [s["action"] for s in trace if s["policy"] == "mcp_request"] ==
          ["review_citation", "finish_fulltext_review"], "补查或收尾记录不完整")
    html = (report / "report.html").read_text(encoding="utf-8")
    check((report / "dashboard/index.html").is_file(), "星图入口缺失")
    js = (report / "dashboard/data/dashboard-data.js").read_text(encoding="utf-8")
    digest = paper["fulltext"]["sha256"]
    check(sha256((report / "sources" / (digest + ".pdf")).read_bytes()).hexdigest() == digest,
          "报告归档 PDF 指纹不一致")
    for hit in hits:
        check(hit["classification"]["status"] == "needs_review" and not hit["confirmed_labels"]
              and hit["pdf_check"]["status"] == "matched", "短引核验或标签状态错误")
        check(f'sources/{digest}.pdf#page={hit["pdf_page"]}' in html, "报告缺少原文页链接")
        check(hit["evidence_key"] in js and hit["evidence_id"] in js, "星图缺少证据编号")
    return {"source_kind": "pilot", "driver": "offline_replay", "model_calls": 0,
            "registered_tools": len(session["tools"]), "mcp_calls": len(session["calls"]),
            "pdf_matches": len(hits), "needs_review": summary["needs_review"],
            "accepted": summary["accepted"], "formal_pairs": coverage["fulltext_attempted"]["denominator"]}


def run_demo(output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        run, meta = stage_pilot(base)
        source, session = asyncio.run(replay(base, run, meta))
        publish_pilot(source, meta, session, output)
    result = verify(output)
    save(output / "acceptance.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="指定尚不存在的目录")
    args = parser.parse_args()
    output = args.output_dir or ROOT / "runs/fulltext_demo" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if output.exists():
        parser.error("输出目录已存在，请指定新目录")
    result = run_demo(output)
    print("PASS | offline pilot | MCP calls:", result["mcp_calls"], "| PDF matches:", result["pdf_matches"],
          "| needs_review:", result["needs_review"], "| formal pairs:", result["formal_pairs"])
    print("验收", output / "acceptance.json")
    print("报告", output / "report/report.html")
    print("星图", output / "report/dashboard/index.html")


if __name__ == "__main__":
    main()
