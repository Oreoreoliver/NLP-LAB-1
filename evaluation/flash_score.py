"""Score the saved Flash runs using the project PDF and classification checks."""
from collections import Counter
from hashlib import sha256
from html import escape
import json

from handoff.module3.classifier import validate_reply
from handoff.module3.mcp_review import save
from handoff.module4.build_report import LABEL_NAMES, OUTCOME_NAMES, _outcome
from handoff.module4.pdf_evidence import check_excerpt, normalized_pages


def assess(task, answer, pages):
    result = {"id": task["evidence_key"], "page": task["page"], "labels": [], "matched": False,
              "submitted": False, "quote": "", "reason": "模型漏答"}
    if not answer:
        return result
    quote = answer.get("quote")
    result["submitted"] = isinstance(quote, str) and bool(quote.strip())
    if result["submitted"]:
        result["quote"] = quote
        result["matched"] = (answer.get("page") == task["page"] and
                             check_excerpt(pages, task["page"], quote)["status"] == "matched")
    if not result["matched"]:
        return {**result, "reason": "短引缺失或指定页不匹配"}
    labels = answer.get("labels")
    reply = dict(answer, evidence_key=task["evidence_key"], needs_followup=not labels,
                 attribution="supported" if labels else "uncertain")
    try:
        decision = validate_reply(task, json.dumps(reply))
    except ValueError as error:
        return {**result, "reason": str(error)}
    return {**result, "labels": decision["labels"], "reason": decision["reason"],
            "accepted": decision["classification"]["status"] == "accepted"}


