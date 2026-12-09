"""Course representative selection adapted from Scholars-Profiles f3af754."""

from dataclasses import replace
import math

from scholar_profile_v2.models import WorkRecord
from scholar_profile_v2.works import _career_bin, _work_terms, derive_topic_terms


def score_works(works: list[WorkRecord], identity_topics: list[str]) -> list[WorkRecord]:
    topic_terms = derive_topic_terms(works, identity_topics)
    max_citations = max((work.cited_by_count or 0 for work in works), default=0)
    log_denominator = math.log1p(max_citations) or 1.0
    output: list[WorkRecord] = []
    for work in works:
        terms = _work_terms(work)
        overlap = len(terms & topic_terms) / max(1, min(12, len(topic_terms)))
        relevance = min(1.0, overlap)
        citations = math.log1p(work.cited_by_count or 0) / log_denominator
        metadata = (
            0.45 * bool(work.abstract)
            + 0.25 * bool(work.keywords)
            + 0.15 * bool(work.doi or work.openalex_id)
            + 0.15 * bool(work.open_access_url)
        )
        corresponding = any(author.corresponding for author in work.authors)
        score = 0.50 * relevance + 0.30 * citations + 0.15 * metadata + 0.05 * corresponding
        reasons = [
            f"topic_overlap={relevance:.3f}",
            f"citation_percentile_proxy={citations:.3f}",
            f"metadata_completeness={metadata:.3f}",
        ]
        if corresponding:
            reasons.append("corresponding_author=true")
        output.append(replace(work, selection_score=round(score, 6), selection_reasons=reasons))
    return sorted(output, key=lambda item: (-item.selection_score, -(item.year or 0), item.title))


def select_representative_works(
    works: list[WorkRecord],
    limit: int,
    identity_topics: list[str],
) -> list[WorkRecord]:
    """Coverage-aware selection; author position is never an exclusion criterion."""
    ranked = score_works(works, identity_topics)
    if len(ranked) <= limit:
        return ranked

    selected: list[WorkRecord] = []
    selected_ids: set[str] = set()
    bin_candidates = [
        next(work for work in ranked if _career_bin(work.year) == career_bin)
        for career_bin in sorted({_career_bin(work.year) for work in ranked})
    ]
    if len(bin_candidates) > limit:
        if limit == 1:
            bin_candidates = [ranked[0]]
        else:
            indexes = {
                round(position * (len(bin_candidates) - 1) / (limit - 1))
                for position in range(limit)
            }
            bin_candidates = [bin_candidates[index] for index in sorted(indexes)]
    for candidate in bin_candidates:
        career_bin = _career_bin(candidate.year)
        if candidate and candidate.work_id not in selected_ids and len(selected) < limit:
            candidate.selection_reasons.append(f"career_coverage={career_bin or 'unknown'}")
            selected.append(candidate)
            selected_ids.add(candidate.work_id)

    selected_terms: set[str] = set()
    for work in selected:
        selected_terms.update(_work_terms(work))
    while len(selected) < limit:
        remaining = [work for work in ranked if work.work_id not in selected_ids]
        if not remaining:
            break
        best: WorkRecord | None = None
        best_score = -1.0
        best_novelty = 0.0
        for candidate in remaining:
            candidate_terms = _work_terms(candidate)
            novelty = len(candidate_terms - selected_terms) / max(1, len(candidate_terms))
            diversified_score = 0.82 * candidate.selection_score + 0.18 * novelty
            if diversified_score > best_score:
                best = candidate
                best_score = diversified_score
                best_novelty = novelty
        assert best is not None
        best.selection_reasons.append(f"topic_novelty={best_novelty:.3f}")
        selected.append(best)
        selected_ids.add(best.work_id)
        selected_terms.update(_work_terms(best))
    return selected
