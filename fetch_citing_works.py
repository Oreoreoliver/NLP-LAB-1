"""Fetch a bounded queue of citing works for one OpenAlex work."""

import argparse
from datetime import datetime, timezone
import json
import os
import re
import sys
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen


OPENALEX_WORKS = "https://api.openalex.org/works"


def work_id(value):
    match = re.fullmatch(r"(?:https://openalex\.org/)?(W[0-9]+)", value.strip(), re.I)
    if not match:
        raise argparse.ArgumentTypeError("expected an OpenAlex work ID such as W2741809807")
    return match.group(1).upper()


def summarize_work(record):
    authors = []
    for authorship in record.get("authorships") or []:
        author = authorship["author"]
        authors.append({
            "id": author.get("id"),
            "name": author.get("display_name"),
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
        "cited_by_count": record.get("cited_by_count"),
        "authors": authors,
        "locations": locations,
    }


def fetch_candidates(target, limit):
    params = {
        "filter": f"referenced_works:{target}",
        "per_page": limit,
        "sort": "cited_by_count:desc",
        "select": "id,display_name,doi,publication_year,cited_by_count,authorships,locations",
    }
    public_query = f"{OPENALEX_WORKS}?{urlencode(params)}"
    api_key = os.getenv("OPENALEX_API_KEY")
    if api_key:
        params["api_key"] = api_key

    with urlopen(f"{OPENALEX_WORKS}?{urlencode(params)}", timeout=20) as response:
        data = json.load(response)
    candidates = [summarize_work(record) for record in data["results"]]
    return {
        "target_work_id": f"https://openalex.org/{target}",
        "source": "OpenAlex",
        "query_url": public_query,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "matched_count": data["meta"]["count"],
        "requested_limit": limit,
        "returned_count": len(candidates),
        "candidates": candidates,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=work_id)
    parser.add_argument("--limit", type=int, choices=range(1, 101), default=5,
                        metavar="1-100", help="maximum candidates (default: 5)")
    args = parser.parse_args()
    try:
        result = fetch_candidates(args.target, args.limit)
    except (URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
        detail = f" (HTTP {error.code})" if hasattr(error, "code") else ""
        sys.exit(f"Could not fetch citing works from OpenAlex: {type(error).__name__}{detail}")
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
