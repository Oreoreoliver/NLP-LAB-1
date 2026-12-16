"""Investigation aids and optional audit files. No downstream inputs are read here."""
from collections import defaultdict
from itertools import zip_longest
import re

from citation_screening import identifier, title_key


def keys(a):
    return {identifier(a.get(k)) for k in ("id", "openalex_id", "orcid")} - {""}


def relations(selected, queues, identity):
    target_keys = keys(identity)
    # A split OpenAlex profile can have more than one ID on verified publications.
    for w in selected:
        exact = [a for a in w.get("authors", []) if a.get("name") and a["name"].casefold() ==
                 (identity.get("name") or identity.get("display_name") or "").casefold()]
        if len(exact) == 1 and not (exact[0].get("orcid") and identity.get("orcid") and
                                   identifier(exact[0]["orcid"]) != identifier(identity["orcid"])):
            target_keys.update(keys(exact[0]))
    by_id = {identifier(w["openalex_id"]): w for w in selected}
    rows = []
    for queue in queues:
        target = queue["target_work_id"]
        rep = by_id.get(identifier(target), {})
        team = set().union(*(keys(a) for a in rep.get("authors", []))) - target_keys
        year = rep.get("year")
        urls = [rep.get("arxiv_id"), rep.get("open_access_url"), rep.get("landing_page_url")]
        dates = [int(m[1]) for url in urls if url for m in
                 [re.search(r"(?:^|arxiv.org/(?:abs|pdf)/|arxiv\.)(\d\d)(?:0[1-9]|1[012])\.\d+", url, re.I)] if m]
        preprint = min((2000 + yy for yy in dates), default=None)
        all_works = queue.get("candidates", []) + queue.get("outside_budget", [])
        near = defaultdict(list)
        for paper in all_works:
            if paper.get("title") and paper.get("authors"):
                near[(title_key(paper), identifier(paper["authors"][0].get("id")))].append(paper["citing_work_id"])
        for paper in all_works:
            authors = paper.get("authors", [])
            cited_by = set().union(*(keys(a) for a in authors))
            own = bool(cited_by & target_keys)
            coauthor = bool(cited_by & team)
            paper_year = paper.get("publication_year")
            early = bool(year and paper_year and paper_year < year)
            versions = near.get((title_key(paper), identifier(authors[0].get("id"))), []) if authors else []
            rows.append({"target_work_id": target, "citing_work_id": paper["citing_work_id"],
                         "target_author_present": own, "original_coauthor_present": coauthor,
                         "shared_author_identifiers": sorted(cited_by & (team | target_keys)),
                         "target_year": year, "citing_year": paper_year, "earlier_than_publication": early,
                         "possible_preprint_year": preprint, "needs_version_check": early or len(versions) > 1,
                         "possible_other_versions": [v for v in versions if v != paper["citing_work_id"]]})
    return rows


def overlaps(row):
    return row["target_author_present"] or row["original_coauthor_present"]


def investigation_progress(registry, relationships, queues, events):
    """Recommend the best remaining options for each gap. Never infer success from a search."""
    targets = {q["target_work_id"] for q in queues}
    available = {(r["target_work_id"], r["citing_work_id"]) for r in relationships if not overlaps(r)}
    verified = available.intersection(
        (q["target_work_id"], p["citing_work_id"]) for q in queues for p in q.get("important_scholar_citations", []))
    relevance = {(q["target_work_id"], p["citing_work_id"]): p["screening"]["relevance"]
                 for q in queues for p in q.get("candidates", []) + q.get("outside_budget", [])}
    missing = targets - {t for t, _ in verified}
    searched = {e["author_id"] for e in events if e["action"] in {
        "read_citing_author_source", "verify_discovered_honor", "record_citing_author_search"}
        and e["outcome"] != "search_unavailable"}
    touched = set()
    options = defaultdict(list)
    for person in registry["authors"]:
        links = person["targets"]
        papers = {t: [(t, w) for w in link["citing_work_ids"] if (t, w) in available]
                  for t, link in links.items()}
        eligible = {t for t, pairs in papers.items() if pairs}
        if searched.intersection(person["identifiers"]):
            touched.update(eligible)
            continue
        if person["identity_conflict"] or not eligible:
            continue
        h = max(((p.get("summary_stats") or {}).get("h_index") or 0 for p in person["profiles"]), default=0)
        for t in sorted(eligible):
            options[t].append({
                "target_work_id": t, "author_id": links[t]["author_ids"][0], "name": person["name"],
                "h_index": h, "relevance": max(relevance.get(pair, 0.) for pair in papers[t]),
                "nonoverlap_papers": len(papers[t]), "open_targets": sorted(eligible & missing),
            })
    # A single scholar may cover several gaps. Offer choices by record and relevance,
    # leaving the full paginated pool available and the search decision to the model.
    choices = {}
    for target in sorted((missing & options.keys()) or options.keys()):
        for primary, secondary in (("h_index", "relevance"), ("relevance", "h_index")):
            lead = min(options[target], key=lambda x: (
                -x[primary], -len(x["open_targets"]), -x[secondary], -x["nonoverlap_papers"], x["author_id"]))
            choices.setdefault(lead["author_id"], lead)
    return {"without_nonoverlap_evidence": sorted(missing),
            "without_nonoverlap_search": sorted(targets - touched),
            "nonoverlap_verified_pairs": len(verified),
            "nonoverlap_verified_targets": len(targets - missing),
            "unsearched_options_by_target": {t: len(options.get(t, [])) for t in sorted(targets)},
            "next_leads": list(choices.values())}


