"""Rank citations and audit the metadata used for screening."""

from collections import Counter
import math
from datetime import date
import re
import unicodedata


HONOR_WEIGHT = 0.15

STOP_WORDS = set("""
a an and are as at be been by can for from has have in into is it its of on or that the
their these this those to using use was we were which with also approach based paper
model models method methods proposed result results different study studies new
""".split())


def terms(text):
    return set(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text or "").casefold())) - STOP_WORDS


def identifier(value):
    return (value or "").strip().casefold().rstrip("/").rsplit("/", 1)[-1]


def doi_key(value):
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", (value or "").strip().lower())


def title_key(work):
    title = unicodedata.normalize("NFKC", work["title"] or "").casefold()
    return " ".join(re.findall(r"[^\W_]+", title))


def is_preprint(work):
    return (
        work.get("type") == "preprint"
        or doi_key(work["doi"]).startswith("10.48550/arxiv.")
        or any(location.get("version") == "submittedVersion"
               for location in work["locations"])
        and not any(location.get("version") == "publishedVersion"
                    for location in work["locations"])
    )


def first_author(work):
    authors = work["authors"]
    if not authors:
        return None
    author = authors[0]
    return identifier(author.get("orcid") or author.get("id")) or None


def duplicate_reason(left, right):
    if left["citing_work_id"] == right["citing_work_id"]:
        return "same_openalex_id"
    if doi_key(left["doi"]) and doi_key(left["doi"]) == doi_key(right["doi"]):
        return "same_doi"
    left_year, right_year = left["publication_year"], right["publication_year"]
    if (
        is_preprint(left) != is_preprint(right)
        and title_key(left) and title_key(left) == title_key(right)
        and first_author(left) and first_author(left) == first_author(right)
        and left_year and right_year and abs(left_year - right_year) <= 2
    ):
        return "preprint_and_publication_match"
    if (left_year and left_year == right_year and title_key(left) and title_key(left) == title_key(right)
            and {left.get("type"), right.get("type")} == {"book", "article"}):
        def team(work):
            return [identifier(a.get("orcid") or a.get("id")) for a in work["authors"]]
        ids = team(left)
        if len(ids) >= 2 and all(ids) and ids == team(right):
            return "same_book_article_team_title_year"
    return None


def group_versions(candidates):
    groups = []
    index = {}
    merges = []
    # Start with published records so their IDs and bibliographic fields are retained.
    for work in sorted(candidates, key=is_preprint):
        keys = [(kind, value) for kind, value in (("id", work["citing_work_id"]),
                ("doi", doi_key(work["doi"])), ("title", title_key(work))) if value]
        for i in sorted({i for key in keys for i in index.get(key, [])}):
            group = groups[i]
            reason = duplicate_reason(group[0], work)
            if reason:
                group.append(work)
                merges.append({"retained_work_id": group[0]["citing_work_id"],
                               "merged_work_id": work["citing_work_id"], "reason": reason})
                break
        else:
            for key in keys:
                index.setdefault(key, []).append(len(groups))
            groups.append([work])
    return groups, merges


DEFAULT_SCORING = {
    "weights": {"relevance": .70, "fulltext": .15, "prestige": .15},
    "honor_strength": {"distinction": 1., "other_award": .6},
    "award_timing": {"before_publication": 1., "same_year": .9, "after_publication": .8, "unknown": .8},
}


def load_citation_scoring(overrides):
    if not isinstance(overrides, dict) or set(overrides) - DEFAULT_SCORING.keys():
        raise ValueError("citation_scoring must contain only weights, award_timing and honor_strength")
    policy = {}
    for group, defaults in DEFAULT_SCORING.items():
        values = overrides.get(group, {})
        if not isinstance(values, dict) or set(values) - defaults.keys() or any(
            type(value) not in (float, int) or not 0 <= value <= 1 for value in values.values()
        ):
            raise ValueError(f"invalid citation_scoring.{group}; use numeric values from 0 to 1")
        policy[group] = {**defaults, **values}
    if not math.isclose(sum(policy["weights"].values()), 1.0):
        raise ValueError("citation_scoring.weights must sum to 1")
    return policy


def honor_matches(authors, records, publication_year, target_author, publication_date=None):
    matches = []
    for author in authors:
        author_id, orcid = identifier(author.get("id")), identifier(author.get("orcid"))
        if target_author and target_author in (author_id, orcid):
            continue
        for record in records:
            record_orcid = identifier(record.get("orcid"))
            record_id = identifier(record.get("openalex_id"))
            if orcid and record_orcid:
                match = "orcid" if orcid == record_orcid else None
            else:
                match = "openalex_id" if author_id and author_id == record_id else None
            if match and record.get("honor") and record.get("source_url"):
                year = record.get("award_year")
                timing = "unknown"
                if year and publication_year:
                    timing = ("before_publication" if year < publication_year else
                              "after_publication" if year > publication_year else "same_year")
                if timing == "same_year" and publication_date and record.get("award_date"):
                    try:
                        award_date = date.fromisoformat(record["award_date"])
                        work_date = date.fromisoformat(publication_date)
                    except ValueError:
                        pass
                    else:
                        if award_date != work_date:
                            timing = "before_publication" if award_date < work_date else "after_publication"
                matches.append({**record, "author": author, "matched_by": match,
                                "timing": timing, "status": "source_verified"})
    return matches


