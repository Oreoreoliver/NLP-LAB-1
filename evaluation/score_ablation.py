"""Label-free paired evaluation of citation location and model evidence."""
import argparse
from collections import Counter
from copy import deepcopy
from html import escape
import json
from pathlib import Path
from unittest.mock import patch

from evaluation.evaluate import LABEL_NAMES, STATUSES, _run_prediction, _run_rows, frozen_pdf_pages, quote_check
from evaluation.run_ablation import ALL_CONDITIONS, MODEL, frozen_inputs, read_source
from handoff.module3.citation_locator import locate
from handoff.module3.pdf_parser import clean_text


def covers_marker(item, pages, hits):
    """Require an actual body occurrence inside the submitted span, including its full marker."""
    number = item["locator"]["page"]
    text = clean_text(pages[number - 1])
    excerpt = "".join(clean_text(item["excerpt"].strip("…")).split())
    compact = "".join(text.split())
    for hit in hits:
        if hit["locator"]["page"] != number:
            continue
        start = len("".join(text[:hit["locator"]["offset"]].split()))
        end = start + len("".join(hit["marker"].split()))
        # A match must begin no later than the marker and end no earlier than it.
        if compact.find(excerpt, max(0, end - len(excerpt)), start + len(excerpt)) >= 0:
            return True
    return False


def score(folder):
    cases, inputs = frozen_inputs(folder)
    directory = folder / "model_runs"
    runs = {name: _run_rows(directory / f"{name}.jsonl", cases) for name in ALL_CONDITIONS}
    ids = set()
    for name, rows in runs.items():
        for key, row in rows.items():
            if row["request_id"] in ids or row["model_version"] != MODEL or row["prompt_version"] != "frozen-pdf-v1":
                raise ValueError(f"Duplicate request or inconsistent model/prompt: {key} {name}")
            ids.add(row["request_id"])
            tools = row["tool_results"]
            if len(tools) != row["tool_calls"] or int("expansion" in tools) != row["followup_calls"]:
                raise ValueError(f"Tool log mismatch: {key} {name}")
    totals = {name: Counter() for name in ALL_CONDITIONS}
    locator = {"numeric_only": Counter(), "with_author_year": Counter()}
    details = {}
    for key, case in cases.items():
        expected = deepcopy(runs["full"][key]["tool_results"])
        if expected:
            basic = {"verification": expected["verification"]}
            if basic != runs["no_evidence_followup"][key]["tool_results"]:
                raise ValueError(f"Verification differs between conditions: {key}")
            expected["verification"]["reference"].pop("excerpt", None)
        if expected != runs["no_bibliography_text"][key]["tool_results"]:
            raise ValueError(f"Extra differences in diagnostic condition: {key}")
        context = json.loads(inputs[key]["initial_context"])
        pages = read_source(folder, case)
        normalized = frozen_pdf_pages(folder, case)
        detail = {"title": case["citing_title"], "pdf": case["fulltext"].get("local_file"),
                  "initial_passages": len(context["passages"]), "locator": {}, "runs": {}}
        details[key] = detail
        hits = []
        if pages:
            args = pages, case["target_title"], key
            with patch("handoff.module3.citation_locator.author_year_references", return_value=[]):
                numeric = locate(*args)
            for name, (ref, hits, _) in (("numeric_only", numeric), ("with_author_year", locate(*args))):
                stats = {"papers": 1, "references": int(ref["status"] == "matched"),
                         "located": int(bool(hits)), "passages": len(hits),
                         "matched": sum(quote_check(normalized, h)["status"] == "matched" for h in hits)}
                detail["locator"][name] = stats
                locator[name].update(stats)
        for name, rows in runs.items():
            pred = _run_prediction(rows[key], name, inputs[key]["initial_context"])
            evidence = pred["evidence"]
            checks = [quote_check(normalized, item) for item in evidence]
            ref = rows[key]["tool_results"].get("verification", {}).get("reference", {})
            bibliography = "".join(ref.get("excerpt", "").split())
            copied = any("".join(item["excerpt"].split()) in bibliography for item in evidence)
            matched = sum(c["status"] == "matched" for c in checks)
            anchored = any(c["status"] == "matched" and covers_marker(item, pages, hits)
                           for item, c in zip(evidence, checks))
            known = bool(pred["labels"]) or pred["usage_known"]
            abstained = not known and not evidence
            totals[name].update(
                cases=1, quotes=len(evidence), page_matches=matched, anchored_cases=int(anchored),
                claims=int(known), claims_without_anchor=int(known and not anchored),
                copied_reference=int(copied),
                unavailable=int(not pages), abstained_unavailable=int(not pages and abstained),
                correct_unavailable_status=int(not pages and pred["citation_context_status"] == "not_checked"),
                input_tokens=pred["input_tokens"], output_tokens=pred["output_tokens"],
                tool_calls=pred["tool_calls"], followups=pred["followup_calls"],
            )
            detail["runs"][name] = {"status": pred["citation_context_status"], "labels": pred["labels"],
                                    "known": known, "evidence": evidence, "checks": checks,
                                    "anchored": anchored, "copied_reference": copied,
                                    "expanded": bool(pred["followup_calls"])}
    paired = {}
    for baseline in ("single_pass", "no_evidence_followup", "no_bibliography_text"):
        groups = {k: [] for k in ("full_only", "baseline_only", "both", "neither")}
        for key, detail in details.items():
            flags = detail["runs"]["full"]["anchored"], detail["runs"][baseline]["anchored"]
            group = {(True, False): "full_only", (False, True): "baseline_only",
                     (True, True): "both", (False, False): "neither"}[flags]
            groups[group].append(key)
        paired[baseline] = groups
    return {"model": MODEL, "requests": len(ids), "locator": locator, "conditions": totals,
            "paired_anchor": paired, "details": details}


