"""Bounded evidence follow-up for ambiguous identities and citing-author honors."""

from dataclasses import replace
import re
import unicodedata

from bs4 import BeautifulSoup

from citation_screening import identifier


CROSSREF_WORKS = "https://api.crossref.org/works"
LAB_NAME = re.compile(r"\b([A-Z][A-Z0-9-]{2,})\s+(?:[Ll]ab(?:oratory)?)\b")
ORCID = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", re.IGNORECASE)


def normalized(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text or "").casefold()))


def has_phrase(text, phrase):
    phrase = normalized(phrase)
    return bool(phrase) and f" {phrase} " in f" {normalized(text)} "


def page_soup(http, url):
    response = http.get(url, max_bytes=2_000_000)
    return BeautifulSoup(response.text, "html.parser")


def publisher_identity_evidence(items, name, affiliation, lab):
    evidence = {}
    for work in items:
        doi = work.get("DOI")
        if not doi:
            continue
        for author in work.get("author") or []:
            author_name = " ".join((author.get("given") or "", author.get("family") or ""))
            orcid = identifier(author.get("ORCID")).upper()
            if normalized(author_name) != normalized(name) or not ORCID.fullmatch(orcid):
                continue
            for organization in author.get("affiliation") or []:
                value = organization.get("name")
                if has_phrase(value, affiliation) and has_phrase(value, lab):
                    evidence.setdefault(orcid, {})[doi.lower()] = {
                        "doi": doi, "url": f"https://doi.org/{doi}", "author_name": author_name,
                        "affiliation": value, "orcid": orcid,
                    }
                    break
    return evidence


def follow_identity(initial, hints, name, resolver, openalex, http, candidate_limit, events, http_error,
                    candidate_orcid=None):
    event = {
        "stage": "identity", "trigger": "ambiguous_identity",
        "action": ("verify_candidate_orcid_in_publisher_records" if candidate_orcid else
                   "verify_homepage_affiliation_with_publisher_records"),
        "before": {"candidate_count": len(initial.candidates), "reasons": initial.reasons},
        "homepage": hints.homepage,
    }
    events.append(event)

    def stop(reason):
        event.update({"outcome": "needs_review", "reason": reason})
        return initial

    if not hints.affiliation or not hints.homepage:
        return stop("homepage_and_institution_required")
    try:
        page = page_soup(http, hints.homepage)
        headings = [node.get_text(" ", strip=True) for node in page.select("title, h1, h2, h3, h4")]
        if not any(has_phrase(heading, name) for heading in headings):
            return stop("homepage_name_not_confirmed")
        # Use a distinctive lab named on the same page element as the institution.
        affiliations = [node.get_text(" ", strip=True) for node in page.select("a, p, h1, h2, h3, h4")]
        labs = {match.group(1) for text in affiliations if len(text) <= 250
                and has_phrase(text, hints.affiliation) for match in LAB_NAME.finditer(text)}
        if len(labs) != 1:
            return stop("homepage_lab_not_unique")
        lab = labs.pop()
        params = {"query.author": name, "query.affiliation": f"{lab} Lab {hints.affiliation}",
                  "filter": "has-orcid:true", "rows": 30, "select": "DOI,title,author"}
        if candidate_orcid:
            params["filter"] = f"orcid:{candidate_orcid}"
        event.update({"lab": lab, "publisher_query": {"url": CROSSREF_WORKS, "params": params}})
        data = http.get_json(CROSSREF_WORKS, params=params)
        found = publisher_identity_evidence(data["message"]["items"], name, hints.affiliation, lab)
        event["publisher_evidence"] = {key: list(works.values()) for key, works in found.items()}
        if len(found) != 1:
            return stop("publisher_orcid_not_unique")
        orcid, works = next(iter(found.items()))
        if len(works) < 2:
            return stop("fewer_than_two_independent_publications")
        if candidate_orcid and candidate_orcid.upper() != orcid:
            return stop("publisher_orcid_conflicts_with_candidate")
        if hints.orcid and identifier(hints.orcid).upper() != orcid:
            return stop("publisher_orcid_conflicts_with_input")
        author_url = f"{openalex.BASE_URL}/authors/https://orcid.org/{orcid}"
        event["openalex_lookup"] = author_url
        record = http.get_json(author_url, params=openalex._params({"select": "id,orcid,display_name"}))
        openalex_id = identifier(record.get("id")).upper()
        if (not re.fullmatch(r"A[0-9]+", openalex_id)
                or identifier(record.get("orcid")).upper() != orcid
                or normalized(record.get("display_name")) != normalized(name)
                or hints.openalex_id and identifier(hints.openalex_id).upper() != openalex_id):
            return stop("openalex_identity_conflict")
        decision = resolver.resolve(name, replace(hints, orcid=orcid, openalex_id=openalex_id),
                                    candidate_limit)
        if decision.requires_review or decision.identity is None:
            return stop("resolver_did_not_accept_verified_ids")
        event.update({"outcome": "accepted", "orcid": orcid, "openalex_id": openalex_id})
        return decision
    except (http_error, ValueError, KeyError, TypeError) as error:
        event["error_type"] = type(error).__name__
        return stop("external_evidence_unavailable")


def institutional_candidates(pending, institution_id):
    candidates = {}
    for item in pending:
        author = item["author"]
        if any(identifier(org.get("id")) == identifier(institution_id)
               for org in author.get("institutions") or []):
            name = normalized(author.get("name"))
            if name:
                candidates.setdefault(name, []).append(item)
    return candidates


def verify_announcement(page, source, candidates):
    heading = page.find("h1")
    headline = heading.get_text(" ", strip=True) if heading else ""
    # Both award and year must be stated by the source, and the person named in its headline.
    if not has_phrase(headline, source["honor"]) and not has_phrase(headline, source["honor"] + "s"):
        return []
    if not has_phrase(headline, str(source["award_year"])):
        return []
    records = []
    for name, matches in candidates.items():
        if len(matches) != 1 or not has_phrase(headline, name):
            continue
        author = matches[0]["author"]
        records.append({
            "name": author["name"], "openalex_id": author.get("id"), "orcid": author.get("orcid"),
            "honor": source["honor"], "award_year": source["award_year"], "source_url": source["url"],
            "identity_basis": {"match": "name_and_publication_affiliation",
                               "institution_id": source["institution_id"]},
            "source_headline": headline,
        })
    return records


class HonorFollowup:
    """Search configured official sources when unresolved candidates match their scope."""

    def __init__(self, http, sources, page_limit, events, http_error):
        self.http = http
        self.sources = sources
        self.page_limit = page_limit
        self.events = events
        self.http_error = http_error
        self.pages = {}

    def lookup(self, target_id, pending):
        found = []
        for source in self.sources:
            candidates = institutional_candidates(pending, source["institution_id"])
            if not candidates:
                continue
            url = source["url"]
            if url not in self.pages:
                if len(self.pages) >= self.page_limit:
                    break
                try:
                    self.pages[url] = page_soup(self.http, url)
                except (self.http_error, ValueError):
                    self.pages[url] = None
            page = self.pages[url]
            records = verify_announcement(page, source, candidates) if page is not None else []
            self.events.append({
                "stage": "citing_author_honor", "target_work_id": target_id,
                "trigger": "unverified_authors_match_official_source_institution",
                "action": "check_official_announcement", "source_url": url,
                "examined_authors": [entry["author"] for matches in candidates.values() for entry in matches],
                "outcome": "verified" if records else (
                    "source_unavailable" if page is None else "no_verified_match"),
                "evidence": records,
            })
            found.extend(records)
        return found
