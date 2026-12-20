"""Fetch a bounded queue of citing works for one OpenAlex work."""

import argparse
from datetime import datetime, timezone
import json
import os
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from citation_screening import HONOR_WEIGHT, identifier, rank_candidates
from scholar_profile_v2.openalex_limits import check_openalex


OPENALEX_WORKS = "https://api.openalex.org/works"


def work_id(value):
    match = re.fullmatch(r"(?:https://openalex\.org/)?(W[0-9]+)", value.strip(), re.I)
    if not match:
        raise argparse.ArgumentTypeError("expected an OpenAlex work ID such as W2741809807")
    return match.group(1).upper()


def abstract_text(index):
    return " ".join(word for _, word in sorted(
        (position, word) for word, positions in (index or {}).items() for position in positions
    ))


def summarize_work(record):
    authors = []
    for authorship in record.get("authorships") or []:
        author = authorship["author"]
        authors.append({
            "id": author.get("id"),
            "name": author.get("display_name"),
            "author_position": authorship.get("author_position"),
            "is_corresponding": authorship.get("is_corresponding"),
            "raw_author_name": authorship.get("raw_author_name"),
            "orcid": author.get("orcid"),
            "institutions": authorship.get("institutions") or [],
        })

    locations = []
    for location in record.get("locations") or []:
        if location.get("landing_page_url") or location.get("pdf_url"):
            locations.append({
                "landing_page_url": location.get("landing_page_url"),
                "pdf_url": location.get("pdf_url"),
                "version": location.get("version"),
                "is_oa": location.get("is_oa"),
            })
    return {
        "citing_work_id": record["id"],
        "title": record.get("display_name"),
        "doi": record.get("doi"),
        "publication_year": record.get("publication_year"),
        "publication_date": record.get("publication_date"),
        "cited_by_count": record.get("cited_by_count"),
        "type": record.get("type"),
        "venue": (((record.get("primary_location") or {}).get("source") or {})
                  .get("display_name")),
        "abstract": abstract_text(record.get("abstract_inverted_index")),
        "authors": authors,
        "locations": locations,
    }


def openalex_json(url, params=None):
    params = dict(params or {})
    public_url = f"{url}?{urlencode(params)}" if params else url
    api_key = os.getenv("OPENALEX_API_KEY")
    if api_key:
        params["api_key"] = api_key
    request_url = f"{url}?{urlencode(params)}" if params else url
    for attempt in range(4):
        try:
            with urlopen(request_url, timeout=20) as response:
                return json.load(response), public_url
        except HTTPError as error:
            if error.code not in (401, 429):
                raise
            try:
                payload = json.load(error)
            except ValueError:
                payload = None
            finally:
                error.close()
            delay = check_openalex(error.code, error.headers, payload, last_attempt=attempt == 3)
            time.sleep(delay if delay is not None else 2 ** attempt)


def rank_candidate_pool(candidates, target_metadata, honors, limit, previous=(), *, honor_weight=HONOR_WEIGHT,
                        scoring=None, overlapping_ids=()):
    ranked, version_merges, pending_authors = rank_candidates(
        candidates, target_metadata, honors, limit, identifier(target_metadata.get("author_id")),
        honor_weight=honor_weight, scoring=scoring, overlapping_ids=overlapping_ids,
    )
    before = {work["citing_work_id"]: work["screening"] for work in previous}
    changes = []
    for work in ranked:
        key = work["citing_work_id"]
        after = work["screening"]
        if key in before and before[key]["priority_score"] != after["priority_score"]:
            fields = ("rank", "priority_score", "status")
            changes.append({
                "citing_work_id": key, "title": work["title"],
                "before": {field: before[key][field] for field in fields},
                "after": {field: after[field] for field in fields},
            })
    result = {
        "unique_count": len(ranked), "returned_count": min(limit, len(ranked)),
        "candidates": ranked[:limit], "outside_budget": ranked[limit:],
        "version_merges": version_merges, "authors_needing_review": pending_authors,
        "honor_rank_changes": changes,
    }
    if scoring is not None:
        result["scoring_policy"] = scoring
    if scoring is not None or honor_weight == 0:
        result["important_scholar_citations"] = [work for work in ranked if work["honors"]]
        result["fulltext_handoff"] = [
            {"citing_work_id": work["citing_work_id"], "fulltext_priority": index < limit,
             "important_scholar_citation": bool(work["honors"])}
            for index, work in enumerate(ranked) if index < limit or work["honors"]
        ]
    return result


