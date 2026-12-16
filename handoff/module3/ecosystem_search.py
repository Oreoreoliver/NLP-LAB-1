"""从 6.1 试跑摘录或选篇清单生成待复核线索。只有 --online 会联网。"""
import argparse
from collections import Counter
from datetime import datetime
from html import escape
from pathlib import Path
import re
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from handoff.module3 import ecosystem as eco
from handoff.module3.ecosystem_sources import Sources, PROVIDERS, seed_project, resource, HF
from handoff.module3.mcp_review import load, lines, save
from handoff.module3.classifier import check

LABELS = {"listing": "文献收录", "mention": "题名提及", "implementation": "代码实现线索",
          "reuse": "资源复用线索", "application": "应用线索", "indirect": "后续论文线索",
          "unlinked": "未匹配目标", "failed": "读取失败"}
CUES = (("application", r"\b(deployed|powers our|production use|integrated into)\b|已部署|应用于"),
        ("reuse", r"\b(fine[- ]?tuned (?:on|from)|trained (?:on|using)|uses? (?:the )?(?:code|dataset|model|weights))\b|复用|基于.+训练"),
        ("implementation", r"\b(re[- ]?implement(?:ation|ed|s)?|implement(?:ation|ed|s)?|code for)\b|复现|实现"))


def locate(text, title):
    """返回原始行的连续子串。题名允许换行和 Markdown 标记，不用模糊关键词归因。"""
    words = re.findall(r"\w+", title)
    check(words, "缺少题名")
    pattern = re.compile(r"(?<!\w)" + r"[^\w]{1,16}".join(map(re.escape, words)) + r"(?!\w)", re.I)
    hits = []
    for match in pattern.finditer(text):
        first = text.count("\n", 0, match.start()) + 1
        last = first + match[0].count("\n")
        if last - first > 2:
            continue
        start = max(text.rfind("\n", 0, match.start()) + 1, match.start() - 110)
        end = text.find("\n", match.end())
        end = min(len(text) if end < 0 else end, match.end() + 110)
        excerpt = text[start:end]
        kind = "mention"
        if not re.search(r"\b(no|not|without|never|doesn't)\b|并未|没有|尚未|未实现", excerpt, re.I):
            kind = next((name for name, cue in CUES if re.search(cue, excerpt, re.I)), kind)
        hits.append({"first_line": first, "last_line": last, "excerpt": excerpt, "signal": kind})
        if len(hits) == 5:
            break
    return hits


def scope(selection, target):
    if selection is None:
        check(not target, "--target 需要 --selection")
        group = load(eco.PILOT)
        listings, leads = eco.collect(group, eco.rows(eco.LISTINGS), eco.rows(eco.LEADS))
        return {"source_kind": "pilot", "target_work_id": eco.wid(group["target_work_id"]),
                "target_title": group["target_title"]}, [seed_project(r) for r in listings + leads]
    data = load(selection)
    check(data.get("status") == "research_only" and re.fullmatch("[0-9a-f]{32}", str(data.get("run_id")))
          and isinstance(data.get("works"), dict), "需要 Stage 6.1 选篇清单")
    key = eco.wid(target)
    title = data["works"].get(key)
    check(isinstance(title, str) and title.strip(), "目标不在选篇中")
    return {"source_kind": "research_only", "target_work_id": key,
            "target_title": title.strip(), "run_id": data["run_id"]}, []


def inspect(project, info, sources, online):
    provider, name = project["provider"], project["name"]
    seed = project.get("seed", {})
    row = {**info, "provider": provider, "external_user_or_project": name,
           "resource_url": resource(provider, name), "review_status": "needs_review",
           "origin": "seed" if seed else "linked_model" if project.get("linked_from") else "search", "hits": []}
    if project.get("linked_from"):
        row["linked_from"] = project["linked_from"]
    if seed:
        row["prior_source_url"] = seed["source_url"]
        for key in ("citing_work_id", "citing_title", "citing_source_url", "gap", "model_url"):
            if key in seed:
                row[key] = seed[key]
    if online:
        try:
            text, meta = sources.document(project)
        except ValueError as error:
            return {**row, "signal": "failed", "reason": str(error)}
        row.update(meta, material="document")
    else:
        text = seed["evidence_excerpt"]
        row.update(source_url=seed["source_url"], material="saved_excerpt",
                   checked_at=seed["checked_at"], sha256=sources.archive(text.encode("utf-8")))
    hits = locate(text, info["target_title"])
    if not online:
        for hit in hits:
            # 片段的首行不是在线文档的首行。
            hit.pop("first_line")
            hit.pop("last_line")
    row["hits"] = hits
    if hits:
        row["signal"] = ("listing" if seed.get("evidence_type") == "listing" else
                         next((h["signal"] for h in hits if h["signal"] != "mention"), "mention"))
        primary = next((h for h in hits if h["signal"] == row["signal"]), hits[0])
        row["evidence_excerpt"] = primary["excerpt"]
        if online and provider == "github":
            row["source_url"] += "#L" + str(primary["first_line"])
    elif seed.get("citing_work_id") and seed["evidence_excerpt"] in text:
        row.update(signal="indirect", evidence_excerpt=seed["evidence_excerpt"])
    else:
        row.update(signal="unlinked", reason="未找到目标题名，搜索命中不能证明关联")
    return row


