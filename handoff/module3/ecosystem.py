"""生态证据试跑与按代表作生成的调查清单。所有读写均为离线操作。"""
import argparse
from datetime import date, datetime
from html import escape
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlencode, urlsplit

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dashboard.build_dashboard_data import valid_source_url
from handoff.module3.classifier import check
from handoff.module3.main import ROOT, PILOT
from handoff.module3.mcp_review import load, save, lines
from handoff.module4.build_report import build

LISTINGS = ROOT / "handoff/module4/ecosystem_pilot.jsonl"
LEADS = Path(__file__).with_name("ecosystem_leads_pilot.jsonl")


def wid(value):
    match = re.fullmatch(r"(?:https?://openalex\.org/)?(W[0-9]+)/?", str(value).strip(), re.I)
    check(match, "无法识别的 OpenAlex 论文编号")
    return match[1].upper()


def rows(path):
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError as error:
                raise ValueError(f"{path.name} 第 {number} 行 JSON 无效") from error
            check(isinstance(row, dict), f"{path.name} 第 {number} 行需要 JSON 对象")
            yield row


def check_row(row, target, title):
    check(row.get("source_kind") == "pilot" and not row.get("run_id"), "仅接收试跑资料")
    check(wid(row.get("target_work_id")) == target and row.get("target_title") == title, "目标论文不符")
    for key in ("resource_type", "resource_url", "external_user_or_project", "connection_basis",
                "evidence_excerpt", "source_url", "checked_at", "allowed_conclusion"):
        check(isinstance(row.get(key), str) and row[key].strip(), f"缺少 {key}")
    for key, value in row.items():
        if key.endswith("_url"):
            check(valid_source_url(value) and urlsplit(value).username is None, f"无效链接 {key}")
    stamp = date.fromisoformat(row["checked_at"])
    check(stamp.isoformat() == row["checked_at"] and stamp <= date.today(), "检查日期无效")
    return {**row, "target_work_id": target}


def project_key(row):
    url = urlsplit(row["resource_url"])
    path = url.path.rstrip("/")
    if url.hostname in ("github.com", "www.github.com"):
        parts = path.strip("/").split("/")
        check(len(parts) >= 2 and all(parts[:2]), "缺少 GitHub 仓库名")
        return "github.com/" + "/".join(parts[:2]).lower().removesuffix(".git")
    return url.netloc.lower() + path


def collect(group, listings, leads):
    target, title = wid(group["target_work_id"]), group["target_title"]
    index = {wid(p["citing_work_id"]): p["title"] for field in ("candidates", "outside_budget")
             for p in group.get(field, []) if p.get("citing_work_id") and p.get("title")}
    projects = {}
    for item in listings:
        row = check_row(item, target, title)
        check(row["resource_type"] == "社区文献清单" and row["evidence_excerpt"].strip() == title
              and not row.get("related_evidence_id") and not row.get("review_status"),
              "收录样例仅接受题名匹配的社区文献清单")
        project = project_key(row)
        if project in projects:
            check(projects[project]["source_url"] == row["source_url"]
                  and projects[project]["connection_basis"] == row["connection_basis"],
                  "同一项目有多份不同来源，请合并后再核查")
            continue
        projects[project] = {**row, "evidence_type": "listing",
            "allowed_conclusion": f"{row['external_user_or_project']} 的文献清单收录了该论文。"}
    pending = []
    for item in leads:
        row = check_row(item, target, title)
        check(row.get("review_status") == "needs_review" and str(row.get("gap") or "").strip()
              and row.get("citing_source_url"), "线索须注明待核查原因和后续论文链接")
        check(row.get("citing_title") and index.get(wid(row.get("citing_work_id"))) == row["citing_title"],
              "后续论文不在本次检索结果中或题名不符")
        if row not in pending:
            pending.append(row)
    return list(projects.values()), pending


def research_queue(works, pending, output):
    """搜索链接只供调查，既不访问页面，也不自动转为证据。"""
    pages = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>生态影响调查</title>',
             '<style>body{max-width:850px;margin:4em auto;padding:0 2em;font:17px/1.7 system-ui;'
             'color:#173048}article{border-top:1px solid #bfd1dc;padding:1em 0}'
             'a{color:#00665b;margin-right:1em}small{color:#526478}</style><body>',
             '<h1>生态影响调查</h1><p>检索入口和待核查线索均不计入正式统计。点击外部链接将访问对应网站。</p>']
    def link(url, label):
        return f'<a href="{escape(url, quote=True)}" rel="noreferrer">{escape(label)}</a>'
    for target, title in works.items():
        pages.append(f'<article><small>{target}</small><h2>{escape(title)}</h2>')
        query = urlencode({"search": title})
        github = urlencode({"q": f'"{title}" in:readme', "type": "repositories"})
        pages.append(link("https://openalex.org/" + target, "论文记录"))
        pages.append(link("https://github.com/search?" + github, "GitHub 仓库"))
        pages.append(link("https://huggingface.co/models?" + query, "模型"))
        pages.append(link("https://huggingface.co/datasets?" + query, "数据集"))
        for row in pending:
            if row["target_work_id"] != target:
                continue
            pages.append('<h3>待核查 · ' + escape(row["external_user_or_project"]) + '</h3>')
            for key in ("connection_basis", "evidence_excerpt", "gap"):
                pages.append("<p>" + escape(row[key]) + "</p>")
            for key, name in (("citing_source_url", "后续论文"), ("source_url", "项目说明"),
                              ("model_url", "模型页面")):
                if row.get(key):
                    pages.append(link(row[key], name))
        pages.append("</article>")
    (output / "research_queue.html").write_text("\n".join(pages) + "</body></html>", encoding="utf-8")


