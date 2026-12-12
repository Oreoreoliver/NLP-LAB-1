"""Score three citation-evidence conditions against adjudicated JSONL cases."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path


CONDITIONS = ("full", "single_pass", "no_evidence_followup")
PREDICTION_FIELDS = (
    "citation_context_status",
    "labels",
    "usage_known",
    "locator_verified",
)
LABELS = {
    "method_adoption",
    "resource_reuse",
    "extension",
    "positive_evaluation",
    "background_mention",
    "limitation_criticism",
}


def validate_annotation(entry: dict, name: str) -> None:
    status = entry.get("citation_context_status")
    if status not in ("reviewed", "grouped_attribution_ambiguous", "citation_not_located",
                      "reference_not_matched", "not_checked"):
        raise ValueError(f"{name} 需要填写核查状态")
    labels = entry.get("labels")
    if not isinstance(labels, list) or not set(labels) <= LABELS:
        raise ValueError(f"{name} 引用标签无效")
    if entry.get("usage_known") is not bool(labels) or (status != "reviewed" and labels):
        raise ValueError(f"{name} 的核查状态、用途判断与标签不一致")
    if "locator_verified" not in entry or type(entry["locator_verified"]) not in (bool, type(None)):
        raise ValueError(f"{name} 的定位判断应为 true、false 或 null")
    evidence = entry.get("evidence")
    if not isinstance(evidence, list) or (status in ("reviewed", "grouped_attribution_ambiguous") and not evidence):
        raise ValueError(f"{name} 请提供定位证据，未定位时填空数组")
    if any(not item.get("locator") or not (item.get("excerpt") or "").strip() for item in evidence):
        raise ValueError(f"{name} 的每条证据都需要原文短引和位置")


def _score_condition(cases: list[dict], condition: str) -> dict:
    status_confusion = {}
    status_correct = 0
    locator_correct = 0
    locator_total = 0
    unknown_gold_total = 0
    unknown_retained = 0
    unknown_false_certain = 0
    label_tp = label_fp = label_fn = 0
    label_case_count = 0
    errors = []
    costs = {
        field: {"total": 0, "available_cases": 0}
        for field in ("tool_calls", "input_tokens", "output_tokens")
    }
    version_counts = {}

    for case in cases:
        gold = case["gold"]
        prediction = case["predictions"][condition]
        version = (prediction.get("model_version"), prediction.get("prompt_version"))
        version_counts[version] = version_counts.get(version, 0) + 1
        gold_status = gold["citation_context_status"]
        predicted_status = prediction.get("citation_context_status")
        status_confusion.setdefault(gold_status, {}).setdefault(predicted_status, 0)
        status_confusion[gold_status][predicted_status] += 1
        status_correct += gold_status == predicted_status
        if isinstance(gold.get("locator_verified"), bool):
            locator_total += 1
            locator_correct += gold["locator_verified"] is prediction.get("locator_verified")

        if gold.get("usage_known") is False:
            unknown_gold_total += 1
            if prediction.get("usage_known") is False:
                unknown_retained += 1
            elif prediction.get("usage_known") is True:
                unknown_false_certain += 1

        if gold.get("usage_known") is True and prediction.get("usage_known") is True:
            gold_labels = set(gold.get("labels", [])) & LABELS
            predicted_labels = set(prediction.get("labels", [])) & LABELS
            label_tp += len(gold_labels & predicted_labels)
            label_fp += len(predicted_labels - gold_labels)
            label_fn += len(gold_labels - predicted_labels)
            label_case_count += 1

        differences = {}
        for field in PREDICTION_FIELDS:
            gold_value = gold.get(field)
            predicted_value = prediction.get(field)
            if field == "locator_verified" and gold_value is None:
                continue
            if field == "labels":
                gold_value = sorted(set(gold_value or []))
                predicted_value = sorted(set(predicted_value or []))
            if gold_value != predicted_value:
                differences[field] = {"gold": gold_value, "prediction": predicted_value}
        if differences:
            errors.append({"case_id": case["case_id"], "differences": differences})

        for field in costs:
            value = prediction.get(field)
            if value is not None:
                costs[field]["total"] += value
                costs[field]["available_cases"] += 1

    label_total = label_case_count * len(LABELS)
    label_tn = label_total - label_tp - label_fp - label_fn
    label_precision = label_tp / (label_tp + label_fp) if label_tp + label_fp else None
    label_recall = label_tp / (label_tp + label_fn) if label_tp + label_fn else None
    label_f1_denominator = 2 * label_tp + label_fp + label_fn
    label_f1 = 2 * label_tp / label_f1_denominator if label_f1_denominator else None
    for cost in costs.values():
        if cost["available_cases"] == 0:
            cost["total"] = None
    return {
        "case_count": len(cases),
        "versions_used": [
            {"model_version": model, "prompt_version": prompt, "case_count": count}
            for (model, prompt), count in sorted(version_counts.items(), key=lambda item: str(item[0]))
        ],
        "status_accuracy": {"correct": status_correct, "total": len(cases)},
        "status_confusion": status_confusion,
        "label_micro": {
            "eligible_cases": label_case_count,
            "tp": label_tp,
            "fp": label_fp,
            "fn": label_fn,
            "tn": label_tn,
            "correct_judgments": label_tp + label_tn,
            "total_judgments": label_total,
            "accuracy": (label_tp + label_tn) / label_total if label_total else None,
            "precision": label_precision,
            "recall": label_recall,
            "f1": label_f1,
        },
        "unknown_retention": {
            "retained": unknown_retained,
            "total": unknown_gold_total,
            "false_certain": unknown_false_certain,
            "false_certain_rate": unknown_false_certain / unknown_gold_total if unknown_gold_total else None,
        },
        "locator_accuracy": {"correct": locator_correct, "total": locator_total},
        "costs": costs,
        "errors": errors,
    }


def evaluate(records: list[dict], *, frozen_ids: set[str] | None = None) -> dict:
    cases = [
        row for row in records
        if row.get("source_kind") != "pilot" and row.get("is_pilot") is not True
    ]
    submitted = {case["case_id"] for case in cases}
    if len(submitted) != len(cases):
        raise ValueError("存在重复 case_id，请核对冻结样本")
    if frozen_ids is not None and frozen_ids != submitted:
        raise ValueError(f"仲裁文件与冻结清单的案例不一致：{sorted(frozen_ids ^ submitted)}")
    models = set()
    for case in cases:
        key = case["case_id"]
        decision = case.get("adjudication")
        if decision is not None:
            if decision.get("status") != "confirmed" or not case.get("gold"):
                raise ValueError(f"{key} 尚未完成仲裁")
            if case.get("disagreements") and not decision.get("reason", "").strip():
                raise ValueError(f"{key} 缺少分歧仲裁理由")
            validate_annotation(case["gold"], f"{key} 仲裁")
        for condition in CONDITIONS:
            prediction = case.get("predictions", {}).get(condition)
            if not prediction or not prediction.get("citation_context_status"):
                raise ValueError(f"{key} 缺少 {condition} 条件的结果")
            if decision is not None:
                if not prediction.get("model_version") or not prediction.get("prompt_version"):
                    raise ValueError(f"{key} 的 {condition} 缺少模型或提示版本")
                if not isinstance(prediction.get("labels"), list) or not isinstance(prediction.get("usage_known"), bool):
                    raise ValueError(f"{key} 的 {condition} 缺少引用标签或用途判断")
                models.add(prediction["model_version"])
    if len(models) > 1:
        raise ValueError("三种条件须使用同一模型版本")
    conditions = {condition: _score_condition(cases, condition) for condition in CONDITIONS}
    return {
        "scope": "descriptive_results_for_frozen_adjudicated_cases",
        "case_count": len(cases),
        "pilot_cases_excluded": len(records) - len(cases),
        "conditions": conditions,
        "interpretation": "结果仅描述本次冻结并经人工仲裁的样本。",
    }


def _render_markdown(result: dict) -> str:
    lines = [
        "# 对照评测结果",
        "",
        f"纳入案例数：{result['case_count']}。练习 pilot 排除：{result['pilot_cases_excluded']}。",
        "",
        result["interpretation"],
        "",
    ]
    for condition, metrics in result["conditions"].items():
        micro = metrics["label_micro"]
        unknown = metrics["unknown_retention"]
        lines.extend([
            f"## {condition}",
            "",
            f"状态准确：{metrics['status_accuracy']['correct']}/{metrics['status_accuracy']['total']}",
            f"模型/提示版本：`{json.dumps(metrics['versions_used'], ensure_ascii=False)}`",
            f"状态混淆计数：`{json.dumps(metrics['status_confusion'], ensure_ascii=False)}`",
            f"标签 micro P/R/F1：{micro['precision']} / {micro['recall']} / {micro['f1']}，"
            f"判断正确 {micro['correct_judgments']}/{micro['total_judgments']}（准确率 {micro['accuracy']}），"
            f"TP/FP/FN={micro['tp']}/{micro['fp']}/{micro['fn']}，可评案例={micro['eligible_cases']}",
            f"未知保留：{unknown['retained']}/{unknown['total']}，错误确定={unknown['false_certain']}，错误确定率={unknown['false_certain_rate']}",
            f"定位正确：{metrics['locator_accuracy']['correct']}/{metrics['locator_accuracy']['total']}",
            "成本：",
        ])
        for field, cost in metrics["costs"].items():
            lines.append(f"- {field} 总数 {cost['total']}，可统计案例 {cost['available_cases']}")
        lines.extend(["", "错误案例："])
        if metrics["errors"]:
            for error in metrics["errors"]:
                lines.append(f"- `{error['case_id']}`：`{json.dumps(error['differences'], ensure_ascii=False)}`")
        else:
            lines.append("- 无")
        lines.append("")
    return "\n".join(lines)


def _render_html(result: dict) -> str:
    names = {"full": "完整流程", "single_pass": "单轮阅读", "no_evidence_followup": "关闭补查"}
    rows = []
    details = []
    for condition, metrics in result["conditions"].items():
        status = metrics["status_accuracy"]
        locator = metrics["locator_accuracy"]
        labels = metrics["label_micro"]
        unknown = metrics["unknown_retention"]
        f1 = "—" if labels["f1"] is None else f'{labels["f1"]:.1%}'
        rows.append(
            f'<tr><th>{names[condition]}</th><td>{status["correct"]} / {status["total"]}</td>'
            f'<td>{labels["correct_judgments"]} / {labels["total_judgments"]}</td>'
            f'<td>{f1}</td><td>{locator["correct"]} / {locator["total"]}</td>'
            f'<td>{unknown["retained"]} / {unknown["total"]}</td><td>{unknown["false_certain"]}</td></tr>'
        )
        details.append(f'<section><h2>{names[condition]}</h2>')
        costs = []
        for key, title in (("tool_calls", "工具调用"), ("input_tokens", "输入 token"), ("output_tokens", "输出 token")):
            cost = metrics["costs"][key]
            value = cost["total"] if cost["total"] is not None else "未知"
            costs.append(f'{title} {value}（{cost["available_cases"]} 例可统计）')
        details.append(f'<p>{" · ".join(costs)}</p>')
        details.append(f'<details><summary>错误案例 · {len(metrics["errors"])} 例</summary>')
        for error in metrics["errors"]:
            differences = json.dumps(error["differences"], ensure_ascii=False, indent=2)
            details.append(f'<h3>{html.escape(str(error["case_id"]))}</h3><pre>{html.escape(differences)}</pre>')
        raw = json.dumps(metrics, ensure_ascii=False, indent=2)
        details.append('</details><details><summary>版本、混淆计数与完整指标</summary>'
                       f'<pre>{html.escape(raw)}</pre></details></section>')
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>对照评测结果</title>'
        '<style>body{font:16px/1.65 system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#18243b}'
        'section{border-top:1px solid #dce1eb;padding:.6rem 0 1.2rem}h2{font-size:1.2rem}'
        'div{overflow-x:auto}table{border-collapse:collapse;width:100%;white-space:nowrap;text-align:left}'
        'thead,pre{background:#f4f5fb}td,th{padding:.55rem;border-bottom:1px solid #dce1eb}'
        'summary{color:#4036b4;cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:1rem}</style>'
        f'<h1>对照评测结果</h1><p>纳入 {result["case_count"]} 例 · 排除练习样例 {result["pilot_cases_excluded"]} 例</p>'
        '<div><table><thead><tr><th>实验条件</th><th>状态正确</th><th>标签判断正确</th><th>微平均 F1</th>'
        '<th>定位判断正确</th><th>保留未知</th><th>误判为确定</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
        '<p>标签按双方均能判定用途的案例计算，每例判断六项。定位以仲裁给出明确判断的案例为分母。</p>'
        f'{"".join(details)}<p>{html.escape(result["interpretation"])}</p></html>'
    )


def build(input_path: Path, output_dir: Path) -> dict:
    records = [
        json.loads(line)
        for line in input_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    manifest = input_path.parent / "cases.jsonl"
    frozen = None
    if manifest.is_file():
        frozen = {json.loads(line)["case_id"] for line in manifest.read_text(encoding="utf-8").splitlines() if line.strip()}
    result = evaluate(records, frozen_ids=frozen)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "evaluation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output_dir / "evaluation.md").write_text(_render_markdown(result), encoding="utf-8")
    (output_dir / "evaluation.html").write_text(_render_html(result), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate citation evidence conditions against adjudicated JSONL")
    parser.add_argument("--input", required=True, type=Path, help="adjudicated.jsonl")
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    result = build(args.input, args.output_dir)
    print(json.dumps({"case_count": result["case_count"], "output_dir": str(args.output_dir)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