def build_leads(registry, relationships):
    """Round-robin per work and across works; no fixed author quota or author whitelist."""
    flags = {(r["target_work_id"], r["citing_work_id"]): r for r in relationships}
    per_target = defaultdict(list)
    all_rows = []
    for item in registry["authors"]:
        profiles, targets = item["profiles"], item["targets"]
        if not targets:
            continue
        papers = {paper for link in targets.values() for paper in link["citing_work_ids"]}
        external = {paper for target, link in targets.items() for paper in link["citing_work_ids"]
                    if (r := flags.get((target, paper))) and not overlaps(r)}
        h = max(((p.get("summary_stats") or {}).get("h_index") or 0 for p in profiles), default=0)
        best = max(targets, key=lambda t: targets[t]["max_relevance"])
        lead = {"name": item["name"], "target_work_id": best, "author_id": targets[best]["author_ids"][0],
                "target_count": len(targets), "paper_count": len(papers), "papers_without_detected_overlap": len(external),
                "h_index": h, "max_relevance": targets[best]["max_relevance"],
                "nonoverlap_targets": sorted(t for t, link in targets.items() if any(
                    (r := flags.get((t, p))) and not overlaps(r) for p in link["citing_work_ids"])),
                "identity_conflict": item["identity_conflict"]}
        all_rows.append(lead)
        for t, link in targets.items():
            per_target[t].append((lead, link["max_relevance"], link["author_ids"][0], t))

    def round_robin(academic):
        def priority(pair):
            l, rel, _, target = pair
            key = (-l["h_index"], -rel) if academic else (-rel, -l["h_index"])
            return (l["identity_conflict"], target not in l["nonoverlap_targets"], *key, l["author_id"])
        columns = [sorted(entries, key=priority) for entries in per_target.values()]
        for group in zip_longest(*columns):
            for target, pair in zip(per_target, group):
                if pair:
                    yield pair[0], target, pair[2]

    def global_order(repeated):
        def priority(l):
            signal = (len(l["nonoverlap_targets"]), l["papers_without_detected_overlap"], l["h_index"])
            return (l["identity_conflict"], not l["nonoverlap_targets"], *(-s for s in (signal if repeated else signal[::-1])), l["author_id"])
        for l in sorted(all_rows, key=priority):
            if not repeated or (l["target_count"] > 1 and l["paper_count"] > 1):
                yield l, l["target_work_id"], l["author_id"]

    lanes = {"cross_work": global_order(True), "per_work_record": round_robin(True),
             "global_record": global_order(False), "per_work_relevance": round_robin(False)}
    seen = set()
    for group in zip_longest(*lanes.values()):
        for channel, entry in zip(lanes, group):
            if entry and entry[0]["author_id"] not in seen:
                lead, target, aid = entry
                seen.add(lead["author_id"])
                yield {**lead, "channel": channel, "target_work_id": target, "author_id": aid}


def audit_claims(events):
    fields = ("target_work_id", "author_id", "source_ref", "source_url", "selected_block_ids",
              "identity_source_url", "author_alias", "proposed_honor", "proposed_award_year",
              "model_reason", "model_judgment", "outcome", "source_check", "evidence")
    return [{k: e.get(k) for k in fields} for e in events if e["action"] == "verify_discovered_honor"]


def validate_handoff(works, queues):
    """Use the same join and two detail arrays as the module-3 reader."""
    by_id = {identifier(w["openalex_id"]) for w in works}
    pairs = set()
    if len(by_id) != len(works) or len(works) != len(queues) or by_id != {
            identifier(q["target_work_id"]) for q in queues}:
        raise ValueError("04/05 target mismatch")
    for q in queues:
        main, important = ({p["citing_work_id"]: p for p in q[key]}
                           for key in ("candidates", "important_scholar_citations"))
        details = main | important
        if len(q["fulltext_handoff"]) != len(details):
            raise ValueError("inconsistent handoff length")
        for item in q["fulltext_handoff"]:
            key = item["citing_work_id"]
            pair = (q["target_work_id"], key)
            expected = {"citing_work_id": key, "fulltext_priority": key in main,
                        "important_scholar_citation": key in important}
            if (item != expected or pair in pairs or key not in details or not isinstance(key, str)
                    or any(type(item[k]) is not bool for k in expected if k != "citing_work_id")):
                raise ValueError(f"invalid handoff {pair}")
            paper = details[key]
            if ("doi" not in paper or not isinstance(paper["screening"], dict)
                    or not all(isinstance(paper[k], list) for k in ("authors", "honors", "locations", "version_work_ids"))):
                raise ValueError(f"invalid details {pair}")
            pairs.add(pair)
    return len(pairs)
