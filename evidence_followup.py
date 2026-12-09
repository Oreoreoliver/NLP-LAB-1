"""Bounded evidence follow-up for ambiguous identities and citing-author honors."""

from dataclasses import replace
import re
import unicodedata
from urllib.parse import urlsplit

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
    headlines = [node.get_text(" ", strip=True) for node in page.select("h1, h2")]
    records = []
    for name, matches in candidates.items():
        headline = next((text for text in headlines
                         if has_phrase(text, name) and has_phrase(text, str(source["award_year"]))
                         and (has_phrase(text, source["honor"]) or has_phrase(text, source["honor"] + "s"))),
                        None)
        if len(matches) != 1 or not headline:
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


def official_host(url):
    parsed = urlsplit(url or "")
    if parsed.scheme in ("http", "https") and parsed.netloc == parsed.hostname:
        return (parsed.hostname or "").removeprefix("www.")
    return ""


SOCIETY_DOMAINS = {
    "ACM Fellow": "acm.org", "Turing Award": "acm.org", "ACM Prize in Computing": "acm.org",
    "IEEE Fellow": "ieee.org", "IEEE Medal of Honor": "ieee.org",
    "AAAI Fellow": "aaai.org", "ACL Fellow": "aclweb.org",
}


def under_domain(host, domain):
    return bool(domain and (host == domain or host.endswith("." + domain)))


def verify_official_honor(ctx, pending, author, url, honor, year):
    """Use the award society directly when its page also identifies the author's ORCID."""
    society = SOCIETY_DOMAINS.get(honor)
    if not under_domain(official_host(url), society):
        return verify_institution_honor(ctx, pending, author, url, honor, year)
    if urlsplit(url).scheme != "https":
        return []
    response = ctx.http.get(url, max_bytes=2_000_000)
    if not under_domain(official_host(response.url), society):
        return []
    page = BeautifulSoup(response.text, "html.parser")
    orcid = identifier(author.get("orcid"))
    if not orcid or not any(
        official_host(link["href"]) == "orcid.org" and identifier(link["href"]) == orcid
        for link in page.select("a[href]")
    ):
        return []
    source = {"url": response.url, "honor": honor, "award_year": year, "institution_id": None}
    records = verify_announcement(page, source, {normalized(author["name"]): [{"author": author}]})
    for record in records:
        record["identity_basis"] = {"match": "award_page_orcid", "orcid": orcid}
    return records


def verify_institution_honor(ctx, pending, author, url, honor, year):
    """Confirm a discovered institutional source independently of the search summary."""
    host = official_host(url)
    if not host or urlsplit(url).scheme != "https":
        return []
    for org in author.get("institutions") or []:
        institution_id = identifier(org.get("id")).upper()
        if not re.fullmatch(r"I[0-9]+", institution_id):
            continue
        institution = ctx.http.get_json(
            f"{ctx.openalex.BASE_URL}/institutions/{institution_id}",
            params=ctx.openalex._params({"select": "id,homepage_url"}),
        )
        domain = official_host(institution.get("homepage_url"))
        if not under_domain(host, domain):
            continue
        candidates = institutional_candidates(pending, institution_id)
        matching_names = candidates.get(normalized(author["name"]), [])
        if len(matching_names) != 1:
            return []
        response = ctx.http.get(url, max_bytes=2_000_000)
        final_host = official_host(response.url)
        if not under_domain(final_host, domain):
            return []
        page = BeautifulSoup(response.text, "html.parser")
        source = {"url": response.url, "honor": honor, "award_year": year, "institution_id": institution_id}
        records = verify_announcement(page, source, candidates)
        key = identifier(author.get("id") or author.get("orcid"))
        for record in records:
            if identifier(record.get("openalex_id") or record.get("orcid")) == key:
                return [record]
        # On a faculty profile the name may be in the heading and the award in an honors row.
        heading = page.find("h1")
        if heading and normalized(heading.get_text(" ", strip=True)) == normalized(author["name"]):
            for node in page.select("p, li, tr"):
                excerpt = node.get_text(" ", strip=True)
                if len(excerpt) > 240 or not has_phrase(excerpt, str(year)):
                    continue
                award = re.escape(honor)
                if not re.search(
                    rf"\b(?:{award}(?:ship)?\s*[,(:–-]?\s*{year}\b|"
                    rf"{year}\s*[,):–-]?\s*{award}\b)", excerpt, re.I,
                ):
                    continue
                return [{
                    "name": author["name"], "openalex_id": author.get("id"), "orcid": author.get("orcid"),
                    "honor": honor, "award_year": year, "source_url": response.url,
                    "source_excerpt": excerpt,
                    "identity_basis": {"match": "institution_profile_name", "institution_id": institution_id},
                }]
        return []
    return []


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
