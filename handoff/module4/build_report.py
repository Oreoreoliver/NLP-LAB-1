"""Build a traceable evidence ledger, coverage summary, and HTML report."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import shutil
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dashboard.build_dashboard_data import _sourced_honors, _work_key, pack, valid_source_url, version_aliases
from citation_screening import identifier
from handoff.module4.pdf_evidence import check_pdf, pdf_check_html, pdf_page


REVIEWED_CONTEXT_STATUSES = {"reviewed"}
AMBIGUOUS_CONTEXT_STATUSES = {
    "ambiguous",
    "grouped_attribution_ambiguous",
    "grouped_citation_attribution_ambiguous",
}
LOCATED_CONTEXT_STATUSES = REVIEWED_CONTEXT_STATUSES | AMBIGUOUS_CONTEXT_STATUSES
LABEL_NAMES = {
    "method_adoption": "方法采用", "extension": "基于原作扩展", "resource_reuse": "数据或资源复用",
    "positive_evaluation": "明确正面评价", "limitation_criticism": "负向评价或局限讨论",
    "background_mention": "背景提及",
}
POSITIVE_LABELS = {"method_adoption", "extension", "resource_reuse", "positive_evaluation"}
OUTCOME_NAMES = {"positive": "正向影响", "filtered": "已过滤", "unknown": "用途未知"}
DEFERRED_REASONS = {
    "budget": "超出核查名额", "unavailable": "全文不可得", "unreadable": "全文无法解析",
    "fulltext_without_reference_match": "参考文献未匹配", "reference_matched": "正文引用未定位",
}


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
        "decision_trace": payload.get("decision_trace", []),
    }
    if "manual_corrections" in payload:
        row["manual_corrections"] = payload["manual_corrections"]
    if "pilot_id" in payload:
        row["pilot_id"] = payload["pilot_id"]
    return [row]


def _pair_key(row: dict) -> tuple[str, str]:
    target = row.get("target_work_id") or ""
    citing = row.get("citing_work_id") or ""
    return _work_key(target) or target, _work_key(citing) or citing


def _is_pilot(row: dict) -> bool:
    return row.get("source_kind") == "pilot" or row.get("is_pilot") is True


def _evidence_id(row: dict, occurrence: dict) -> str:
    key = occurrence.get("evidence_key") or json.dumps(
        [occurrence.get("locator") or occurrence.get("location"), occurrence.get("excerpt")], sort_keys=True
    )
    pair = [f"https://openalex.org/{value}" if _work_key(value) else value for value in _pair_key(row)]
    raw = "\0".join((*pair, str(key)))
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


def _records_to_ledger(rows: list[dict], aliases: dict, pilot_retrieval: bool) -> list[dict]:
    by_pair = {}
    for row in sorted(rows, key=_pair_key):
        pair = _pair_key(row)
        original_id = pair[1]
        retained = aliases.get(pair) if _is_pilot(row) == pilot_retrieval else None
        if retained:
            row = {**row, "citing_work_id": retained}
            pair = (pair[0], retained)
        occurrences = row.get("occurrences", [])
        evidence = []
        for occurrence in occurrences:
            locator = occurrence.get("locator")
            position = _locator(locator)
            if not position:
                locator = occurrence.get("location")
                position = _locator(locator)
            excerpt = occurrence.get("excerpt")
            quote = (occurrence.get("classification") or {}).get("quote")
            # 让紧随引文的评价依据一并参加 PDF 回查并展示，保留模块三原始定位片段。
            if excerpt and isinstance(quote, str) and quote.startswith(excerpt):
                excerpt = quote
            evidence.append({
                "evidence_id": _evidence_id(row, occurrence),
                "evidence_key": occurrence.get("evidence_key"),
                "marker": occurrence.get("marker") or occurrence.get("citation_marker"),
                "locator": position,
                "pdf_page": pdf_page(locator),
                "excerpt": excerpt,
                "attribution_status": occurrence.get("attribution_status") or (occurrence.get("attribution") or {}).get("status"),
                "classification": occurrence.get("classification"),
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
            "citation_relations": [row["citation_relation"]] if row.get("citation_relation") else [],
            "fulltext": row.get("fulltext", {}),
            "reference_match": row.get("reference_match", {}),
            "citation_context": row.get("citation_context", {}),
            "source_kind": "pilot" if _is_pilot(row) else row.get("source_kind", "formal"),
            "decision_trace": list(row.get("decision_trace", [])),
            "occurrences": evidence,
        }
        if "manual_corrections" in row:
            record["manual_corrections"] = row["manual_corrections"]
        if "pilot_id" in row:
            record["pilot_id"] = row["pilot_id"]
        if retained:
            record["merged_work_ids"] = [original_id]
        if pair in by_pair:
            previous = by_pair[pair]
            if previous["source_kind"] != record["source_kind"]:
                raise ValueError(f"Conflicting formal/pilot records for {pair}")
            if any(previous[key] != record[key] for key in ("fulltext", "reference_match", "citation_context")):
                raise ValueError(f"Conflicting reviews for {pair}. Supply one review per paper pair.")
            if previous["author_overlap"] is None and record["author_overlap"] is not None:
                previous["author_overlap"] = []
            for key in ("occurrences", "decision_trace", "manual_corrections", "merged_work_ids",
                        "author_overlap", "citation_relations"):
                for item in record.get(key) or []:
                    if item not in previous.setdefault(key, []):
                        previous[key].append(item)
        else:
            by_pair[pair] = record
    for record in by_pair.values():
        # 版本归并后仍保留各版本原始关系。旧版 author_overlap 只记录目标学者姓名。
        relations = record["citation_relations"]
        labels = []
        if record["author_overlap"]:
            labels.append("目标学者本人（" + "、".join(record["author_overlap"]) + "）")
        elif any(r.get("target_author_present") for r in relations):
            labels.append("目标学者本人")
        if any(r.get("original_coauthor_present") for r in relations):
            labels.append("原作合作者")
        record["overlap_labels"] = labels
        evidence = record["occurrences"]
        if len({item["evidence_id"] for item in evidence}) != len(evidence):
            raise ValueError(f"Use distinct evidence_key values for {_pair_key(record)}")
    return list(by_pair.values())


def _retrieval_summary(groups: list[dict] | None) -> dict:
    candidate_titles = {}
    memberships = {field: set() for field in (
        "candidates", "outside_budget", "important_scholar_citations", "fulltext_handoff"
    )}
    deferred = {}
    preflight_scope = set()
    queue_targets = set()
    totals = {field: None for field in ("matched_count", "pool_count")}
    if groups is None:
        return {"memberships": memberships, "queue_targets": queue_targets, "titles": candidate_titles,
                "candidate_count": None, "queue_size": None, "deferred_count": None,
                "preflight_scope": None, "totals": {
                    **totals, "selected_count": None, "important_scholar_count": None}}
    retrieved = [group for group in groups if group.get("status") != "query_failed"]
    for group in retrieved:
        target_id = _pair_key(group)[0]
        if "fulltext_handoff" in group:
            queue_targets.add(target_id)
        if "preflight_deferred_handoff" in group:
            preflight_scope.update((target_id, _pair_key(paper)[1]) for paper in group.get("fulltext_handoff", []))
            for paper in group["preflight_deferred_handoff"]:
                check = paper.get("preflight", {})
                reason = "budget" if check.get("deferred_reason") == "budget" else check.get("readiness")
                deferred[target_id, _pair_key(paper)[1]] = DEFERRED_REASONS.get(reason, "预检暂缓")
        for field, pairs in memberships.items():
            for paper in group.get(field, []):
                citing_id = _pair_key(paper)[1]
                if target_id and citing_id:
                    pairs.add((target_id, citing_id))
                    if field != "fulltext_handoff":
                        candidate_titles.setdefault((target_id, citing_id), paper.get("title"))
    for field in totals:
        if groups and all(field in group for group in groups):
            totals[field] = sum(group[field] for group in groups)
    totals["selected_count"] = (
        len(memberships["candidates"]) if all("candidates" in group for group in groups) else None
    )
    totals["important_scholar_count"] = (
        len(memberships["important_scholar_citations"])
        if groups and all("important_scholar_citations" in group for group in groups) else None
    )
    return {
        "memberships": memberships,
        "titles": candidate_titles,
        "queue_targets": queue_targets,
        "candidate_count": len(candidate_titles) if retrieved or not groups else None,
        "queue_size": len(memberships["fulltext_handoff"])
        if retrieved and all("fulltext_handoff" in group for group in retrieved) else None,
        "deferred_count": len(deferred),
        "deferred": deferred,
        "preflight_scope": len(preflight_scope | deferred.keys())
        if any("preflight_deferred_handoff" in group for group in retrieved) else None,
        "totals": totals,
    }


def _matches_author(honor: dict, author: dict) -> bool:
    identity = honor.get("author") or {}
    orcid = identifier(identity.get("orcid") or honor.get("orcid"))
    if orcid and author.get("orcid"):
        return orcid == identifier(author["orcid"])
    author_id = identifier(identity.get("id") or honor.get("openalex_id"))
    if author_id:
        return author_id == identifier(author.get("id"))
    return not orcid and honor["name"].strip().casefold() == (author.get("name") or "").strip().casefold()


def _attach_retrieval_metadata(ledger: list[dict], groups: list[dict], dsh_run: Path | None, pilot: bool) -> None:
    checks = []
    if dsh_run and (dsh_run / "result/06_decisions.json").is_file():
        events = json.loads((dsh_run / "result/06_decisions.json").read_text(encoding="utf-8"))
        checks = [event for event in events if event.get("outcome") == "verified"
                  and event.get("action") in ("verify_citing_author", "verify_discovered_honor")]
    by_pair = {}
    for group in groups:
        target = _pair_key(group)[0]
        for field in ("candidates", "outside_budget", "important_scholar_citations"):
            for paper in group.get(field, []):
                by_pair.setdefault((target, _pair_key(paper)[1]), []).append(paper)
    for row in ledger:
        if _is_pilot(row) != pilot:
            continue
        papers = by_pair.get(_pair_key(row), [])
        if not row["citing_authors"]:
            byline = next((paper["authors"] for paper in papers if paper.get("authors")), [])
            if byline:
                row["retrieval_authors"] = [author["name"] for author in byline if author.get("name")]
        if pilot:
            continue
        authors = [author for paper in papers for author in paper.get("authors", [])]
        honors = []
        for paper in papers:
            for honor in _sourced_honors(paper.get("honors") or []):
                if honor not in honors and any(_matches_author(honor, author) for author in authors):
                    honors.append(honor)
        # DSH reuses a verified author across papers. Match the source record, never just the name.
        for honor in honors:
            source = {key: value for key, value in honor.items()
                      if key not in ("author", "matched_by", "timing", "status")}
            for event in checks:
                if source in event["evidence"]:
                    honor["source_decision"] = {key: event[key] for key in
                                                ("model_reason", "selected_block_ids", "source_ref") if event.get(key)}
                    break
        row["verified_honors"] = honors


def _attach_decisions(ledger: list[dict], path: Path | None, aliases: dict) -> None:
    if path is None:
        return
    by_pair = {_pair_key(row): row for row in ledger}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        decision = json.loads(line)
        if not all(isinstance(decision.get(field), str) and decision[field].strip()
                   for field in ("target_work_id", "citing_work_id")):
            raise ValueError("Decision rows require target_work_id and citing_work_id")
        pair = _pair_key(decision)
        if pair not in by_pair and pair in aliases:
            pair = (pair[0], aliases[pair])
        row = by_pair.get(pair)
        if row is None:
            raise ValueError(f"Orphan decision for {pair}")
        if "source_kind" in decision and decision["source_kind"] != row["source_kind"]:
            raise ValueError(f"Conflicting formal/pilot decision for {pair}")
        step = {key: value for key, value in decision.items()
                if key not in ("target_work_id", "citing_work_id", "source_kind")}
        if step not in row["decision_trace"]:
            row["decision_trace"].append(step)


def _ecosystem_records(path: Path | None, pilot_target: str | None) -> list[dict]:
    if path is None:
        return []
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    identified = []
    counts = {}
    fields = {
        "target_work_id": "代表作 ID", "resource_type": "资源类型",
        "external_user_or_project": "外部使用者或项目", "connection_basis": "关联依据",
        "evidence_excerpt": "原文短引", "checked_at": "检查日期", "allowed_conclusion": "允许表述",
    }
    for row in sorted(rows, key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True)):
        canonical = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12].upper()
        counts[digest] = counts.get(digest, 0) + 1
        missing = [name for key, name in fields.items() if not (row.get(key) or "").strip()]
        if not valid_source_url(row.get("resource_url")):
            missing.append("有效资源链接")
        source = row.get("source_url") or row.get("evidence_url")
        if source and not valid_source_url(source):
            missing.append("有效证据来源链接")
        reason = "缺少" + "、".join(missing) if missing else None
        preview = False
        if _is_pilot(row) and not missing:
            reason = "练习样例"
            preview = _pair_key(row)[0] == pilot_target
        work_id = _work_key(row.get("target_work_id") or "")
        if work_id and not row.get("target_url"):
            row["target_url"] = f"https://openalex.org/{work_id}"
        identified.append({**row, "ecosystem_evidence_id": f"X-{digest}-{counts[digest]:03d}",
                           "exclusion_reason": reason, "pilot_preview": preview})
    return identified


def _passage_supported(row: dict, occurrence: dict) -> bool:
    if not (row["body_context_located"] and (occurrence["excerpt"] or "").strip() and occurrence["locator"]):
        return False
    audit = row.get("pdf_audit")
    if audit:
        if audit["status"] != "parsed":
            return False
        if "reference" in audit and audit["reference"]["status"] not in ("matched", "text_only"):
            return False
        if occurrence["pdf_check"]["status"] not in ("matched", "text_only"):
            return False
    return True


def _confirmed_labels(row: dict, occurrence: dict) -> list[str]:
    context = row["citation_context"].get("status")
    attribution = occurrence["attribution_status"]
    classification = occurrence["classification"]
    if classification is not None or attribution == "supported":
        # Module 3 keeps the pair not_checked when another passage still needs review.
        if attribution != "supported" or not classification or classification.get("status") != "accepted":
            return []
        if classification.get("needs_followup") or context not in ("reviewed", "not_checked"):
            return []
    elif context not in REVIEWED_CONTEXT_STATUSES or attribution not in (None, "attributed", "reviewed"):
        return []
    return [label for label in LABEL_NAMES if label in occurrence["labels"]]


def _coverage(ledger: list[dict], retrieval: dict) -> dict:
    formal = [row for row in ledger if row["source_kind"] != "pilot"]
    formal_pairs = {_pair_key(row) for row in formal}
    pair_count = len(formal_pairs)
    fulltext_attempted = [row for row in formal if row["fulltext"].get("status") not in (None, "not_attempted")]
    readable = [row for row in formal if row["fulltext"].get("status") == "parsed"]
    reference_matched = [row for row in readable if row["reference_match"].get("status") in ("matched", "found")]
    located = [row for row in formal if row["body_context_located"]]
    grouped = [row for row in formal if any(
        item["attribution_status"] in AMBIGUOUS_CONTEXT_STATUSES for item in row["occurrences"]
    )]
    grouped_with_individual = [row for row in grouped if any(
        item["confirmed_labels"] for item in row["occurrences"]
    )]
    label_pairs = {label: set() for label in LABEL_NAMES}
    for row in formal:
        pair = _pair_key(row)
        for occurrence in row["occurrences"]:
            for label in occurrence["confirmed_labels"]:
                label_pairs[label].add(pair)
    outcomes = {key: sum(row["outcome"] == key for row in formal) for key in OUTCOME_NAMES}
    excerpts = [item for row in formal for item in row["occurrences"] if (item["excerpt"] or "").strip()]
    matched = sum(item.get("pdf_check", {}).get("status") == "matched" for item in excerpts)
    candidate_count = retrieval["candidate_count"]
    queued_count = retrieval["queue_size"]
    queue_targets = retrieval["queue_targets"]
    queued = retrieval["memberships"]["fulltext_handoff"]
    handoffs = {}
    for target in sorted(queue_targets):
        expected = {citing for work, citing in queued if work == target}
        received = {citing for work, citing in formal_pairs if work == target}
        handoffs[target] = {
            "size": len(expected), "returned": len(expected & received),
            "pending": sorted(expected - received), "outside": sorted(received - expected),
        }
        gaps = {citing: reason for (work, citing), reason in retrieval["deferred"].items() if work == target}
        if gaps:
            handoffs[target]["deferred"] = gaps
    queue_observed_count = sum(item["returned"] for item in handoffs.values()) if handoffs else pair_count
    return {
        "scope": "formal_records_only",
        "pilot_records_excluded": sum(row["source_kind"] == "pilot" for row in ledger),
        "counting_unit": "distinct (target_work_id, citing_work_id) pairs",
        "retrieval_candidates": {"count": candidate_count, "denominator": candidate_count, "source": "05_citing_candidates.json" if candidate_count is not None else None},
        "entered_review_queue": {"count": queue_observed_count, "denominator": queued_count, "source": "05_citing_candidates.json" if queue_targets else "citation_evidence.jsonl observed records"},
        "preflight_deferred": {"count": retrieval["deferred_count"], "denominator": retrieval["preflight_scope"]},
        "explicit_queue_size": len(queued) if queue_targets else None,
        "outside_queue_count": sum(len(item["outside"]) for item in handoffs.values()) if handoffs else None,
        "handoff_by_work": handoffs,
        "retrieval_totals": retrieval["totals"],
        "fulltext_attempted": {"count": len(fulltext_attempted), "denominator": pair_count},
        "fulltext_readable": {"count": len(readable), "denominator": len(fulltext_attempted)},
        "reference_matched": {"count": len(reference_matched), "denominator": len(readable)},
        "body_context_located": {"count": len(located), "denominator": len(reference_matched)},
        "supported_pairs": {"count": len(set().union(*label_pairs.values())), "denominator": pair_count},
        "grouped_attribution_ambiguous": {"count": len(grouped), "denominator": pair_count},
        "grouped_only": {"count": len(grouped) - len(grouped_with_individual), "denominator": pair_count},
        "grouped_with_individual": {"count": len(grouped_with_individual), "denominator": pair_count},
        "confirmed_labels": {label: {"count": len(pairs), "denominator": len(located)}
                             for label, pairs in label_pairs.items()},
        "outcomes": outcomes,
        "pdf_excerpt_matches": {"count": matched, "denominator": len(excerpts)},
        "usage_unknown": {"count": outcomes["unknown"], "denominator": pair_count},
        "unknown_reasons": dict(Counter(row["unknown_reason"] for row in formal if row["outcome"] == "unknown")),
    }


def _dsh_scope(run: Path, selected: dict, groups: list[dict], evidence: list[dict]) -> dict:
    result = run / "result"
    config = json.loads((result / "input.json").read_text(encoding="utf-8"))
    identity = json.loads((result / "01_identity.json").read_text(encoding="utf-8"))["identity"]
    status = json.loads((run / "status.json").read_text(encoding="utf-8"))["status"]
    by_target = {_pair_key(group)[0]: group for group in groups}
    if by_target.keys() != selected.keys():
        raise ValueError(f"{run.name} 的代表作与检索结果不一致：{sorted(by_target.keys() ^ selected.keys())}")
    for row in evidence:
        target, citing = _pair_key(row)
        if _is_pilot(row) or target not in selected or row.get("run_id", run.name) != run.name:
            raise ValueError(f"证据与 DSH 运行 {run.name} 不一致：{target} {citing}")

    works = {}
    for target, work in selected.items():
        group = by_target[target]
        info = {"title": work["title"], "status": group.get("status", "retrieved"),
                "model_selection_reason": work.get("model_selection_reason")}
        if info["status"] == "query_failed":
            info["error"] = group["error"]
        else:
            for field in ("source", "retrieved_at", "matched_count", "pool_count", "unique_count"):
                info[field] = group[field]
        works[target] = info

    screening = config["citation_screening"]
    return {
        "run_id": run.name, "retrieval_status": status,
        "scholar": identity["display_name"], "scholar_id": identity.get("openalex_id"),
        "research_focus": config.get("research_focus"),
        "min_citation_candidates": config.get("min_citation_candidates"),
        "from_year": screening.get("from_year"), "to_year": screening.get("to_year"),
        "work_types": screening.get("work_types", []), "pool_limit": screening["pool_limit"],
        "discovery_limit": screening.get("discovery_limit"),
        "citation_limit": config["citation_limit"], "works": works,
    }


def _selection_scope(payload: dict, minimum: int | None) -> dict:
    """Describe the pre-selection query separately from subsequent citation coverage."""
    selected = len(payload["works"])
    summary = [f"入选 {selected} 篇代表作"]
    scope = {"selected": selected, "eligible": payload.get("eligible_count"),
             "limit": payload.get("requested_limit"), "minimum": minimum}
    if payload.get("scholar_name"):
        scope["scholar_name"] = payload["scholar_name"]
    if scope["eligible"] is not None:
        summary.insert(0, f'归属核验后可选 {scope["eligible"]} 篇')
    if scope["limit"] is not None:
        summary.append(f'选篇上限 {scope["limit"]} 篇')
    if minimum == 0:
        summary.append("未设引用候选数门槛")
    elif minimum is not None:
        summary.append(f"每篇至少返回 {minimum} 篇引用候选")
    checks = payload.get("candidate_coverage")
    if checks:
        # The staged run saves count/eligible. The CLI export saves returned_count/status.
        failed = sum(row.get("count", row.get("returned_count")) is None for row in checks)
        passed = sum(row.get("eligible", row.get("status") == "eligible") for row in checks)
        below = len(checks) - passed - failed
        scope["precheck"] = {"total": len(checks), "passed": passed, "below": below, "failed": failed}
        summary.append(f"预查 {len(checks)} 篇，达标 {passed} 篇，未达标 {below} 篇，查询失败 {failed} 篇")
    elif minimum:
        summary.append("未提供逐篇预查结果")
    scope["summary"] = " · ".join(summary)
    return scope


def _provenance(
    ledger: list[dict], input_path: Path | None, retrieval_input: Path | None, selected_input: Path | None
) -> dict:
    formal = [row for row in ledger if row["source_kind"] != "pilot"]
    checked_at = sorted({
        row["fulltext"].get("checked_at")
        for row in formal
        if row["fulltext"].get("checked_at")
    })
    return {
        "evidence_input": input_path.name if input_path else None,
        "retrieval_input": retrieval_input.name if retrieval_input else None,
        "selected_works_input": selected_input.name if selected_input else None,
        "formal_filter": "source_kind != pilot",
        "formal_pair_count": len({_pair_key(row) for row in formal}),
        "representative_work_ids": sorted({row["target_work_id"] for row in formal if row["target_work_id"]}),
        "fulltext_checked_at": checked_at,
    }


def _safe_link(url: str | None, label: str = "来源") -> str:
    if not valid_source_url(url):
        return ""
    escaped = html.escape(url, quote=True)
    return f'<a href="{escaped}" rel="noreferrer">{html.escape(label)}</a>'


def _outcome(labels: set[str], pending: bool) -> str:
    if labels & POSITIVE_LABELS:
        return "positive"
    return "filtered" if labels and not pending else "unknown"


def _unknown_reason(row: dict) -> str:
    status = row["fulltext"].get("status")
    if status != "parsed":
        return {"unavailable": "缺少全文", "unreadable": "全文无法解析",
                "not_attempted": "尚未尝试获取全文"}.get(status, "全文状态未记录")
    hits = row["occurrences"]
    if any(hit["confirmed_labels"] for hit in hits):
        return "部分已核查"
    if hits and all(hit["attribution_status"] in AMBIGUOUS_CONTEXT_STATUSES for hit in hits):
        return "仅合引，归因不明"
    context = row["citation_context"].get("status")
    if context == "reference_not_matched" or row["reference_match"].get("status") == "unmatched":
        return "参考文献未匹配"
    if context == "citation_not_located":
        return "正文引用未定位"
    return "已定位，待核查" if row["body_context_located"] else "用途未确认"


def _assess_passages(row: dict) -> None:
    status = row["citation_context"].get("status")
    pending = status == "not_checked" and any(
        item["locator"] and (item["excerpt"] or "").strip() for item in row["occurrences"]
    )
    row["body_context_located"] = (
        row["fulltext"].get("status") == "parsed"
        and row["reference_match"].get("status") in ("matched", "found")
        and (status in LOCATED_CONTEXT_STATUSES or pending)
    )
    support = Counter()
    for item in row["occurrences"]:
        item["confirmed_labels"] = []
        if not _passage_supported(row, item):
            continue
        if item["attribution_status"] in AMBIGUOUS_CONTEXT_STATUSES:
            group = (item["classification"] or {}).get("group_labels", [])
            item["group_labels"] = [label for label in LABEL_NAMES if label in group]
            continue
        item["confirmed_labels"] = _confirmed_labels(row, item)
        support.update(item["confirmed_labels"])
    row["outcome"] = _outcome(set(support), pending)
    if row["outcome"] == "unknown":
        row["unknown_reason"] = _unknown_reason(row)

    for item in row["occurrences"]:
        if not (item["excerpt"] or "").strip():
            continue
        lost = {label for label in item["confirmed_labels"] if support[label] == 1}
        remaining = set(support) - lost
        result = _outcome(remaining, pending)
        change = "仍归为" if result == row["outcome"] else "改列为"
        note = f"这篇引用论文{change}「{OUTCOME_NAMES[result]}」。"
        if lost:
            names = "、".join(LABEL_NAMES[key] for key in LABEL_NAMES if key in lost)
            note += f"其余材料不足以确认{names}。"
        elif not item["confirmed_labels"]:
            note += "这段原文未用于确认引用性质。"
        if remaining:
            names = "、".join(LABEL_NAMES[key] for key in LABEL_NAMES if key in remaining)
            note += f"这篇论文的其余证据仍支持{names}。"
        item["without_passage"] = note


def _text(value) -> str:
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    return html.escape(str(value))


def _pdf_note(audit: dict, check: dict | None) -> str:
    if not check:
        return ""
    url = f'sources/{audit["sha256"]}.pdf' if audit.get("bundled") else None
    return pdf_check_html(check, url)


def _paper_link(target: str, citing: str, pilot: bool, label: str) -> str:
    query = urlencode({"target": target, "citing": citing, "source": "pilot" if pilot else "formal"})
    return f'<a class="atlas" href="dashboard/index.html?{_text(query)}">{_text(label)} ↗</a>'


def _handoff_html(target: str, queue: dict, titles: dict, with_dashboard: bool) -> str:
    summary = f'全文交接 · 已回传 {queue["returned"]} / {queue["size"]} 篇' if queue["size"] else "交接清单为空"
    lines = []
    for key, label in (("pending", "待回传"), ("outside", "队列外记录"), ("deferred", "预检暂缓")):
        ids = queue.get(key)
        if not ids:
            continue
        summary += f" · {label} {len(ids)} 篇"
        for citing in ids:
            title = titles.get((target, citing)) or citing
            paper = _paper_link(target, citing, False, title) if with_dashboard and (target, citing) in titles else _text(title)
            reason = ids[citing] if key == "deferred" else label
            lines.append(f'<p>{reason} · {paper}</p>')
    if not lines:
        return f'<p class="meta">{summary}</p>'
    return f'<details class="handoff"><summary>{summary}</summary>{"".join(lines)}</details>'


def _evidence_html(row: dict, anchor: str, with_dashboard: bool) -> str:
    fulltext = row["fulltext"]
    reference = row["reference_match"]
    context = row["citation_context"]
    title = row.get("citing_title") or row["citing_work_id"]
    parts = [f'<article><h3>{_text(title)}</h3>']
    if with_dashboard and not row["occurrences"]:
        parts.append(_paper_link(*_pair_key(row), _is_pilot(row), "星图定位"))
    if row.get("merged_work_ids"):
        merged = "、".join(_text(value) for value in row["merged_work_ids"])
        parts.append(f'<p class="meta">版本归并：{merged} → {_text(row["citing_work_id"])}，按一篇计。</p>')
    audit = row.get("pdf_audit", {})
    if audit.get("message"):
        parts.append(f'<p class="note">{audit["message"]}</p>')
    if audit.get("reference"):
        parts.append(f'<p class="meta">参考文献 · {_pdf_note(audit, audit["reference"])}</p>')
    if row["overlap_labels"]:
        overlap = "、".join(_text(label) for label in row["overlap_labels"])
        parts.append(f'<p class="note">与原作署名重合 · {overlap}</p>')
    version_relations = [r for r in row["citation_relations"] if r.get("needs_version_check")]
    if version_relations:
        related = sorted({work_id for relation in version_relations
                          for work_id in relation.get("possible_other_versions", [])})
        note = "有疑似版本关联待复核，系统保留独立记录，未自动合并。"
        if related:
            note += "关联记录：" + "、".join(related) + "。"
        parts.append(f'<p class="note">{_text(note)}</p>')
    if context.get("status") in AMBIGUOUS_CONTEXT_STATUSES:
        parts.append('<p class="note">成组引文无法将贡献单独归到目标代表作。</p>')
    if row["body_context_located"] and context.get("status") == "not_checked":
        parts.append('<p class="note">已定位正文，仍有引文待核查。仅统计已确认的片段。</p>')
    for honor in row.get("verified_honors", []):
        timing = {"before_publication": "发表前获授", "same_year": "发表同年获授",
                  "after_publication": "发表后获授"}.get(honor.get("timing"), "授予时点未知")
        parts.append(
            f'<p>署名作者 {_text(honor["name"])} · {_text(honor["honor"])} · '
            f'{_text(honor.get("award_year") or "年份未知")}（{timing}） '
            f'{_safe_link(honor["source_url"], "身份来源")}</p>'
        )
        excerpt = honor.get("source_excerpt") or " · ".join(honor.get("source_excerpts", [])) or honor.get("source_headline")
        decision = honor.get("source_decision", {})
        if excerpt or decision:
            parts.append("<details><summary>查看核验依据</summary>")
            if excerpt:
                parts.append(f'<blockquote>{_text(excerpt)}</blockquote>')
            if honor.get("page_number"):
                parts.append(f'<p>来源第 {_text(honor["page_number"])} 页</p>')
            if decision.get("model_reason"):
                parts.append(f'<p>智能体选取理由 · {_text(decision["model_reason"])}</p>')
            if decision.get("selected_block_ids"):
                parts.append(f'<p class="meta">选中原文段落 · {_text("、".join(decision["selected_block_ids"]))}</p>')
            parts.append("</details>")
    source = fulltext.get("final_url") or fulltext.get("url")
    parts.append(f'<p class="meta">版本：{_text(fulltext.get("version") or "未知")} '
                 f'{_safe_link(source, "全文")} {_safe_link(row.get("citing_doi"), "出版页面")}</p><ul>')
    for item in row["occurrences"]:
        evidence_id = item["evidence_id"]
        labels = item["confirmed_labels"]
        status = item.get("attribution_status") or context.get("status")
        label_text = "、".join(LABEL_NAMES[label] for label in labels) or "用途未确认"
        reason = item["reason"]
        if status in AMBIGUOUS_CONTEXT_STATUSES:
            label_text = "成组歧义，未确认目标论文贡献"
            if item.get("group_labels"):
                roles = "、".join(LABEL_NAMES[label] for label in item["group_labels"])
                label_text = f"共同归因 · {roles}（仅限整组）"
                reason = item["classification"]["model_reason"]
        atlas = f'<a class="atlas" href="dashboard/index.html?evidence={evidence_id}">星图定位 ↗</a>' if with_dashboard else ""
        excerpt = _text(item["excerpt"] or "尚无可引用原文")
        marker = item["marker"]
        if isinstance(marker, str) and marker.strip() and item["excerpt"]:
            excerpt = f"<mark>{_text(marker)}</mark>".join(_text(part) for part in item["excerpt"].split(marker))
        adjustment = ""
        if "without_passage" in item:
            adjustment = ('<details><summary>缺少这段原文，结论会怎样？</summary>'
                          f'<p>{_text(item["without_passage"])}</p></details>')
        parts.append(
            f'<li id="{evidence_id}"><strong>{evidence_id}</strong> <span>{label_text}</span> {atlas}'
            f'<p class="meta">{_text(item["marker"] or "")} · {_text(item["locator"] or "位置未知")} '
            f'{_safe_link(item["source_url"], "原文来源")} {_pdf_note(audit, item.get("pdf_check"))}</p>'
            f'<blockquote>{excerpt}</blockquote>'
            f'<p>{_text(reason or "")}</p>'
            f'{adjustment}'
            f'<details><summary>归因记录</summary>{_text(status or "未知")} · '
            f'<span>{", ".join(labels) or "用途未确认"}</span></details></li>'
        )
    parts.append('</ul>')
    for step in (fulltext, reference, context):
        reason = step.get("failure_reason") or step.get("reason") or step.get("error")
        if reason:
            parts.append(f'<p>{_text(reason)}</p>')
    marker = reference.get("marker") or reference.get("citation_marker") or "未知"
    position = _locator(reference.get("locator") or reference.get("page")) or "未知"
    byline = row["citing_authors"] or row.get("retrieval_authors", [])
    names = [author.get("name") if isinstance(author, dict) else author for author in byline]
    author_label = "引用作者（检索记录）" if row.get("retrieval_authors") else "引用作者"
    parts.append(
        '<details><summary>作者与文献核查</summary>'
        f'<p>{author_label}：{_text("、".join(filter(None, names)) or "未提供")}</p>'
        f'<p>全文：{_text(fulltext.get("status") or "未知")} · '
        f'正文核查：{_text(context.get("status") or "未知")} · '
        f'参考文献匹配：{_text(reference.get("status") or "未知")} · '
        f'标记：{_text(marker)} · 位置：{_text(position)}</p>'
        f'<p>{_text(reference.get("excerpt") or "")}</p></details>'
    )
    for key, heading in (("decision_trace", "核查决策"), ("manual_corrections", "人工修正")):
        steps = row.get(key, [])
        if not steps:
            continue
        parts.append(f'<details><summary>{heading} · {len(steps)} 条</summary><div id="{anchor}-{key}">')
        for step in steps:
            if key == "manual_corrections":
                parts.append(f'<p>{_text(step)}</p>')
                continue
            parts.append('<dl>')
            for field, name in (("trigger", "触发"), ("action", "动作"), ("reason", "理由"), ("result", "结果")):
                if step.get(field):
                    parts.append(f'<dt>{name}</dt><dd>{_text(step[field])}</dd>')
            parts.append('</dl>')
        parts.append('</div></details>')
    return "".join(parts) + "</article>"


def _impact_summary(positive: list[dict]) -> str:
    if not positive:
        return "在已有核查记录中，尚无可归因于本篇代表作的正向影响证据。"
    labels = [{label for item in row["occurrences"] for label in item["confirmed_labels"]} for row in positive]
    effects = {
        "method_adoption": "采用了原方法", "extension": "在原作基础上扩展了研究",
        "resource_reuse": "复用了数据或资源", "positive_evaluation": "给出了明确正面评价",
    }
    findings = []
    for label, action in effects.items():
        count = sum(label in paper for paper in labels)
        if count:
            findings.append(f"{count} 篇{action}")
    summary = f'本次计入正向影响的 {len(positive)} 篇论文中，{"，".join(findings)}。'
    examples = []
    for row in positive[:2]:
        labels_for_paper = {label for item in row["occurrences"] for label in item["confirmed_labels"]}
        if not labels_for_paper:
            continue
        label_text = "、".join(LABEL_NAMES[label] for label in LABEL_NAMES if label in labels_for_paper)
        title = _text(row.get("citing_title") or row["citing_work_id"])
        examples.append(f'《{title}》·{label_text}')
    if examples:
        summary += "例证：" + "、".join(examples) + "。"
    if any(len(paper & POSITIVE_LABELS) > 1 for paper in labels):
        summary += "同一篇论文可涉及多种用途。"
    with_honors = sum(bool(row.get("verified_honors")) for row in positive)
    if with_honors:
        summary += f"其中 {with_honors} 篇有已核验头衔的作者参与。评价归于论文中的具体表述。"
    overlap = sum(bool(row["overlap_labels"]) for row in positive)
    if overlap:
        summary += f"有 {overlap} 篇记录了作者重合，不能据此认定为独立团队的认可。"
    return summary


def _summary_line(row: dict, anchor: str) -> str:
    by_label = {}
    for item in row["occurrences"]:
        for label in item["confirmed_labels"]:
            by_label.setdefault(label, []).append(item["evidence_id"])
    findings = []
    for label, name in LABEL_NAMES.items():
        if label not in by_label:
            continue
        if label == "resource_reuse" and not {"method_adoption", "extension"}.intersection(by_label):
            name += "（未确认方法采用或扩展）"
        links = " ".join(f'<a href="#{eid}">{eid}</a>' for eid in by_label[label])
        findings.append(f'{name} {links}')
    if findings and row["outcome"] == "unknown":
        findings.insert(0, row["unknown_reason"])
    if not findings:
        reason = row["unknown_reason"]
        links = " ".join(f'<a href="#{item["evidence_id"]}">{item["evidence_id"]}</a>' for item in row["occurrences"])
        findings.append(f"{reason} {links}")
    title = _text(row.get("citing_title") or row["citing_work_id"])
    honors = "、".join(_safe_link(h["source_url"], f'{h["name"]}（{h["honor"]}）')
                      for h in row.get("verified_honors", []))
    participation = f'<p class="meta">已核验署名作者 · {honors}</p>' if honors else ""
    if row["overlap_labels"]:
        participation += f'<p class="note">与原作署名重合 · {_text("、".join(row["overlap_labels"]))}</p>'
    trace = f' <a href="#{anchor}-decision_trace">查看核查决策</a>' if row["decision_trace"] else ""
    return (f'<div class="finding"><a href="#{anchor}">{title}</a>{participation}'
            f'<p>{" · ".join(findings)}{trace}</p></div>')


def _render_html(
    ledger: list[dict], coverage: dict, ecosystem_records: list[dict], selected: dict,
    candidate_titles: dict, with_dashboard: bool,
) -> str:
    titles = candidate_titles.copy()
    groups = {(False, key): [] for key in selected}
    for key in coverage["handoff_by_work"]:
        groups.setdefault((False, key), [])
    for row in ledger:
        pair = _pair_key(row)
        groups.setdefault((_is_pilot(row), pair[0]), []).append(row)
        if not _is_pilot(row):
            titles[pair] = row["citing_title"] or titles.get(pair)
    grouped_ecosystem = {}
    exclusions = []
    for row in ecosystem_records:
        if row["exclusion_reason"] and not row["pilot_preview"]:
            exclusions.append(f'<p>{row["ecosystem_evidence_id"]} · {_text(row["exclusion_reason"])}</p>')
            continue
        grouped_ecosystem.setdefault((row["pilot_preview"], _pair_key(row)[0]), []).append(row)
    navigation = []
    sections = []
    run = coverage.get("dsh")
    if run:
        sections.append(f'<h2>{_text(run["scholar"])}</h2>')
        if run["research_focus"]:
            sections.append(f'<p>{_text(run["research_focus"])}</p>')
        if not coverage["provenance"]["evidence_input"]:
            sections.append('<p class="note">检索预览 · 尚未接收正文核查记录。</p>')
    if "selection" in coverage:
        if not run and coverage["selection"].get("scholar_name"):
            sections.append(f'<h2>{_text(coverage["selection"]["scholar_name"])}</h2>')
        sections.append(f'<p class="meta">{_text(coverage["selection"]["summary"])}</p>')
    for index, ((pilot, target_id), rows) in enumerate(groups.items()):
        selection = {} if pilot else selected.get(target_id, {})
        title = selection.get("title") or next((r["target_title"] for r in rows if r["target_title"]), target_id)
        work_id = ("pilot-" if pilot else "work-") + _text(target_id)
        navigation.append(f'<a href="#{work_id}">{_text(title)}</a>')
        sections.append(f'<section id="{work_id}"><h2>{_text(title)}</h2>')
        related = grouped_ecosystem.get((pilot, target_id))
        if related:
            sections.append(f'<a href="#{related[0]["ecosystem_evidence_id"]}">论文之外的影响 · {len(related)} 条 ↓</a>')
        if pilot:
            sections.append('<p class="note">试跑练习记录，不计入正式覆盖统计。</p>')
            preview = coverage.get("pilot_retrieval")
            if preview and preview["target_work_id"] == target_id:
                sections.append(
                    f'<p class="meta">练习检索 · {_text(preview["source"])} · {_text(preview["retrieved_at"])}<br>'
                    f'命中 {_text(preview["matched_count"])} 条 · 去重后 {_text(preview["unique_count"])} 篇</p>'
                )
        elif selection:
            reason_names = {"topic_overlap": "主题相关性", "citation_percentile_proxy": "对数归一化被引量",
                            "metadata_completeness": "元数据完整性"}
            reasons = []
            for reason in selection.get("selection_reasons") or []:
                field, _, value = str(reason).partition("=")
                if field in reason_names:
                    reasons.append(f"{reason_names[field]} {value}")
                elif reason == "corresponding_author=true":
                    reasons.append("论文标有通讯作者")
                else:
                    reasons.append(str(reason))
            metadata = [_text(selection[k]) for k in ("year", "venue") if selection.get(k)]
            if _work_key(target_id):
                metadata.append(_safe_link("https://openalex.org/" + target_id, "原作记录 ↗"))
            if metadata:
                sections.append(f'<p class="meta">{" · ".join(metadata)}</p>')
            if selection.get("model_selection_reason"):
                sections.append(f'<p>模型选择理由：{_text(selection["model_selection_reason"])}</p>')
            sections.append('<details><summary>代表作入选依据与摘要</summary>')
            if selection.get("selection_score") is not None:
                sections.append(f'<p>选篇参考分 {_text(selection["selection_score"])}</p>')
            sections.append(f'<p>代表作选篇理由：{_text("、".join(reasons) or "未提供")}</p>')
            if selection.get("abstract"):
                sections.append(f'<blockquote>{_text(selection["abstract"])}</blockquote>')
            sections.append('</details>')
        if run:
            info = run["works"][target_id]
            if with_dashboard and len(selected) > 1:
                query = urlencode({"target": target_id})
                sections.append(f'<a href="dashboard/index.html?{query}">查看本篇星图 →</a>')
            if info["status"] == "query_failed":
                sections.append(f'<p class="note">引用检索失败 · {_text(info["error"])}</p>')
            else:
                sections.append(
                    f'<p class="meta">{_text(info["source"])} · {_text(info["retrieved_at"])}<br>'
                    f'命中 {_text(info["matched_count"])} 条 · 取样 {_text(info["pool_count"])} 条 · '
                    f'去重后 {_text(info["unique_count"])} 篇</p>'
                )
        if not pilot and target_id in coverage["handoff_by_work"]:
            sections.append(_handoff_html(target_id, coverage["handoff_by_work"][target_id], titles, with_dashboard))
        elif run and run["works"][target_id]["status"] != "query_failed":
            sections.append('<p class="meta">未提供全文交接清单。</p>')
        if not rows:
            sections.append('<p>尚无正文核查记录。</p></section>')
            continue
        by_outcome = {key: [] for key in OUTCOME_NAMES}
        for row in rows:
            by_outcome[row["outcome"]].append(row)
        totals = " · ".join(f"{name} {len(by_outcome[key])} 篇" for key, name in OUTCOME_NAMES.items())
        located = sum(row["body_context_located"] for row in rows)
        supported = sum(any(hit["confirmed_labels"] for hit in row["occurrences"]) for row in rows)
        sections.append(f'<div class="totals"><p>{_impact_summary(by_outcome["positive"])}</p>'
                        f'<p class="meta">有核查记录 {len(rows)} 篇 · 已登记正文位置 {located} 篇 · 有单篇证据 {supported} 篇</p>'
                        f'<p>{totals}</p></div>')
        papers = []
        for key, items in by_outcome.items():
            if not items:
                continue
            if key == "unknown":
                reasons = Counter(row["unknown_reason"] for row in items)
                breakdown = " · ".join(f"{reason} {count} 篇" for reason, count in reasons.most_common())
                sections.append(f'<details><summary>用途未知 {len(items)} 篇 · 查看核查详情</summary>')
                sections.append(f'<p class="meta">{breakdown}</p>')
            else:
                sections.append(f'<h3 class="{key}">{OUTCOME_NAMES[key]}</h3>')
            for row in items:
                anchor = f"paper-{index}-{len(papers)}"
                sections.append(_summary_line(row, anchor))
                papers.append(f'<div id="{anchor}">{_evidence_html(row, anchor, with_dashboard)}'
                              f'<a class="back" href="#{work_id}">返回本篇摘要 ↑</a></div>')
            if key == "unknown":
                sections.append('</details>')
        navigation.append(f'<a class="sub" href="#proof-{index}">逐篇证据 · {len(rows)} 篇</a>')
        sections.append(f'<h3 class="heading" id="proof-{index}">逐篇证据</h3>' + "".join(papers) + "</section>")
    ecosystem_sections = []
    for (pilot, target_id), records in sorted(grouped_ecosystem.items()):
        target_title = selected.get(target_id, {}).get("title") or next(
            (row["target_title"] for row in records if row.get("target_title")), target_id
        )
        entries = []
        for row in records:
            resource_url = row["resource_url"]
            source_url = row.get("source_url") or row.get("evidence_url") or resource_url
            evidence_id = row["ecosystem_evidence_id"]
            query = urlencode({"evidence": evidence_id, "target": target_id})
            locator = (f'<a class="atlas" href="dashboard/index.html?{_text(query)}">看板定位 ↗</a>'
                       if with_dashboard else "")
            links = [
                _safe_link(row.get("target_url"), "代表作记录"),
                _safe_link(resource_url, "项目主页") if source_url != resource_url else "",
                _safe_link(source_url, "证据来源 ↗"),
                _safe_link(row.get("author_url"), "作者主页 ↗"),
                _safe_link(row.get("implementation_url"), "策略实现 ↗"),
                _safe_link(row.get("configuration_url"), "训练配置 ↗"),
            ]
            if related_id := row.get("related_evidence_id"):
                links.append(f'<a href="#{_text(related_id)}">关联引文 {_text(related_id)}</a>')
            metrics = " · ".join(
                f"{name} {_text(row[key])}" for key, name in (("stars", "星标"), ("forks", "派生仓库"), ("downloads", "下载量"))
                if row.get(key) is not None
            )
            reach = f'<p class="meta">传播指标（仅供参考） · {metrics}</p>' if metrics else ""
            entries.append(
                f'<article id="{evidence_id}">'
                f"<h4>{_text(row['resource_type'])} · {_text(row['external_user_or_project'])}</h4>"
                f'<p>{_text(row["allowed_conclusion"])}</p>'
                f"<blockquote>{_text(row['evidence_excerpt'])}</blockquote>"
                f'<p>{_text(row["connection_basis"])}</p>'
                f'<p class="meta">{_text(row["checked_at"])}　{"　".join(filter(None, links))}</p>'
                f'{reach}<small>{evidence_id}</small>　{locator}</article>'
            )
        notice = '<p class="note">试跑资料 · 不计入正式统计</p>' if pilot else ""
        ecosystem_sections.append(
            f"<section><h3>{html.escape(str(target_title))}</h3>{notice}{''.join(entries)}</section>"
        )
    if exclusions:
        ecosystem_sections.append(f'<details><summary>未纳入外部影响统计 · {len(exclusions)} 条</summary>'
                                  f'{"".join(exclusions)}</details>')
    ecosystem_html = ""
    if ecosystem_sections:
        navigation.append('<a href="#ecosystem">论文之外的影响</a>')
        ecosystem_html = f'<h2 id="ecosystem">论文之外的影响证据</h2>{"".join(ecosystem_sections)}'
    coverage_text = html.escape(json.dumps(coverage, ensure_ascii=False, indent=2))
    provenance = coverage["provenance"]
    checked_at = ", ".join(provenance["fulltext_checked_at"]) or "未提供"
    representative_ids = ", ".join(provenance["representative_work_ids"]) or "无"
    provenance_html = (
        "<h2>数据范围</h2><p>证据输入文件："
        f"{html.escape(provenance['evidence_input'] or '未提供')}；检索队列来源："
        f"{html.escape(provenance['retrieval_input'] or '未提供')}；代表作来源："
        f"{html.escape(provenance['selected_works_input'] or '未提供')}；"
        f"筛选规则：{html.escape(provenance['formal_filter'])}；"
        f"全文检查时间：{html.escape(checked_at)}；"
        f"样本：{provenance['formal_pair_count']} 个论文对，证据涉及代表作 {html.escape(representative_ids)}</p>"
    )
    if run:
        types = "、".join(run["work_types"]) or "不限"
        expansion = f'扩检上限 {_text(run["discovery_limit"])} · ' if run["discovery_limit"] else ""
        provenance_html += (
            f'<p>DSH 运行 {_text(run["run_id"])} · 检索状态 {_text(run["retrieval_status"])}<br>'
            f'发表年份 {_text(run["from_year"] or "不限")} 至 {_text(run["to_year"] or "不限")} · '
            f'文献类型 {_text(types)} · 初检候选池上限 {_text(run["pool_limit"])} · {expansion}'
            f'常规优先上限 {_text(run["citation_limit"])}</p>'
        )
    stages = {
        "retrieval_candidates": "已返回的去重候选", "entered_review_queue": "已回传记录 / 全文交接队列",
        "preflight_deferred": "预检暂缓 / 主队列与暂缓合计",
        "fulltext_attempted": "尝试获取 / 有核查记录", "fulltext_readable": "可读全文 / 已尝试",
        "reference_matched": "参考文献匹配 / 可读全文", "body_context_located": "已登记正文定位 / 参考文献匹配",
        "supported_pairs": "有单篇证据 / 有核查记录",
        "grouped_attribution_ambiguous": "含合引证据 / 正式论文对", "grouped_only": "仅有合引证据 / 正式论文对",
        "grouped_with_individual": "同时有单独归因与合引 / 正式论文对", "usage_unknown": "用途未知 / 有核查记录",
        "pdf_excerpt_matches": "PDF 指定页匹配 / 全部非空正文短引（条）",
    }
    if not coverage["handoff_by_work"]:
        stages["entered_review_queue"] = "已收到的正式记录 / 交接总数"
    stats = []
    for key, name in stages.items():
        metric = coverage[key]
        count, denominator = metric["count"], metric["denominator"]
        if key == "preflight_deferred" and denominator is None:
            continue
        value = "未知" if count is None else str(count)
        if key != "retrieval_candidates":
            value += " / " + ("未知" if denominator is None else str(denominator))
        stats.append(f'<dt>{name}</dt><dd>{value}</dd>')
    label_stats = "".join(
        f'<dt>{LABEL_NAMES[key]}</dt><dd>{metric["count"]} / {metric["denominator"]}</dd>'
        for key, metric in coverage["confirmed_labels"].items()
    )
    atlas = '<a class="atlas" href="dashboard/index.html">查看交互星图 ↗</a>' if with_dashboard else ""
    styles = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>代表作引用影响力报告</title><style>{styles}</style></head>
<body><header><h1>代表作引用影响力报告</h1>{atlas}</header>
<div class="layout"><nav aria-label="报告目录">
<h2>报告目录</h2>{"".join(navigation)}
<a href="#coverage">覆盖统计与数据范围</a>
<div class="files"><a href="evidence.json">证据与过程记录（JSON）</a>
<a href="coverage.json">覆盖统计（JSON）</a></div></nav>
<main>{"".join(sections)}{ecosystem_html}
<footer id="coverage"><h2>正式覆盖统计</h2>
<p>每篇代表作与同一篇引用论文计为一对。星图默认展示至少有一处可单独归因证据的论文。仅有背景提及或局限讨论的论文归入已过滤。仅能共同归因或仍有待核查片段且未确认正向影响的论文归入用途未知。其中已有单篇证据的论文在星图标为部分核实。</p>
<dl>{"".join(stats)}</dl>
<h3>已确认引用性质</h3><p>分母为已定位正文的论文对数。同一论文对在每种性质下最多计一次。</p>
<dl>{label_stats}</dl>{provenance_html}
<details><summary>完整统计记录</summary><pre>{coverage_text}</pre></details></footer>
</main></div></body></html>"""


