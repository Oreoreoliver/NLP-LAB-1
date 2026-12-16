"""6.3 复核 6.2 的联网试跑，并单独记录 LGESQL → MetaSQL 代码复用案例。"""
import argparse
from datetime import datetime
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from handoff.module3 import ecosystem as eco
from handoff.module3 import ecosystem_search as search
from handoff.module3.ecosystem_sources import Sources, GH
from handoff.module3.classifier import check
from handoff.module3.mcp_review import load, save, lines

CASE = Path(__file__).with_name("metasql_case.json")
CONFIG = eco.ROOT / "lu_chen_independent.json"


def latest_scan():
    folder = eco.ROOT / "runs/ecosystem_search"
    for file in sorted(folder.glob("*/summary.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True):
        record = load(file)
        if (record.get("mode"), record.get("source_kind"), record.get("status")) == ("online", "pilot", "complete"):
            return file.parent
    raise ValueError("找不到完整的 6.2 联网试跑，请指定 --scan 或先运行 ecosystem_search.py --online --limit 2")


def read_blob(folder, digest):
    check(isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest), "指纹格式错误")
    path = (folder / (digest + ".bin")).resolve()
    check(path.parent == folder.resolve(), "缓存路径越界")
    raw = path.read_bytes()
    check(sha256(raw).hexdigest() == digest, "缓存指纹不一致")
    return raw


def audit(scan):
    """用原始 API 字节重放，不以候选标签或汇总数字作为证据。"""
    summary = load(scan / "summary.json")
    check(summary["mode"] == "online" and summary["source_kind"] == "pilot"
          and summary["status"] == "complete" and summary["errors"] == 0,
          "需要完整的 6.2 联网试跑")
    check(not list(eco.rows(scan / "errors.jsonl")), "存在未处理的请求错误")
    cache = scan / "archive"
    events = list(eco.rows(scan / "requests.jsonl"))
    cursor = iter(events)

    def replay(url):
        event = next(cursor, None)
        check(event and event["status"] == "received" and event["url"] == url, "请求顺序或地址不符")
        content = read_blob(cache, event["sha256"])
        check(len(content) == event["size"], "响应大小不一致")
        return content

    with TemporaryDirectory() as tmp:
        dest = Path(tmp) / "replay"
        rebuilt = search.run(dest, online=True, keyword=summary["term"],
                             limit=summary["limit_per_provider"], fetch=replay)
        check(next(cursor, None) is None and rebuilt == summary, "缓存重放与原始汇总不符")
        original = list(eco.rows(scan / "candidates.jsonl"))
        fresh = list(eco.rows(dest / "candidates.jsonl"))
        check(len(original) == len(fresh), "候选数量不符")
        documents = [e for e in events if not e["action"].startswith("search_")]
        check(len(documents) == len(fresh), "文档读取日志数量异常")
        decisions = []
        for row, expected, event in zip(original, fresh, documents):
            # 原记录的日期由首次读取产生，重放只核对内容与定位。
            # UTC 午夜前发出的请求可能在次日返回。
            days = (datetime.fromisoformat(row["checked_at"]).date() -
                    datetime.fromisoformat(event["at"]).date()).days
            check(days in (0, 1), "文档检查日期与请求时间不符")
            expected["checked_at"] = row["checked_at"]
            check(row == expected, "候选原文、来源或归因与缓存重放不符")
            read_blob(cache, row["sha256"])
            signal = row["signal"]
            outcome = {"listing": "listing_only", "indirect": "indirect_only",
                       "unlinked": "no_target_match"}.get(signal, "manual_review")
            decisions.append({**row, "decision": outcome, "include_in_formal": False})
    return decisions, len(events)


def norm(value):
    return " ".join(value.casefold().split())


def doi(value):
    return norm(str(value or "")).removeprefix("https://doi.org/")


def author_id(value):
    return str(value or "").rstrip("/").split("/")[-1].upper()


def case_record():
    c = load(CASE)
    group = load(eco.PILOT)
    papers = [p for k in ("candidates", "outside_budget") for p in group.get(k, [])
              if norm(p.get("title", "")) == norm(c["title"]) and doi(p.get("doi")) == c["doi"]]
    check(len(papers) == 1, "本地 LGESQL 题名与 DOI 未能唯一匹配")
    paper = papers[0]
    work = eco.wid(paper["citing_work_id"])
    check(work != eco.wid(group["target_work_id"]), "不得将新的案例归给原试跑论文")
    chen = [a for a in paper["authors"] if norm(a.get("name", "")) == "lu chen"]
    check(len(chen) == 1, "作者姓名无法唯一定位")
    aid = author_id(chen[0].get("id"))
    configured = author_id(load(CONFIG)["hints"]["openalex_id"])
    check(re.fullmatch("A[0-9]+", configured), "项目学者编号无效")
    check(not set(map(norm, c["authors"])).intersection(map(norm, c["project_authors"])),
          "存在同名作者，请复核项目关系")
    return {
        "source_kind": "pilot", "target_work_id": work, "target_title": c["title"],
        "target_url": c["paper"], "doi": c["doi"], "resource_type": "第三方代码复用",
        "external_user_or_project": c["project"], "resource_url": "https://github.com/" + c["project"],
        "source_url": c["readme"], "source_location": c["location"], "checked_at": c["checked_at"],
        "original_repo": c["original_repo"], "project_paper": c["project_paper"],
        "connection_basis": c["basis"], "evidence_excerpt": c["quote"],
        "allowed_conclusion": c["conclusion"], "scope_limit": c["boundary"],
        "identity_check": {"configured_id": configured, "candidate_id": aid,
                           "id_mismatch": aid != configured, "paper": c["paper_pdf"],
                           "homepage": c["homepage"], "basis": c["identity_basis"]},
        "verification": "saved_web_excerpt", "eligible_for_statistics": False,
    }


def pin_case(record, output, fetch=None):
    """直接核对 MetaSQL 的 README 原文和指向原仓库的链接，记录不可变提交。"""
    sources = Sources(output / "archive", fetch)
    project = record["external_user_or_project"]
    check(project == "Kaimary/MetaSQL", "案例仓库不匹配")
    try:
        ref = json.loads(sources.request(GH + "/repos/" + project + "/git/ref/heads/main", "metasql_commit"))
        rev = ref["object"]["sha"]
        check(ref["object"]["type"] == "commit" and re.fullmatch("[0-9a-f]{40}", str(rev)), "提交编号无效")
        text, meta = sources.document({"provider": "github", "name": project,
                                       "path": "README.md", "revision": rev})
        # 原作者旧地址和组织地址指向同一 LGESQL 项目。
        link = re.compile(r"\[Lgesql code base\]\((https://github\.com/(?:X-LANCE|rhythmcao)/"
                          r"text2sql-lgesql(?:\.git)?/?)\)", re.I)
        found = []
        for number, line in enumerate(text.split("\n"), 1):
            line = " ".join(line.replace("**", "").replace("`", "").split())
            match = link.search(line)
            if not match:
                continue
            visible = line[:match.start()] + "Lgesql code base" + line[match.end():]
            if (record["evidence_excerpt"] in visible and
                    "replace the decoding part with a simple classification model" in visible):
                found.append((number, match[1]))
        check(len(found) == 1, "未能在 README 的同一行唯一核实分类器说明、解码修改和 LGESQL 源码链接")
        number, destination = found[0]
        return {**record, **meta, "verification": "commit_verified", "commit": rev,
                "linked_repo": destination, "line": number, "source_url": meta["source_url"] + "#L" + str(number)}
    finally:
        lines(output / "case_requests.jsonl", sources.log)


def bind_to_run(record, run):
    """正式导出只与同轮身份及选篇对接。保留本地旧记录中的作者编号差异。"""
    run = Path(run).resolve()
    check(record.get("verification") == "commit_verified", "需要在线核验过的项目提交")
    check(re.fullmatch("[0-9a-f]{32}", run.name), "DSH 目录编号无效")
    state = load(run / "status.json")
    check(state.get("status") in ("complete", "partial") and state.get("source_kind") != "pilot",
          "需要已收尾的正式检索")
    root = run / "result"
    identity = load(root / "01_identity.json")["identity"]
    check(author_id(identity.get("openalex_id")) == record["identity_check"]["configured_id"]
          and norm(identity.get("display_name", "")) == "lu chen", "学者身份与项目配置不匹配")
    works = load(root / "04_selected_works.json")["works"]
    selected = [w for w in works if eco.wid(w["openalex_id"]) == record["target_work_id"]]
    check(len(selected) == 1 and norm(selected[0]["title"]) == norm(record["target_title"]),
          "该轮未选中对应的 LGESQL，禁止将本案例归给其他论文")
    work = selected[0]
    check(not work.get("doi") or doi(work["doi"]) == record["doi"], "选篇 DOI 冲突")
    groups = load(root / "05_citing_candidates.json")
    check(any(eco.wid(g["target_work_id"]) == record["target_work_id"] for g in groups), "检索结果缺少该代表作")
    return {**record, "run_id": run.name, "source_kind": "formal", "eligible_for_statistics": True}


def page(output, record, audit_rows):
    def link(url, label):
        return f'<a href="{escape(url, quote=True)}" rel="noreferrer">{escape(label)}</a>'
    identity = record["identity_check"]
    status = "已匹配正式轮次" if record["eligible_for_statistics"] else "独立案例预览 · 未计入正式统计"
    method = "已复核 GitHub 固定提交" if record["verification"] == "commit_verified" else "已保存网页摘录 · 本次离线读取"
    body = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>MetaSQL 代码复用核查</title>',
            '<style>body{max-width:850px;margin:3em auto;padding:0 20px;color:#20364a;font:16px/1.75 system-ui}'
            'h1{line-height:1.25}a{color:#07665a}small{color:#4a5c70}blockquote{margin:1em 0;padding:1em;'
            'background:#e7f5f1;border-left:4px solid #127560}section{border-top:1px solid #cedbe0;margin-top:2em}'
            'li{padding:4px 0}</style><body>', f'<small>{status} · {method}</small>',
            '<h1>MetaSQL 如何复用 LGESQL 代码</h1>', '<p>' + escape(record["allowed_conclusion"]) + '</p>',
            '<blockquote lang="en">' + escape(record["evidence_excerpt"]) + '</blockquote>',
            '<p>' + link(record["source_url"], "MetaSQL 训练说明") + ' · ' + escape(record["checked_at"]) + '</p>',
            '<p>' + escape(record["connection_basis"]) + '</p>', '<p>' + escape(record["scope_limit"]) + '</p>',
            '<p>' + ' · '.join([link(record["target_url"], "LGESQL 论文"), link(record["original_repo"], "原始代码"),
                                 link(record["project_paper"], "MetaSQL 论文")]) + '</p>',
            '<section><h2>论文与学者核对</h2>', '<p>' + escape(record["target_title"]) + '</p>',
            '<p>项目配置 ' + escape(identity["configured_id"]) + ' · 旧候选 ' + escape(identity["candidate_id"]) + '</p>',
            '<p>' + escape(identity["basis"]) + '</p>', link(identity["paper"], "论文首页") + ' · ' +
            link(identity["homepage"], "交大教师主页") + '</section>']
    if audit_rows:
        labels = {"listing_only": "仅收录", "indirect_only": "后续工作线索", "no_target_match": "未匹配目标",
                  "manual_review": "待复核"}
        body.append('<section><h2>另附 6.2 试跑复核</h2><p>' + escape(audit_rows[0]["target_title"]) +
                    ' 与 LGESQL 是两篇不同的论文。以下结果单列。</p><ul>')
        for row in audit_rows:
            body.append("<li>" + escape(row["external_user_or_project"]) + " · " + labels[row["decision"]] + "</li>")
        body.append("</ul></section>")
    (output / "case.html").write_text("\n".join(body) + "</body></html>", encoding="utf-8")


