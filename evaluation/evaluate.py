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


def _score_condition(cases: list[dict], condition: str) -> dict:
    status_confusion = {}
    status_correct = 0
    locator_correct = 0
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
        locator_correct += gold.get("locator_verified") == prediction.get("locator_verified")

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
            if field == "labels":
                gold_value = sorted(gold_value or [])
                predicted_value = sorted(predicted_value or [])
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
        "locator_accuracy": {"correct": locator_correct, "total": len(cases)},
        "costs": costs,
        "errors": errors,
    }


def evaluate(records: list[dict]) -> dict:
    cases = [
        row for row in records
        if row.get("source_kind") != "pilot" and row.get("is_pilot") is not True
    ]
    conditions = {condition: _score_condition(cases, condition) for condition in CONDITIONS}
    return {
        "scope": "descriptive_results_for_frozen_adjudicated_cases",
        "case_count": len(cases),
        "pilot_cases_excluded": len(records) - len(cases),
        "conditions": conditions,
        "interpretation": "Small-sample results describe only the frozen cases and are not generalized to other scholars or fields.",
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
    body = []
    for condition, metrics in result["conditions"].items():
        body.append(f"<section><h2>{html.escape(condition)}</h2>")
        body.append(f"<pre>{html.escape(json.dumps(metrics, ensure_ascii=False, indent=2))}</pre></section>")
    note = html.escape(result["interpretation"])
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width"><title>对照评测结果</title>'
        '<style>body{font:16px/1.6 system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#202124}section{border-top:1px solid #ccc;padding:1rem 0}pre{white-space:pre-wrap;background:#f4f4f4;padding:1rem}</style>'
        f"<h1>对照评测结果</h1><p>纳入案例数：{result['case_count']} · 排除 pilot：{result['pilot_cases_excluded']}</p>"
        f"<p>{note}</p>{''.join(body)}</html>"
    )


def build(input_path: Path, output_dir: Path) -> dict:
    records = [
        json.loads(line)
        for line in input_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    result = evaluate(records)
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