def build(
    input_path: Path | None,
    output_dir: Path,
    retrieval_input: Path | None = None,
    ecosystem_input: Path | None = None,
    selected_input: Path | None = None,
    *,
    decision_input: Path | None = None,
    with_dashboard: bool = False,
    pilot_retrieval_input: Path | None = None,
    include_pdfs: bool = False,
    dsh_run: Path | None = None,
    replay: bool = False,
) -> dict:
    if replay and (not dsh_run or not input_path or decision_input):
        raise ValueError("--replay 需要 --dsh-run 和 --input，直接读取快照内的决策记录")
    if dsh_run:
        if retrieval_input or selected_input or pilot_retrieval_input:
            raise ValueError("--dsh-run 已指定选篇与检索数据，请勿同时传入单独的选篇或检索文件")
        dsh_run = dsh_run.resolve()
        selected_input = dsh_run / "result/04_selected_works.json"
        retrieval_input = dsh_run / "result/05_citing_candidates.json"
    elif not input_path:
        raise ValueError("请提供 --input 或 --dsh-run")

    rows = _read_input(input_path) if input_path else []
    groups = json.loads(retrieval_input.read_text(encoding="utf-8")) if retrieval_input else None
    selected_works = {}
    if selected_input:
        selected_payload = json.loads(selected_input.read_text(encoding="utf-8"))
        for work in selected_payload["works"]:
            key = work["openalex_id"]
            selected_works[_work_key(key) or key] = work
    pilot_group = json.loads(pilot_retrieval_input.read_text(encoding="utf-8")) if pilot_retrieval_input else None
    auto_ecosystem = False
    if ecosystem_input is None and input_path and not pilot_group:
        sibling = input_path.with_name("ecosystem_evidence.jsonl")
        if sibling.is_file():
            ecosystem_input = sibling
            auto_ecosystem = True
    ecosystem_records = _ecosystem_records(ecosystem_input, _pair_key(pilot_group)[0] if pilot_group else None)
    if auto_ecosystem and not dsh_run:
        targets = set(selected_works) | {_pair_key(row)[0] for row in rows if not _is_pilot(row)}
        run_ids = {row["run_id"] for row in rows if row.get("run_id")}
        for record in ecosystem_records:
            if _pair_key(record)[0] not in targets or (
                run_ids and record.get("run_id") and record["run_id"] not in run_ids
            ):
                record["exclusion_reason"] = "同目录的外部证据与本次代表作或运行不符"
    scope = _dsh_scope(dsh_run, selected_works, groups, rows + ecosystem_records) if dsh_run else None
    if replay:
        from handoff.module3.preflight import replay_snapshot
        rows = replay_snapshot(groups, rows, input_path.parent, dsh_run.name)
        scope["replayed_snapshot"] = input_path.name
    retrieval_groups = [pilot_group] if pilot_group else groups or []
    aliases = version_aliases(retrieval_groups)
    ledger = _records_to_ledger(rows, aliases, pilot_retrieval_input is not None)
    _attach_decisions(ledger, decision_input, aliases)
    if dsh_run:
        for row in ledger:
            if any(step.get("run_id", dsh_run.name) != dsh_run.name for step in row["decision_trace"]):
                raise ValueError(f'核查决策与 DSH 运行 {dsh_run.name} 不一致：{_pair_key(row)}')
    if input_path:
        input_dir = input_path.resolve().parent
        for row in ledger:
            check_pdf(row, input_dir, output_dir / "sources" if include_pdfs else None)
            _assess_passages(row)
    if groups is not None or pilot_group:
        _attach_retrieval_metadata(ledger, retrieval_groups, dsh_run, bool(pilot_group))
    retrieval = _retrieval_summary(groups)
    coverage = _coverage(ledger, retrieval)
    if pilot_group and "unique_count" in pilot_group:
        coverage["pilot_retrieval"] = {
            "target_work_id": _pair_key(pilot_group)[0],
            "source": pilot_group.get("source", "来源未知"),
            "retrieved_at": pilot_group.get("retrieved_at", "日期未知"),
            "matched_count": pilot_group.get("matched_count", "未知"),
            "unique_count": pilot_group["unique_count"],
        }
    if scope:
        for target, queue in coverage["handoff_by_work"].items():
            scope["works"][target]["handoff_count"] = queue["size"]
        coverage["dsh"] = scope
    if selected_input:
        coverage["selection"] = _selection_scope(selected_payload, scope["min_citation_candidates"] if scope else None)
    coverage["provenance"] = _provenance(ledger, input_path, retrieval_input, selected_input)
    confirmed = {(_pair_key(row)[0], hit["evidence_id"]) for row in ledger if not _is_pilot(row)
                 for hit in row["occurrences"] if hit["confirmed_labels"]}
    for record in ecosystem_records:
        related_id = record.get("related_evidence_id")
        if related_id and not record["exclusion_reason"] and (_pair_key(record)[0], related_id) not in confirmed:
            record["exclusion_reason"] = "未找到本篇代表作对应的已确认正文证据"
    documented = [row for row in ecosystem_records if not row["exclusion_reason"]]
    coverage["ecosystem_impact"] = {
        "input_provided": ecosystem_input is not None,
        "record_count": len(documented),
        "representative_work_count": len({_pair_key(row)[0] for row in documented}),
        "excluded_count": len(ecosystem_records) - len(documented),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    if replay:
        retrieval_input = output_dir / "preflight_queue.json"
        retrieval_input.write_text(json.dumps(groups, ensure_ascii=False, indent=2), encoding="utf-8")
    evidence = {"run_id": scope["run_id"] if scope else None, "papers": ledger, "ecosystem": ecosystem_records}
    (output_dir / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output_dir / "ledger.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in ledger), encoding="utf-8"
    )
    (output_dir / "decision_trace.jsonl").write_text(
        "".join(json.dumps({**step, "target_work_id": row["target_work_id"],
                            "citing_work_id": row["citing_work_id"], "source_kind": row["source_kind"]},
                           ensure_ascii=False) + "\n"
                for row in ledger for step in row["decision_trace"]), encoding="utf-8"
    )
    (output_dir / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output_dir / "ecosystem_evidence.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in ecosystem_records), encoding="utf-8"
    )
    if with_dashboard:
        assets = Path(__file__).resolve().parents[2] / "dashboard"
        site = output_dir / "dashboard"
        pack(output_dir, site / "data/dashboard-data.js", retrieval_input=retrieval_input,
             pilot_retrieval_input=pilot_retrieval_input)
        shutil.copytree(assets / "vendor", site / "vendor", dirs_exist_ok=True)
        for name in ("styles.css", "app.js"):
            shutil.copyfile(assets / name, site / name)
        index = (assets / "index.html").read_text(encoding="utf-8")
        index = index.replace("<!-- report-link -->",
                              '<a id="report-link" class="appnav-link" href="../report.html">调研报告</a>')
        index = index.replace("<!-- evidence-link -->",
                              '<a href="../evidence.json">查看完整证据与过程记录（JSON）</a>')
        (site / "index.html").write_text(index, encoding="utf-8")
    (output_dir / "report.html").write_text(
        _render_html(ledger, coverage, ecosystem_records, selected_works, retrieval["titles"], with_dashboard), encoding="utf-8"
    )
    return coverage


def main() -> None:
    parser = argparse.ArgumentParser(description="Build module 4 evidence outputs")
    parser.add_argument("--input", type=Path, help="citation_evidence.jsonl or pilot JSON")
    parser.add_argument("--output-dir", required=True, type=Path)
    retrieval = parser.add_mutually_exclusive_group()
    retrieval.add_argument("--dsh-run", type=Path, help="DSH run directory, omit --input to preview its retrieval queue")
    retrieval.add_argument("--retrieval-input", type=Path, help="05_citing_candidates.json for retrieval/queue denominators")
    retrieval.add_argument("--pilot-retrieval-input", type=Path, help="Include pilot candidates in the offline dashboard")
    parser.add_argument("--dashboard", action="store_true", help="Build an offline dashboard beside report.html")
    parser.add_argument("--brief", action="store_true", help="Print only paths and key counts for DSH")
    parser.add_argument("--replay", action="store_true", help="按本轮导出 PDF 重放定位，单列未命中的论文对")
    parser.add_argument("--include-pdfs", action="store_true", help="Bundle local PDF copies with page links")
    parser.add_argument("--ecosystem-input", type=Path, help="ecosystem_evidence.jsonl with external-impact evidence")
    parser.add_argument("--selected-input", type=Path, help="04_selected_works.json for representative-work reasons")
    parser.add_argument("--decision-input", type=Path, help="decision_trace.jsonl with pair-level decisions")
    args = parser.parse_args()
    coverage = build(args.input, args.output_dir, args.retrieval_input, args.ecosystem_input,
                     args.selected_input, decision_input=args.decision_input,
                     with_dashboard=args.dashboard or args.pilot_retrieval_input is not None or args.dsh_run is not None,
                     pilot_retrieval_input=args.pilot_retrieval_input, include_pdfs=args.include_pdfs,
                     dsh_run=args.dsh_run, replay=args.replay)
    if args.brief:
        print(json.dumps({"output": str(args.output_dir), "located": coverage["body_context_located"],
                          "quotes": coverage["pdf_excerpt_matches"], "supported_pairs": coverage["supported_pairs"],
                          "outcomes": coverage["outcomes"],
                          "deferred": coverage["preflight_deferred"],
                          "ecosystem": coverage["ecosystem_impact"]}, ensure_ascii=False))
    else:
        print(json.dumps(coverage, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