def run_review(output, *, scan=None, online=False, dsh_run=None, fetch=None):
    check(not dsh_run or (online and scan is None), "正式导出使用 --online --dsh-run，不能附带试跑")
    check(not output.exists(), "输出目录已存在，请使用新目录")
    decisions, requests = [], 0
    if not dsh_run:
        scan = scan or latest_scan()
        decisions, requests = audit(scan)
    record = case_record()
    output.mkdir(parents=True, exist_ok=False)
    if online:
        record = pin_case(record, output, fetch)
    if dsh_run:
        record = bind_to_run(record, dsh_run)
    else:
        lines(output / "pilot_decisions.jsonl", decisions)
    page(output, record, decisions)
    filename = "ecosystem_evidence.jsonl" if dsh_run else "case_preview.jsonl"
    lines(output / filename, [record])
    result = {"scan": scan.name if scan else None, "requests_replayed": requests, "audited": len(decisions),
              "case_target": record["target_work_id"], "verification": record["verification"],
              "author_id_mismatch": record["identity_check"]["id_mismatch"],
              "formal_records": int(record["eligible_for_statistics"]), "case_file": filename}
    save(output / "summary.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scan", type=Path, help="完整的 6.2 联网试跑目录，默认取最近一轮")
    parser.add_argument("--online", action="store_true", help="核对 MetaSQL 当前提交和 README")
    parser.add_argument("--dsh-run", type=Path, help="核对正式选篇后导出，须同时启用 --online")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    output = args.output_dir or eco.ROOT / "runs/ecosystem_review" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    try:
        summary = run_review(output, scan=args.scan, online=args.online, dsh_run=args.dsh_run)
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))
    print("PASS | audited:", summary["audited"], "| case:", summary["verification"],
          "| formal:", summary["formal_records"])
    if summary["author_id_mismatch"]:
        print("提示：旧候选作者编号与项目配置不同，已保留核查记录。")
    print("案例", output / "case.html")
    print("结果", output / summary["case_file"])


if __name__ == "__main__":
    main()
