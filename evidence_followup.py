"""Bounded evidence follow-up for ambiguous identities and citing-author honors."""

from dataclasses import replace
from datetime import date
from hashlib import sha256
import re
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from citation_screening import identifier
from claim_scope import (
    award_year_for, biography_anchor, fold, profile_heading, recipient_scope, roster_continues,
    same_institution_line, sentences,
)
from honor_documents import award_table_rows, document_format, evidence_year, pdf_pages


CROSSREF_WORKS = "https://api.crossref.org/works"
LAB_NAME = re.compile(r"\b([A-Z][A-Z0-9-]{2,})\s+(?:[Ll]ab(?:oratory)?)\b")
ORCID = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", re.IGNORECASE)


def normalized(text):
    return " ".join(re.findall(r"[^\W_]+", fold(text)))


def has_phrase(text, phrase):
    phrase = normalized(phrase)
    if re.fullmatch(r"[\u3400-\u9fff]{2,}", phrase):
        return phrase in normalized(text)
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
    headlines = [node.get_text(" ", strip=True) for node in page.select("h1, h2, h3")]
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
    try:
        parsed = urlsplit(url or "")
    except ValueError:
        return ""
    if parsed.scheme in ("http", "https") and parsed.netloc == parsed.hostname:
        return (parsed.hostname or "").removeprefix("www.")
    return ""




def under_domain(host, domain):
    return bool(domain and (host == domain or host.endswith("." + domain)))


CONFERRAL = re.compile(
    r"\b(?:named|elected|selected|awarded|elevated|inducted|appointed|honou?red)\b", re.I
)
NON_AWARD = re.compile(r"\b(?:nominat\w*|nominees?|finalists?|shortlist\w*|call for)\b", re.I)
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
    if normalized(honor).endswith(" fellow") and has_phrase(excerpt, honor + " award"):
        return False
    if has_phrase(excerpt, honor) or has_phrase(excerpt, honor + "s"):
        return True
    title = normalized(honor)
    expanded = re.fullmatch(r"fellow(?:ship)? of (?:the )?(.+?)\s*\(([A-Z][A-Z0-9-]+)\)", honor.strip(), re.I)
    if expanded:
        organization, acronym = expanded.groups()
        if any(has_phrase(excerpt, phrase) for phrase in (
            f"{acronym} fellow", f"{acronym} fellows", f"{organization} fellow", f"{organization} fellows",
        )):
            return True
    membership = re.fullmatch(r"(?:election to|membership of|member of) (?:the )?(.+)", title)
    if membership:
        institution = membership.group(1)
        return any(has_phrase(excerpt, phrase) for phrase in (
            f"elected to the {institution}", f"elected to {institution}", f"member of the {institution}",
        ))
    if title.endswith(" fellow") and any(has_phrase(excerpt, f"Fellow {article} {title[:-7]}")
                                        for article in ("des", "der")):
        return True
    if not title.endswith(" fellow"):
        return False
    organization = title.removesuffix(" fellow")
    if any(has_phrase(excerpt, f"{form} of {article}{organization}")
           for form in ("fellow", "fellows", "fellowship") for article in ("", "the ")):
        return True
    # A source may write the society's expanded name followed by the claimed acronym.
    if len(organization.split()) == 1 and organization.isascii():
        return bool(re.search(r"\bfellows?(?:hip)? of (?:the )?[^.!?();]{4,100}\(\s*"
                              + re.escape(organization) + r"\s*\)", excerpt, re.I))
    return False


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


