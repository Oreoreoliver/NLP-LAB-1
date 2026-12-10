"""Bounded evidence follow-up for ambiguous identities and citing-author honors."""

from dataclasses import replace
from datetime import date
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




def under_domain(host, domain):
    return bool(domain and (host == domain or host.endswith("." + domain)))


CONFERRAL = re.compile(
    r"\b(?:named|elected|selected|awarded|elevated|inducted|appointed|honou?red)\b", re.I
)
NON_AWARD = re.compile(r"\b(?:nominat\w*|finalists?|shortlist\w*|call for)\b", re.I)
AWARD_YEAR = re.compile(
    r"\b(?:for|class of|cohort of|effective(?:\s+\w+)?|in)\s+((?:19|20)\d{2})\b", re.I
)
RECIPIENT = (
    r"(?:joins?\s+(?:the|a)\s+(?:list|cohort|class)\b|"
    r"(?:receives?|received|earns?|earned)\s+the\s+(?:distinction|honou?r|fellowship|rank)\b|"
    r"(?:was|is|were|has been|have been)\s+(?:named|elected|inducted)\s+"
    r"(?:as\s+)?(?:a\s+)?(?:fellow|recipient)\b)"
)


def honor_phrase(excerpt, honor):
    if has_phrase(excerpt, honor) or has_phrase(excerpt, honor + "s"):
        return True
    title = normalized(honor)
    if not title.endswith(" fellow"):
        return False
    organization = title.removesuffix(" fellow")
    return any(has_phrase(excerpt, f"{form} of {article}{organization}")
               for form in ("fellow", "fellows", "fellowship") for article in ("", "the "))


def announcement_recipient(page, names, honor, year, *, required_affiliations=()):
    """Connect an article's announced award to an explicit recipient and cohort."""
    aliases = sorted(name for name in names if name)
    if not aliases:
        return [], None
    recipient = re.compile(
        r"\b(?:" + "|".join(map(re.escape, aliases)) + r")"
        r"(?:\s*,[^.;]{0,180},)?\s+" + RECIPIENT, re.I,
    )
    for heading in page.select("h1"):
        title = heading.get_text(" ", strip=True)
        if not honor_phrase(title, honor) or not CONFERRAL.search(title) or NON_AWARD.search(title):
            continue
        semantic_scope = heading.find_parent(["article", "main"])
        scopes = [semantic_scope] if semantic_scope else [tag for tag in heading.parents if tag.name != "[document]"]
        for scope in scopes:
            if len(scope.select("h1")) != 1:
                break
            blocks = [node.get_text(" ", strip=True) for node in scope.select("p, li, tr")]
            recipient_text = next((block for block in blocks if len(block) <= 900
                                   and recipient.search(block) and not NON_AWARD.search(block)
                                   and (not required_affiliations or any(
                                       has_phrase(block, org) for org in required_affiliations if org
                                   ))), "")
            if not recipient_text:
                continue
            years = set(AWARD_YEAR.findall(title))
            year_evidence = []
            if not years:
                for block in blocks:
                    if len(block) > 900 or NON_AWARD.search(block):
                        continue
                    # A class/cohort reference in a sentence about fellows is award dating,
                    # even if the news item's byline uses the previous calendar year.
                    hits = re.findall(r"\b(?:class|cohort) of ((?:19|20)\d{2})\b", block, re.I)
                    if hits and re.search(r"\bfellows?\b", block, re.I):
                        years.update(hits)
                        year_evidence.append(block)
                    elif honor_phrase(block, honor) and CONFERRAL.search(block):
                        explicit = AWARD_YEAR.findall(block)
                        if explicit:
                            years.update(explicit)
                            year_evidence.append(block)
            if len(years) > 1 or year is not None and years != {str(year)}:
                continue
            actual_year = int(next(iter(years))) if years else None
            return [*dict.fromkeys([title, recipient_text, *year_evidence])], actual_year
    return [], None