def selected_queue(run, output):
    run = Path(run).resolve()
    check(re.fullmatch("[0-9a-f]{32}", run.name), "需要 DSH 运行目录")
    state = load(run / "status.json")
    check(state["status"] in ("partial", "complete") and state.get("source_kind") != "pilot",
          "需要已收尾的正式检索")
    works = {}
    for item in load(run / "result/04_selected_works.json")["works"]:
        target, title = wid(item["openalex_id"]), item["title"]
        check(isinstance(title, str) and title.strip() and target not in works, "选篇题名缺失或编号重复")
        works[target] = title
    check(works, "无已选代表作")
    output.mkdir(parents=True, exist_ok=False)
    research_queue(works, [], output)
    save(output / "selection.json", {"run_id": run.name, "works": works, "status": "research_only"})
    return len(works)


def latest_demo(base):
    runs = [p for p in base.glob("*") if p.is_dir() and (p / "acceptance.json").is_file()]
    check(runs, "未找到已验收的 5.5 样例，请运行 python -B integrations/fulltext_demo.py")
    return max(runs, key=lambda p: (p / "acceptance.json").stat().st_mtime_ns)


def run_pilot(demo, output):
    from integrations.fulltext_demo import verify
    check(not output.exists(), "输出目录已存在")
    check(verify(demo) == load(demo / "acceptance.json"), "5.5 验收记录不一致")
    group = load(PILOT)
    evidence, pending = collect(group, rows(LISTINGS), rows(LEADS))
    target = wid(group["target_work_id"])
    citation = demo / "module3/citation_evidence.jsonl"
    papers = list(rows(citation))
    check(len(papers) == 1 and papers[0].get("source_kind") == "pilot"
          and wid(papers[0]["target_work_id"]) == target, "正文证据与样例不符")
    output.mkdir(parents=True, exist_ok=False)
    path = output / "ecosystem_evidence.jsonl"
    lines(path, evidence)
    lines(output / "ecosystem_leads.jsonl", pending)
    research_queue({target: group["target_title"]}, pending, output)
    report = output / "report"
    coverage = build(citation, report, pilot_retrieval_input=PILOT, ecosystem_input=path,
                     with_dashboard=True, include_pdfs=True)
    counts = coverage["ecosystem_impact"]
    check(counts["record_count"] == 0 and counts["excluded_count"] == len(evidence)
          and coverage["pilot_records_excluded"] == 1, "样例统计隔离失败")
    exported = load(report / "evidence.json")
    check(len(exported["ecosystem"]) == len(evidence) and len(evidence) > 0
          and all(r["pilot_preview"] and r["evidence_type"] == "listing" for r in exported["ecosystem"]),
          "报告中的试跑收录记录不完整")
    html = (report / "report.html").read_text(encoding="utf-8")
    js = (report / "dashboard/data/dashboard-data.js").read_text(encoding="utf-8")
    for item in exported["ecosystem"]:
        key = item["ecosystem_evidence_id"]
        check(key in html and key in js, "报告或星图数据缺少生态证据编号")
    hits = exported["papers"][0]["occurrences"]
    check(len(hits) == 2 and all(h["pdf_check"]["status"] == "matched" and not h["confirmed_labels"]
                                 for h in hits), "正文证据回查失败")
    summary = {"source_kind": "pilot", "demo": demo.name, "listings": len(evidence),
               "leads": len(pending), "formal_records": counts["record_count"], "pdf_matches": len(hits)}
    save(output / "acceptance.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--demo-dir", type=Path, help="指定已完成的 Stage 5.5 目录，默认取最近验收的一轮")
    choice.add_argument("--dsh-run", type=Path, help="按正式检索选篇生成调查清单，不导入样例")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    output = args.output_dir or ROOT / "runs/ecosystem" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    try:
        if args.dsh_run:
            print("待调查代表作", selected_queue(args.dsh_run, output))
        else:
            result = run_pilot(args.demo_dir or latest_demo(ROOT / "runs/fulltext_demo"), output)
            print("PASS | pilot listings:", result["listings"], "| leads:", result["leads"],
                  "| formal:", result["formal_records"], "| PDF matches:", result["pdf_matches"])
            print("报告", output / "report/report.html")
            print("星图", output / "report/dashboard/index.html")
        print("调查清单", output / "research_queue.html")
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
