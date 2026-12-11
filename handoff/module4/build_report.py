"""Build a traceable evidence ledger, coverage summary, and HTML report."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
from pathlib import Path
from urllib.parse import urlparse


REVIEWED_CONTEXT_STATUSES = {"reviewed"}
AMBIGUOUS_CONTEXT_STATUSES = {
    "ambiguous",
    "grouped_attribution_ambiguous",
    "grouped_citation_attribution_ambiguous",
}
LOCATED_CONTEXT_STATUSES = REVIEWED_CONTEXT_STATUSES | AMBIGUOUS_CONTEXT_STATUSES
LABELS = (
    "method_adoption",
    "resource_reuse",
    "extension",
    "positive_evaluation",
    "background_mention",
    "limitation_criticism",
)


def _read_input(path: Path) -> list[dict]:
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    payload = json.loads(path.read_text(encoding="utf-8"))
    if "occurrences" in payload:
        return [payload]

    context = payload.get("citation_context", {})
    reference = payload.get("reference_match", {})
    occurrence = {
        "evidence_key": f"{payload.get('pilot_id', 'pilot')}:1",
        "marker": context.get("citation_marker"),
        "locator": {"page": context.get("page")},
        "excerpt": context.get("excerpt"),
        "attribution_status": "ambiguous" if context.get("status") in AMBIGUOUS_CONTEXT_STATUSES else context.get("status"),
        "labels": context.get("labels_confirmed", []),
        "reason": context.get("provisional_interpretation"),
    }
    row = {
        "target_work_id": payload.get("target_work_id"),
        "target_title": payload.get("target_title"),
        "citing_work_id": payload.get("citing_work_id"),
        "citing_title": payload.get("citing_title"),
        "citing_doi": payload.get("citing_doi"),
        "fulltext": payload.get("fulltext", {}),
        "author_overlap": payload.get("citation_relationship", {}).get("shared_target_authors", []),
        "reference_match": reference,
        "citation_context": {"status": "grouped_attribution_ambiguous" if context.get("status") in AMBIGUOUS_CONTEXT_STATUSES else context.get("status")},
        "occurrences": [occurrence],
        "source_kind": "pilot",
        "source_url": payload.get("fulltext", {}).get("final_url") or payload.get("fulltext", {}).get("url"),
    }
    return [row]


def _pair_key(row: dict) -> tuple[str, str]:
    return str(row.get("target_work_id", "")), str(row.get("citing_work_id", ""))


def _is_pilot(row: dict) -> bool:
    return row.get("source_kind") == "pilot" or row.get("is_pilot") is True


def _evidence_id(row: dict, occurrence: dict, index: int) -> str:
    key = occurrence.get("evidence_key") or str(index)
    raw = "\0".join((*_pair_key(row), str(key)))
    return "E-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12].upper()


def _locator(value) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return ", ".join(
            f"{key}: {item}" for key, item in value.items()
            if type(item) is int or isinstance(item, str) and item.strip()
        )
    return str(value) if type(value) is int else ""


def _records_to_ledger(rows: list[dict]) -> list[dict]:
    ledger = []
    for row in sorted(rows, key=_pair_key):
        occurrences = row.get("occurrences", [])
        evidence = []
        for index, occurrence in enumerate(occurrences, 1):
            evidence.append({
                "evidence_id": _evidence_id(row, occurrence, index),
                "evidence_key": occurrence.get("evidence_key"),
                "marker": occurrence.get("marker") or occurrence.get("citation_marker"),
                "locator": _locator(occurrence.get("locator")) or _locator(occurrence.get("location")),
                "excerpt": occurrence.get("excerpt"),
                "attribution_status": occurrence.get("attribution_status") or (occurrence.get("attribution") or {}).get("status"),
                "labels": occurrence.get("labels") or occurrence.get("citation_types") or [],
                "reason": occurrence.get("reason") or occurrence.get("rationale"),
                "source_url": occurrence.get("source_url") or row.get("source_url") or row.get("fulltext", {}).get("final_url") or row.get("fulltext", {}).get("url"),
            })
        record = {
            "target_work_id": row.get("target_work_id"),
            "target_title": row.get("target_title"),
            "citing_work_id": row.get("citing_work_id"),
            "citing_title": row.get("citing_title"),
            "citing_doi": row.get("citing_doi"),
            "citing_authors": row.get("citing_authors", []),
            "author_overlap": row.get("author_overlap", []),
            "fulltext": row.get("fulltext", {}),
            "reference_match": row.get("reference_match", {}),
            "citation_context": row.get("citation_context", {}),
            "source_kind": "pilot" if _is_pilot(row) else row.get("source_kind", "formal"),
            "occurrences": evidence,
        }
        for item in evidence:
            item["confirmed_labels"] = _confirmed_labels(record, item)
        ledger.append(record)
    return ledger


def _retrieval_counts(path: Path | None) -> tuple[int | None, int | None]:
    if path is None:
        return None, None
    groups = json.loads(path.read_text(encoding="utf-8"))
    candidates = set()
    queued = set()
    for group in groups:
        target_id = group.get("target_work_id")
        for field in ("candidates", "important_scholar_citations"):
            for paper in group.get(field, []):
                citing_id = paper.get("citing_work_id")
                if target_id and citing_id:
                    candidates.add((target_id, citing_id))
        for handoff in group.get("fulltext_handoff", []):
            citing_id = handoff.get("citing_work_id")
            if target_id and citing_id:
                queued.add((target_id, citing_id))
    return len(candidates), len(queued)


def _ecosystem_records(path: Path | None) -> list[dict]:
    if path is None:
        return []
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    identified = []
    counts = {}
    for row in sorted(rows, key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True)):
        canonical = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12].upper()
        counts[digest] = counts.get(digest, 0) + 1
        identified.append({**row, "ecosystem_evidence_id": f"X-{digest}-{counts[digest]:03d}"})
    return identified


def _confirmed_labels(row: dict, occurrence: dict) -> list[str]:
    if (
        row["fulltext"].get("status") == "parsed"
        and row["reference_match"].get("status") in ("matched", "found")
        and row["citation_context"].get("status") in REVIEWED_CONTEXT_STATUSES
        and occurrence["attribution_status"] in (None, "attributed", "reviewed")
        and (occurrence["excerpt"] or "").strip()
        and occurrence["locator"]
    ):
        return [label for label in occurrence["labels"] if label in LABELS]
    return []


def _coverage(ledger: list[dict], retrieval_counts: tuple[int | None, int | None]) -> dict:
    formal = [row for row in ledger if row["source_kind"] != "pilot"]
    pair_count = len({(row["target_work_id"], row["citing_work_id"]) for row in formal})
    fulltext_attempted = [row for row in formal if row["fulltext"].get("status") not in (None, "not_attempted")]
    readable = [row for row in formal if row["fulltext"].get("status") == "parsed"]
    reference_matched = [row for row in readable if row["reference_match"].get("status") in ("matched", "found")]
    located = [row for row in reference_matched if row["citation_context"].get("status") in LOCATED_CONTEXT_STATUSES]
    ambiguous = [row for row in located if row["citation_context"].get("status") in AMBIGUOUS_CONTEXT_STATUSES]
    label_pairs = {label: set() for label in LABELS}
    for row in formal:
        pair = _pair_key(row)
        for occurrence in row["occurrences"]:
            for label in occurrence["confirmed_labels"]:
                label_pairs[label].add(pair)
    known_usage_pairs = set().union(*label_pairs.values())
    candidate_count, queued_count = retrieval_counts
    return {
        "scope": "formal_records_only",
        "pilot_records_excluded": sum(row["source_kind"] == "pilot" for row in ledger),
        "counting_unit": "distinct (target_work_id, citing_work_id) pairs",
        "retrieval_candidates": {"count": candidate_count, "denominator": candidate_count, "source": "05_citing_candidates.json" if candidate_count is not None else None},
        "entered_review_queue": {"count": pair_count, "denominator": queued_count, "source": "05_citing_candidates.json" if queued_count is not None else "citation_evidence.jsonl observed records"},
        "fulltext_attempted": {"count": len({ _pair_key(row) for row in fulltext_attempted }), "denominator": pair_count},
        "fulltext_readable": {"count": len({ _pair_key(row) for row in readable }), "denominator": len({ _pair_key(row) for row in fulltext_attempted })},
        "reference_matched": {"count": len({ _pair_key(row) for row in reference_matched }), "denominator": len({ _pair_key(row) for row in readable })},
        "body_context_located": {"count": len({ _pair_key(row) for row in located }), "denominator": len({ _pair_key(row) for row in reference_matched })},
        "grouped_attribution_ambiguous": {"count": len({ _pair_key(row) for row in ambiguous }), "denominator": len({ _pair_key(row) for row in located })},
        "confirmed_labels": {label: {"count": len(pairs), "denominator": len({ _pair_key(row) for row in located })} for label, pairs in label_pairs.items()},
        "usage_unknown": {"count": pair_count - len(known_usage_pairs), "denominator": pair_count},
    }


def _provenance(
    ledger: list[dict], input_path: Path, retrieval_input: Path | None, selected_input: Path | None
) -> dict:
    formal = [row for row in ledger if row["source_kind"] != "pilot"]
    checked_at = sorted({
        row["fulltext"].get("checked_at")
        for row in formal
        if row["fulltext"].get("checked_at")
    })
    return {
        "evidence_input": input_path.name,
        "retrieval_input": retrieval_input.name if retrieval_input else None,
        "selected_works_input": selected_input.name if selected_input else None,
        "formal_filter": "source_kind != pilot",
        "formal_pair_count": len({_pair_key(row) for row in formal}),
        "representative_work_ids": sorted({row["target_work_id"] for row in formal if row["target_work_id"]}),
        "fulltext_checked_at": checked_at,
    }


def _safe_link(url: str | None, label: str = "来源") -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return ""
    escaped = html.escape(url, quote=True)
    return f'<a href="{escaped}" rel="noreferrer">{html.escape(label)}</a>'


def _render_html(
    ledger: list[dict], coverage: dict, ecosystem_records: list[dict], selected_works: dict
) -> str:
    sections = []
    for row in ledger:
        context_status = row["citation_context"].get("status")
        entries = []
        for item in row["occurrences"]:
            attribution_status = item.get("attribution_status")
            labels = ", ".join(item["confirmed_labels"]) or "用途未确认"
            if (attribution_status or context_status) in AMBIGUOUS_CONTEXT_STATUSES:
                labels = "成组歧义，未确认目标论文贡献"
            entries.append(
                "<li>"
                f"<strong>{html.escape(item['evidence_id'])}</strong> "
                f"{html.escape(str(item.get('marker') or ''))} "
                f"{html.escape(item.get('locator', ''))} "
                f"<span>归因状态：{html.escape(str(attribution_status or '未知'))}</span> "
                f"<span>{html.escape(labels)}</span> "
                f"<blockquote>{html.escape(item.get('excerpt') or '尚无可引用原文')}</blockquote>"
                f"{html.escape(item.get('reason') or '')} {_safe_link(item.get('source_url'))}"
                "</li>"
            )
        pilot_note = '<p class="note">试跑练习记录，不计入正式覆盖统计。</p>' if row["source_kind"] == "pilot" else ""
        authors = html.escape(json.dumps(row["citing_authors"], ensure_ascii=False))
        overlap = html.escape(json.dumps(row["author_overlap"], ensure_ascii=False))
        fulltext = row["fulltext"]
        reference = row["reference_match"]
        selection = selected_works.get(row.get("target_work_id"), {})
        selection_reasons = selection.get("selection_reasons") or []
        selection_text = "；".join(str(reason) for reason in selection_reasons) or "未提供"
        model_reason = selection.get("model_selection_reason")
        ambiguity_note = ""
        if context_status in AMBIGUOUS_CONTEXT_STATUSES:
            ambiguity_note = (
                '<p class="note">成组引文无法将贡献单独归到目标代表作，'
                "不据此确认正面评价或方法采用。</p>"
            )
        sections.append(
            f"<section><h2>{html.escape(row.get('target_title') or row.get('target_work_id') or '代表作')}</h2>"
            f"<h3>{html.escape(row.get('citing_title') or row.get('citing_work_id') or '引用论文')}</h3>"
            f"<p>代表作选篇理由：{html.escape(selection_text)} · "
            f"模型选择理由：{html.escape(str(model_reason or '未提供'))}</p>"
            f"<p>引用作者：{authors} · 与目标学者重合：{overlap}</p>"
            f"<p>核查状态：{html.escape(str(context_status or '未知'))} · "
            f"全文：{html.escape(str(fulltext.get('status') or '未知'))} · "
            f"版本：{html.escape(str(fulltext.get('version') or '未知'))} "
            f"{_safe_link(fulltext.get('final_url') or fulltext.get('url'), '全文')}</p>"
            f"<p>参考文献匹配：{html.escape(str(reference.get('status') or '未知'))} · "
            f"标记：{html.escape(str(reference.get('marker') or reference.get('citation_marker') or '未知'))} · "
            f"位置：{html.escape(_locator(reference.get('locator') or reference.get('page')) or '未知')}</p>"
            f"{pilot_note}{ambiguity_note}<ul>{''.join(entries)}</ul></section>"
        )
    ecosystem_sections = []
    grouped_ecosystem = {}
    for row in ecosystem_records:
        grouped_ecosystem.setdefault(row["target_work_id"], []).append(row)
    for target_id, records in sorted(grouped_ecosystem.items()):
        target_title = next((row.get("target_title") for row in records if row.get("target_title")), target_id)
        entries = []
        for row in records:
            source_url = row.get("source_url") or row.get("evidence_url")
            resource_url = row.get("resource_url")
            entries.append(
                "<article>"
                f"<h4>{html.escape(str(row.get('resource_type') or '外部资源'))} · "
                f"{html.escape(str(row.get('external_user_or_project') or '未注明使用者/项目'))}</h4>"
                f"<p>资源：{_safe_link(resource_url, str(resource_url or '未提供'))}</p>"
                f"<p>关联依据：{html.escape(str(row.get('connection_basis') or '未提供'))}</p>"
                f"<blockquote>{html.escape(str(row.get('evidence_excerpt') or '未提供原文证据'))}</blockquote>"
                f"<p>检查日期：{html.escape(str(row.get('checked_at') or '未知'))} · "
                f"允许表述：{html.escape(str(row.get('allowed_conclusion') or '未提供'))} · "
                f"{_safe_link(source_url, '证据来源')}</p>"
                f"<small>{html.escape(row['ecosystem_evidence_id'])}</small></article>"
            )
        ecosystem_sections.append(
            f"<section><h3>{html.escape(str(target_title))}</h3>{''.join(entries)}</section>"
        )
    ecosystem_html = f"<h2>论文之外的影响证据</h2>{''.join(ecosystem_sections)}" if ecosystem_sections else ""
    coverage_text = html.escape(json.dumps(coverage, ensure_ascii=False, indent=2))
    provenance = coverage["provenance"]
    checked_at = ", ".join(provenance["fulltext_checked_at"]) or "未提供"
    representative_ids = ", ".join(provenance["representative_work_ids"]) or "无"
    provenance_html = (
        "<h2>数据范围</h2><p>正式证据来源："
        f"{html.escape(provenance['evidence_input'])}；检索队列来源："
        f"{html.escape(provenance['retrieval_input'] or '未提供')}；代表作来源："
        f"{html.escape(provenance['selected_works_input'] or '未提供')}；"
        f"筛选规则：{html.escape(provenance['formal_filter'])}；"
        f"全文检查时间：{html.escape(checked_at)}；"
        f"样本：{provenance['formal_pair_count']} 个论文对，代表作 {html.escape(representative_ids)}</p>"
    )
    return """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>引用证据报告</title>