def verify_official_honor(ctx, pending, author, url, honor, year, *,
                          profiles=(), awarding_organization="", award_date=None):
    """Establish the publisher's domain and recipient's identity before recording the honor."""
    host = official_host(url)
    if not host or urlsplit(url).scheme != "https":
        return []
    cited_institutions = {identifier(org.get("id")) for org in author.get("institutions", [])} - {""}
    historical_institutions = {
        identifier(aff["institution"].get("id"))
        for profile in profiles for aff in profile.get("affiliations") or [] if aff.get("institution")
    } - {""}
    # Lookup domains from the author's actual affiliations rather than a configured list of sites.
    candidates = [("publication_affiliation", key) for key in sorted(cited_institutions)]
    candidates += [("historical_affiliation", key) for key in sorted(historical_institutions - cited_institutions)]
    sources = []
    for basis, key in candidates:
        if not re.fullmatch(r"i[0-9]+", key):
            continue
        institution = ctx.http.get_json(
            f"{ctx.openalex.BASE_URL}/institutions/{key.upper()}",
            params=ctx.openalex._params({"select": "id,homepage_url"}),
        )
        domain = official_host(institution.get("homepage_url"))
        if under_domain(host, domain):
            sources.append((basis, key, domain))
            break
    if not sources and awarding_organization:
        result = ctx.http.get_json(f"{ctx.openalex.BASE_URL}/institutions", params=ctx.openalex._params({
            "search": awarding_organization, "select": "id,display_name,display_name_alternatives,homepage_url",
        }))
        for org in result["results"]:
            names = [org.get("display_name"), *(org.get("display_name_alternatives") or [])]
            domain = official_host(org.get("homepage_url"))
            if normalized(awarding_organization) in {normalized(name) for name in names} and under_domain(host, domain):
                sources.append(("awarding_organization", identifier(org["id"]), domain))
                break
    organization_name = normalized(awarding_organization)
    if not sources and organization_name:
        registry = ctx.http.get_json("https://api.ror.org/v2/organizations", params={"query": organization_name})
        for org in registry.get("items", []):
            if organization_name not in {normalized(item["value"]) for item in org.get("names", [])}:
                continue
            domains = [*org.get("domains", []), *(official_host(item["value"]) for item in org.get("links", [])
                                                if item["type"] == "website")]
            domain = next((domain for domain in domains if under_domain(host, domain)), None)
            if domain:
                sources.append(("awarding_organization", identifier(org["id"]), domain))
                break
    if not sources:
        return []
    basis, organization_id, domain = sources[0]
    response = ctx.http.get(url, max_bytes=2_000_000)
    if not under_domain(official_host(response.url), domain) or urlsplit(response.url).scheme != "https":
        return []
    page = BeautifulSoup(response.text, "html.parser")
    orcid = identifier(author.get("orcid")) or next((
        identifier(profile["orcid"]) for profile in profiles if profile.get("orcid")
    ), "")
    source_orcids = {identifier(anchor["href"]) for anchor in page.select("a[href]")
                     if official_host(anchor["href"]) == "orcid.org"}
    orcid_match = bool(orcid and orcid in source_orcids)
    if len(source_orcids) == 1 and orcid and not orcid_match:
        return []
    def name_forms(value):
        exact = normalized(value)
        words = exact.split()
        if len(words) < 3:
            return {exact}
        compact = " ".join([words[0], *(word for word in words[1:-1] if len(word) > 1), words[-1]])
        return {exact, compact}

    names = name_forms(author["name"])
    if not orcid_match:
        if basis == "publication_affiliation":
            institutional = institutional_candidates(pending, organization_id)
            same_name = [row for form, rows in institutional.items() if names & name_forms(form) for row in rows]
        else:
            same_name = [row for row in pending if names & name_forms(row["author"]["name"])]
        if len(same_name) != 1:
            return []

    announcement = page.find("meta", attrs={"property": "article:published_time"})
    announcement_date = None
    if announcement and (value := announcement.get("content")):
        try:
            announcement_date = date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            pass
    headings = page.select("h1, h2")
    is_profile = any(normalized(heading.get_text(" ", strip=True)) in names for heading in headings)
    author_institutions = {org.get("display_name") for org in author.get("institutions", [])}
    author_institutions.update(aff["institution"].get("display_name") for profile in profiles
                               for aff in profile.get("affiliations") or [] if aff.get("institution"))
    source_excerpts = []
    evidence_nodes = [*headings, *page.select("p, li, tr")]
    for node in evidence_nodes:
        excerpt = node.get_text(" ", strip=True)
        if len(excerpt) > 400:
            continue
        matches_name = any(has_phrase(excerpt, form) for form in names if form)
        recipient_affiliation = matches_name and any(has_phrase(excerpt, org) for org in author_institutions if org)
        if basis == "awarding_organization" and not (orcid_match or recipient_affiliation):
            continue
        list_entry = False
        if node.name in {"li", "tr"} and matches_name and (recipient_affiliation or orcid_match):
            section = node.find_previous(["h2", "h1"])
            if section:
                title = section.get_text(" ", strip=True)
                if honor_phrase(title, honor):
                    excerpt = f"{title} · {excerpt}"
                    list_entry = True
        if not honor_phrase(excerpt, honor):
            continue
        if not matches_name and not is_profile:
            continue
        if NON_AWARD.search(excerpt):
            continue
        if node.name not in {"h1", "h2"} and not (is_profile or list_entry) and not re.search(
            r"\b(named|elected|selected|awarded|received|recipient|inducted|recognized|honou?red)\b",
            excerpt, re.I,
        ):
            continue
        # A supplied year must occur in the award evidence, never only in page metadata.
        if year is not None and not has_phrase(excerpt, str(year)):
            continue
        if year is None and re.search(r"\b(?:19|20)\d{2}\b", excerpt):
            continue
        source_excerpts = [excerpt]
        break
    if not source_excerpts:
        required_affiliations = author_institutions if basis == "awarding_organization" and not orcid_match else ()
        if basis == "awarding_organization" and not orcid_match and not any(required_affiliations):
            return []
        source_excerpts, year = announcement_recipient(
            page, names, honor, year, required_affiliations=required_affiliations,
        )
    if not source_excerpts:
        return []
    verified_date = None
    if award_date:
        proposed = date.fromisoformat(award_date)
        formats = (proposed.isoformat(), f"{proposed:%B} {proposed.day} {proposed.year}",
                   f"{proposed.day} {proposed:%B} {proposed.year}")
        if proposed.year == year and any(has_phrase(excerpt, form)
                                        for excerpt in source_excerpts for form in formats):
            verified_date = proposed.isoformat()
    return [{
        "name": author["name"], "openalex_id": author.get("id"), "orcid": orcid or None,
        "honor": honor, "award_year": year, "award_date": verified_date,
        "announcement_date": announcement_date, "source_url": response.url,
        "source_excerpt": " · ".join(source_excerpts), "source_excerpts": source_excerpts,
        "identity_basis": {"match": ("official_source_orcid" if orcid_match else
                                     "award_roster_name_and_affiliation" if basis == "awarding_organization"
                                     else f"name_and_{basis}"),
                           "institution_id": organization_id},
    }]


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
