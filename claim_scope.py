"""Local scope checks used after publisher and identity resolution."""
import re
import unicodedata


def fold(text):
    value = unicodedata.normalize("NFKD", (text or "").casefold()).replace("ı", "i")
    return "".join(c for c in value if not unicodedata.combining(c))


def profile_heading(text, names):
    text = re.sub(r"^(?:(?:prof(?:essor)?|dr)\.?\s+)+", "", fold(text.strip()))
    text = re.sub(r"\s*[(（][\u3400-\u9fff ]+[)）]\s*$", "", text)
    return " ".join(re.findall(r"[^\W_]+", text)) in names


def sentences(text):
    # Preserve initials and common title abbreviations.
    return re.split(r"(?<=[。！？])|(?<!\b[A-Z]\.)(?<!\bDr\.)(?<!Prof\.)(?<=[.!?])\s+(?=[A-Z])", text)


def recipient_scope(text, names, profile, heading, list_entry, has_phrase):
    if re.search(r"\b(?:not|never|no|denied|former advisor|student of|congratulat\w*|"
                 r"mentored|advised|nominat\w*|shortlist\w*|finalists?|unsuccessful|"
                 r"(?:his|her|their|my) (?:advisor|student|colleague|mentor))\b|未获|未当选|提名|祝贺", text, re.I):
        return False
    if list_entry:
        return True
    if any(has_phrase(text, n) for n in names):
        # A mention in an article about another awardee is insufficient.
        if re.search(r"\b(?:introduc\w*|interview\w*|presented to|announc\w* that|supervis\w*)\b", text, re.I):
            return False
        return bool(heading or profile or re.search(
            r"\b(?:named|elected|selected|awarded|received|recipient|inducted|recognized|honou?red|"
            r"became|is|was|has been|elevated)\b|当选|获评|荣获", text, re.I))
    if not profile:
        return False
    # Allow pronouns, surname-led prose and short award list items on the subject's own page.
    if re.match(r"^(?:an? |as an? )[^.!?]{1,230},\s*(?:he|she|they)\s+"
                r"(?:is|are|was|were|has|have|serves?|leads?|works?|holds?)\b", text, re.I):
        return True
    subject = re.match(r"^(?:he|she|they|i|(?:prof(?:essor)?\.? |dr\.? )?(\S+))\s+"
                       r"(?:is|are|am|was|were|has|have|became|received|won|joined|serves?)\b", fold(text))
    if subject:
        return not subject[1] or subject[1] in {n.split()[-1] for n in names if n}
    return bool(re.match(r"^(?:(?:19|20)\d{2}[\s:,-]+)?(?:[A-Z][A-Z0-9-]{1,10} Fellows?\b|"
                         r"Fellow (?:of|des|der) |Elected (?:a |an |to )|[当获荣])", text))


def award_year_for(text, honor, honor_phrase, evidence_year):
    # Do not let an earlier job, another award, or a dateline supply the year.
    clauses = re.split(r"\s+(?:and|but|then)\s+|[;；]|,\s+(?=(?:an? |was |in \d{4}|[A-Z]{2,} Fellow))", text)
    local = [c for c in clauses if honor_phrase(c, honor)]
    clause = local[0] if len(local) == 1 else text
    if re.search(r"\b(?:joined|graduated|born|founded|degree|ph\.?d\.?)\b", clause, re.I):
        clause = re.split(r"\b(?:elected|named|awarded|inducted|elevated)\b", clause, flags=re.I)[-1]
        if re.search(r"\b(?:joined|graduated|born|founded|degree|ph\.?d\.?)\b", clause, re.I):
            return None
    return evidence_year(clause, table=True)


def selected_proves(choices, excerpts, normalized):
    # For a multi-block claim (e.g. headline + recipient + cohort), require every part.
    selected = [normalized(c) for c in choices]
    parts = [part for e in excerpts for part in e.split(" · ")]
    return bool(parts) and all(normalized(e) and any(normalized(e) in c for c in selected) for e in parts)


def same_institution_line(text, institutions):
    for name in institutions:
        if not name:
            continue
        base = re.sub(r"\s+\([a-zA-Z][a-zA-Z .-]+\)$",
                      "", name, flags=re.I)
        if fold(text.strip()) == fold(name) or (len(base) >= 6 and fold(text.strip()) == fold(base)):
            return True
    return False


def biography_anchor(parts, index, names, institutions):
    """Resolve a pronoun only back to the named subject in the same biography."""
    if not index or index > 5:
        return ""
    subject = re.match(r"^(he|she|they)\s+(?:is|are|was|were|has been|have been|received|won|became)\s+",
                       parts[index], re.I)
    if not subject or any(not re.match(re.escape(subject[1]) + r"\s+", sentence, re.I)
                          for sentence in parts[1:index]):
        return ""
    first = parts[0]
    prefix = re.sub(r"^(?:(?:dr|prof|professor)\.?\s+)+", "", fold(first))
    if not any(re.match(re.escape(n) + r"\s+(?:is|was|serves as|works at)\b", prefix) for n in names if n):
        return ""
    if re.search(r"\b(?:advisor|student of|supervised by|mentor|colleague|worked with)\b", first, re.I):
        return ""
    for org in institutions:
        if not org:
            continue
        for candidate in (org, org.split(" (")[0]):
            if (len(candidate) >= 6 or candidate == org) and re.search(
                    r"(?<!\w)" + re.escape(fold(candidate)) + r"(?!\w)", fold(first)):
                return first
    return ""


def roster_continues(lines):
    """Only carry a cohort across pages with the same distinctive entry structure."""
    return any(re.match(r"^For (?:outstanding |significant |pioneering )?contributions? (?:to|in)\b", line, re.I)
               for line in lines) and not any(
        re.match(r"^(?:About |Other (?:honors?|awards?|recipients?)|Nominees|Finalists|Shortlist|Members|Honorable Mentions)"
                 r"|^(?:(?:19|20)\d\d )?.{1,65}\b(?:Fellows|Awards|Recipients)$", line, re.I) for line in lines)
