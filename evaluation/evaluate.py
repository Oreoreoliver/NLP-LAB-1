"""Score three citation-evidence conditions against adjudicated JSONL cases."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dashboard.build_dashboard_data import _read_jsonl, valid_source_url
from handoff.module4.pdf_evidence import check_excerpt, normalized_pages, pdf_check_html, pdf_page


CONDITIONS = ("full", "single_pass", "no_evidence_followup")
CONDITION_NAMES = {"full": "完整流程", "single_pass": "单轮阅读", "no_evidence_followup": "关闭补查"}
PREDICTION_FIELDS = (
    "citation_context_status",
    "labels",
    "usage_known",
    "locator_verified",
)
LABEL_NAMES = {
    "method_adoption": "方法采用",
    "resource_reuse": "资源复用",
    "extension": "原作扩展",
    "positive_evaluation": "正面评价",
    "background_mention": "背景提及",
    "limitation_criticism": "局限讨论",
}
LABELS = set(LABEL_NAMES)
STATUSES = {
    "reviewed": "已核查", "grouped_attribution_ambiguous": "合引归因不明",
    "citation_not_located": "正文未定位", "reference_not_matched": "参考文献未匹配",
    "not_checked": "未核查",
}
FIELD_NAMES = {"citation_context_status": "核查状态", "labels": "引用性质", "usage_known": "用途已知",
               "locator_verified": "定位通过", "evidence": "短引或位置"}


def _validate_quotes(evidence: list[dict], name: str) -> None:
    if not isinstance(evidence, list):
        raise ValueError(f"{name} 证据应为数组")
    for item in evidence:
        if not isinstance(item, dict) or not isinstance(item.get("excerpt"), str) or not item["excerpt"].strip():
            raise ValueError(f"{name} 缺少原文短引，未提供证据时请用空数组")


def validate_annotation(entry: dict, name: str) -> None:
    status = entry.get("citation_context_status")
    if status not in STATUSES:
        raise ValueError(f"{name} 需要填写核查状态")
    labels = entry.get("labels")
    if not isinstance(labels, list) or not set(labels) <= LABELS:
        raise ValueError(f"{name} 引用标签无效")
    if entry.get("usage_known") is not bool(labels) or (status != "reviewed" and labels):
        raise ValueError(f"{name} 的核查状态、用途判断与标签不一致")
    if "locator_verified" not in entry or type(entry["locator_verified"]) not in (bool, type(None)):
        raise ValueError(f"{name} 的定位判断应为 true、false 或 null")
    evidence = entry.get("evidence")
    _validate_quotes(evidence, name)
    if status in ("reviewed", "grouped_attribution_ambiguous") and not evidence:
        raise ValueError(f"{name} 请提供定位证据，未定位时填空数组")
    if any(not item.get("locator") for item in evidence):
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
    end_to_end_tp = end_to_end_fp = end_to_end_fn = 0
    known_gold_count = 0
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
            if prediction.get("usage_known") is True or prediction.get("labels"):
                unknown_false_certain += 1
            elif prediction.get("usage_known") is False:
                unknown_retained += 1

        if gold.get("usage_known") is True and prediction.get("usage_known") is True:
            gold_labels = set(gold.get("labels", [])) & LABELS
            predicted_labels = set(prediction.get("labels", [])) & LABELS
            label_tp += len(gold_labels & predicted_labels)
            label_fp += len(predicted_labels - gold_labels)
            label_fn += len(gold_labels - predicted_labels)
            label_case_count += 1

        if gold.get("usage_known") is True:
            gold_labels = set(gold.get("labels", [])) & LABELS
            predicted_labels = set(prediction.get("labels", [])) & LABELS
            end_to_end_tp += len(gold_labels & predicted_labels)
            end_to_end_fp += len(predicted_labels - gold_labels)
            end_to_end_fn += len(gold_labels - predicted_labels)
            known_gold_count += 1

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
    end_to_end_f1_denominator = 2 * end_to_end_tp + end_to_end_fp + end_to_end_fn
    end_to_end_f1 = 2 * end_to_end_tp / end_to_end_f1_denominator if end_to_end_f1_denominator else None
    for cost in costs.values():
        if cost["available_cases"] == 0:
            cost["total"] = None
    return {
        "case_count": len(cases),
        "exact_match": {"correct": len(cases) - len(errors), "total": len(cases)},
        "known_coverage": {"identified": label_case_count, "total": len(cases) - unknown_gold_total},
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
        "end_to_end_label_micro": {
            "eligible_cases": known_gold_count,
            "tp": end_to_end_tp,
            "fp": end_to_end_fp,
            "fn": end_to_end_fn,
            "f1": end_to_end_f1,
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


def _formal_cases(records: list[dict]) -> list[dict]:
    return [row for row in records if row.get("source_kind") != "pilot" and row.get("is_pilot") is not True]


def _run_rows(path: Path, frozen: dict) -> dict:
    rows = _read_jsonl(path)
    indexed = {row["case_id"]: row for row in rows}
    if len(indexed) != len(rows) or indexed.keys() != frozen.keys():
        raise ValueError(f"{path.name} 有重复、缺失或额外案例，请与冻结清单核对")
    return indexed


def read_annotations(directory: Path, frozen: dict) -> dict:
    """Join both independent files by frozen case ID before comparison or scoring."""
    by_case = {key: {} for key in frozen}
    for person in ("A", "B"):
        rows = _run_rows(directory / f"annotations_{person}.jsonl", frozen)
        for key, entry in rows.items():
            del entry["case_id"]
            validate_annotation(entry, f"{key} 标注 {person}")
            by_case[key][person] = entry
    return by_case


def annotation_differences(annotations: dict) -> list[str]:
    first, second = annotations["A"], annotations["B"]
    differences = [field for field in ("citation_context_status", "usage_known", "locator_verified")
                   if first[field] != second[field]]
    if set(first["labels"]) != set(second["labels"]):
        differences.append("labels")
    if first["evidence"] != second["evidence"]:
        differences.append("evidence")
    return differences


def _run_prediction(row: dict, name: str, context: str) -> dict:
    key = row["case_id"]
    label = f"{key} 的 {name}"
    if row.get("condition") != name:
        raise ValueError(f"{label} 条件与文件名不一致")
    if row.get("initial_context") != context:
        raise ValueError(f"{label} 初始上下文与冻结输入不一致")
    for field in ("tool_calls", "followup_calls", "input_tokens", "output_tokens"):
        value = row.get(field)
        if field.endswith("_tokens") and value is None:
            continue
        if type(value) is not int or value < 0:
            raise ValueError(f"{label} 的 {field} 应为非负整数")
    if name == "single_pass" and row["tool_calls"]:
        raise ValueError(f"{label} 单轮阅读含工具调用")
    sources = row.get("followup_sources", [])
    if not isinstance(sources, list) or not all(valid_source_url(url) for url in sources):
        raise ValueError(f"{label} 补查来源须为 URL 列表")
    if row["followup_calls"] > row["tool_calls"] or (sources and not row["followup_calls"]):
        raise ValueError(f"{label} 补查记录与调用次数不一致")
    if name not in ("full", "no_bibliography_text") and row["followup_calls"]:
        raise ValueError(f"{label} 含证据触发的补查")
    try:
        answer = json.loads(row.get("raw_output", ""))
    except (TypeError, json.JSONDecodeError) as error:
        raise ValueError(f"{label} 原始输出须为 JSON 对象文本") from error
    if not isinstance(answer, dict):
        raise ValueError(f"{label} 原始输出须为 JSON 对象文本")
    return {
        **{field: answer[field] for field in (*PREDICTION_FIELDS, "evidence") if field in answer},
        **{field: row.get(field) for field in ("model_version", "prompt_version", "tool_calls",
                                                "input_tokens", "output_tokens", "followup_calls")},
        "followup_sources": sources,
    }


def _load_runs(directory: Path, frozen: dict, records: list[dict]) -> None:
    """Join independent run logs only in memory, leaving adjudication untouched."""
    inputs = _run_rows(directory / "inputs.jsonl", frozen)
    runs = {name: _run_rows(directory / f"{name}.jsonl", frozen) for name in CONDITIONS}
    for case in _formal_cases(records):
        key = case["case_id"]
        if key not in frozen:
            raise ValueError(f"{key} 不在冻结清单中")
        context = inputs[key]["initial_context"]
        digest = sha256(context.encode("utf-8")).hexdigest()
        if frozen[key].get("initial_context_sha256") != digest or case.get("initial_context_sha256") != digest:
            raise ValueError(f"{key} 初始上下文与冻结摘要不一致")
        if any(case.get("predictions", {}).values()):
            raise ValueError(f"{key} 已有手填预测，请勿与原始运行记录混用")
        case["initial_context"] = context
        case["predictions"] = {
            name: _run_prediction(rows[key], name, context) for name, rows in runs.items()
        }


def evaluate(records: list[dict], *, frozen_ids: set[str] | None = None) -> dict:
    cases = _formal_cases(records)
    submitted = {case["case_id"] for case in cases}
    if len(submitted) != len(cases):
        raise ValueError("存在重复 case_id，请核对冻结样本")
    if frozen_ids is not None and frozen_ids != submitted:
        raise ValueError(f"仲裁文件与冻结清单的案例不一致：{sorted(frozen_ids ^ submitted)}")
    models = set()
    for case in cases:
        key = case["case_id"]
        decision = case.get("adjudication")
        if frozen_ids is not None and not decision:
            raise ValueError(f"{key} 缺少仲裁记录")
        if decision is not None:
            if decision.get("status") != "confirmed" or not case.get("gold"):
                raise ValueError(f"{key} 尚未完成仲裁")
            if case.get("disagreements") and not decision.get("reason", "").strip():
                raise ValueError(f"{key} 缺少分歧仲裁理由")
            validate_annotation(case["gold"], f"{key} 仲裁")
        else:
            _validate_quotes(case["gold"].get("evidence", []), f"{key} 仲裁")
        for condition in CONDITIONS:
            prediction = case.get("predictions", {}).get(condition)
            if not prediction or not prediction.get("citation_context_status"):
                raise ValueError(f"{key} 缺少 {condition} 条件的结果")
            _validate_quotes(prediction.get("evidence", []), f"{key} 的 {condition}")
            if decision is not None:
                if not prediction.get("model_version") or not prediction.get("prompt_version"):
                    raise ValueError(f"{key} 的 {condition} 缺少模型或提示版本")
                if not isinstance(prediction.get("labels"), list) or not isinstance(prediction.get("usage_known"), bool):
                    raise ValueError(f"{key} 的 {condition} 缺少引用标签或用途判断")
                if prediction["citation_context_status"] not in STATUSES or not set(prediction["labels"]) <= LABELS:
                    raise ValueError(f"{key} 的 {condition} 含未定义的状态或引用标签")
                if type(prediction.get("locator_verified")) not in (bool, type(None)):
                    raise ValueError(f"{key} 的 {condition} 定位判断应为 true、false 或 null")
                models.add(prediction["model_version"])
    if len(models) > 1:
        raise ValueError("三种条件须使用同一模型版本")
    conditions = {condition: _score_condition(cases, condition) for condition in CONDITIONS}
    full_errors = {error["case_id"] for error in conditions["full"]["errors"]}
    comparisons = {}
    for baseline in ("single_pass", "no_evidence_followup"):
        baseline_errors = {error["case_id"] for error in conditions[baseline]["errors"]}
        comparisons[baseline] = {
            "full_only": sorted(baseline_errors - full_errors),
            "baseline_only": sorted(full_errors - baseline_errors),
            "both_correct": sorted(submitted - full_errors - baseline_errors),
            "both_incorrect": sorted(full_errors & baseline_errors),
        }
    return {
        "scope": "descriptive_results_for_frozen_adjudicated_cases",
        "case_count": len(cases),
        "pilot_cases_excluded": len(records) - len(cases),
        "conditions": conditions,
        "paired_exact_match": comparisons,
        "interpretation": "结果仅描述本次冻结并经人工仲裁的样本。",
    }


def _sample_scope(cases: list[dict], frozen: dict) -> dict:
    scope = {"located": [], "ambiguous": [], "background_or_limitation": [], "unavailable": [],
             "access_recorded": 0}
    for case in cases:
        key = case["case_id"]
        gold = case["gold"]
        if gold["citation_context_status"] == "reviewed":
            if gold.get("locator_verified") is True and gold.get("evidence"):
                scope["located"].append(key)
            if gold.get("labels") and set(gold["labels"]) <= {"background_mention", "limitation_criticism"}:
                scope["background_or_limitation"].append(key)
        if gold["citation_context_status"] == "grouped_attribution_ambiguous":
            scope["ambiguous"].append(key)
        access = frozen.get(key, {}).get("fulltext_status")
        if access:
            scope["access_recorded"] += 1
            if access == "unavailable":
                scope["unavailable"].append(key)
    return scope


def frozen_pdf_pages(directory: Path, case: dict) -> dict[int, str] | None:
    material = case.get("fulltext", {})
    local = material.get("local_file")
    if not local:
        return None
    digest = material["sha256"]
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or local != f"sources/{digest}.pdf":
        raise ValueError(f'{case["case_id"]} 的冻结 PDF 文件名与摘要不一致')
    content = (directory / local).read_bytes()
    if sha256(content).hexdigest() != digest:
        raise ValueError(f'{case["case_id"]} 的冻结 PDF 已变更')
    return normalized_pages(content)


def quote_check(pages: dict[int, str] | None, item: dict) -> dict:
    page = pdf_page(item.get("locator"))
    if pages is None:
        check = {"status": "no_pdf", "message": "无冻结 PDF"}
    elif not pages:
        check = {"status": "unreadable", "message": "PDF 无法解析"}
    else:
        check = check_excerpt(pages, page, item["excerpt"])
    return {"page": page, **check}


def _audit_evidence(records: list[dict], frozen: dict, directory: Path, result: dict) -> None:
    """Check submitted quotes against the shared PDF, keeping human and model counts separate."""
    reviews = {}
    annotations = {}
    if frozen and any((directory / f"annotations_{person}.jsonl").is_file() for person in ("A", "B")):
        annotations = read_annotations(directory, frozen)
    disagreements = []
    evidence_only = []
    quote_counts = {
        name: {"cases_with_quotes": 0, "submitted": 0, "checked": 0, "matched": 0, "mismatch_cases": []}
        for name in ("gold", *CONDITIONS)
    }
    cases = _formal_cases(records)
    for case in cases:
        key = case["case_id"]
        source = frozen.get(key, case)
        for field in ("target_work_id", "citing_work_id", "fulltext", "run_id", "fulltext_status"):
            if source.get(field) != case.get(field):
                raise ValueError(f"{key} 的 {field} 与冻结清单不一致")
        material = source.get("fulltext", {})
        local = material.get("local_file") if key in frozen else None
        pages = frozen_pdf_pages(directory, source) if local else None
        review = {
            "target": source.get("target_title") or source.get("target_work_id"),
            "citing": source.get("citing_title") or source.get("citing_work_id"),
            "version": material.get("version"), "local_file": local,
            "url": material.get("final_url") or material.get("url"),
            "reason": (case.get("adjudication") or {}).get("reason"),
            "judgments": {},
        }
        if "initial_context_sha256" in source and key in frozen:
            full = case["predictions"]["full"]
            review["initial_context"] = case["initial_context"]
            review["initial_context_sha256"] = source["initial_context_sha256"]
            review["followup_calls"] = full["followup_calls"]
            review["followup_sources"] = full["followup_sources"]
        if annotations:
            pair = annotations[key]
            differences = annotation_differences(pair)
            if pair != case.get("annotations") or differences != case.get("disagreements"):
                raise ValueError(f"{key} 的仲裁记录与原始标注或冻结材料不一致")
            review["disagreements"] = differences
            if differences == ["evidence"]:
                evidence_only.append(key)
            elif differences:
                disagreements.append(key)
        entries = {"gold": case["gold"], **annotations.get(key, {})}
        entries.update((name, case["predictions"][name]) for name in CONDITIONS)
        for name, entry in entries.items():
            review["judgments"][name] = {field: entry.get(field) for field in PREDICTION_FIELDS}
            checks = [{"locator": item.get("locator"), "excerpt": item["excerpt"], **quote_check(pages, item)}
                      for item in entry.get("evidence", [])]
            review[name] = checks
            if name in quote_counts:
                counts = quote_counts[name]
                counts["cases_with_quotes"] += bool(checks)
                counts["submitted"] += len(checks)
                if pages:
                    checked = [item for item in checks if item["page"] is not None]
                    matched = sum(item["status"] == "matched" for item in checked)
                    counts["checked"] += len(checked)
                    counts["matched"] += matched
                    if matched < len(checked):
                        counts["mismatch_cases"].append(key)
        reviews[key] = review
    result["gold_pdf_quotes"] = quote_counts["gold"]
    for name, metrics in result["conditions"].items():
        metrics["pdf_quotes"] = quote_counts[name]
    result["evidence_review"] = reviews
    result["annotation_audit"] = {"verified_cases": len(annotations), "judgment_disagreements": disagreements,
                                  "evidence_only": evidence_only}
    result["sample_scope"] = _sample_scope(cases, frozen)


def _annotation_summary(result: dict) -> str:
    audit = result["annotation_audit"]
    if not audit["verified_cases"]:
        return "未核对两份独立标注。"
    return (f'已核对双人原始标注 {audit["verified_cases"]} 例 · 判断分歧 {len(audit["judgment_disagreements"])} 例'
            f' · 仅短引或位置不同 {len(audit["evidence_only"])} 例')


def _gold_quote_summary(result: dict) -> str:
    quotes = result["gold_pdf_quotes"]
    return (f'仲裁短引 {quotes["submitted"]} 条，按页核对 {quotes["checked"]} 条，'
            f'匹配 {quotes["matched"]} 条')


def _scope_counts(result: dict) -> dict[str, str]:
    scope = result["sample_scope"]
    recorded = scope["access_recorded"]
    return {
        "已核查且定位通过": f'{len(scope["located"])} / {result["case_count"]}',
        "合引归因不明": f'{len(scope["ambiguous"])} / {result["case_count"]}',
        "仅背景或局限": f'{len(scope["background_or_limitation"])} / {result["case_count"]}',
        "全文不可得": f'{len(scope["unavailable"])} / {recorded}' if recorded else "无冻结获取记录",
    }


def _audit_summary(result: dict) -> str:
    audit = result["input_audit"]
    if not audit["verified_cases"]:
        return "使用汇总预测，未核对三组运行的初始上下文。"
    return (f'三组运行记录的初始上下文与冻结输入一致 {audit["verified_cases"]} / {result["case_count"]} 例'
            f' · 完整流程中由证据触发的补查共 {audit["followup_calls"]} 次')


def _comparison_groups(result: dict, baseline: str) -> dict[str, list]:
    groups = result["paired_exact_match"][baseline]
    return {
        "仅完整流程符合": groups["full_only"],
        f"仅{CONDITION_NAMES[baseline]}符合": groups["baseline_only"],
        "双方均符合": groups["both_correct"],
        "双方均有偏差": groups["both_incorrect"],
    }


def _render_markdown(result: dict) -> str:
    lines = [
        "# 对照评测结果",
        "",
        f"纳入案例数：{result['case_count']}。练习 pilot 排除：{result['pilot_cases_excluded']}。",
        "",
        result["interpretation"],
        "",
        _audit_summary(result),
        "",
        _annotation_summary(result),
        "",
        _gold_quote_summary(result),
        "",
        " · ".join(f"{name} {count}" for name, count in _scope_counts(result).items()),
        "",
    ]
    mismatches = result["gold_pdf_quotes"]["mismatch_cases"]
    if mismatches:
        lines.extend(["仲裁短引指定页未匹配 · " + "、".join(mismatches), ""])
    for key, review in result["evidence_review"].items():
        if review.get("disagreements"):
            fields = "、".join(FIELD_NAMES[field] for field in review["disagreements"])
            lines.append(f'- `{key}` 分歧涉及{fields}。仲裁理由为{review["reason"]}')
    lines.extend(["", "## 同一案例上的整例判断与仲裁对照", ""])
    for baseline in result["paired_exact_match"]:
        lines.extend([f'### 完整流程与{CONDITION_NAMES[baseline]}', ""])
        for label, keys in _comparison_groups(result, baseline).items():
            examples = "、".join(f"`{key}`" for key in keys)
            lines.append(f'- {label} {len(keys)} / {result["case_count"]} 例 {examples}'.rstrip())
        lines.append("")
    for condition, metrics in result["conditions"].items():
        micro = metrics["label_micro"]
        unknown = metrics["unknown_retention"]
        exact = metrics["exact_match"]
        known = metrics["known_coverage"]
        quotes = metrics["pdf_quotes"]
        lines.extend([
            f"## {condition}",
            "",
            f"整例一致 {exact['correct']}/{exact['total']}，已知用途覆盖 {known['identified']}/{known['total']}",
            f"提交短引 {quotes['cases_with_quotes']} 例，共 {quotes['submitted']} 条，"
            f"冻结 PDF 指定页匹配 {quotes['matched']}/{quotes['checked']} 条",
            f"状态准确：{metrics['status_accuracy']['correct']}/{metrics['status_accuracy']['total']}",
            f"模型/提示版本：`{json.dumps(metrics['versions_used'], ensure_ascii=False)}`",
            f"状态混淆计数：`{json.dumps(metrics['status_confusion'], ensure_ascii=False)}`",
            f"已作答案例标签 micro P/R/F1：{micro['precision']} / {micro['recall']} / {micro['f1']}，"
            f"判断正确 {micro['correct_judgments']}/{micro['total_judgments']}（准确率 {micro['accuracy']}），"
            f"TP/FP/FN={micro['tp']}/{micro['fp']}/{micro['fn']}，可评案例={micro['eligible_cases']}",
            f"端到端标签 micro F1（弃答计漏判）：{metrics['end_to_end_label_micro']['f1']}，"
            f"TP/FP/FN={metrics['end_to_end_label_micro']['tp']}/"
            f"{metrics['end_to_end_label_micro']['fp']}/{metrics['end_to_end_label_micro']['fn']}，"
            f"仲裁已知案例={metrics['end_to_end_label_micro']['eligible_cases']}",
            f"未知保留：{unknown['retained']}/{unknown['total']}，错误确定={unknown['false_certain']}，错误确定率={unknown['false_certain_rate']}",
            f"定位正确：{metrics['locator_accuracy']['correct']}/{metrics['locator_accuracy']['total']}",
            "成本：",
        ])
        for field, cost in metrics["costs"].items():
            lines.append(f"- {field} 总数 {cost['total']}，可统计案例 {cost['available_cases']}")
        if quotes["mismatch_cases"]:
            lines.append("指定页未匹配的案例 · " + "、".join(quotes["mismatch_cases"]))
        lines.extend(["", "错误案例："])
        if metrics["errors"]:
            for error in metrics["errors"]:
                lines.append(f"- `{error['case_id']}`：`{json.dumps(error['differences'], ensure_ascii=False)}`")
        else:
            lines.append("- 无")
        lines.append("")
    return "\n".join(lines)


def _display_value(field: str, value) -> str:
    if field == "labels":
        return "、".join(LABEL_NAMES.get(label, label) for label in value) or "无"
    if field == "citation_context_status":
        return STATUSES.get(value, str(value))
    return {True: "是", False: "否", None: "未提供"}[value]


def _review_html(key: str, review: dict, anchor: str, source_dir: str) -> str:
    title = f'{key} · {review["citing"]}' if review["citing"] else key
    if review.get("disagreements"):
        title = "有分歧 · " + title
    parts = [
        f'<details class="review"><summary>{html.escape(str(title))}</summary><article id="{anchor}">',
        f'<p>代表作 · {html.escape(str(review["target"] or "未提供"))}</p>',
    ]
    version = html.escape(str(review["version"] or "版本未注明"))
    url = f'{source_dir}/{review["local_file"]}'
    if review["local_file"]:
        parts.append(f'<a href="{url}">冻结 PDF · {version} ↗</a>')
    elif valid_source_url(review["url"]):
        parts.append(f'<a href="{html.escape(review["url"])}">原文 · {version} ↗</a>')
    if "initial_context" in review:
        parts.append(
            '<details class="context"><summary>查看三组共同输入</summary>'
            f'<pre>{html.escape(review["initial_context"])}</pre>'
            f'<p class="muted">SHA-256 · {review["initial_context_sha256"]}</p></details>'
        )

    def judgment(name: str, title: str) -> str:
        vote = review["judgments"][name]
        status = _display_value("citation_context_status", vote["citation_context_status"])
        labels = _display_value("labels", vote["labels"]) if vote["labels"] else "用途未知"
        if vote["usage_known"] is True and not vote["labels"]:
            labels = "标为用途已知，未给出标签"
        elif vote["usage_known"] is False and vote["labels"]:
            labels = f"标为用途未知，同时给出{labels}"
        locator = {True: "定位通过", False: "定位有误", None: "定位未判定"}[vote["locator_verified"]]
        content = [f'<h3>{title} · {html.escape(status)} · {html.escape(labels)}</h3>',
                   f'<p class="muted">{locator}</p>']
        if not review[name]:
            content.append('<p class="muted">未提供短引</p>')
        for item in review[name]:
            position = item["locator"]
            message = pdf_check_html(item, url if review["local_file"] else None)
            if isinstance(position, dict):
                position = " · ".join(
                    f"第 {value} 页" if field == "page" else f"{field} {value}"
                    for field, value in position.items() if field != "page" or item["status"] != "matched"
                )
            if position or not item["locator"]:
                message = f'{html.escape(str(position or "位置未提供"))} · {message}'
            content.append(f'<p class="muted">{message}</p>'
                           f'<blockquote>{html.escape(item["excerpt"])}</blockquote>')
        return "<div>" + "".join(content) + "</div>"

    if "disagreements" in review:
        differences = "、".join(FIELD_NAMES[field] for field in review["disagreements"])
        parts.append(f'<p class="difference">分歧涉及{differences}</p>' if differences else "<p>两份标注一致</p>")
        parts.append(f'<div class="pair">{judgment("A", "标注 A")}{judgment("B", "标注 B")}</div>')
    parts.append(judgment("gold", "人工仲裁"))
    if review["reason"]:
        parts.append(f'<p>仲裁理由 · {html.escape(review["reason"])}</p>')
    for name, title in CONDITION_NAMES.items():
        parts.append(judgment(name, title))
    if "initial_context" in review:
        parts.append(f'<p>完整流程补查 {review["followup_calls"]} 次</p>')
        for url_found in review["followup_sources"]:
            link = html.escape(url_found)
            parts.append(f'<p><a href="{link}">{link} ↗</a></p>')
    return "".join(parts) + '<p><a href="#comparison">返回逐例对照 ↑</a></p></article></details>'


def _render_html(result: dict, source_dir: str) -> str:
    def ratio(count: int, total: int) -> str:
        return f"{count} / {total}" if total else "—"

    anchors = {key: f"review-{index}" for index, key in enumerate(result["evidence_review"])}
    reviews = [_review_html(key, review, anchors[key], source_dir)
               for key, review in result["evidence_review"].items()]
    comparisons = []
    for baseline in result["paired_exact_match"]:
        groups = _comparison_groups(result, baseline)
        counts = " · ".join(f"{label} {len(keys)} 例" for label, keys in list(groups.items())[:2])
        comparisons.append(f'<details class="comparison"><summary>完整流程与{CONDITION_NAMES[baseline]}'
                           f'<span>{counts}</span></summary><div class="pair">')
        for label, keys in groups.items():
            links = []
            for key in keys:
                calls = result["evidence_review"][key].get("followup_calls")
                note = f"（补查 {calls} 次）" if calls is not None else ""
                links.append(f'<a href="#{anchors[key]}">{html.escape(str(key))}{note}</a>')
            comparisons.append(f'<div><b>{label} {ratio(len(keys), result["case_count"])}</b>'
                               f'<p>{" · ".join(links)}</p></div>')
        comparisons.append("</div></details>")
    rows = []
    details = []
    audit = result["annotation_audit"]
    sample = " · ".join(f"{name} {count}" for name, count in _scope_counts(result).items())
    annotation_links = ""
    if audit["verified_cases"]:
        annotation_links = " · ".join(
            f'<a href="{source_dir}/annotations_{person}.jsonl">原始标注 {person}</a>' for person in ("A", "B")
        )
    for keys, title in ((audit["judgment_disagreements"], "判断分歧"),
                        (audit["evidence_only"], "仅证据不同"),
                        (result["gold_pdf_quotes"]["mismatch_cases"], "仲裁短引指定页未匹配")):
        if keys:
            links = " · ".join(f'<a href="#{anchors[key]}">复核 {html.escape(str(key))}</a>' for key in keys)
            annotation_links += f'<p>{title} · {links}</p>'
    run_links = ""
    if result["input_audit"]["verified_cases"]:
        files = {"inputs": "冻结输入", **CONDITION_NAMES}
        run_links = " · ".join(
            f'<a href="{source_dir}/model_runs/{name}.jsonl">{title}</a>' for name, title in files.items()
        )
        run_links = f'<p class="logs">原始记录 · {run_links}</p>'
    for condition, metrics in result["conditions"].items():
        status = metrics["status_accuracy"]
        locator = metrics["locator_accuracy"]
        labels = metrics["label_micro"]
        end_to_end = metrics["end_to_end_label_micro"]
        unknown = metrics["unknown_retention"]
        exact = metrics["exact_match"]
        known = metrics["known_coverage"]
        quotes = metrics["pdf_quotes"]
        f1 = "—" if labels["f1"] is None else f'{labels["f1"]:.1%}'
        end_to_end_f1 = "—" if end_to_end["f1"] is None else f'{end_to_end["f1"]:.1%}'
        match = ratio(quotes["matched"], quotes["checked"])
        name = CONDITION_NAMES[condition]
        rows.append(
            f'<tr><th><a href="#{condition}">{name}</a></th>'
            f'<td><b>{ratio(exact["correct"], exact["total"])}</b></td>'
            f'<td>{ratio(status["correct"], status["total"])}</td>'
            f'<td>{ratio(known["identified"], known["total"])}</td><td>{f1}</td><td>{end_to_end_f1}</td>'
            f'<td>{ratio(unknown["retained"], unknown["total"])}</td>'
            f'<td>{ratio(locator["correct"], locator["total"])}</td><td>{match}</td></tr>'
        )
        details.append(f'<section id="{condition}"><h2>{name}</h2>')
        costs = []
        for key, title in (("tool_calls", "工具调用"), ("input_tokens", "输入 token"), ("output_tokens", "输出 token")):
            cost = metrics["costs"][key]
            value = cost["total"] if cost["total"] is not None else "未知"
            costs.append(f'{title} {value}（{cost["available_cases"]} 例可统计）')
        details.append(
            f'<p>标签判断正确 {ratio(labels["correct_judgments"], labels["total_judgments"])}'
            f' · 未知误判为确定 {unknown["false_certain"]} 例'
            f' · {quotes["cases_with_quotes"]} 例提供短引，共 {quotes["submitted"]} 条，'
            f'{quotes["checked"]} 条可按页核对</p><p class="muted">{" · ".join(costs)}</p>'
        )
        if quotes["mismatch_cases"]:
            links = " · ".join(f'<a href="#{anchors[key]}">{html.escape(str(key))}</a>'
                               for key in quotes["mismatch_cases"])
            details.append(f'<p>指定页未匹配 · {links}</p>')
        details.append(f'<details><summary>错误案例 · {len(metrics["errors"])} 例</summary>')
        for error in metrics["errors"]:
            key = error["case_id"]
            details.append(f'<h3><a href="#{anchors[key]}">{html.escape(str(key))}</a></h3>')
            for field, diff in error["differences"].items():
                gold = html.escape(_display_value(field, diff["gold"]))
                predicted = html.escape(_display_value(field, diff["prediction"]))
                details.append(f'<p>{FIELD_NAMES[field]} · 仲裁 <b>{gold}</b> · 预测 {predicted}</p>')
        raw = json.dumps(metrics, ensure_ascii=False, indent=2)
        details.append('</details><details><summary>版本、混淆计数与完整指标</summary>'
                       f'<pre>{html.escape(raw)}</pre></details></section>')
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>对照评测结果</title>
<style>
body{{font:16px/1.65 Inter,"Segoe UI","Microsoft YaHei",sans-serif;max-width:1100px;margin:2rem auto;
padding:0 1rem;color:#181715;background:#faf9f6;overflow-wrap:anywhere}}
h1,h2{{font-family:"Noto Serif SC","Songti SC",SimSun,serif;font-weight:900}}
h1{{font-size:clamp(26px,3vw,36px);margin:0}}h2{{font-size:22px;margin:0 0 8px}}h3{{font-size:16px}}
section{{border-top:1px solid #aaa69a;padding:20px 0}}p{{margin:6px 0}}
.muted{{color:#625f56;font-size:14px}}.scroll{{overflow-x:auto;margin:20px 0 8px}}
table{{border-collapse:collapse;width:100%;white-space:nowrap;text-align:left;font-variant-numeric:tabular-nums}}
thead{{background:#181715;color:white}}td,th{{padding:12px 14px;border-bottom:1px solid #ddd9cf}}
tbody tr:nth-child(even),pre,blockquote{{background:#efede6}}
summary,a{{color:#282721;cursor:pointer}}details{{margin-top:10px}}
a{{text-underline-offset:4px}}a:hover,summary:hover{{color:#076951}}
.logs a{{white-space:nowrap}}.context pre{{max-height:45vh;overflow:auto}}
blockquote,pre{{white-space:pre-wrap;padding:1rem;margin:8px 0}}blockquote{{border-left:3px solid #181715}}
.review{{padding:.7rem 0;border-bottom:1px solid #ddd9cf}}article:target{{border-left:3px solid #bd8630;padding-left:16px}}
.pair{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}}
.pair>div{{border-top:1px solid #aaa69a}}article h3{{margin:14px 0 0}}
.difference{{color:#924a0c;font-weight:600}}.sample{{padding:14px 0;border-top:1px solid #ddd9cf}}
#comparison{{margin-top:24px;border-top:2px solid}}
.comparison{{background:white;border:1px solid #aaa69a;padding:12px 16px}}
.comparison summary{{font-weight:600}}.comparison span{{float:right;font-weight:400}}
.comparison[open] summary span{{display:none}}
.comparison .pair{{margin-top:16px}}.comparison .pair>div{{padding-top:8px}}
.comparison a{{display:inline-block;font-size:14px}}
[id]{{scroll-margin-top:24px}}article[id]{{scroll-margin-top:80px}}
@media (max-width:850px){{
  .pair{{grid-template-columns:1fr}}
  .comparison span{{display:block;float:none;font-size:14px;margin-top:4px}}
  table{{display:grid;grid-auto-flow:column;grid-template-rows:repeat(8,auto);
    grid-template-columns:1.45fr repeat(3,1fr);font-size:14px;white-space:normal}}
  thead,tbody,tr{{display:contents}}
  th,td{{padding:8px 3px;text-align:center;align-content:center}}
  thead th{{text-align:left;padding-left:6px;color:#181715;background:#efede6}}
  tr th:first-child{{background:#181715;color:white}}
  th a{{color:white}}
}}
</style><body><h1>对照评测结果</h1>
<p>纳入 {result["case_count"]} 例 · 排除练习样例 {result["pilot_cases_excluded"]} 例 · <a href="#review">逐例回查</a></p>
<p>{_audit_summary(result)}</p>{run_links}
<div class="scroll"><table><thead><tr><th>实验条件</th><th>整例一致</th><th>状态正确</th>
<th>已知用途覆盖</th><th>已作答案例 F1</th><th>端到端 F1</th><th>保留未知</th><th>定位判断一致</th><th>PDF 短引匹配</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
<p class="muted">整例一致要求状态、用途判断、标签集合和可评分的定位判断均与仲裁相符。已知用途覆盖显示仲裁已知的案例中有多少得到明确预测。“已作答案例 F1”只计算明确作答的案例，“端到端 F1”将已知用途上的弃答计为漏判。</p>
<p class="muted">PDF 匹配独立核对提交的原文与页码。缺少可核对材料时显示“—”。</p>
<section id="comparison"><h2>逐例对照</h2>
<p class="muted">按同一案例的整例判断与人工仲裁比对。{"括号内为完整流程的补查次数。" if run_links else ""}</p>
{"".join(comparisons)}</section>
<details class="sample"><summary>样本与仲裁 · {_annotation_summary(result)}</summary>
<p>{sample}</p><p class="muted">同一案例可覆盖多个情形。全文不可得按冻结时有获取记录的案例计数。</p>
<p>{_gold_quote_summary(result)}。回查结果供人工复核，三组评分各自使用模型提交的短引。</p>
{annotation_links}</details>
{"".join(details)}<section id="review"><h2>逐例回查</h2>{"".join(reviews)}</section>
<p>{html.escape(result["interpretation"])}</p></body></html>"""


