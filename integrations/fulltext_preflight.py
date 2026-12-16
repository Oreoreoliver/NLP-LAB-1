"""Stage 7.1 联合服务预检和独立标注练习。不会启动 DSH、请求模型或下载 PDF。"""
import argparse
import asyncio
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from dotenv import dotenv_values
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evaluation import prepare
from evaluation.evaluate import CONDITIONS, LABEL_NAMES
from handoff.module3.classifier import LABELS, check
from handoff.module3.classify import prepare as initial_tasks
from handoff.module3.ecosystem import latest_demo, rows
from handoff.module3.mcp_review import load, save
from integrations.fulltext_demo import verify
from integrations.fulltext_mcp import ROOT, REVIEW_TOOLS

PATCH = "integrations/dsh_fulltext.patch.yml"
UPSTREAM = {"resolve_identity", "check_identity", "list_representative_candidates",
            "select_representatives", "search_citing_works", "finish_scholar_retrieval",
            "get_retrieval_summary"}


def smoke_config(original):
    """沿用主项目 1×1 预算，仅复制公开学者字段。"""
    profile = deepcopy(original)
    hints = profile["hints"]
    result = {"name": profile["name"], "hints": {key: hints[key] for key in
              ("affiliation", "homepage", "research_topics", "dblp_pid", "openalex_id", "orcid")
              if key in hints}, "representative_limit": 1, "citation_limit": 1, "min_citation_candidates": 1}
    for key in ("publication_sources", "research_focus"):
        if key in profile:
            result[key] = profile[key]
    result["citation_screening"] = {
        k: v for k, v in profile["citation_screening"].items() if k in ("pool_limit", "discovery_limit")}
    result["citation_screening"]["honor_verification_limit"] = 0
    return result


def check_tools(names):
    missing = (UPSTREAM | REVIEW_TOOLS) - set(names)
    check(not missing, "联合服务缺少工具 " + ", ".join(sorted(missing)))
    check(set(LABEL_NAMES) == set(LABELS), "模块三与评测模块的引用标签不一致")
    check(set(CONDITIONS) == {"full", "single_pass", "no_evidence_followup"}, "评测条件发生变化")
    return {"registered": len(set(names)), "fulltext": len(REVIEW_TOOLS), "labels": len(LABELS),
            "conditions": list(CONDITIONS)}


async def probe_mcp():
    # 与联合补丁使用同一入口，进行真正的 stdio 握手，仅列工具。
    patch = (ROOT / PATCH).read_text(encoding="utf-8")
    check("integrations/fulltext_mcp.py" in patch and "NLP_MCP_PYTHON" in patch
          and "serverName: nlp_lab" in patch, "联合补丁入口或服务名不符")
    for folder in ("scholar-citation-retrieval", "citation-fulltext-review"):
        check((ROOT / ".dsh/skills" / folder / "SKILL.md").is_file(), "缺少 DSH 工作流文件 " + folder)
    params = StdioServerParameters(command=sys.executable, cwd=str(ROOT),
                                   args=["-B", "-u", "integrations/fulltext_mcp.py"], env={"PYTHONUTF8": "1"})
    async with asyncio.timeout(40):
        async with stdio_client(params) as pipes:
            async with ClientSession(*pipes) as session:
                await session.initialize()
                return check_tools([t.name for t in (await session.list_tools()).tools])


def credential_flags(env, dotenv):
    # 与仓库入口一致。只保留存在性，环境中已设置的空值也优先于文件。
    return {"deepseek_env": bool((env.get("DEEPSEEK_API_KEY") or "").strip()),
            "openalex_env_or_file": bool((env.get("OPENALEX_API_KEY", dotenv.get("OPENALEX_API_KEY")) or "").strip())}


def environment():
    flags = credential_flags(os.environ, dotenv_values(ROOT / ".env", interpolate=False))
    binary = shutil.which("node")
    version = ""
    if binary:
        try:
            version = subprocess.run([binary, "--version"], check=True, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version)
    node_ok = bool(match and tuple(map(int, match.groups())) >= (24, 9, 0))
    return {**flags, "node_version": version if match else None, "node_ok": node_ok,
            "npm_found": bool(shutil.which("npm.cmd" if os.name == "nt" else "npm"))}