def organization_domains(ctx, name, expected_hosts=()):
    """Resolve an institution's official domain from dynamically queried directories."""
    def forms(value):
        return {normalized(value), normalized(re.sub(r"\s*\([^()]+\)\s*$", "", value or ""))} - {""}

    organization_names = forms(name)
    if not organization_names:
        return []
    domains = []
    try:
        result = ctx.http.get_json(f"{ctx.openalex.BASE_URL}/institutions", params=ctx.openalex._params({
            "search": name, "select": "id,display_name,display_name_alternatives,homepage_url",
        }))
        for org in result.get("results", []):
            names = [org.get("display_name"), *(org.get("display_name_alternatives") or [])]
            if any(organization_names & forms(item) for item in names):
                if domain := official_host(org.get("homepage_url")):
                    domains.append((identifier(org["id"]), domain))
    except (getattr(ctx, "http_error", RuntimeError), ValueError, KeyError):
        pass
    if any(under_domain(host, domain) for _, domain in domains for host in expected_hosts):
        return domains
    try:
        query = re.sub(r"\s*\([^()]+\)\s*$", "", name).strip()
        registry = ctx.http.get_json("https://api.ror.org/v2/organizations", params={"query": query})
        for org in registry.get("items", []):
            if not any(organization_names & forms(item["value"]) for item in org.get("names", [])):
                continue
            registered = [*org.get("domains", []), *(official_host(item["value"]) for item in org.get("links", [])
                                                    if item["type"] == "website")]
            domains.extend((identifier(org["id"]), domain) for domain in registered if domain)
    except (getattr(ctx, "http_error", RuntimeError), ValueError, KeyError):
        pass
    return domains


def institution_domains(ctx, author, profiles):
    cited = {identifier(org.get("id")) for org in author.get("institutions", [])} - {""}
    historical = {identifier(row["institution"].get("id"))
                  for p in profiles for row in p.get("affiliations") or [] if row.get("institution")} - {""}
    candidates = [(basis, key) for basis, ids in (("publication_affiliation", cited),
                                                   ("historical_affiliation", historical - cited))
                  for key in sorted(ids) if re.fullmatch(r"i[0-9]+", key)]
    for basis, key in candidates:
        try:
            institution = ctx.http.get_json(f"{ctx.openalex.BASE_URL}/institutions/{key.upper()}",
                                           params=ctx.openalex._params({"select": "id,homepage_url"}))
            if domain := official_host(institution.get("homepage_url")):
                yield basis, key, domain
        except (getattr(ctx, "http_error", RuntimeError), ValueError, KeyError):
            continue


def verified_alias(ctx, identity_url, alias, author, domains, orcid):
    """Accept a proposed alias only when an official profile binds it to the existing identity."""
    if not alias or not identity_url or not any(under_domain(official_host(identity_url), domain) for domain in domains):
        return False
    try:
        response = ctx.http.get(identity_url, max_bytes=2_000_000)
        if not any(under_domain(official_host(response.url), domain) for domain in domains):
            return False
        page = BeautifulSoup(response.text, "html.parser")
        headings = [node.get_text(" ", strip=True) for node in page.select("h1, h2")]
        bio = page.find(["article", "main"]) or page
        names = [*headings, *(node.get_text(" ", strip=True) for node in bio.select("p") if len(node.get_text()) < 400)]
        links = {identifier(node["href"]) for node in bio.select("a[href]") if official_host(node["href"]) == "orcid.org"}
        alias_heading = any(has_phrase(text, alias) for text in headings)
        return (alias_heading and (orcid and orcid in links or any(has_phrase(line, author["name"]) for line in names))
                or any(has_phrase(line, alias) and has_phrase(line, author["name"]) for line in names))
    except (getattr(ctx, "http_error", RuntimeError), ValueError):
        return False


def inspect_official_honor(ctx, pending, author, url, honor, year, *,
                           profiles=(), awarding_organization="", award_date=None,
                           publishing_organization="", official_linking_url="",
                           author_alias="", identity_source_url=""):
    """Return evidence and the first failing stage of an official-source check."""
    audit = {"reason": "publisher_unconfirmed", "evidence": [], "official": False, "readable": False}
    try:
        return inspect_honor_document(
            ctx, pending, author, url, honor, year, audit, profiles=profiles,
            awarding_organization=awarding_organization, award_date=award_date,
            publishing_organization=publishing_organization, official_linking_url=official_linking_url,
            author_alias=author_alias, identity_source_url=identity_source_url,
        )
    except (getattr(ctx, "http_error", RuntimeError), URLError) as error:
        audit.update(reason="http_error", http_status=getattr(error, "status", None) or getattr(error, "code", None),
                     error_type=type(error).__name__)
        return audit
    except (ValueError, KeyError, TypeError) as error:
        audit.update(reason="source_parse_error", error_type=type(error).__name__)
        return audit


