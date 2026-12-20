from __future__ import annotations

from dataclasses import replace
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from .models import (
    IdentityCandidate,
    IdentityDecision,
    IdentityHints,
    IdentityStatus,
    ScholarIdentity,
)
from .openalex_limits import OpenAlexPause
from .providers import DblpProvider, OpenAlexProvider
from .utils import (
    normalize_openalex_id,
    normalize_orcid,
    normalize_text,
    normalize_title,
    strip_dblp_disambiguation_suffix,
    tokens,
)


def _similarity(left: str | None, right: str | None) -> float:
    a = _identity_name(left)
    b = _identity_name(right)
    if not a or not b:
        return 0.0
    sequence = SequenceMatcher(None, a, b).ratio()
    left_tokens = set(a.split())
    right_tokens = set(b.split())
    jaccard = len(left_tokens & right_tokens) / max(1, len(left_tokens | right_tokens))
    return max(sequence, jaccard)


def _identity_name(value: str | None) -> str:
    """Normalize DBLP's trailing disambiguation labels without hiding real initials."""
    return normalize_text(strip_dblp_disambiguation_suffix(value))


def _best_similarity(needle: str | None, values: list[str]) -> float:
    return max((_similarity(needle, value) for value in values), default=0.0)


def _topic_similarity(hints: list[str], concepts: list[str]) -> float:
    actual = set().union(*(tokens(item) for item in concepts)) if concepts else set()
    if not hints or not actual:
        return 0.0
    scores = []
    for hint in hints:
        expected = tokens(hint)
        if expected:
            scores.append(len(expected & actual) / len(expected))
    return max(scores, default=0.0)


def _homepage_similarity(expected: str | None, actual: str | None) -> float:
    if not expected or not actual:
        return 0.0
    try:
        left = (urlsplit(expected).hostname or "").removeprefix("www.")
        right = (urlsplit(actual).hostname or "").removeprefix("www.")
    except ValueError:
        return 0.0
    return 1.0 if left and left == right else 0.0


