"""Resolve a scholar, verify paper attribution, and fetch forward citations."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys
from urllib.error import URLError

from fetch_citing_works import fetch_candidates


def verify_catalog(catalog, orcid_records, dblp_evidence):
    """Attach independent evidence before allowing any work into ranking."""
    verified = []
    audit = []
    for work in catalog:
        evidence = list(orcid_records.get(work.doi, []))
        evidence.extend(dblp_evidence(work))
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


def run(args):
    # Reuse the upstream components from the supplied checkout.
    sys.path.insert(0, str(args.profiles_repo.resolve() / "xlab/skills/scholar_profile_v2/scripts"))
    from scholar_profile_v2.config import PipelineConfig
    from scholar_profile_v2.http_client import CachedHttpClient, HttpError
    from scholar_profile_v2.identity import IdentityResolver
    from scholar_profile_v2.models import IdentityHints
    from scholar_profile_v2.providers.dblp import DblpProvider
    from scholar_profile_v2.providers.openalex import OpenAlexProvider
    from scholar_profile_v2.store import StateStore
    from scholar_profile_v2.utils import normalize_doi, normalize_orcid, write_json
    from scholar_profile_v2.works import WorkCatalogBuilder, merge_catalog
    from representative_selection import select_representative_works

    args.output_dir.mkdir(parents=True, exist_ok=False)
    config = PipelineConfig.from_env(args.output_dir.resolve(), args.cache_dir.resolve())
    http = CachedHttpClient(config, StateStore(config.cache_dir / "state.sqlite3"))
    dblp = DblpProvider(http)
    openalex = OpenAlexProvider(http, config)
    write_json(args.output_dir / "input.json", args.input_data)
    if args.honors:
        write_json(args.output_dir / "honors_sources.json", args.honors)

    resolver = IdentityResolver(dblp, openalex, config.identity_accept_threshold, config.identity_margin_threshold)
    decision = resolver.resolve(args.input_data["name"], IdentityHints(**args.input_data["hints"]),
                                config.max_identity_candidates)
    write_json(args.output_dir / "01_identity.json", decision)
    if decision.requires_review or decision.identity is None:
        return "identity_needs_review"

    identity, catalog, _, diagnostics = WorkCatalogBuilder(dblp, openalex).build(
        decision.identity, config.max_works
    )
    records = {}
    if orcid := normalize_orcid(identity.orcid):
        source_url = f"https://pub.orcid.org/v3.0/{orcid}/works"
        try:
            payload = http.get_json(source_url, headers={"Accept": "application/json"})
            records = orcid_dois(payload, source_url, normalize_doi)
        except (HttpError, ValueError) as error:
            diagnostics.append({"provider": "orcid", "error": type(error).__name__})

    # Look up missing, independently attested DOIs by work rather than by author.
    # These records can be missing from a split or incomplete author profile.
    existing_dois = {work.doi for work in catalog if work.openalex_id}
    missing_dois = sorted(set(records) - existing_dois)
    for start in range(0, len(missing_dois), 25):
        doi_batch = missing_dois[start:start + 25]
        params = {"filter": "doi:" + "|".join(doi_batch), "per_page": len(doi_batch)}
        if config.openalex_api_key:
            params["api_key"] = config.openalex_api_key
        try:
            data = http.get_json(f"{openalex.BASE_URL}/works", params=params)
        except HttpError as error:
            diagnostics.append({"provider": "openalex_doi_lookup", "error": type(error).__name__,
                                "dois": doi_batch})
            continue
        catalog.extend(openalex._work(record) for record in data.get("results", [])
                       if normalize_doi(record.get("doi")) in doi_batch)

    catalog = merge_catalog(catalog)
    write_json(args.output_dir / "02_work_catalog.json", {"works": catalog, "diagnostics": diagnostics})

    def dblp_evidence(work):
        # Only provenance from this verified person's DBLP bibliography qualifies.
        if identity.dblp_pid and work.dblp_key:
            return [{"provider": "dblp", "url": f"https://dblp.org/pid/{identity.dblp_pid}.html",
                     "record_url": f"https://dblp.org/rec/{work.dblp_key}.html"}]
        return []

    verified, audit = verify_catalog(catalog, records, dblp_evidence)
    write_json(args.output_dir / "03_attribution.json", {"verified_count": len(verified), "works": audit,
               "orcid_dois_without_openalex_id": sorted(set(records) - {w.doi for w in catalog if w.openalex_id})})
    eligible = [work for work in verified if work.openalex_id]
    selected = select_representative_works(eligible, args.input_data["representative_limit"],
                                          args.input_data["hints"].get("research_topics", []))
    write_json(args.output_dir / "04_selected_works.json", {"works": selected, "eligible_count": len(eligible)})
    if not selected:
        return "no_verified_works_with_openalex_id"

    results = []
    for work in selected:
        try:
            results.append(fetch_candidates(
                work.openalex_id, args.input_data["citation_limit"],
                target_metadata={"title": work.title, "abstract": work.abstract,
                                 "author_id": identity.openalex_id or identity.orcid},
                pool_limit=args.screening["pool_limit"],
                from_year=args.screening.get("from_year"),
                to_year=args.screening.get("to_year"),
                work_types=args.screening.get("work_types", ()),
                honors=args.honors,
            ))
        except (URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            results.append({"target_work_id": f"https://openalex.org/{work.openalex_id}",
                            "status": "query_failed", "error": type(error).__name__,
                            "http_status": getattr(error, "code", None)})
    write_json(args.output_dir / "05_citing_candidates.json", results)
    return "partial" if any(result.get("status") == "query_failed" for result in results) else "complete"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles-repo", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--cache-dir", type=Path, default=Path("runs/.cache"))
    args = parser.parse_args()
    args.input_data = json.loads(args.input.read_text(encoding="utf-8"))
    for key in ("representative_limit", "citation_limit"):
        value = args.input_data.get(key)
        if type(value) is not int or not 1 <= value <= 100:
            parser.error(f"{key} must be an integer from 1 to 100")
    args.screening = dict(args.input_data.get("citation_screening", {}))
    args.screening.setdefault("pool_limit", max(40, args.input_data["citation_limit"]))
    pool_limit = args.screening["pool_limit"]
    if type(pool_limit) is not int or not args.input_data["citation_limit"] <= pool_limit <= 100:
        parser.error("citation_screening.pool_limit must be between citation_limit and 100")
    start, end = args.screening.get("from_year"), args.screening.get("to_year")
    for year in (start, end):
        if year is not None and (type(year) is not int or not 1 <= year <= 9999):
            parser.error("citation screening years must be integers from 1 to 9999")
    if start is not None and end is not None and start > end:
        parser.error("citation screening from_year must not exceed to_year")
    work_types = args.screening.get("work_types", [])
    if not isinstance(work_types, list) or not all(
        isinstance(kind, str) and kind and kind.replace("-", "").isalnum() for kind in work_types
    ):
        parser.error("citation_screening.work_types must be a list of OpenAlex work types")
    honors_path = args.screening.get("honors_file")
    args.honors = json.loads((args.input.parent / honors_path).read_text(encoding="utf-8")) if honors_path else []
    args.input_data["citation_screening"] = args.screening
    if args.output_dir.exists():
        parser.error("--output-dir must be a new directory so earlier run records stay intact")
    status = run(args)
    print(json.dumps({"status": status, "output_dir": str(args.output_dir)}, ensure_ascii=True))
    return 0 if status == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
