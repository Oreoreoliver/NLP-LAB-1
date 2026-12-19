"""Keep body-located citations in the primary queue and defer the rest."""
import argparse
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from handoff.module3.input_loader import load_relations, short_id, work_id
from handoff.module3.main import analyze, locate_in_text
from handoff.module3.pdf_parser import parse_pdf


READINESS = ("citation_located", "grouped_citation_located", "reference_matched",
             "fulltext_without_reference_match", "unreadable", "unavailable")


def readiness(row):
    if row["fulltext"]["status"] == "parsed":
        if any(hit.get("attribution_status") == "pending_review" for hit in row["occurrences"]):
            return 0
        if row["occurrences"]:
            return 1
        if row["reference_match"]["status"] == "matched":
            return 2
        return 3
    if row["fulltext"]["status"] == "unreadable":
        return 4
    return 5


def _relocate(row, folder):
    info = row["fulltext"]
    path = (folder / info["local_file"]).resolve()
    if path.parent != folder.resolve() or path.suffix.lower() != ".pdf":
        raise ValueError(f"快照中的 PDF 路径无效：{row['citing_work_id']}")
    pages, actual = parse_pdf(path)
    if actual["sha256"] != info["sha256"]:
        raise ValueError(f"快照 PDF 指纹变化：{row['citing_work_id']}")
    previous = {hit["evidence_key"]: hit for hit in row["occurrences"]}
    locate_in_text(row, pages)
    reused = 0
    for hit in row["occurrences"]:
        old = previous.get(hit["evidence_key"])
        if not old or not old.get("classification"):
            continue
        if any(old[field] != hit[field] for field in ("marker", "locator", "excerpt")):
            continue
        grouped = "grouped_attribution_ambiguous"
        if (old["attribution_status"] == grouped) != (hit["attribution_status"] == grouped):
            continue
        hit.update(old)
        reused += 1
    if row["occurrences"] and all(h.get("classification", {}).get("status") == "accepted"
                                  for h in row["occurrences"]):
        row["citation_context"]["status"] = "reviewed"
    row["decision_trace"].append({
        "trigger": "同轮快照重放", "action": "核对 PDF 指纹、标记、页内位置、原文和合引状态",
        "reason": "只复用相同片段的原判读", "result": f"定位 {len(row['occurrences'])} 处，复用 {reused} 处",
    })


def replay_snapshot(groups, rows, folder, run_id):
    """Recheck exported PDF versions. Unvisited tasks stay pending, new passages stay unclassified."""
    remaining = {(work_id(g["target_work_id"]), work_id(p["citing_work_id"]))
                 for g in groups for p in g.get("fulltext_handoff", [])}
    deferred = {}
    located = []
    for row in rows:
        pair = work_id(row["target_work_id"]), work_id(row["citing_work_id"])
        if row.get("run_id") != run_id or pair not in remaining:
            raise ValueError(f"快照与 DSH 运行 {run_id} 的交接清单不一致或论文对重复：{pair}")
        remaining.remove(pair)
        if row["fulltext"]["status"] == "parsed":
            _relocate(row, folder)
        if row["occurrences"]:
            located.append(row)
        else:
            deferred[pair] = READINESS[readiness(row)]

    for group in groups:
        if "fulltext_handoff" not in group:
            continue
        main, gaps = [], []
        for paper in group["fulltext_handoff"]:
            pair = work_id(group["target_work_id"]), work_id(paper["citing_work_id"])
            if pair in deferred:
                gaps.append({**paper, "preflight": {"readiness": deferred[pair],
                                                   "deferred_reason": "missing_evidence"}})
            else:
                main.append(paper)
        group.update(fulltext_handoff=main, preflight_deferred_handoff=gaps)
    return located