def _normalize_dblp_pid(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    text = text.removeprefix("https://dblp.org/pid/")
    return text.removesuffix(".html").removesuffix(".xml").strip("/") or None


class IdentityResolver:
    """Resolve identities using evidence and an explicit ambiguity gate."""

    def __init__(self, dblp: DblpProvider, openalex: OpenAlexProvider, threshold: float, margin: float):
        self.dblp = dblp
        self.openalex = openalex
        self.threshold = threshold
        self.margin = margin

    def resolve(self, query_name: str, hints: IdentityHints, limit: int = 10) -> IdentityDecision:
        explicit_hint_supplied = bool(hints.dblp_pid or hints.openalex_id or hints.orcid)
        stable_hint_required = bool(
            hints.dblp_pid or hints.openalex_id or normalize_orcid(hints.orcid)
        )
        provider_errors: list[str] = []
        try:
            dblp_candidates = self._dblp_candidates(query_name, hints, limit)
        except Exception as error:
            dblp_candidates = []
            provider_errors.append(f"DBLP unavailable: {type(error).__name__}: {error}"[:500])
        try:
            openalex_candidates = self._openalex_candidates(query_name, hints, limit)
        except OpenAlexPause:
            raise
        except Exception as error:
            openalex_candidates = []
            provider_errors.append(f"OpenAlex unavailable: {type(error).__name__}: {error}"[:500])
        if self._needs_linkage_enrichment(query_name, dblp_candidates, openalex_candidates):
            dblp_candidates, openalex_candidates = self._enrich_linkage_candidates(
                query_name,
                dblp_candidates,
                openalex_candidates,
                max_candidates=min(6, limit),
            )
        candidates = self._fuse(dblp_candidates, openalex_candidates)

        for index, candidate in enumerate(candidates):
            candidates[index] = self._score(candidate, query_name, hints, explicit_hint_supplied)
        candidates.sort(
            key=lambda item: (
                -item.score,
                -self._publication_link_strength(item),
                normalize_text(item.display_name),
                item.provider_id,
            )
        )

        if not candidates:
            return IdentityDecision(
                status=IdentityStatus.NOT_FOUND,
                query_name=query_name,
                confidence=0.0,
                margin=0.0,
                reasons=["DBLP and OpenAlex returned no usable identity candidates.", *provider_errors],
                requires_review=True,
            )

        best = candidates[0]
        candidate_margin = best.score - candidates[1].score if len(candidates) > 1 else 1.0
        explicit_id_match = bool(
            best.score_breakdown.get("explicit_id") or best.score_breakdown.get("orcid")
        )
        explicit_verified = explicit_id_match and best.score_breakdown.get("name", 0.0) >= 0.45
        publication_verified = self._publication_link_verified(best, candidates[1:], hints)
        reasons = self._reasons(
            best,
            candidate_margin,
            explicit_verified,
            publication_verified,
        )
        reasons.extend(provider_errors)
        accepted = explicit_verified or publication_verified or (
            not stable_hint_required
            and best.score >= self.threshold
            and candidate_margin >= self.margin
        )
        if not accepted:
            if explicit_id_match and not explicit_verified:
                reasons.append("Stable identifier matched, but its display name is inconsistent with the query.")
            if best.score < self.threshold:
                reasons.append(
                    f"Top score {best.score:.3f} is below acceptance threshold {self.threshold:.3f}."
                )
            if candidate_margin < self.margin:
                reasons.append(
                    f"Top-two margin {candidate_margin:.3f} is below ambiguity margin {self.margin:.3f}."
                )
            return IdentityDecision(
                status=IdentityStatus.AMBIGUOUS,
                query_name=query_name,
                confidence=best.score,
                margin=candidate_margin,
                reasons=reasons,
                candidates=candidates,
                requires_review=True,
            )

        metadata = best.metadata
        dblp_pid = metadata.get("dblp_pid")
        openalex_id = normalize_openalex_id(metadata.get("openalex_id"))
        aliases = [
            strip_dblp_disambiguation_suffix(alias) if dblp_pid else alias
            for alias in best.aliases
        ]
        provider_display_name = (
            strip_dblp_disambiguation_suffix(best.display_name)
            if dblp_pid
            else best.display_name
        )
        identity = ScholarIdentity(
            display_name=query_name.strip(),
            aliases=sorted(set([provider_display_name, *aliases]) - {query_name.strip()}),
            affiliations=best.affiliations,
            concepts=best.concepts,
            homepage=best.homepage,
            dblp_pid=dblp_pid,
            dblp_url=f"https://dblp.org/pid/{dblp_pid}" if dblp_pid else None,
            openalex_id=openalex_id,
            orcid=normalize_orcid(hints.orcid) or normalize_orcid(best.orcid),
            provider_records={
                key: value
                for key, value in {"dblp": dblp_pid, "openalex": openalex_id}.items()
                if value
            },
        )
        return IdentityDecision(
            status=IdentityStatus.ACCEPTED,
            query_name=query_name,
            confidence=best.score,
            margin=candidate_margin,
            reasons=reasons,
            identity=identity,
            candidates=candidates,
            requires_review=False,
        )

    @staticmethod
    def _publication_link_strength(candidate: IdentityCandidate) -> int:
        if candidate.metadata.get("linkage_basis") != "shared_publications":
            return 0
        return (
            2 * int(candidate.metadata.get("shared_doi_count") or 0)
            + int(candidate.metadata.get("shared_title_count") or 0)
        )

    @classmethod
    def _publication_link_verified(
        cls,
        best: IdentityCandidate,
        alternatives: list[IdentityCandidate],
        hints: IdentityHints,
    ) -> bool:
        contextual_hint = bool(hints.research_topics or hints.affiliation or hints.homepage)
        if not contextual_hint or best.score_breakdown.get("name", 0.0) < 0.9:
            return False
        if hints.research_topics and best.score_breakdown.get("topic", 0.0) <= 0.0:
            return False
        strength = cls._publication_link_strength(best)
        runner_up = max((cls._publication_link_strength(item) for item in alternatives), default=0)
        return strength >= 6 and strength >= max(6, 2 * runner_up)

    def _dblp_candidates(self, query_name: str, hints: IdentityHints, limit: int) -> list[IdentityCandidate]:
        if hints.dblp_pid:
            normalized_pid = _normalize_dblp_pid(hints.dblp_pid)
            if not normalized_pid:
                return []
            return [self.dblp.get_person(normalized_pid, max_works=0).candidate]
        candidates: list[IdentityCandidate] = []
        soft_pid = _normalize_dblp_pid(hints.candidate_dblp_pid)
        if soft_pid:
            try:
                candidate = self.dblp.get_person(soft_pid, max_works=0).candidate
                candidate.metadata["soft_seed"] = True
                candidates.append(candidate)
            except Exception:
                pass
        searched = self.dblp.search_authors(query_name, limit)
        if hints.homepage:
            for index, candidate in enumerate(searched[:3]):
                if _similarity(query_name, candidate.display_name) < 0.65:
                    continue
                try:
                    person_candidate = self.dblp.get_person(candidate.provider_id, max_works=0).candidate
                    person_candidate.aliases = sorted(
                        set([*candidate.aliases, *person_candidate.aliases])
                    )
                    searched[index] = person_candidate
                except Exception:
                    continue
        candidates.extend(searched)
        deduplicated: dict[str, IdentityCandidate] = {}
        for candidate in candidates:
            deduplicated.setdefault(candidate.provider_id, candidate)
        return list(deduplicated.values())

    def _openalex_candidates(self, query_name: str, hints: IdentityHints, limit: int) -> list[IdentityCandidate]:
        if hints.openalex_id:
            return [self.openalex.get_author(hints.openalex_id)]
        candidates = self.openalex.search_authors(query_name, limit)
        expected_orcid = normalize_orcid(hints.orcid)
        if expected_orcid:
            matches = [item for item in candidates if normalize_orcid(item.orcid) == expected_orcid]
            return matches or candidates
        return candidates

    @staticmethod
    def _candidate_matches_query(candidate: IdentityCandidate, query_name: str) -> bool:
        return _best_similarity(query_name, [candidate.display_name, *candidate.aliases]) >= 0.9

    @classmethod
    def _needs_linkage_enrichment(
        cls,
        query_name: str,
        dblp_candidates: list[IdentityCandidate],
        openalex_candidates: list[IdentityCandidate],
    ) -> bool:
        matching_dblp = [
            item for item in dblp_candidates if cls._candidate_matches_query(item, query_name)
        ]
        matching_openalex = [
            item for item in openalex_candidates if cls._candidate_matches_query(item, query_name)
        ]
        if len(matching_dblp) > 1 or len(matching_openalex) > 1:
            return True

        # A non-query-matching record can still tie a legitimate candidate after
        # aliases and token-order-insensitive name similarity are considered.
        # Enrich the query-compatible side so publication overlap can break that tie.
        for dblp in matching_dblp:
            compatible = sum(
                max(
                    _similarity(left, right)
                    for left in [dblp.display_name, *dblp.aliases]
                    for right in [openalex.display_name, *openalex.aliases]
                )
                >= 0.84
                for openalex in openalex_candidates
            )
            if compatible > 1:
                return True
        for openalex in matching_openalex:
            compatible = sum(
                max(
                    _similarity(left, right)
                    for left in [dblp.display_name, *dblp.aliases]
                    for right in [openalex.display_name, *openalex.aliases]
                )
                >= 0.84
                for dblp in dblp_candidates
            )
            if compatible > 1:
                return True
        return False

    def _enrich_linkage_candidates(
        self,
        query_name: str,
        dblp_candidates: list[IdentityCandidate],
        openalex_candidates: list[IdentityCandidate],
        max_candidates: int,
    ) -> tuple[list[IdentityCandidate], list[IdentityCandidate]]:
        enriched_dblp = list(dblp_candidates)
        dblp_indexes = [
            index
            for index, candidate in enumerate(dblp_candidates)
            if self._candidate_matches_query(candidate, query_name)
        ][:max_candidates]
        for index in dblp_indexes:
            candidate = dblp_candidates[index]
            try:
                person = self.dblp.get_person(candidate.provider_id, max_works=60)
            except Exception:
                continue
            dois = sorted({work.doi for work in person.works if work.doi})
            titles = sorted(
                {
                    f"{normalize_title(work.title)}|{work.year or ''}"
                    for work in person.works
                    if normalize_title(work.title)
                }
            )
            detailed = person.candidate
            enriched_dblp[index] = replace(
                detailed,
                aliases=sorted(set([*candidate.aliases, *detailed.aliases])),
                metadata={
                    **candidate.metadata,
                    **detailed.metadata,
                    "sample_dois": dois,
                    "sample_titles": titles,
                },
            )

        enriched_openalex = list(openalex_candidates)
        sample_method = getattr(self.openalex, "sample_work_keys", None)
        if callable(sample_method):
            openalex_indexes = [
                index
                for index, candidate in enumerate(openalex_candidates)
                if self._candidate_matches_query(candidate, query_name)
            ][:max_candidates]
            for index in openalex_indexes:
                candidate = openalex_candidates[index]
                try:
                    samples = sample_method(candidate.provider_id, 60)
                except OpenAlexPause:
                    raise
                except Exception:
                    continue
                enriched_openalex[index] = replace(
                    candidate,
                    metadata={
                        **candidate.metadata,
                        "sample_dois": list(samples.get("dois") or []),
                        "sample_titles": list(samples.get("titles") or []),
                    },
                )
        return enriched_dblp, enriched_openalex

    @staticmethod
    def _work_overlap(
        dblp: IdentityCandidate,
        openalex: IdentityCandidate,
    ) -> tuple[int, int]:
        shared_dois = len(
            set(dblp.metadata.get("sample_dois") or [])
            & set(openalex.metadata.get("sample_dois") or [])
        )
        shared_titles = len(
            set(dblp.metadata.get("sample_titles") or [])
            & set(openalex.metadata.get("sample_titles") or [])
        )
        return shared_dois, shared_titles

    @staticmethod
    def _fuse(
        dblp_candidates: list[IdentityCandidate],
        openalex_candidates: list[IdentityCandidate],
    ) -> list[IdentityCandidate]:
        pair_scores: dict[tuple[int, int], float] = {}
        work_overlaps: dict[tuple[int, int], tuple[int, int]] = {}
        for dblp_index, dblp in enumerate(dblp_candidates):
            for oa_index, openalex in enumerate(openalex_candidates):
                names_left = [dblp.display_name, *dblp.aliases]
                names_right = [openalex.display_name, *openalex.aliases]
                score = max(_similarity(left, right) for left in names_left for right in names_right)
                if score >= 0.84:
                    pair_scores[(dblp_index, oa_index)] = score
                    work_overlaps[(dblp_index, oa_index)] = IdentityResolver._work_overlap(
                        dblp,
                        openalex,
                    )

        # Name-only cross-provider linkage is safe only when it is mutually unique.
        # Tied same-name records must survive as separate candidates for the ambiguity gate.
        unique_for_dblp: dict[int, int] = {}
        for dblp_index in range(len(dblp_candidates)):
            matches = [
                (score, oa_index)
                for (candidate_index, oa_index), score in pair_scores.items()
                if candidate_index == dblp_index
            ]
            matches.sort(reverse=True)
            if matches and (len(matches) == 1 or matches[0][0] - matches[1][0] >= 0.02):
                unique_for_dblp[dblp_index] = matches[0][1]

        unique_for_openalex: dict[int, int] = {}
        for oa_index in range(len(openalex_candidates)):
            matches = [
                (score, dblp_index)
                for (dblp_index, candidate_index), score in pair_scores.items()
                if candidate_index == oa_index
            ]
            matches.sort(reverse=True)
            if matches and (len(matches) == 1 or matches[0][0] - matches[1][0] >= 0.02):
                unique_for_openalex[oa_index] = matches[0][1]

        used_dblp: set[int] = set()
        used_openalex: set[int] = set()
        fused: list[IdentityCandidate] = []
        strong_pairs = sorted(
            (
                (shared_dois, shared_titles, pair_scores[pair], pair[0], pair[1])
                for pair, (shared_dois, shared_titles) in work_overlaps.items()
                if shared_dois >= 1 or shared_titles >= 2
            ),
            reverse=True,
        )
        selected_pairs: list[tuple[int, int, float, str, int, int]] = []
        for shared_dois, shared_titles, consensus, dblp_index, oa_index in strong_pairs:
            if dblp_index in used_dblp or oa_index in used_openalex:
                continue
            used_dblp.add(dblp_index)
            used_openalex.add(oa_index)
            selected_pairs.append(
                (
                    dblp_index,
                    oa_index,
                    consensus,
                    "shared_publications",
                    shared_dois,
                    shared_titles,
                )
            )

        for dblp_index, oa_index in sorted(unique_for_dblp.items()):
            if unique_for_openalex.get(oa_index) != dblp_index:
                continue
            if dblp_index in used_dblp or oa_index in used_openalex:
                continue
            consensus = pair_scores[(dblp_index, oa_index)]
            used_dblp.add(dblp_index)
            used_openalex.add(oa_index)
            selected_pairs.append(
                (dblp_index, oa_index, consensus, "mutually_unique_name_match", 0, 0)
            )

        for (
            dblp_index,
            oa_index,
            consensus,
            linkage_basis,
            shared_dois,
            shared_titles,
        ) in selected_pairs:
            dblp = dblp_candidates[dblp_index]
            openalex = openalex_candidates[oa_index]
            fused.append(
                IdentityCandidate(
                    provider="fused",
                    provider_id=f"dblp:{dblp.provider_id}|openalex:{openalex.provider_id}",
                    display_name=dblp.display_name,
                    aliases=sorted(set([*dblp.aliases, openalex.display_name, *openalex.aliases])),
                    affiliations=openalex.affiliations,
                    concepts=openalex.concepts,
                    homepage=dblp.homepage,
                    orcid=openalex.orcid,
                    works_count=openalex.works_count or dblp.works_count,
                    cited_by_count=openalex.cited_by_count,
                    metadata={
                        **dblp.metadata,
                        **openalex.metadata,
                        "dblp_pid": dblp.provider_id,
                        "openalex_id": openalex.provider_id,
                        "provider_consensus": consensus,
                        "linkage_basis": linkage_basis,
                        "shared_doi_count": shared_dois,
                        "shared_title_count": shared_titles,
                    },
                )
            )

        for index, candidate in enumerate(dblp_candidates):
            if index not in used_dblp:
                metadata = {**candidate.metadata, "dblp_pid": candidate.provider_id}
                fused.append(replace(candidate, metadata=metadata))
        for index, candidate in enumerate(openalex_candidates):
            if index not in used_openalex:
                metadata = {**candidate.metadata, "openalex_id": candidate.provider_id}
                fused.append(replace(candidate, metadata=metadata))
        return fused

    @staticmethod
    def _score(
        candidate: IdentityCandidate,
        query_name: str,
        hints: IdentityHints,
        has_explicit_hint: bool,
    ) -> IdentityCandidate:
        names = [candidate.display_name, *candidate.aliases]
        name_score = _best_similarity(query_name, names)
        exact_name = 1.0 if _identity_name(query_name) in {_identity_name(name) for name in names} else 0.0
        consensus = float(candidate.metadata.get("provider_consensus") or 0.0)
        record_quality = 1.0 if candidate.provider == "fused" else 0.0
        affiliation = _best_similarity(hints.affiliation, candidate.affiliations) if hints.affiliation else 0.0
        topic = _topic_similarity(hints.research_topics, candidate.concepts)
        homepage = _homepage_similarity(hints.homepage, candidate.homepage)
        expected_orcid = normalize_orcid(hints.orcid)
        orcid_match = 1.0 if expected_orcid and normalize_orcid(candidate.orcid) == expected_orcid else 0.0
        explicit_id = 0.0
        if hints.dblp_pid and _normalize_dblp_pid(candidate.metadata.get("dblp_pid")) == _normalize_dblp_pid(hints.dblp_pid):
            explicit_id = 1.0
        if hints.openalex_id and normalize_openalex_id(candidate.metadata.get("openalex_id")) == normalize_openalex_id(hints.openalex_id):
            explicit_id = 1.0

        score = (
            0.68 * name_score
            + 0.10 * exact_name
            + 0.08 * consensus
            + 0.06 * record_quality
            + 0.08 * affiliation
            + 0.05 * topic
            + 0.12 * homepage
            + 0.12 * orcid_match
            + 0.20 * explicit_id
        )
        if has_explicit_hint and (explicit_id or orcid_match):
            score = max(score, 0.99)
        breakdown = {
            "name": round(name_score, 4),
            "exact_name": exact_name,
            "provider_consensus": round(consensus, 4),
            "record_quality": record_quality,
            "affiliation": round(affiliation, 4),
            "topic": round(topic, 4),
            "homepage": homepage,
            "orcid": orcid_match,
            "explicit_id": explicit_id,
        }
        return replace(candidate, score=round(min(score, 1.0), 6), score_breakdown=breakdown)

    @staticmethod
    def _reasons(
        candidate: IdentityCandidate,
        margin: float,
        explicit_verified: bool,
        publication_verified: bool = False,
    ) -> list[str]:
        breakdown = candidate.score_breakdown
        reasons = [
            f"Name similarity={breakdown.get('name', 0):.3f}; exact={bool(breakdown.get('exact_name'))}.",
            f"Provider={candidate.provider}; cross-source consensus={breakdown.get('provider_consensus', 0):.3f}.",
            f"Candidate margin={margin:.3f}.",
        ]
        if explicit_verified:
            reasons.append("A caller-supplied stable identifier was verified against this candidate.")
        if publication_verified:
            reasons.append(
                "Cross-provider publication overlap is strong, context-compatible, and dominant over alternatives."
            )
        return reasons
