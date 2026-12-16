"""Check provenance and data consistency for a judgment made by the DSH model.

The model interprets who was honoured, what was conferred, and when.  The
checker deliberately does not parse titles, awards, sentences or pronouns.
"""
import re
import unicodedata

from citation_screening import identifier
from evidence_followup import author_forms, has_phrase, normalized, preview_honor_source

AFFILIATION_SOURCES = {"publication_affiliation", "historical_affiliation"}


def literal(text):
    """Allow layout whitespace and Unicode composition, but not paraphrases."""
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def source_check(ctx, record, ids, author, profiles):
    """Re-extract blocks from the run's original HTTP snapshot."""
    if not record or not record.get("official") or not record.get("readable"):
        return {"reason": "untrusted_source"}, []
    current = preview_honor_source(ctx, author, record["source_url"], profiles=profiles, **record["inputs"])
    blocks = {b["id"]: b for b in current.pop("blocks")}
    if not current.get("official") or not current.get("readable"):
        return current, []
    if (not record.get("digest") or current.get("digest") != record["digest"]
            or current["final_url"] != record["final_url"]):
        return {**current, "reason": "document_changed"}, []
    stored = {b["id"]: b for b in record["blocks"]}
    if (not ids or len(set(ids)) != len(ids) or
            any(i not in blocks or stored.get(i) != blocks[i] for i in ids)):
        return {**current, "reason": "block_mismatch"}, []
    return current, [blocks[i] for i in ids]


def institutional_names(author, profiles):
    orgs = list(author.get("institutions") or [])
    orgs.extend(a["institution"] for p in profiles for a in p.get("affiliations") or [] if a.get("institution"))
    return {name for org in orgs if (name := org.get("display_name"))}


def name_anchor(quote, forms):
    return any(has_phrase(quote, f) for f in forms)


def matches_organization(texts, organizations):
    for org in organizations:
        base = org.partition(" (")[0]
        forms = {org, base} if len(base) >= 6 else {org}
        if any(has_phrase(t, f) for f in forms for t in texts):
            return True
    return False


def verify_model_judgment(ctx, author, profile, reviewable, record, block_ids, judgment, honor, year,
                          identity_record=None, author_alias=""):
    profiles = profile.get("profiles", [])
    audit, blocks = source_check(ctx, record, block_ids, author, profiles)

    def reject(reason):
        return {**audit, "reason": reason, "evidence": []}

    if not blocks:
        return reject(audit["reason"])
    if profile.get("identity_conflict"):
        return reject("identity_conflict")
    if not isinstance(judgment, dict):
        return reject("missing_judgment")
    verdict = judgment.get("verdict")
    if verdict in {"insufficient", "contradicted"}:
        return reject("model_" + verdict)
    if (verdict != "supported" or judgment.get("honor_category") not in {"distinction", "other_award"}
            or not literal(honor) or not literal(judgment.get("identity_reason"))
            or not literal(judgment.get("year_reason"))):
        return reject("incomplete_judgment")
    texts = [b["text"] for b in blocks]
    for key in ("recipient_quote", "honor_quote"):
        phrase = literal(judgment.get(key))
        if len(phrase) < 2 or not any(phrase in literal(t) for t in texts):
            return reject(key + "_not_found")
    if year is not None and (type(year) is not int or not 1900 <= year <= 2100 or not any(
            re.search(rf"(?<!\d){year}(?!\d)", t) for t in texts)):
        return reject("year_not_in_selected_blocks")

    orcids = {identifier(row.get("orcid")) for row in [author, *profiles]} - {""}
    if len(orcids) > 1:
        return reject("identity_conflict")
    orcid = next(iter(orcids), "")
    forms = author_forms(author)
    quote = judgment["recipient_quote"]
    direct = name_anchor(quote, forms)
    official_profile = audit.get("publisher_basis") in AFFILIATION_SOURCES
    page_orcids = set(audit.get("source_orcids", []))
    if orcid and len(page_orcids) == 1 and orcid not in page_orcids:
        return reject("identity_conflict")
    orcid_proof = bool(orcid and any(has_phrase(t, orcid) for t in texts))
    affiliation = matches_organization(texts, institutional_names(author, profiles))
    linked = False
    if identity_record:
        if identity_record["author_id"] != record["author_id"]:
            return reject("identity_conflict")
        identity_audit, identity_blocks = source_check(
            ctx, identity_record, judgment.get("identity_block_ids", []), author, profiles)
        if not identity_blocks or identity_audit.get("publisher_basis") not in AFFILIATION_SOURCES:
            return reject("identity_profile_unconfirmed")
        identity_texts = [b["text"] for b in identity_blocks]
        linked_orcids = set(identity_audit.get("source_orcids", []))
        if orcid and len(linked_orcids) == 1 and orcid not in linked_orcids:
            return reject("identity_conflict")
        if not any(name_anchor(t, forms) or (orcid and has_phrase(t, orcid)) for t in identity_texts):
            return reject("identity_profile_unconfirmed")
        if not direct and not (author_alias and has_phrase(quote, author_alias)
                               and any(has_phrase(t, author_alias) for t in identity_texts)):
            return reject("unbound_alias")
        # A second name-only page cannot disambiguate an unrelated roster.
        linked = bool(author_alias and has_phrase(quote, author_alias) and
                      any(has_phrase(t, author_alias) for t in identity_texts) and
                      normalized(author_alias) not in forms)
        audit["identity_source_ref"] = identity_record["source_ref"]
        audit["identity_digest"] = identity_audit["digest"]
    if not (direct or linked or orcid_proof):
        return reject("identity_unconfirmed")
    if not (official_profile or affiliation or linked or orcid_proof):
        return reject("affiliation_not_in_selected_blocks")
    # Where names collide even within the same institution, require a persistent identifier.
    org_key = audit.get("institution_id")
    if not orcid_proof:
        for row in reviewable:
            other = row["author"]
            if identifier(other.get("id")) == identifier(author.get("id")):
                continue
            if orcid and orcid == identifier(other.get("orcid")):
                continue
            if not forms.intersection(author_forms(other)):
                continue
            if ((official_profile and org_key and any(identifier(i.get("id")) == org_key
                                                     for i in other.get("institutions", [])))
                    or (affiliation and matches_organization(texts, institutional_names(other, [])))):
                return reject("ambiguous_identity")

    basis = ("official_source_orcid" if orcid_proof else "official_profile_alias" if linked else
             "name_and_" + audit["publisher_basis"] if official_profile else "award_roster_name_and_affiliation")
    honor_block = next(b for b in blocks if literal(judgment["honor_quote"]) in literal(b["text"]))
    evidence = {
        "name": author["name"], "openalex_id": author.get("id"), "orcid": orcid or None,
        "honor": honor, "award_year": year, "award_date": None, "announcement_date": audit.get("announcement_date"),
        "source_url": audit["final_url"], "awarding_organization": record["inputs"]["awarding_organization"] or None,
        "publisher_domain": audit["publisher_domain"], "source_excerpt": " · ".join(texts),
        "source_excerpts": texts, "identity_basis": {"match": basis, "institution_id": org_key},
        "honor_category": judgment["honor_category"],
    }
    if "page_number" in honor_block:
        evidence["page_number"] = honor_block["page_number"]
    return {**audit, "reason": "verified", "evidence": [evidence]}