def verify_official_honor(ctx, pending, author, url, honor, year, **kwargs):
    return inspect_official_honor(ctx, pending, author, url, honor, year, **kwargs)["evidence"]


def open_honor_source(ctx, author, profiles, url, audit, *,
                      awarding_organization="", publishing_organization="",
                      official_linking_url="", identity_source_url=""):
    """Open an attributable source and record its identity and format once."""
    host = official_host(url)
    if host and urlsplit(url).scheme == "http":
        url = urlsplit(url)._replace(scheme="https").geturl()
        audit["https_upgrade"] = url
    if not host or urlsplit(url).scheme != "https":
        audit["reason"] = "invalid_url"
        return None, [], None
    parent_host = official_host(official_linking_url)
    institutions = []
    source = None
    for candidate in institution_domains(ctx, author, profiles):
        institutions.append(candidate)
        if under_domain(host, candidate[2]):
            source = candidate
            if not identity_source_url:
                break
    if not source:
        # A related hostname is only a lookup hint. Require an exact institutional directory
        # name AND an independently registered domain covering both sites.
        names = {identifier(org.get("id")): org.get("display_name")
                 for org in author.get("institutions", [])}
        names.update({identifier(a["institution"].get("id")): a["institution"].get("display_name")
                      for p in profiles for a in p.get("affiliations") or [] if a.get("institution")})
        for basis, key, domain in institutions:
            if domain.count(".") < 2 or not under_domain(host, domain.split(".", 1)[1]):
                continue
            for _, confirmed in organization_domains(ctx, names.get(key), (host,)):
                if confirmed and under_domain(host, confirmed) and under_domain(domain, confirmed):
                    source = basis, key, confirmed
                    audit["domain_confirmation"] = "institution_directory"
                    break
            if source:
                institutions.append(source)
                break
    available = list(institutions)
    if not source:
        for organization in dict.fromkeys(filter(None, (awarding_organization, publishing_organization))):
            for organization_id, domain in organization_domains(ctx, organization, (host, parent_host)):
                candidate = ("awarding_organization" if organization == awarding_organization else "publisher",
                             organization_id, domain)
                available.append(candidate)
                if under_domain(host, domain):
                    source = candidate
                    break
            if source:
                break
    if not source and official_linking_url and urlsplit(official_linking_url).scheme == "https":
        parent = next((entry for entry in available if under_domain(parent_host, entry[2])), None)
        if parent:
            official = ctx.http.get(official_linking_url, max_bytes=2_000_000)
            if under_domain(official_host(official.url), parent[2]):
                anchors = BeautifulSoup(official.text, "html.parser").select("a[href]")
                if any(urljoin(official.url, anchor["href"]).split("#")[0] == url.split("#")[0]
                       for anchor in anchors):
                    source = ("delegated_publisher", parent[1], host)
                    audit["official_linking_url"] = official.url
    if not source:
        return None, institutions, None
    basis, source_id, domain = source
    audit.update(official=True, publisher_domain=domain, publisher_basis=basis, institution_id=source_id)
    response = ctx.http.get(url, max_bytes=2_000_000)
    audit.update(final_url=response.url, http_status=getattr(response, "status", 200))
    if not under_domain(official_host(response.url), domain) or urlsplit(response.url).scheme != "https":
        audit["reason"] = "redirect_untrusted"
        return None, institutions, source
    kind = document_format(response)
    audit["format"] = kind
    if kind not in {"html", "pdf"}:
        audit["reason"] = kind
        return None, institutions, source
    audit["digest"] = document_digest(response)
    return response, institutions, source


def document_digest(response):
    payload = getattr(response, "body", None)
    return sha256(payload if payload is not None else response.text.encode("utf-8")).hexdigest()