def build(input_path: Path, output_dir: Path) -> dict:
    records = _read_jsonl(input_path)
    manifest = input_path.parent / "cases.jsonl"
    frozen = {}
    if manifest.is_file():
        for row in _read_jsonl(manifest):
            key = row["case_id"]
            if key in frozen:
                raise ValueError(f"冻结清单存在重复案例 {key}")
            frozen[key] = row
    runs = input_path.parent / "model_runs"
    has_contexts = any("initial_context_sha256" in row for row in frozen.values())
    if has_contexts:
        _load_runs(runs, frozen, records)
    elif runs.is_dir():
        raise ValueError("原始运行记录缺少冻结的初始上下文摘要，请用 --contexts 冻结样本")
    result = evaluate(records, frozen_ids=set(frozen) if manifest.is_file() else None)
    _audit_evidence(records, frozen, input_path.parent, result)
    result["input_audit"] = {
        "verified_cases": len(frozen) if has_contexts else 0,
        "followup_calls": sum(review["followup_calls"] for review in result["evidence_review"].values())
        if has_contexts else None,
    }
    # Both evaluation/results and reproduced/results refer to the same archived sources.
    source = input_path.resolve().parent
    source_dir = quote((Path(os.path.relpath(source.parent, output_dir)) / source.name).as_posix())
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "evaluation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output_dir / "evaluation.md").write_text(_render_markdown(result), encoding="utf-8")
    (output_dir / "evaluation.html").write_text(_render_html(result, source_dir), encoding="utf-8")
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
