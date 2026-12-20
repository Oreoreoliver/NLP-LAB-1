"""Resolve a scholar, verify paper attribution, and fetch forward citations."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.error import URLError

from fetch_citing_works import fetch_candidates


def verify_catalog(catalog, orcid_records, dblp_evidence, reviewed_works=None):
    """Attach independent evidence before allowing any work into ranking."""
    reviewed_works = reviewed_works or {}
    verified = []
    audit = []
    for work in catalog:
        evidence = list(orcid_records.get(work.doi, []))
        evidence.extend(dblp_evidence(work))
        if review := reviewed_works.get(work.openalex_id):
            evidence.append({**review, "provider": "manual_review"})
        if evidence:
            verified.append(work)
        audit.append({
            "work_id": work.work_id,
            "title": work.title,
            "doi": work.doi,
            "status": "verified" if evidence else "needs_review",
            "evidence": evidence,
        })
    return verified, audit


def orcid_dois(payload, source_url, normalize_doi):
    records = defaultdict(list)
    for group in payload.get("group") or []:
        for work in group.get("work-summary") or []:
            identifiers = (work.get("external-ids") or {}).get("external-id") or []
            for identifier in identifiers:
                if (identifier.get("external-id-type") != "doi"
                        or identifier.get("external-id-relationship") != "self"):
                    continue
                doi = normalize_doi(identifier.get("external-id-value"))
                if doi:
                    records[doi].append({
                        "provider": "orcid",
                        "url": source_url,
                        "put_code": work.get("put-code"),
                        "doi": doi,
                        "record_source": ((work.get("source") or {}).get("source-name") or {}).get("value"),
                    })
    return records


def open_context(args):
    from scholar_profile_v2.config import PipelineConfig
    from scholar_profile_v2.http_client import CachedHttpClient, HttpError
    from scholar_profile_v2.identity import IdentityResolver
    from scholar_profile_v2.models import IdentityHints
    from scholar_profile_v2.providers.dblp import DblpProvider
    from scholar_profile_v2.providers.openalex import OpenAlexProvider
    from scholar_profile_v2.store import StateStore
    from scholar_profile_v2.utils import normalize_doi, normalize_orcid, write_json
    from scholar_profile_v2.serde import identity_decision
    from scholar_profile_v2.works import WorkCatalogBuilder, merge_catalog
    from representative_selection import score_works, select_representative_works

    config = PipelineConfig.from_env(args.output_dir.resolve(), args.cache_dir.resolve())
    http = CachedHttpClient(config, StateStore(config.cache_dir / "state.sqlite3"))
    dblp = DblpProvider(http)
    openalex = OpenAlexProvider(http, config)
    resolver = IdentityResolver(dblp, openalex, config.identity_accept_threshold, config.identity_margin_threshold)
    return SimpleNamespace(
        config=config, http=http, openalex=openalex, resolver=resolver, hints_type=IdentityHints,
        http_error=HttpError, normalize_doi=normalize_doi, normalize_orcid=normalize_orcid,
        build_catalog=WorkCatalogBuilder(dblp, openalex).build, merge_catalog=merge_catalog,
        write_json=write_json, identity_decision=identity_decision,
        score_works=score_works, select_representative_works=select_representative_works,
    )


def collect_verified_catalog(args, ctx, decision):
    config, http, openalex = ctx.config, ctx.http, ctx.openalex
    normalize_doi, normalize_orcid, write_json = ctx.normalize_doi, ctx.normalize_orcid, ctx.write_json
    identity, catalog, _, diagnostics = ctx.build_catalog(
        decision.identity, config.max_works
    )
    records = {}
    if orcid := normalize_orcid(identity.orcid):
        source_url = f"https://pub.orcid.org/v3.0/{orcid}/works"
        try:
            payload = http.get_json(source_url, headers={"Accept": "application/json"})
            records = orcid_dois(payload, source_url, normalize_doi)
        except (ctx.http_error, ValueError) as error:
            diagnostics.append({"provider": "orcid", "error": type(error).__name__})

    reviewed_works = {}
    if args.reviewed_sources:
        reviewed_orcid = normalize_orcid(args.reviewed_sources["scholar_orcid"])
        if reviewed_orcid and reviewed_orcid == normalize_orcid(identity.orcid):
            reviewed_works = args.reviewed_sources["works"]
            write_json(args.output_dir / "work_attribution_sources.json", args.reviewed_sources)
        else:
            diagnostics.append({"provider": "manual_review", "error": "scholar_orcid_mismatch"})

    # Recover independently attributed works omitted by a split author profile.
    existing_dois = {work.doi for work in catalog if work.openalex_id}
    missing_dois = sorted(set(records) - existing_dois)
    existing_ids = {work.openalex_id for work in catalog}
    missing_ids = sorted(
        work_id for work_id in reviewed_works.keys() - existing_ids if re.fullmatch(r"W[0-9]+", work_id)
    )
    for field, missing, result_id in (
        ("doi", missing_dois, lambda row: normalize_doi(row.get("doi"))),
        ("openalex", missing_ids, lambda row: (row.get("id") or "").rsplit("/", 1)[-1]),
    ):
        for start in range(0, len(missing), 25):
            batch = missing[start:start + 25]
            params = {"filter": f"{field}:" + "|".join(batch), "per_page": len(batch)}
            if config.openalex_api_key:
                params["api_key"] = config.openalex_api_key
            try:
                data = http.get_json(f"{openalex.BASE_URL}/works", params=params)
            except ctx.http_error as error:
                diagnostics.append({"provider": f"openalex_{field}_lookup", "error": type(error).__name__,
                                    "dois" if field == "doi" else "work_ids": batch})
                # OpenAlex meters list queries separately from exact Work ID lookups.
                if field != "openalex" or error.status != 429:
                    continue
                for work_id in batch:
                    lookup = {"provider": "openalex_work", "work_id": work_id}
                    diagnostics.append(lookup)
                    try:
                        auth = {"params": {"api_key": config.openalex_api_key}} if config.openalex_api_key else {}
                        record = http.get_json(f"{openalex.BASE_URL}/works/{work_id}", **auth)
                    except ctx.http_error as lookup_error:
                        lookup["error"] = str(lookup_error)
                        continue
                    if result_id(record) != work_id:
                        lookup["error"] = "OpenAlex returned a different work ID"
                        continue
                    catalog.append(openalex._work(record))
                    lookup["recovered_after"] = "HTTP 429"
                continue
            catalog.extend(openalex._work(record) for record in data.get("results", [])
                           if result_id(record) in batch)

    orcid_doi_set = set(records)
    if "acl_anthology" in getattr(args, "input_data", {}).get("publication_sources", []):
        from publication_discovery import supplement_acl
        supplement_acl(args, ctx, catalog, records, diagnostics)
    catalog = ctx.merge_catalog(catalog)
    write_json(args.output_dir / "02_work_catalog.json", {"works": catalog, "diagnostics": diagnostics})

    def dblp_evidence(work):
        # Only provenance from this verified person's DBLP bibliography qualifies.
        if identity.dblp_pid and work.dblp_key:
            return [{"provider": "dblp", "url": f"https://dblp.org/pid/{identity.dblp_pid}.html",
                     "record_url": f"https://dblp.org/rec/{work.dblp_key}.html"}]
        return []

    verified, audit = verify_catalog(catalog, records, dblp_evidence, reviewed_works)
    write_json(args.output_dir / "03_attribution.json", {"verified_count": len(verified), "works": audit,
               "diagnostics": diagnostics,
               "orcid_dois_without_openalex_id": sorted(orcid_doi_set - {w.doi for w in catalog if w.openalex_id})})
    return identity, [work for work in verified if work.openalex_id]

def run(args):
    from evidence_followup import HonorFollowup, follow_identity

    args.output_dir.mkdir(parents=True, exist_ok=False)
    ctx = open_context(args)
    write_json = ctx.write_json
    write_json(args.output_dir / "input.json", args.input_data)
    if args.honors:
        write_json(args.output_dir / "honors_sources.json", args.honors)

    resolver = ctx.resolver
    events = []
    decisions_path = args.output_dir / "06_decisions.json"
    name = args.input_data["name"]
    hints = ctx.hints_type(**args.input_data["hints"])
    decision = resolver.resolve(name, hints, ctx.config.max_identity_candidates)
    if decision.requires_review or decision.identity is None:
        write_json(args.output_dir / "01_identity_initial.json", decision)
        decision = follow_identity(decision, hints, name, resolver, ctx.openalex, ctx.http,
                                   ctx.config.max_identity_candidates, events, ctx.http_error)
    write_json(args.output_dir / "01_identity.json", decision)
    write_json(decisions_path, events)
    honor_followup = HonorFollowup(ctx.http, args.honor_sources, args.honor_page_limit, events, ctx.http_error)
    if decision.requires_review or decision.identity is None:
        return "identity_needs_review"

    identity, eligible = collect_verified_catalog(args, ctx, decision)

    def query_citations(work):
        try:
            result = fetch_candidates(
                work.openalex_id, args.input_data["citation_limit"],
                target_metadata={"title": work.title, "abstract": work.abstract,
                                 "author_id": identity.openalex_id or identity.orcid},
                pool_limit=args.screening["pool_limit"],
                from_year=args.screening.get("from_year"),
                to_year=args.screening.get("to_year"),
                work_types=args.screening.get("work_types", ()),
                honors=args.honors,
                honor_lookup=honor_followup.lookup,
            )
            if changes := result["honor_rank_changes"]:
                events.append({"stage": "citation_ranking", "target_work_id": result["target_work_id"],
                               "trigger": "newly_verified_honor", "action": "rerank",
                               "outcome": "updated", "changes": changes})
            return result
        except (URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            return {"target_work_id": f"https://openalex.org/{work.openalex_id}",
                    "status": "query_failed", "error": type(error).__name__,
                    "http_status": getattr(error, "code", None)}
        finally:
            write_json(decisions_path, events)

    representative_limit = args.input_data["representative_limit"]
    minimum = args.input_data["min_citation_candidates"]
    prechecked = {}
    coverage = []
    available = eligible
    if minimum:
        available = []
        for work in eligible:
            result = query_citations(work)
            prechecked[work.work_id] = result
            count = result.get("returned_count")
            meets_minimum = count is not None and count >= minimum
            coverage.append({
                "work_id": work.work_id, "openalex_id": work.openalex_id, "title": work.title,
                "returned_count": count,
                "status": ("query_failed" if count is None else
                           "eligible" if meets_minimum else "below_candidate_minimum"),
            })
            if meets_minimum:
                available.append(work)

    selected = ctx.select_representative_works(available, representative_limit,
                                          args.input_data["hints"].get("research_topics", []))
    write_json(args.output_dir / "04_selected_works.json", {
        "works": selected, "eligible_count": len(eligible), "requested_limit": representative_limit,
        "eligible_after_candidate_minimum": len(available), "candidate_coverage": coverage,
    })
    if not selected:
        return "no_works_meet_candidate_minimum" if minimum and eligible else "no_verified_works_with_openalex_id"

    results = [prechecked[work.work_id] if minimum else query_citations(work) for work in selected]
    write_json(args.output_dir / "05_citing_candidates.json", results)
    if (minimum and len(selected) < representative_limit) or any(
        result.get("status") == "query_failed" for result in results
    ):
        return "partial"
    return "complete"


def load_screening_config(args, input_dir):
    args.screening = dict(args.input_data.get("citation_screening", {}))
    args.screening.setdefault("pool_limit", max(40, args.input_data["citation_limit"]))
    pool_limit = args.screening["pool_limit"]
    if type(pool_limit) is not int or not args.input_data["citation_limit"] <= pool_limit <= 100:
        raise ValueError("citation_screening.pool_limit must be between citation_limit and 100")
    discovery = args.screening.get("discovery_limit", pool_limit)
    if type(discovery) is not int or not pool_limit <= discovery <= 500:
        raise ValueError("citation_screening.discovery_limit must be between pool_limit and 500")
    start, end = args.screening.get("from_year"), args.screening.get("to_year")
    for year in (start, end):
        if year is not None and (type(year) is not int or not 1 <= year <= 9999):
            raise ValueError("citation screening years must be integers from 1 to 9999")
    if start is not None and end is not None and start > end:
        raise ValueError("citation screening from_year must not exceed to_year")
    work_types = args.screening.get("work_types", [])
    if not isinstance(work_types, list) or not all(
        isinstance(kind, str) and kind and kind.replace("-", "").isalnum() for kind in work_types
    ):
        raise ValueError("citation_screening.work_types must be a list of OpenAlex work types")
    honors_path = args.screening.get("honors_file")
    args.honors = json.loads((input_dir / honors_path).read_text(encoding="utf-8")) if honors_path else []
    args.input_data["citation_screening"] = args.screening
    sources_file = args.screening.get("honor_announcements_file")
    args.honor_sources = (
        json.loads((input_dir / sources_file).read_text(encoding="utf-8")) if sources_file else []
    )
    args.honor_page_limit = args.screening.get("honor_page_limit", 3)
    if type(args.honor_page_limit) is not int or not 0 <= args.honor_page_limit <= 20:
        raise ValueError("citation_screening.honor_page_limit must be an integer from 0 to 20")
    verification_limit = args.screening.get("honor_verification_limit")
    if verification_limit is not None and (type(verification_limit) is not int or verification_limit < 0):
        raise ValueError("citation_screening.honor_verification_limit must be a nonnegative integer or null")
    reviewed_file = args.input_data.get("reviewed_work_sources_file")
    args.reviewed_sources = (
        json.loads((input_dir / reviewed_file).read_text(encoding="utf-8")) if reviewed_file else {}
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--cache-dir", type=Path, default=Path("runs/.cache"))
    parser.add_argument("--representative-limit", type=int, help="maximum representative works")
    parser.add_argument("--citation-limit", type=int, help="maximum citing candidates per representative")
    parser.add_argument("--min-citation-candidates", type=int,
                        help="require at least this many unique candidates when selecting representative works")
    args = parser.parse_args()
    args.input_data = json.loads(args.input.read_text(encoding="utf-8"))
    for key in ("representative_limit", "citation_limit"):
        override = getattr(args, key)
        value = args.input_data.get(key) if override is None else override
        if type(value) is not int or not 1 <= value <= 100:
            parser.error(f"{key} must be an integer from 1 to 100")
        args.input_data[key] = value
    minimum = args.min_citation_candidates
    if minimum is None:
        minimum = args.input_data.get("min_citation_candidates", 0)
    if type(minimum) is not int or not 0 <= minimum <= args.input_data["citation_limit"]:
        parser.error("min_citation_candidates must be between 0 and citation_limit")
    args.input_data["min_citation_candidates"] = minimum
    try:
        load_screening_config(args, args.input.parent)
    except ValueError as error:
        parser.error(str(error))
    if args.output_dir.exists():
        parser.error("--output-dir must be a new directory so earlier run records stay intact")
    status = run(args)
    print(json.dumps({"status": status, "output_dir": str(args.output_dir)}, ensure_ascii=True))
    return 0 if status == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