def inspect_honor_document(ctx, pending, author, url, honor, year, audit, *,
                           profiles, awarding_organization, award_date, publishing_organization,
                           official_linking_url, author_alias, identity_source_url):
    response, institutions, source = open_honor_source(
        ctx, author, profiles, url, audit, awarding_organization=awarding_organization,
        publishing_organization=publishing_organization, official_linking_url=official_linking_url,
        identity_source_url=identity_source_url,
    )
    if response is None:
        return audit
    basis, organization_id, domain = source
    if not re.search(r"\b(?:fellows?|medals?|prizes?|awards?|academ(?:y|ies|ician)|prix|laureates?|"
                     r"distinction|honou?rs?|fellowships?)\b|院士|会士|會士|奖|獎", honor, re.I):
        return {**audit, "reason": "not_academic_honor"}
    kind = audit["format"]
    orcid = identifier(author.get("orcid")) or next((
        identifier(profile["orcid"]) for profile in profiles if profile.get("orcid")
    ), "")
    names = name_forms(author["name"])
    domains = [entry[2] for entry in institutions]
    if verified_alias(ctx, identity_source_url, author_alias, author, domains, orcid):
        names.add(normalized(author_alias))
        audit["identity_source_url"] = identity_source_url
    author_institutions = {org.get("display_name") for org in author.get("institutions", [])}
    author_institutions.update(aff["institution"].get("display_name") for profile in profiles
                               for aff in profile.get("affiliations") or [] if aff.get("institution"))
    source_excerpts = []
    locator = {}
    announcement_date = None
    strict_identity = basis in {"awarding_organization", "publisher", "delegated_publisher"}
    if kind == "pdf":
        pages = pdf_pages(response.body)
        if not any(content.strip() for _, content in pages):
            return {**audit, "reason": "pdf_has_no_readable_text"}
        audit["readable"] = True
        identity_seen = False
        cohort = None
        for number, content in pages:
            lines = [" ".join(line.split()) for line in content.splitlines() if line.strip()]
            if not roster_continues(lines):
                cohort = None
            headings = [cohort] if cohort else []
            for index, line in enumerate(lines):
                if honor_phrase(line, honor) and not any(has_phrase(line, form) for form in names):
                    headings = [line] if len(line) < 160 and re.search(r"Fellows|Class of|Recipients", line, re.I) else []
                    cohort = line if (headings and re.fullmatch(r"(?:19|20)\d\d [\w &-]{2,65}Fellows", line, re.I)
                                      and roster_continues(lines[index+1:])) else None
                elif re.search(r"^(?:[A-Z]+ )?(?:Members|Awards|Finalists|Nominees|Honorable Mentions)", line):
                    headings = []
                    cohort = None
                if not any(has_phrase(line, form) for form in names):
                    continue
                identity_seen = True
                adjacent_org = index + 1 < len(lines) and same_institution_line(lines[index+1], author_institutions)
                if adjacent_org:
                    line += " | " + lines[index+1]
                if not recipient_scope(line, names, False, True, False, has_phrase):
                    continue
                if strict_identity and not (adjacent_org or orcid and has_phrase(line, orcid)
                                            or any(has_phrase(line, org) for org in author_institutions if org)):
                    continue
                heading = next((title for title in reversed(headings)
                                if year is None or has_phrase(title, str(year))), "")
                text = " | ".join(filter(None, (heading, line)))
                if honor_phrase(text, honor) and not NON_AWARD.search(text):
                    found_year = evidence_year(text, table=True)
                    if year is not None and found_year != year:
                        continue
                    year = found_year
                    source_excerpts = [heading, line] if heading else [line]
                    locator = {"page_number": number}
                    break
            if source_excerpts:
                break
        if not source_excerpts:
            return {**audit, "reason": "claim_not_supported" if identity_seen else "identity_unconfirmed"}
        orcid_match = bool(orcid and any(has_phrase(line, orcid) for line in source_excerpts))
    else:
        result = extract_html_honor(response, pending, author, names, orcid, author_institutions,
                                    honor, year, basis, organization_id, strict_identity)
        if not result["evidence"]:
            if (urlsplit(response.url).path.rstrip("/") != urlsplit(url).path.rstrip("/")
                    and result["reason"] == "identity_unconfirmed"):
                result["reason"] = "redirect_not_evidence"
            return {**audit, "readable": True, "reason": result["reason"]}
        source_excerpts = result["evidence"]
        year, announcement_date = result["award_year"], result["announcement_date"]
        locator, orcid_match = result["locator"], result["orcid_match"]
        audit["readable"] = True
    verified_date = None
    if award_date:
        proposed = date.fromisoformat(award_date)
        formats = (proposed.isoformat(), f"{proposed:%B} {proposed.day} {proposed.year}",
                   f"{proposed.day} {proposed:%B} {proposed.year}")
        if proposed.year == year and any(has_phrase(excerpt, form)
                                        for excerpt in source_excerpts for form in formats):
            verified_date = proposed.isoformat()
    return {**audit, "reason": "verified", "evidence": [{
        "name": author["name"], "openalex_id": author.get("id"), "orcid": orcid or None,
        "honor": honor, "award_year": year, "award_date": verified_date,
        "announcement_date": announcement_date, "source_url": response.url,
        "awarding_organization": awarding_organization or None, "publisher_domain": domain,
        "source_excerpt": " · ".join(source_excerpts), "source_excerpts": source_excerpts, **locator,
        "identity_basis": {"match": ("official_source_orcid" if orcid_match else
                                     "award_roster_name_and_affiliation" if basis == "awarding_organization"
                                     else f"name_and_{basis}"), "institution_id": organization_id},
    }]}


