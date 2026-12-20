"""Check provenance and data consistency for a judgment made by the DSH model.

The model interprets who was honoured, what was conferred, and when.  The
checker deliberately does not parse titles, awards, sentences or pronouns.
"""
import re
import unicodedata

from citation_screening import identifier
from evidence_followup import (
    ORCID, author_forms, contact_emails, has_phrase, normalized, preview_honor_source, under_domain,
)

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


def orcid_conflict(audit, texts, orcid):
    if not orcid:
        return False
    page_ids = set(audit.get("source_orcids", []))
    selected_ids = {identifier(value) for text in texts for value in ORCID.findall(text)}
    return (len(page_ids) == 1 and orcid not in page_ids) or bool(selected_ids and orcid not in selected_ids)


def bilingual_name(blocks, alias, forms):
    """Only bind colocated names. A publication list elsewhere is not an alias."""
    pairs = {f"{a} {b}" for name in forms for a, b in
             ((name, normalized(alias)), (normalized(alias), name))}
    for block in blocks:
        text = literal(block["text"])
        if block["kind"] in {"h1", "h2", "h3", "tr", "p"} and len(text) <= 160:
            if normalized(text) in pairs and not re.search(r"[,，、;&]", text):
                return True
            # Allow an explicit parenthetical name in a short profile line.
            for outside, inside in re.findall(r"([^()（）]+)[(（]([^()（）]+)[)）]", text):
                left, right = normalized(outside), normalized(inside)
                if ((right == normalized(alias) and any((" " + left).endswith(" " + n) for n in forms))
                        or (right in forms and (" " + left).endswith(" " + normalized(alias)))):
                    return True
    return False


def profile_contact(blocks, names):
    addresses = set()
    has_name = False
    for block in blocks:
        text = block["text"]
        if block["kind"] == "li" or len(text) > 600:
            continue
        contacts = contact_emails(text)
        addresses.update(contacts)
        # A dotted email local part can normalize to the author's full name.
        label = re.sub(r"\S+\s*(?:@|\[at\]|\(at\))\S*", "", text, flags=re.I)
        if (block["kind"] in {"h1", "h2", "h3"} or contacts) and name_anchor(label, names):
            has_name = True
    return addresses.pop() if has_name and len(addresses) == 1 else ""


def linked_language_profiles(audit, blocks, alias, other, other_blocks, forms):
    """Check re-extracted links and a common institutional mailbox in the selected blocks."""
    if (audit.get("publisher_basis") not in AFFILIATION_SOURCES
            or not audit.get("institution_id") or audit["institution_id"] != other.get("institution_id")
            or audit["final_url"] == other["final_url"]):
        return False
    if (other["final_url"] not in audit.get("language_links", [])
            and audit["final_url"] not in other.get("language_links", [])):
        return False
    address = profile_contact(blocks, {alias})
    if not address or address != profile_contact(other_blocks, forms):
        return False
    local, domain = address.split("@")
    # Reject generic lab/department inboxes even when mirrored across two pages.
    return (under_domain(domain, audit["publisher_domain"])
            and any(len(part) >= 3 and part in local for name in forms for part in name.split()))