def prepare_groups(run, pdf_dir):
    run = Path(run)
    result = run / "result"
    groups = json.loads((result / "05_citing_candidates.json").read_text(encoding="utf-8-sig"))
    identity = json.loads((result / "01_identity.json").read_text(encoding="utf-8-sig"))
    scholar_id = identity["identity"].get("openalex_id")
    relations = load_relations(result / "05_citing_candidates.json")
    output, summaries = [], []

    for group in groups:
        target = work_id(group["target_work_id"])
        papers = {}
        for field in ("candidates", "outside_budget", "important_scholar_citations"):
            for paper in group.get(field, []):
                papers.setdefault(work_id(paper["citing_work_id"]), paper)

        checked = []
        for citing, paper in papers.items():
            local_dir = Path(pdf_dir)
            nested = local_dir / short_id(citing)
            if nested.is_dir():
                local_dir = nested
            pair = {"target_work_id": target, "target_title": group["target_title"],
                    "citing_work_id": citing, "paper": paper,
                    "citation_relation": relations.get((target, citing))}
            row = analyze(pair, local_dir, scholar_id, False)
            checked.append((readiness(row), paper, row["citation_relation"], row))

        checked.sort(key=lambda item: (
            item[0], item[1].get("screening", {}).get("rank", 10**9),
            -(item[1].get("cited_by_count") or 0), item[1]["citing_work_id"],
        ))
        limit = group.get("requested_limit", len(group.get("candidates", [])))
        eligible = [item for item in checked if item[0] < 2]
        priority_ids = {work_id(item[1]["citing_work_id"]) for item in eligible[:limit]}
        honor_ids = {work_id(paper["citing_work_id"]) for paper in group.get("important_scholar_citations", [])}
        handoff_ids = priority_ids | (honor_ids & {work_id(item[1]["citing_work_id"]) for item in eligible})
        handoff = []
        deferred = []
        original_handoff_ids = {work_id(paper["citing_work_id"]) for paper in group.get("fulltext_handoff", [])}
        original_handoff_ids.update(work_id(paper["citing_work_id"]) for paper in group.get("candidates", [])[:limit])
        original_handoff_ids.update(honor_ids)
        for rank, (status, paper, relation, evidence) in enumerate(checked, 1):
            citing = work_id(paper["citing_work_id"])
            if citing not in handoff_ids and citing not in original_handoff_ids:
                continue
            entry = {**paper, "citation_relation": relation,
                     "fulltext_priority": citing in priority_ids,
                     "important_scholar_citation": citing in honor_ids,
                     "preflight": {
                         "rank": rank,
                         "readiness": READINESS[status],
                         "fulltext_status": evidence["fulltext"]["status"],
                         "reference_status": evidence["reference_match"]["status"],
                         "located_occurrences": len(evidence["occurrences"]),
                     }}
            if citing in handoff_ids:
                handoff.append(entry)
            else:
                entry["preflight"]["deferred_reason"] = "budget" if status < 2 else "missing_evidence"
                deferred.append(entry)

        updated = dict(group, fulltext_handoff=handoff, preflight_deferred_handoff=deferred)
        output.append(updated)
        summaries.append({
            "target_work_id": target,
            "candidate_count_checked": len(checked),
            "priority_limit": limit,
            "selected_count": sum(item["fulltext_priority"] for item in handoff),
            "main_queue_count": len(handoff),
            "deferred_count": len(deferred),
            "located_body_citations": sum(item["preflight"]["readiness"] in
                                           ("citation_located", "grouped_citation_located") for item in handoff),
            "unavailable_or_unreadable": sum(item["preflight"]["readiness"] in ("unavailable", "unreadable")
                                              for item in deferred),
        })
    return output, summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsh-run", type=Path, required=True, help="含 result/ 的 DSH 运行目录")
    parser.add_argument("--pdf-dir", type=Path, required=True,
                        help="本地 PDF 目录，可包含以 OpenAlex W ID 命名的子目录")
    parser.add_argument("--output-dir", type=Path, help="默认写入 DSH 运行目录下的 preflight")
    args = parser.parse_args()
    destination = args.output_dir or args.dsh_run / "preflight"
    if destination.exists():
        parser.error(f"输出目录已存在，请指定新目录以保留既有结果：{destination}")
    groups, summaries = prepare_groups(args.dsh_run, args.pdf_dir)
    destination.mkdir(parents=True)
    (destination / "05_citing_candidates.json").write_text(
        json.dumps(groups, ensure_ascii=False, indent=2), encoding="utf-8")
    (destination / "preflight_summary.json").write_text(
        json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in summaries:
        print(row["target_work_id"], row["selected_count"], "优先预算，",
              row["main_queue_count"], "篇主队列，",
              row["located_body_citations"], "篇已有正文引用定位，",
              row["deferred_count"], "篇暂缓")
    print("预检结果", destination)


if __name__ == "__main__":
    main()