<style>body{font:16px/1.6 system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#202124}section{border-top:1px solid #ccc;padding:1rem 0}article{border-top:1px solid #ddd;padding:.75rem 0}blockquote{margin:.5rem 0;padding:.5rem 1rem;border-left:3px solid #55746b;background:#f5f7f5}pre{white-space:pre-wrap;background:#f4f4f4;padding:1rem}.note{color:#805a00}</style>
<h1>引用证据报告</h1>""" + provenance_html + """<h2>覆盖统计</h2><pre>""" + coverage_text + """</pre>
<h2>逐篇证据</h2>""" + "".join(sections) + ecosystem_html + "</html>"


def build(
    input_path: Path,
    output_dir: Path,
    retrieval_input: Path | None = None,
    ecosystem_input: Path | None = None,
    selected_input: Path | None = None,
) -> dict:
    rows = _read_input(input_path)
    ledger = _records_to_ledger(rows)
    ecosystem_records = _ecosystem_records(ecosystem_input)
    coverage = _coverage(ledger, _retrieval_counts(retrieval_input))
    selected_works = {}
    if selected_input:
        selected_payload = json.loads(selected_input.read_text(encoding="utf-8"))
        selected_works = {
            work["openalex_id"]: work for work in selected_payload.get("works", [])
        }
    coverage["provenance"] = _provenance(ledger, input_path, retrieval_input, selected_input)
    coverage["ecosystem_impact"] = {
        "input_provided": ecosystem_input is not None,
        "record_count": len(ecosystem_records),
        "representative_work_count": len({row["target_work_id"] for row in ecosystem_records}),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "ledger.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in ledger), encoding="utf-8"
    )
    (output_dir / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output_dir / "ecosystem_evidence.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in ecosystem_records), encoding="utf-8"
    )
    (output_dir / "report.html").write_text(
        _render_html(ledger, coverage, ecosystem_records, selected_works), encoding="utf-8"
    )
    return coverage


def main() -> None:
    parser = argparse.ArgumentParser(description="Build module 4 evidence outputs")
    parser.add_argument("--input", required=True, type=Path, help="citation_evidence.jsonl or pilot JSON")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--retrieval-input", type=Path, help="05_citing_candidates.json for retrieval/queue denominators")
    parser.add_argument("--ecosystem-input", type=Path, help="ecosystem_evidence.jsonl with external-impact evidence")
    parser.add_argument("--selected-input", type=Path, help="04_selected_works.json for representative-work reasons")
    args = parser.parse_args()
    coverage = build(args.input, args.output_dir, args.retrieval_input, args.ecosystem_input, args.selected_input)
    print(json.dumps(coverage, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