def render(result):
    names = {"single_pass": "单轮阅读", "no_evidence_followup": "核对定位", "full": "核对并扩读",
             "no_bibliography_text": "扩读并隐藏文末原文¹"}
    before, after = result["locator"]["numeric_only"], result["locator"]["with_author_year"]
    n = len(result["details"])
    parts = [f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LGESQL 引用证据消融实验</title>
<style>
body{{max-width:960px;margin:auto;padding:4vw;color:#182b3c;font:16px/1.7 system-ui,sans-serif}}
h1,h2{{line-height:1.3}}h2{{margin-top:2em}}a,strong{{color:#00665c}}small{{color:#536879}}
table{{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right}}th,td{{padding:.6em}}
th:first-child,td:first-child{{text-align:left}}th{{background:#edf4f3}}td,details{{border-bottom:1px solid #dbe3e8}}
summary{{cursor:pointer;padding:1em 0}}blockquote{{margin:.5em 0 1em;border-left:3px solid #90b7b2;padding-left:1em}}
details p{{margin-bottom:0}}div{{overflow:auto}}
</style><body><small>系统评测与对照实验　/　{n} 对引用　/　{result['requests']} 次独立判读</small>
<h1>LGESQL 的引用证据能否回到原文？</h1>
<p>在同一批 {after['papers']} 篇可读论文中，加入作者与年份识别后，能定位正文引用的论文从
<strong>{before['located']} 篇增至 {after['located']} 篇</strong>。匹配的文末条目从 {before['references']} 篇增至
{after['references']} 篇。定位器提取的 {after['passages']} 条短引中，{after['matched']} 条可在指定页回查。</p>
<h2>模型交回的证据</h2>
<p>各组使用同一份冻结输入和 Qwen3-4B-Instruct-2507。先按页核对模型提交的文字，再检查短引是否完整覆盖正文中指向 LGESQL 的引用标记。合引也可通过位置核验，贡献归属仍需另行判定。</p>
<div><table><tr><th>实验条件</th><th>指定页匹配 / 提交</th><th>覆盖正文标记 / 全部</th>
<th>扩读次数</th><th>总 token</th></tr>"""]
    for name, label in names.items():
        s = result["conditions"][name]
        parts.append(f"<tr><td>{label}</td><td>{s['page_matches']} / {s['quotes']}</td>"
                     f"<td>{s['anchored_cases']} / {n}</td><td>{s['followups']}</td>"
                     f"<td>{s['input_tokens'] + s['output_tokens']:,}</td></tr>")
    parts.append("""</table></div><p><small>¹ 观察前三组结果后追加的诊断组。只移除工具返回的参考文献原文。
本实验采用自动核验，没有人工标签，未计算引用意图准确率或 F1。</small></p>
<p><a href="README.md">实验方法与结论</a>　<a href="results.json">逐例数据</a></p>
<h2>逐篇回查</h2><p>展开论文查看模型输出。页码链接指向冻结 PDF。</p>""")
    for key, case in result["details"].items():
        parts.append(f'<details><summary>{escape(case["title"])} <small>{key.split("-")[-1]}</small></summary>')
        if not case["pdf"]:
            parts.append("<strong>本次未取得全文</strong>")
        for name, label in names.items():
            run = case["runs"][name]
            labels = "、".join(LABEL_NAMES[x] for x in run["labels"])
            parts.append(f'<p><b>{label}</b> · {STATUSES[run["status"]]}　{labels}</p>')
            for item, check in zip(run["evidence"], run["checks"]):
                message = check["message"]
                if case["pdf"]:
                    message = f'<a href="{case["pdf"]}#page={check["page"]}">{message}</a>'
                flag = "覆盖正文标记" if run["anchored"] else "未通过正文标记核验"
                note = " · 短引出现在工具返回的文末条目中" if run["copied_reference"] else ""
                parts.append(f'<small>{message} · {flag}{note}</small><blockquote>{escape(item["excerpt"])}</blockquote>')
        parts.append("</details>")
    return "\n".join(parts) + "</body></html>"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    directory = parser.parse_args().folder
    result = score(directory)
    (directory / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (directory / "report.html").write_text(render(result), encoding="utf-8")
    print(json.dumps(result["conditions"], indent=2))