EVIDENCE_TERMS = re.compile(
    r"\b(?:fellow\w*|honou?r\w*|award\w*|elected|recipient\w*|medal\w*|academy|académie)\b"
    r"|获奖|獲獎|会士|會士|院士|当选|當選|荣誉|榮譽", re.I
)


# Navigation hints only. Following a link still requires a normal, budgeted source read.
LANGUAGE_LABEL = re.compile(
    r"(?:English(?:\s+(?:version|site))?|EN|中文(?:版)?|简体中文|繁體中文|日本語|한국어|"
    r"Deutsch|Français|Español|Italiano|Português)", re.I
)


def language_links(page, base, domain):
    links = []
    for node in page.select("link[rel~=alternate][hreflang][href],a[href]"):
        label = node.get_text(" ", strip=True).strip("[]()【】 ")
        if not (node.get("hreflang") or LANGUAGE_LABEL.fullmatch(label)):
            continue
        try:
            url = urljoin(base, node["href"].strip()).split("#", 1)[0]
        except ValueError:
            continue
        if (url.startswith("https://") and under_domain(official_host(url), domain)
                and url != base.split("#", 1)[0] and url not in links):
            links.append(url)
    return links[:6]


def contact_emails(text):
    # Only explicit addresses or bracketed obfuscation. Do not infer a mailbox from a name.
    text = re.sub(r"\s*(?:\[at\]|\(at\))\s*", "@", text.casefold())
    text = re.sub(r"\s*(?:\[dot\]|\(dot\))\s*", ".", text)
    return set(re.findall(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b", text))


def preview_honor_source(ctx, author, url, *, profiles=(), awarding_organization="",
                         publishing_organization="", official_linking_url=""):
    audit = {"reason": "publisher_unconfirmed", "official": False, "readable": False, "blocks": []}
    try:
        response, _, _ = open_honor_source(
            ctx, author, profiles, url, audit, awarding_organization=awarding_organization,
            publishing_organization=publishing_organization, official_linking_url=official_linking_url,
        )
        if response is None:
            return audit
        terms = author_forms(author)
        matches = []
        institutions = [i.get("display_name") for i in author.get("institutions", [])]
        institutions.extend(a["institution"].get("display_name") for p in profiles
                            for a in p.get("affiliations") or [] if a.get("institution"))
        if audit["format"] == "pdf":
            for page_number, content in pdf_pages(response.body):
                for number, text in enumerate(content.splitlines(), 1):
                    if text.strip():
                        matches.append(("pdf_line", {"page_number": page_number, "line": number}, text))
        else:
            page = BeautifulSoup(response.text, "html.parser")
            audit["language_links"] = language_links(page, response.url, audit["publisher_domain"])
            audit["source_orcids"] = sorted({identifier(a["href"]) for a in page.select("a[href]")
                                             if official_host(a["href"]) == "orcid.org"
                                             and ORCID.fullmatch(identifier(a["href"]))})
            meta = page.find("meta", attrs={"property": "article:published_time"})
            if meta and meta.get("content"):
                try:
                    audit["announcement_date"] = date.fromisoformat(meta["content"][:10]).isoformat()
                except ValueError:
                    pass
            scope = page.find("article") or page.find("main") or page
            for number, node in enumerate(scope.select("h1,h2,h3,p,li,tr"), 1):
                if text := node.get_text(" ", strip=True):
                    for part in sentences(text) if len(text) > 800 else [text]:
                        matches.append((node.name, {"block": number}, part))
            if scope is not page and page.h1 and not scope.h1:
                matches.insert(0, ("h1", {"block": 0}, page.h1.get_text(" ", strip=True)))
        if not matches:
            return {**audit, "reason": "pdf_has_no_readable_text" if audit["format"] == "pdf" else "empty_document"}
        ranked = []
        for position, (kind, locator, text) in enumerate(matches):
            identity = any(has_phrase(text, form) for form in terms)
            award = bool(EVIDENCE_TERMS.search(text))
            short_heading = kind in {"h1", "h2", "h3"} and position < 20
            if identity or award or short_heading:
                cohort_heading = kind == "pdf_line" and bool(re.fullmatch(
                    r"(?:19|20)\d\d [\w &-]{2,65}Fellows", text.strip(), re.I))
                ranked.append((-(4 * identity + 3 * award + 2 * short_heading + 4 * cohort_heading), position,
                               {"id": f"b{position + 1}", "kind": kind, **locator, "text": text[:1800]}))
        for left, right in zip(matches, matches[1:]):
            # PDF lists often place the recipient and year on adjacent physical lines.
            if (left[0] == right[0] == "pdf_line" and left[1]["page_number"] == right[1]["page_number"]
                    and any(has_phrase(left[2], term) for term in terms)
                    and (re.fullmatch(r"(?:19|20)\d{2}", right[2].strip())
                         or same_institution_line(right[2], institutions))):
                position = len(matches) + len(ranked)
                ranked.append((-8, position, {"id": f"b{position + 1}", "kind": "pdf_entry",
                                             **left[1], "text": f"{left[2]} | {right[2].strip()}"}))
        # Show nearby section titles (often only a cohort year) and PDF affiliations.
        # They are selectable evidence, never an assertion of who received an award.
        selected = [entry[2] for entry in sorted(ranked)[:12]]
        if audit["format"] == "html":
            # A publication list can fill the preview with coauthors. Keep the original
            # block numbers, but make space for the profile and its own award statement.
            focus = {}
            for i, (kind, loc, text) in enumerate(matches[:24]):
                slot = ("heading" if kind == "h1" else
                        "contact" if contact_emails(text) or ORCID.search(text) else
                        "honor" if EVIDENCE_TERMS.search(text) else None)
                if slot and slot not in focus:
                    focus[slot] = {"id": f"b{i+1}", "kind": kind, **loc, "text": text[:1800]}
            priority = list(focus.values())
            ids = {b["id"] for b in priority}
            selected = priority + [b for b in selected if b["id"] not in ids]
        selected_ids = {b["id"] for b in selected}
        for pos, (kind, locator, text) in enumerate(matches):
            if not any(has_phrase(text, term) for term in terms):
                continue
            if kind == "pdf_line":
                neighbors = [i for i in (pos - 1, pos + 1) if 0 <= i < len(matches)
                             and matches[i][1].get("page_number") == locator["page_number"]]
            else:
                neighbors = []
                for i in range(pos - 1, -1, -1):
                    if matches[i][0] in {"h1", "h2", "h3"}:
                        neighbors.append(i)
                        if len(neighbors) == 2:
                            break
            for i in neighbors:
                k, loc, raw = matches[i]
                key = f"b{i+1}"
                if key not in selected_ids and len(selected) < 18:
                    selected.append({"id": key, "kind": k, **loc, "text": raw[:1800]})
                    selected_ids.add(key)
            if len(selected) >= 18:
                break
        return {**audit, "reason": "readable", "readable": True, "blocks": selected}
    except (getattr(ctx, "http_error", RuntimeError), URLError) as error:
        return {**audit, "reason": "http_error", "http_status": getattr(error, "status", None)
                or getattr(error, "code", None), "error_type": type(error).__name__}
    except (ValueError, KeyError, TypeError) as error:
        return {**audit, "reason": "source_parse_error", "error_type": type(error).__name__}


def author_forms(author):
    """Keep hyphenated components together when moving a family name to either end."""
    forms = set()
    for value in (author.get("name"), author.get("raw_author_name")):
        if not value:
            continue
        parts = [x for word in re.split(r"[\s,]+", value) if (x := normalized(word))]
        if not parts:
            continue
        compact = [parts[0], *(p for p in parts[1:-1] if len(p) > 1), parts[-1]]
        for name in (parts, compact) if len(parts) > 2 else (parts,):
            forms.add(" ".join(name))
            if len(name) > 1:
                forms.add(" ".join(name[-1:] + name[:-1]))
                forms.add(" ".join(name[1:] + name[:1]))
    return forms


def name_forms(value):
    exact = normalized(value)
    words = exact.split()
    if len(words) < 3:
        return {exact}
    compact = " ".join([words[0], *(word for word in words[1:-1] if len(word) > 1), words[-1]])
    return {exact, compact}


def extract_html_honor(response, pending, author, names, orcid, author_institutions,
                       honor, year, basis, organization_id, strict_identity):
    page = BeautifulSoup(response.text, "html.parser")
    source_orcids = {identifier(anchor["href"]) for anchor in page.select("a[href]")
                     if official_host(anchor["href"]) == "orcid.org"}
    orcid_match = bool(orcid and orcid in source_orcids)
    if len(source_orcids) == 1 and orcid and not orcid_match:
        return {"evidence": [], "reason": "identity_unconfirmed"}
    if not orcid_match:
        eligible = (sum(institutional_candidates(pending, organization_id).values(), [])
                    if basis == "publication_affiliation" else pending)
        homonyms = [row for row in eligible if names & name_forms(row["author"]["name"])]
        if len(homonyms) != 1:
            return {"evidence": [], "reason": "identity_unconfirmed"}

    announcement = page.find("meta", attrs={"property": "article:published_time"})
    announcement_date = None
    if announcement and (value := announcement.get("content")):
        try:
            announcement_date = date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            pass
    headings = page.select("h1, h2, h3")
    profile_titles = [h for h in headings if profile_heading(h.get_text(" ", strip=True), names)]
    is_profile = bool(profile_titles) and not page.select("h1 + article, article + article")
    if not is_profile and not orcid_match and len(source_orcids) > 1:
        return {"evidence": [], "reason": "identity_unconfirmed"}
    locator = {}
    source_excerpts = []
    identity_seen = orcid_match or is_profile
    for row_number, fields, excerpt in award_table_rows(page):
        if not any(has_phrase(fields["name"], form) for form in names if form):
            continue
        identity_seen = True
        if strict_identity and not (orcid_match or any(
                has_phrase(fields.get("affiliation", ""), org) for org in author_institutions if org)):
            continue
        title, _, qualifier = honor.replace("（", "(").replace("）", ")").partition("(")
        qualifier = qualifier.rstrip(")").strip()
        role = fields.get("role", "")
        if not honor_phrase(fields["honor"], title.strip()) or qualifier and not (
                has_phrase(role, qualifier) or qualifier.replace("奖", "") in role.replace("奖", "")):
            continue
        actual_year = evidence_year(fields.get("year", ""), table=True)
        if year is not None and actual_year != year:
            continue
        year = actual_year
        source_excerpts = [excerpt]
        locator = {"table_row": row_number, "award_role": role or None,
                   "award_label_from_source": fields["honor"]}
        break
    evidence_nodes = [*headings, *page.select("p, li, tr")]
    def evidence_sentences():
        for node in evidence_nodes:
            text = node.get_text(" ", strip=True)
            parts = sentences(text) if node.name in {"p", "li"} else [text]
            for index, part in enumerate(parts):
                if part and len(part) <= 1800:
                    yield node, part, biography_anchor(parts, index, names, author_institutions)

    for node, excerpt, anchor in ([] if source_excerpts else evidence_sentences()):
        matches_name = any(has_phrase(excerpt, form) for form in names if form)
        identity_seen |= matches_name
        recipient_affiliation = matches_name and any(has_phrase(excerpt, org) for org in author_institutions if org)
        fields = re.split(r"\s+[-–—]\s+", excerpt, maxsplit=2)
        structured_entry = (node.name == "p" and len(fields) == 3 and normalized(fields[0]) in names
                            and same_institution_line(fields[1], author_institutions)
                            and fields[2].lower().startswith("for "))
        if not anchor and not matches_name and not strict_identity and node.name == "p":
            # A university article may introduce the full name once, then use the surname.
            scope = node.find_parent(["article", "main"]) or page
            titles = scope.select("h1")
            if len(titles) == 1 and honor_phrase(excerpt, honor):
                headline = titles[0].get_text(" ", strip=True)
                for name in names:
                    words = name.split()
                    if (len(words) > 1 and has_phrase(headline, name) and
                            normalized(headline).split().count(words[-1]) == 1 and
                            re.match(re.escape(words[-1]) + r"\s+(?:was|is|has been|received|became)\b",
                                     fold(excerpt))):
                        anchor = headline
                        break
        if strict_identity and not (orcid_match or recipient_affiliation or anchor or structured_entry):
            continue
        list_entry = False
        if structured_entry or (node.name in {"li", "tr"} and matches_name and (recipient_affiliation or orcid_match)):
            section = node.find_previous(["h3", "h2", "h1"])
            if section:
                title = section.get_text(" ", strip=True)
                if (honor_phrase(title, honor) and not NON_AWARD.search(title)
                        and section.find_parent(["article", "main"]) is node.find_parent(["article", "main"])):
                    excerpt = f"{title} · {excerpt}"
                    list_entry = True
        if not honor_phrase(excerpt, honor):
            continue
        if not matches_name and not is_profile and not anchor:
            continue
        if NON_AWARD.search(excerpt) or not recipient_scope(
                excerpt, names, is_profile or bool(anchor), node.name in {"h1", "h2", "h3"}, list_entry, has_phrase):
            continue
        actual_year = award_year_for(excerpt, honor, honor_phrase, evidence_year)
        if year is not None and year != actual_year:
            continue
        year = actual_year
        if is_profile and not matches_name:
            locator["profile_heading"] = profile_titles[0].get_text(" ", strip=True)
        source_excerpts = [anchor, excerpt] if anchor else [excerpt]
        break
    if not source_excerpts:
        required_affiliations = author_institutions if strict_identity and not orcid_match else ()
        if not strict_identity or orcid_match or any(required_affiliations):
            source_excerpts, year = announcement_recipient(
                page, names, honor, year, required_affiliations=required_affiliations,
            )
    if not source_excerpts:
        return {"evidence": [], "reason": "claim_not_supported" if identity_seen else "identity_unconfirmed"}
    return {"evidence": source_excerpts, "award_year": year, "announcement_date": announcement_date,
            "locator": locator, "orcid_match": orcid_match}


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