def sample_material(demo):
    check(verify(demo) == load(demo / "acceptance.json"), "5.5 验收文件不一致")
    ledger = demo / "report/ledger.jsonl"
    paper, = list(rows(ledger))
    evidence, = list(rows(demo / "module3/citation_evidence.jsonl"))
    check(paper.get("source_kind") == evidence.get("source_kind") == "pilot", "只能使用试跑论文")
    check(all(paper.get(k) == evidence.get(k) for k in
              ("target_work_id", "citing_work_id", "target_title", "citing_title")), "账本论文对不符")
    # 验证正式冻结入口仍能排除试跑，无需修改源数据的标识。
    with TemporaryDirectory() as temp:
        try:
            prepare.freeze(ledger, Path(temp) / "formal")
        except ValueError as err:
            check("没有可冻结的正式论文对" in str(err), "正式评测入口异常")
        else:
            raise ValueError("试跑数据被误纳入正式评测")
    tasks = initial_tasks([evidence], demo / "module3")
    check({h["evidence_key"] for h in paper["occurrences"]} == set(tasks), "证据编号不一致")
    context = prepare._module3_input(paper, tasks)
    parsed = json.loads(context)
    check(len(parsed["passages"]) == 2 and not any(
        k in item for item in parsed["passages"] for k in ("labels", "classification", "reason")),
        "无法生成独立初始材料")
    digest = evidence["fulltext"]["sha256"]
    check(re.fullmatch("[a-f0-9]{64}", digest) and digest == paper["fulltext"]["sha256"], "版本不一致")
    relative = "sources/" + digest + ".pdf"
    pdf = demo / "report" / relative
    check(sha256(pdf.read_bytes()).hexdigest() == digest, "标注 PDF 指纹有误")
    key = "-".join(paper[k].rstrip("/").split("/")[-1] for k in ("target_work_id", "citing_work_id"))
    case = {k: paper.get(k) for k in ("target_work_id", "citing_work_id", "target_title", "citing_title", "citing_doi")}
    case.update(case_id="PILOT-" + key, source_kind="pilot",
                fulltext={"version": paper["fulltext"]["version"], "sha256": digest, "local_file": relative})
    return case, context, pdf


def write_practice(output, case, context, pdf):
    """只在新目录中生成练习副本。两个页面不含预测或对方标注。"""
    check(case.get("source_kind") == "pilot" and case["case_id"].startswith("PILOT-"), "练习标识缺失")
    digest = sha256(pdf.read_bytes()).hexdigest()
    check(case["fulltext"]["sha256"] == digest and case["fulltext"]["local_file"] == f"sources/{digest}.pdf",
          "PDF 文件或相对路径不一致")
    folder = output / "practice"
    (folder / "sources").mkdir(parents=True)
    shutil.copyfile(pdf, folder / case["fulltext"]["local_file"])
    for person in ("A", "B"):
        name = "practice_" + person + ".html"
        prepare._write_form(folder, name, [case], person)
        file = folder / name
        page = file.read_text(encoding="utf-8")
        before = 'if (!arbitration) return {case_id:item.case_id, ...answer};'
        check(before in page and '"annotations_" + person' in page and "<main>" in page,
              "标注页模板有变化，需核对练习隔离逻辑")
        page = page.replace("<main>", "<main><p><strong>练习样例 · 不纳入正式评测</strong></p>", 1)
        page = page.replace(before, 'if (!arbitration) return {...answer,case_id:item.case_id,source_kind:"pilot",is_pilot:true};')
        page = page.replace('"annotations_" + person', '"practice_annotations_" + person')
        file.write_text(page, encoding="utf-8")
    save(output / "pilot_context.json", {"source_kind": "pilot", "case_id": case["case_id"],
         "initial_context_sha256": sha256(context.encode()).hexdigest(), "initial_context": context})


def generate(output, demo, mcp, env):
    check(not output.exists(), "输出目录已存在，请指定新目录")
    case, context, pdf = sample_material(demo)
    config = smoke_config(load(ROOT / "lu_chen_independent.json"))
    output.mkdir(parents=True, exist_ok=False)
    write_practice(output, case, context, pdf)
    save(output / "smoke.json", config)
    # 放在项目外的测试副本不含可误用的绝对路径。
    path = output.resolve() / "smoke.json"
    config_name = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else "<项目内的配置相对路径>"
    prompt = (f"使用 scholar-citation-retrieval 工作流，调用 resolve_identity，input_config 为 {config_name}。"
              "沿同一 run_id 完成一次独立的 1×1 检索。按本轮候选和依据选篇，不指定预期论文。"
              "荣誉核查预算为零，跳过荣誉调查。仅执行上游检索并调用 finish_scholar_retrieval。"
              "遇到身份或交接问题如实返回状态和原因。返回 run_id、检索状态和 fulltext_handoff 数量。"
              "到此停止，保留原始输入，暂不执行正文判读、补查、生态调查或模型评测。")
    (output / "retrieval_prompt.txt").write_text(prompt + "\n", encoding="utf-8")
    result = {"offline_preflight": "passed", "demo": demo.name, "mcp": mcp, "environment": env,
              "practice_pairs": 1, "practice_passages": len(json.loads(context)["passages"]),
              "formal_cases": 0, "model_calls": 0, "dsh_started": False,
              "missing_local_settings": [k for k in ("node_ok", "npm_found", "deepseek_env",
                                          "openalex_env_or_file") if not env[k]]}
    save(output / "preflight.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo-dir", type=Path)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    folder = args.output_dir or ROOT / "runs/preflight" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    try:
        demo = args.demo_dir or latest_demo(ROOT / "runs/fulltext_demo")
        mcp = asyncio.run(probe_mcp())
        summary = generate(folder, demo, mcp, environment())
    except (OSError, ValueError, KeyError, TimeoutError) as exc:
        parser.error(str(exc))
    print("PASS | offline | MCP:", mcp["registered"], "| fulltext:", mcp["fulltext"],
          "| labels:", mcp["labels"], "| conditions:", len(mcp["conditions"]), "| formal: 0")
    print("未检测到的配置", ", ".join(summary["missing_local_settings"]) or "无，尚未验证联网权限")
    print("练习页", folder / "practice/practice_A.html")
    print("摘要", folder / "preflight.json")
    print("未启动 DSH，未调用模型。")


if __name__ == "__main__":
    main()