def registered_affiliation(ctx, author, blocks, quote, honor):
    """Look up only the citing paper's ROR IDs. Keep the exact registry and page evidence."""
    rows = [b for b in blocks if quote in literal(b["text"])]
    for org in author.get("institutions") or []:
        ror = org.get("ror") or ""
        if not isinstance(ror, str) or not re.fullmatch(r"https://ror\.org/0[a-z0-9]{8}", ror):
            continue
        try:
            data = ctx.http.get_json("https://api.ror.org/v2/organizations/" + identifier(ror))
        except (getattr(ctx, "http_error", RuntimeError), ValueError, OSError):
            continue
        if not isinstance(data, dict) or data.get("id") != ror or data.get("status") != "active":
            continue
        for entry in data.get("names") or []:
            name = entry.get("value") if isinstance(entry, dict) else None
            if (not isinstance(name, str) or len(name) < 6
                    or not {"label", "alias", "ror_display"}.intersection(entry.get("types") or [])):
                continue
            for block in rows:
                # Require a full institution field next to the named recipient, not a
                # substring of another university or a different row on the roster.
                tail = literal(block["text"]).partition(quote)[2]
                field = re.split(r"[;；。]", tail, maxsplit=1)[0]
                for part in re.split(r"[,，|:：–—]", field):
                    # The next field can be an acronym in parentheses or the submitted honor.
                    value = normalized(re.split(r"[(（]", part, maxsplit=1)[0])
                    key = normalized(name)
                    if key and value in {key, key + " " + normalized(honor)}:
                        return {"ror": ror, "name": name, "block_id": block["id"],
                                "institution_id": identifier(org.get("id"))}
    return None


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
    if orcid_conflict(audit, texts, orcid):
        return reject("identity_conflict")
    orcid_proof = bool(orcid and any(has_phrase(t, orcid) for t in texts))
    affiliation = matches_organization(texts, institutional_names(author, profiles))
    alias = (literal(author_alias) if literal(author_alias) == literal(quote)
             and normalized(author_alias) not in forms else "")
    linked = ""
    if identity_record:
        if identity_record["author_id"] != record["author_id"]:
            return reject("identity_conflict")
        identity_audit, identity_blocks = source_check(
            ctx, identity_record, judgment.get("identity_block_ids", []), author, profiles)
        if not identity_blocks or identity_audit.get("publisher_basis") not in AFFILIATION_SOURCES:
            audit["identity_detail"] = ("missing_identity_blocks" if not judgment.get("identity_block_ids")
                                        else identity_audit.get("reason") if not identity_blocks
                                        else "not_an_institutional_profile")
            return reject("identity_profile_unconfirmed")
        identity_texts = [b["text"] for b in identity_blocks]
        if orcid_conflict(identity_audit, identity_texts, orcid):
            return reject("identity_conflict")
        if not any(name_anchor(t, forms) or (orcid and has_phrase(t, orcid)) for t in identity_texts):
            return reject("identity_profile_unconfirmed")
        audit["identity_source_ref"] = identity_record["source_ref"]
        audit["identity_digest"] = identity_audit["digest"]
        if not direct and not orcid_proof:
            if alias and orcid and any(has_phrase(t, alias) and has_phrase(t, orcid) for t in identity_texts):
                linked = "official_profile_alias"
            elif alias and bilingual_name(identity_blocks, alias, forms):
                linked = "official_profile_alias"
            elif alias and linked_language_profiles(audit, blocks, alias, identity_audit, identity_blocks, forms):
                linked = "linked_language_profiles"
            else:
                return reject("unbound_alias")
    elif official_profile and alias and bilingual_name(blocks, alias, forms):
        linked = "official_profile_alias"
    if not (direct or linked or orcid_proof):
        return reject("identity_unconfirmed")
    registration = None
    if not (official_profile or affiliation or linked or orcid_proof):
        registration = registered_affiliation(ctx, author, blocks, literal(quote), honor)
        if not registration:
            return reject("affiliation_not_in_selected_blocks")
        audit["registered_affiliation"] = registration
    # Where names collide even within the same institution, require a persistent identifier.
    org_key = audit.get("institution_id")
    if not orcid_proof:
        for row in reviewable:
            other = row["author"]
            if other is author or (other.get("id") and identifier(other["id"]) == identifier(author.get("id"))):
                continue
            if orcid and orcid == identifier(other.get("orcid")):
                continue
            if not forms.intersection(author_forms(other)):
                continue
            other_orgs = other.get("institutions") or []
            other_ids = {identifier(i.get("id")) for i in other_orgs} - {""}
            other_rors = {i.get("ror") for i in other_orgs}
            if ((official_profile and org_key in other_ids)
                    or (registration and (registration["ror"] in other_rors
                                          or registration["institution_id"] in other_ids))
                    or (affiliation and matches_organization(texts, institutional_names(other, [])))):
                return reject("ambiguous_identity")

    basis = ("official_source_orcid" if orcid_proof else linked or
             ("name_and_" + audit["publisher_basis"] if official_profile else "award_roster_name_and_affiliation"))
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