def report(folder, plan, cases, results, group_names, view):
    summaries, papers = {}, {}
    page_cache = {}
    rows, details = [], []
    for group, keys in plan["groups"].items():
        runs = results[group]
        usage = [step for run in runs for step in run["usage"]]
        tokens = sum(s["totalTokens"] for s in usage) if usage and all(s and "totalTokens" in s for s in usage) else None
        answers = [answer for run in runs for answer in run["answers"]]
        identified = [a for a in answers if isinstance(a, dict) and isinstance(a.get("id"), str)]
        frequency = Counter(a["id"] for a in identified)
        by_id = {a["id"]: a for a in identified if frequency[a["id"]] == 1}
        counts = Counter()
        counts["invalid_answers"] = len(answers) - len(by_id)
        papers[group] = {}
        for key in keys:
            case = cases[key]
            data = view(case, group)
            pdf = data["pdf"]
            digest = pdf.get("sha256")
            tasks = data["tasks"]
            counts["readable"] += int(pdf["status"] == "parsed")
            counts["located"] += int(bool(tasks))
            counts["reviews"] += int(group in "CD" and "review" in case)
            if tasks and digest not in page_cache:
                payload = (folder / "sources" / (digest + ".pdf")).read_bytes()
                if sha256(payload).hexdigest() != digest:
                    raise ValueError(f"{key} 归档 PDF 指纹不一致")
                page_cache[digest] = normalized_pages(payload)
            checks = [assess(t, by_id.pop(t["evidence_key"], None), page_cache[digest]) for t in tasks]
            counts["expected"] += len(tasks)
            counts["submitted"] += sum(c["submitted"] for c in checks)
            counts["matched"] += sum(c["matched"] for c in checks)
            labels = {label for c in checks for label in c["labels"]}
            counts["supported"] += int(bool(labels))
            outcome = _outcome(labels, any(not c.get("accepted") for c in checks))
            counts[outcome] += 1
            papers[group][key] = {"outcome": outcome, "sha256": digest, "checks": checks}
            reason = ""
            if not checks:
                reason = "缺全文" if not digest else "正文未定位" if data["reference"] == "matched" else "文末未匹配"
            elif outcome == "unknown":
                if labels:
                    reason = "部分已核查"
                elif all(t["grouped"] for t in tasks):
                    reason = "仅合引，归因不明"
                elif any(not c["submitted"] for c in checks):
                    reason = "缺少有效提交"
                else:
                    reason = "已定位，待核查"
            body = "".join(
                f'<p><a href="sources/{digest}.pdf#page={c["page"]}">第 {c["page"]} 页</a>　'
                f'{escape("、".join(LABEL_NAMES[x] for x in c["labels"]) or "待核查")}　'
                f'{escape(c["reason"])}</p><blockquote>{escape(c["quote"])}</blockquote>'
                for c in checks)
            status = f"{OUTCOME_NAMES[outcome]} · {reason}" if reason else OUTCOME_NAMES[outcome]
            details.append(f'<details><summary>{group} · {status}　'
                           f'{escape(case["title"])} · {key}</summary>{body}</details>')
        counts["invalid_answers"] += len(by_id)
        cost = round(tokens / counts["supported"]) if tokens is not None and counts["supported"] else None
        summaries[group] = {**counts, "pairs": len(keys), "tokens": tokens, "tokens_per_supported": cost}
        rows.append(f'<tr><th>{group}　{group_names[group]}</th><td>{counts["readable"]}</td>'
                    f'<td>{counts["located"]}/{len(keys)}</td><td>{counts["reviews"]}</td>'
                    f'<td>{counts["matched"]}/{counts["submitted"]}/{counts["expected"]}</td><td>{counts["supported"]}</td>'
                    f'<td>{counts["positive"]}</td><td>{counts["filtered"]}</td><td>{counts["unknown"]}</td>'
                    f'<td>{format(tokens, ",") if tokens is not None else "未返回"}</td>'
                    f'<td>{format(cost, ",") if cost is not None else "—"}</td></tr>')
    save(folder / "results.json", {"summary": summaries, "papers": papers})
    html = f"""<!doctype html><html lang="zh"><meta charset="utf-8"><title>LGESQL · 四组对照</title>
    <style>body{{max-width:1200px;margin:5vw auto;padding:0 24px;color:#172e41;font:16px/1.7 system-ui}}
    table{{width:100%;white-space:nowrap;border-collapse:collapse;font-variant-numeric:tabular-nums}}
    th,td{{padding:12px 8px;text-align:right;border-bottom:1px solid #dde5e7}}th:first-child{{text-align:left}}
    tr:last-child{{background:#e8f6f1}}details{{padding:10px 0;border-bottom:1px solid #e2e9ea}}
    summary{{cursor:pointer}}a{{color:#086856}}blockquote{{color:#536478}}p{{max-width:90ch}}</style>
    <h1>LGESQL 引用核查对照实验</h1>
    <p>JinmaoAPI · {plan["model"]} · {plan["reasoning_effort"].title()}　｜　199 篇去重候选，每组 51 篇</p>
    <div style="overflow:auto"><table><thead><tr><th>实验组</th><th>可读</th><th>定位</th><th>补查</th>
    <th>回查 / 提交 / 应答</th><th>有依据</th><th>正向</th><th>过滤</th><th>未知</th><th>Token</th><th>每篇有依据</th>
    </tr></thead><tbody>{''.join(rows)}</tbody></table></div>
    <p>A、B、D 使用同一名单。B 与 D 对比补查，C 与 D 对比筛选。C 按种子 42 随机抽样，两份名单重合 9 篇。
    固定上游检索后，A 单轮读短引，B 至 D 调用证据工具。补查范围见各论文的冻结材料。</p>
    <p>回查按提交短引计，须匹配指定 PDF 页。其余计数按论文去重。有依据指至少一处短引通过校验并获单篇归因。
    含待核查片段且没有正向证据的论文仍列未知。缺全文和未定位均保留在 51 篇中。Token 取成功批次的 DSH 用量，
    每篇有依据为总 Token 除以有依据篇数。自动回查无法衡量语义分类准确率。</p>
    <h2>逐篇核对</h2>{''.join(details)}</html>"""
    # The archived study has a separate interactive report with sensitivity analysis.
    output = folder / ("report-auto.html" if (folder / "diagnostics.json").exists() else "report.html")
    output.write_text(html, encoding="utf-8")
    return output