def render(folder, records, summary):
    page = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>生态线索复核</title>',
            '<style>body{max-width:880px;margin:3em auto;padding:0 20px;color:#173248;font:16px/1.7 system-ui}'
            'section{border-top:1px solid #bdd2d4;padding:18px 0}a{color:#006e65}small{color:#52667b}'
            'blockquote{margin:12px 0;padding:12px 20px;background:#f0f6f5;white-space:pre-wrap;'
            'overflow-wrap:anywhere}h2{font-size:1.12em}</style><body><h1>生态线索复核</h1>',
            '<p>' + escape(summary["target_title"]) + '</p>',
            '<p>' + ("在线查询" if summary["mode"] == "online" else "离线复查已有摘录") +
            ' · 全部结果待核查，未计入正式统计。</p>']
    if summary["errors"]:
        page.append("<p>存在未完成的查询或读取，请查看 errors.jsonl。</p>")
    for row in records:
        url = escape(row.get("source_url") or row["resource_url"], quote=True)
        page.append(f'<section><small>{LABELS[row["signal"]]} · {row["provider"]}</small>'
                    f'<h2><a href="{url}" rel="noreferrer">{escape(row["external_user_or_project"])}</a></h2>')
        for hit in row["hits"]:
            where = f'第 {hit["first_line"]}–{hit["last_line"]} 行' if "first_line" in hit else "已保存短引"
            page.append(f'<small>{where}</small><blockquote>{escape(hit["excerpt"])}</blockquote>')
        if row["signal"] == "indirect":
            page.append("<blockquote>" + escape(row["evidence_excerpt"]) + "</blockquote>")
        page.append("<p>" + escape(row.get("reason") or row.get("gap") or "还需核实项目归属及具体使用方式。") + "</p></section>")
    (folder / "review.html").write_text("\n".join(page) + "</body></html>", encoding="utf-8")


def run(output, *, online=False, selection=None, target=None, keyword=None, limit=3, fetch=None):
    check(online or not (selection or keyword), "选篇和关键词检索需要 --online")
    check(1 <= limit <= 5, "每个平台的上限为 1 到 5")
    info, projects = scope(selection, target)
    term = (keyword or info["target_title"]).strip()
    check(term and len(term) <= 220, "检索词须为 1 至 220 字符")
    output.mkdir(parents=True, exist_ok=False)
    sources = Sources(output / "archive", fetch)
    errors, results = [], []
    if online:
        # 从 6.1 的后续项目继续查模型卡。独立核对题名，不继承上游项目的证据。
        for project in list(projects):
            model = project["seed"].get("model_url")
            if model:
                name = model.removeprefix(HF + "/")
                check(resource("models", name) == model, "只支持 Hugging Face 模型主页")
                projects.append({"provider": "models", "name": name, "linked_from": project["seed"]["source_url"]})
        for provider in PROVIDERS:
            try:
                projects.extend(sources.search(provider, term, limit))
            except ValueError as error:
                errors.append({"provider": provider, "stage": "search", "reason": str(error)})
    seen = set()
    for project in projects:
        key = (project["provider"], project["name"].casefold() if project["provider"] == "github"
               else project["name"])
        if key in seen:
            continue
        seen.add(key)
        row = inspect(project, info, sources, online)
        if row["signal"] == "failed":
            errors.append({"provider": key[0], "project": key[1], "stage": "document", "reason": row["reason"]})
        results.append(row)
    status = "complete"
    if errors:
        status = "partial" if any(r["signal"] != "failed" for r in results) else "failed"
    summary = {**info, "mode": "online" if online else "offline", "status": status,
               "term": term, "limit_per_provider": limit, "projects": len(results),
               "title_matches": sum(bool(r["hits"]) for r in results),
               "signals": dict(Counter(r["signal"] for r in results)), "errors": len(errors),
               "requests": sum(e["status"] != "skipped" for e in sources.log), "formal_records": 0}
    lines(output / "candidates.jsonl", results)
    lines(output / "requests.jsonl", sources.log)
    lines(output / "errors.jsonl", errors)
    render(output, results, summary)
    save(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--selection", type=Path, help="6.1 产生的 selection.json")
    parser.add_argument("--target", help="选篇清单内的 OpenAlex 论文编号")
    parser.add_argument("--keyword", help="检索词或项目简称，仍以完整论文题名核验")
    parser.add_argument("--limit", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    folder = args.output_dir or eco.ROOT / "runs/ecosystem_search" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    try:
        result = run(folder, online=args.online, selection=args.selection, target=args.target,
                     keyword=args.keyword, limit=args.limit)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(result["mode"], result["status"], "| projects:", result["projects"],
          "| title matches:", result["title_matches"], "| errors:", result["errors"],
          "| formal:", result["formal_records"])
    print("复核页", folder / "review.html")
    print("汇总", folder / "summary.json")
    if result["errors"]:
        print("失败记录", folder / "errors.jsonl")
    if result["status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