def fulltext_score(locations):
    if any(item["is_oa"] and item["pdf_url"] for item in locations):
        return 1.0
    if any(item["is_oa"] and item["landing_page_url"] for item in locations):
        return 0.5
    return 0.0


def honor_category(honor):
    if re.search(r"\bfellow(?:s|ship)? award|\bpostdoctoral\b|\bresearch fellow\b|\bfellowship\b", honor, re.I):
        return "other_award"
    if re.search(r"\bfellows?\b|\bmedals?\b|\bacadem(?:y|ies|ician)\b|院士|会士|會士", honor, re.I):
        return "distinction"
    return "other_award"


def rank_candidates(candidates, target, honors, limit, target_author=None, *, honor_weight=HONOR_WEIGHT,
                    scoring=None, overlapping_ids=()):
    groups, merges = group_versions(candidates)
    target_title = terms(target.get("title"))
    target_abstract = terms(target.get("abstract")) - target_title
    document_frequency = Counter()
    for group in groups:
        vocabulary = set().union(*(terms(w["title"]) | terms(w["abstract"]) for w in group))
        document_frequency.update(vocabulary)

    def weight(term):
        return math.log((len(groups) + 1) / (document_frequency[term] + 1)) + 1

    ranked = []
    authors_to_check = {}
    for group in groups:
        canonical = group[0]
        title_terms = set().union(*(terms(work["title"]) for work in group))
        abstract_terms = set().union(*(terms(work["abstract"]) for work in group))
        target_weights = {term: 2 * weight(term) for term in target_title}
        target_weights.update({term: weight(term) for term in target_abstract})
        matched = title_terms | abstract_terms
        relevance = sum(target_weights[term] * (1 if term in title_terms else 0.65)
                        for term in sorted(target_weights.keys() & matched))
        relevance /= sum(target_weights[term] for term in sorted(target_weights)) or 1
        if scoring:
            # Smooth absolute overlap. A weak match cannot become a perfect one in a sparse pool.
            relevance = 3 * relevance / (1 + 2 * relevance)
        locations = [location for work in group for location in work["locations"]]
        locations = list({(loc["pdf_url"], loc["landing_page_url"], loc["version"], loc["is_oa"]): loc
                          for loc in locations}.values())
        availability = fulltext_score(locations)
        matches = honor_matches(canonical["authors"], honors, canonical["publication_year"], target_author,
                                canonical.get("publication_date"))
        known_at_publication = any(m["timing"] == "before_publication" for m in matches)
        if scoring:
            weights = scoring["weights"]
            prestige = max((scoring["award_timing"][match["timing"]] *
                            scoring.get("honor_strength", {}).get(match.get("honor_category"), 1.)
                            for match in matches), default=0.)
        else:
            weights = {"relevance": .70, "fulltext": .15, "prestige": honor_weight}
            prestige = float(known_at_publication)
        # Keep the evidence in both detail arrays. Only the optional ranking bonus changes.
        if canonical["citing_work_id"] in overlapping_ids:
            prestige = 0.
        contributions = {"relevance": weights["relevance"] * relevance,
                         "fulltext": weights["fulltext"] * availability,
                         "prestige": weights["prestige"] * prestige}
        score = sum(contributions.values())
        reasons = {
            "relevance": round(relevance, 6),
            "matched_title_terms": sorted(target_title & matched),
            "matched_abstract_terms": sorted(target_abstract & matched),
            "open_fulltext_hint": availability,
            "abstract_available": any(bool(work["abstract"]) for work in group),
            "author_prestige": prestige,
            "author_prestige_status": "verified_in_pool" if matches else "no_verified_evidence",
            "score_contributions": {key: round(value, 6) for key, value in contributions.items()},
            "honor_before_publication": known_at_publication,
            "citation_context_status": "requires_full_text",
            "priority_score": round(score, 6),
        }
        ranked.append({**canonical, "locations": locations, "version_work_ids": [
            work["citing_work_id"] for work in group
        ], "honors": matches, "screening": reasons})
        verified_authors = {identifier(m["author"].get("orcid") or m["author"].get("id")) for m in matches}
        for author in canonical["authors"]:
            keys = {identifier(author.get("orcid")), identifier(author.get("id"))} - {""}
            key = identifier(author.get("orcid") or author.get("id"))
            if not key or key in verified_authors or target_author in keys:
                continue
            candidate = authors_to_check.setdefault(
                key, {"author": author, "status": "needs_review", "max_relevance": 0.0,
                      "citing_work_ids": []}
            )
            candidate["max_relevance"] = max(candidate["max_relevance"], round(relevance, 6))
            candidate["citing_work_ids"].append(canonical["citing_work_id"])
            institutions = {org["id"]: org for org in candidate["author"].get("institutions", []) if org.get("id")}
            institutions.update({org["id"]: org for org in author.get("institutions", []) if org.get("id")})
            candidate["author"] = {**candidate["author"], "institutions": list(institutions.values())}
    ranked.sort(key=lambda item: (-item["screening"]["priority_score"],
                                   -(item["cited_by_count"] or 0), item["citing_work_id"]))
    for rank, candidate in enumerate(ranked, 1):
        candidate["screening"].update(
            {"rank": rank, "status": "selected" if rank <= limit else "outside_budget"}
        )
    pending = sorted(authors_to_check.values(), key=lambda item: (
        -item["max_relevance"], -len(item["citing_work_ids"]), item["author"].get("id") or ""
    ))
    return ranked, merges, pending