def fetch_candidates(target, limit, *, target_metadata=None, pool_limit=40,
                     from_year=None, to_year=None, work_types=(), honors=(), honor_lookup=None,
                     include_pool=False, honor_weight=HONOR_WEIGHT, scoring=None):
    target = work_id(target)
    if target_metadata is None:
        record, _ = openalex_json(
            f"{OPENALEX_WORKS}/{target}", {"select": "display_name,abstract_inverted_index"}
        )
        target_metadata = {"title": record["display_name"],
                           "abstract": abstract_text(record.get("abstract_inverted_index"))}

    filters = [f"referenced_works:{target}"]
    if from_year is not None:
        filters.append(f"from_publication_date:{from_year:04d}-01-01")
    if to_year is not None:
        filters.append(f"to_publication_date:{to_year:04d}-12-31")
    if work_types:
        filters.append("type:" + "|".join(work_types))
    params = {
        "filter": ",".join(filters),
        "per_page": min(pool_limit, 100),
        "sort": "cited_by_count:desc",
        "select": ("id,display_name,doi,publication_year,publication_date,cited_by_count,authorships,locations,"
                   "type,abstract_inverted_index,primary_location"),
    }
    popularity, popularity_url = openalex_json(OPENALEX_WORKS, params)
    queries = [popularity_url]
    pool = popularity["results"]
    matched = popularity["meta"]["count"]
    for page in range(2, (min(pool_limit, matched) + 99) // 100 + 1):
        more, page_url = openalex_json(OPENALEX_WORKS, {**params, "page": page})
        pool.extend(more["results"])
        queries.append(page_url)
    pool = list({row["id"]: row for row in pool}.values())[:pool_limit]
    if matched > pool_limit and pool_limit >= 2:
        recent_limit = min(100, max(1, pool_limit // 3))
        recent, recent_url = openalex_json(OPENALEX_WORKS, {
            **params, "per_page": recent_limit, "sort": "publication_date:desc",
        })
        queries.append(recent_url)
        # Reserve recent slots, then fill gaps from the popularity query.
        mixed = recent["results"] + pool
        pool = list({row["id"]: row for row in mixed}.values())[:pool_limit]

    target_id = f"https://openalex.org/{target}"
    candidates = [summarize_work(record) for record in pool]
    ranking = rank_candidate_pool(candidates, target_metadata, honors, limit, honor_weight=honor_weight, scoring=scoring)
    if honor_lookup and ranking["authors_needing_review"]:
        discovered = honor_lookup(target_id, ranking["authors_needing_review"])
        if discovered:
            ranking = rank_candidate_pool(
                candidates, target_metadata, [*honors, *discovered], limit,
                previous=ranking["candidates"] + ranking["outside_budget"], honor_weight=honor_weight, scoring=scoring,
            )
    return {
        "target_work_id": f"https://openalex.org/{target}",
        "target_title": target_metadata.get("title"),
        "source": "OpenAlex",
        "query_url": popularity_url,
        "query_urls": queries,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "matched_count": matched,
        "pool_limit": pool_limit,
        "pool_count": len(pool),
        "requested_limit": limit,
        **ranking,
        **({"candidate_pool": candidates} if include_pool else {}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=work_id)
    parser.add_argument("--limit", type=int, choices=range(1, 101), default=5,
                        metavar="1-100", help="maximum candidates (default: 5)")
    args = parser.parse_args()
    try:
        result = fetch_candidates(args.target, args.limit, pool_limit=max(40, args.limit))
    except (URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
        detail = f" (HTTP {error.code})" if hasattr(error, "code") else ""
        sys.exit(f"Could not fetch citing works from OpenAlex: {type(error).__name__}{detail}")
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
