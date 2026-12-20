from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import Any, Iterable

from .models import ScholarIdentity, WorkRecord
from .openalex_limits import OpenAlexPause
from .providers import DblpProvider, OpenAlexProvider
from .utils import (
    normalize_doi,
    normalize_openalex_id,
    normalize_text,
    normalize_title,
    strip_dblp_disambiguation_suffix,
    tokens,
)


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is",
    "it", "of", "on", "or", "that", "the", "their", "this", "to", "using", "via", "we",
    "with", "new", "toward", "towards", "based", "approach", "analysis", "study", "method",
    "methods", "model", "models", "problem", "problems", "algorithm", "algorithms",
}


def work_matches_identity(identity: ScholarIdentity, work: WorkRecord) -> bool:
    """Reject attributed works whose available author list excludes the target."""
    if not work.authors:
        return True
    target_names = {
        normalize_text(name)
        for name in [identity.display_name, *identity.aliases]
        if normalize_text(name)
    }
    target_openalex = normalize_openalex_id(identity.openalex_id)
    return any(
        (
            target_openalex
            and normalize_openalex_id(author.openalex_id) == target_openalex
        )
        or any(
            target == normalize_text(author.name)
            or (
                min(len(target), len(normalize_text(author.name))) >= 5
                and (target in normalize_text(author.name) or normalize_text(author.name) in target)
            )
            for target in target_names
        )
        for author in work.authors
    )


def work_has_provider(work: WorkRecord, provider: str) -> bool:
    return any(
        item.get("provider") == provider
        for values in work.provenance.values()
        for item in values
    )


def _work_keys(work: WorkRecord) -> list[str]:
    keys: list[str] = []
    if work.doi:
        keys.append(f"doi:{normalize_doi(work.doi)}")
    if work.openalex_id:
        keys.append(f"openalex:{work.openalex_id.upper()}")
    if work.dblp_key:
        keys.append(f"dblp:{work.dblp_key}")
    title = normalize_title(work.title)
    if title:
        keys.append(f"title:{title}|{work.year or ''}")
        if not work.year:
            keys.append(f"title:{title}")
    return keys


def _compatible_match(left: WorkRecord, right: WorkRecord, key: str) -> bool:
    if not key.startswith("title:"):
        return True
    if left.year and right.year and left.year != right.year:
        return False
    left_authors = {normalize_text(author.name) for author in left.authors if author.name}
    right_authors = {normalize_text(author.name) for author in right.authors if author.name}
    if left_authors & right_authors:
        return True
    left_last = {name.rsplit(" ", 1)[-1] for name in left_authors}
    right_last = {name.rsplit(" ", 1)[-1] for name in right_authors}
    return bool(left_last & right_last)


def _merge_provenance(
    left: dict[str, list[dict[str, Any]]],
    right: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    output = {key: list(values) for key, values in left.items()}
    for key, values in right.items():
        existing = output.setdefault(key, [])
        for value in values:
            if value not in existing:
                existing.append(value)
    return output


def merge_work(left: WorkRecord, right: WorkRecord) -> WorkRecord:
    """Merge two provider records while retaining field-level provenance."""
    authors = left.authors
    if len(right.authors) > len(authors) or (
        right.authors and any(author.corresponding is not None for author in right.authors)
    ):
        authors = right.authors
    keywords = list(dict.fromkeys([*left.keywords, *right.keywords]))
    source_urls = list(dict.fromkeys([*left.source_urls, *right.source_urls]))
    doi = normalize_doi(left.doi or right.doi)
    work_id = f"doi:{doi}" if doi else left.work_id or right.work_id
    return WorkRecord(
        work_id=work_id,
        title=left.title if len(left.title) >= len(right.title) else right.title,
        year=left.year or right.year,
        work_type=left.work_type or right.work_type,
        venue=left.venue or right.venue,
        authors=authors,
        doi=doi,
        dblp_key=left.dblp_key or right.dblp_key,
        openalex_id=left.openalex_id or right.openalex_id,
        semantic_scholar_id=left.semantic_scholar_id or right.semantic_scholar_id,
        arxiv_id=left.arxiv_id or right.arxiv_id,
        abstract=left.abstract or right.abstract,
        keywords=keywords,
        conclusion=left.conclusion or right.conclusion,
        cited_by_count=max(left.cited_by_count or 0, right.cited_by_count or 0),
        is_open_access=left.is_open_access if left.is_open_access is not None else right.is_open_access,
        open_access_url=left.open_access_url or right.open_access_url,
        landing_page_url=left.landing_page_url or right.landing_page_url,
        source_urls=source_urls,
        provenance=_merge_provenance(left.provenance, right.provenance),
        selection_score=max(left.selection_score, right.selection_score),
        selection_reasons=list(dict.fromkeys([*left.selection_reasons, *right.selection_reasons])),
    )


def merge_catalog(records: Iterable[WorkRecord]) -> list[WorkRecord]:
    records = list(records)
    parents = list(range(len(records)))

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parents[max(left_root, right_root)] = min(left_root, right_root)

    stable_keys: dict[str, int] = {}
    title_keys: dict[str, list[int]] = {}
    for index, record in enumerate(records):
        for key in _work_keys(record):
            if key.startswith("title:"):
                for other in title_keys.get(key, []):
                    if _compatible_match(records[other], record, key):
                        union(other, index)
                title_keys.setdefault(key, []).append(index)
            elif key in stable_keys:
                union(stable_keys[key], index)
            else:
                stable_keys[key] = index

    groups: dict[int, list[WorkRecord]] = {}
    for index, record in enumerate(records):
        groups.setdefault(find(index), []).append(record)
    merged: list[WorkRecord] = []
    for group in groups.values():
        work = group[0]
        for record in group[1:]:
            work = merge_work(work, record)
        merged.append(work)
    return sorted(merged, key=lambda item: (-(item.year or 0), normalize_title(item.title)))


class WorkCatalogBuilder:
    def __init__(self, dblp: DblpProvider, openalex: OpenAlexProvider):
        self.dblp = dblp
        self.openalex = openalex

    def build(
        self,
        identity: ScholarIdentity,
        max_works: int,
        require_dblp_catalog: bool = False,
        publication_year_min: int | None = None,
    ) -> tuple[ScholarIdentity, list[WorkRecord], list[str], list[dict[str, str]]]:
        if require_dblp_catalog and not identity.dblp_pid:
            raise ValueError(
                "DBLP catalog corroboration was required, but the resolved identity has no DBLP PID."
            )
        records: list[WorkRecord] = []
        external_urls: list[str] = []
        diagnostics: list[dict[str, str]] = []
        if identity.dblp_pid:
            try:
                person = self.dblp.get_person(identity.dblp_pid, max_works=max_works)
                if require_dblp_catalog and not person.works:
                    raise ValueError("DBLP returned an empty work catalog.")
                records.extend(person.works)
                external_urls.extend(person.external_urls)
                provider_names = [person.candidate.display_name, *person.candidate.aliases]
                identity.aliases = sorted(
                    set(
                        [
                            *identity.aliases,
                            *(
                                strip_dblp_disambiguation_suffix(name)
                                for name in provider_names
                                if name
                            ),
                        ]
                    )
                    - {identity.display_name}
                )
                if person.external_urls:
                    identity.homepage = person.external_urls[0]
            except Exception as error:
                if require_dblp_catalog:
                    raise RuntimeError(
                        "DBLP catalog corroboration was required, but the DBLP catalog could not be loaded."
                    ) from error
                diagnostics.append(
                    {"provider": "dblp", "error": f"{type(error).__name__}: {error}"[:500]}
                )
        if identity.openalex_id:
            try:
                records.extend(self.openalex.iter_works(identity.openalex_id, max_works=max_works))
            except OpenAlexPause:
                raise
            except Exception as error:
                diagnostics.append(
                    {"provider": "openalex", "error": f"{type(error).__name__}: {error}"[:500]}
                )
        catalog = merge_catalog(records)
        rejected = [work for work in catalog if not work_matches_identity(identity, work)]
        if rejected:
            diagnostics.append(
                {
                    "provider": "catalog_identity_filter",
                    "error": f"Dropped {len(rejected)} work(s) without a matching target author.",
                    "sample_work_ids": ", ".join(work.work_id for work in rejected[:5]),
                }
            )
        catalog = [work for work in catalog if work_matches_identity(identity, work)]
        if require_dblp_catalog and identity.dblp_pid:
            rejected = [work for work in catalog if not work_has_provider(work, "dblp")]
            if rejected:
                diagnostics.append(
                    {
                        "provider": "catalog_dblp_corroboration_filter",
                        "error": f"Dropped {len(rejected)} OpenAlex-only work(s) lacking DBLP corroboration.",
                        "sample_work_ids": ", ".join(work.work_id for work in rejected[:5]),
                    }
                )
            catalog = [work for work in catalog if work_has_provider(work, "dblp")]
        if publication_year_min is not None:
            rejected = [
                work for work in catalog if work.year is not None and work.year < publication_year_min
            ]
            if rejected:
                diagnostics.append(
                    {
                        "provider": "catalog_year_filter",
                        "error": f"Dropped {len(rejected)} work(s) published before {publication_year_min}.",
                        "sample_work_ids": ", ".join(work.work_id for work in rejected[:5]),
                    }
                )
            catalog = [
                work for work in catalog if work.year is None or work.year >= publication_year_min
            ]
        return identity, catalog[:max_works], sorted(set(external_urls)), diagnostics


def derive_topic_terms(works: list[WorkRecord], identity_topics: list[str]) -> set[str]:
    explicit = set().union(*(tokens(topic) for topic in identity_topics)) if identity_topics else set()
    explicit -= STOPWORDS
    frequencies: Counter[str] = Counter()
    for work in works:
        frequencies.update(token for token in tokens(work.title) if token not in STOPWORDS and len(token) > 2)
        for keyword in work.keywords:
            frequencies.update(token for token in tokens(keyword) if token not in STOPWORDS and len(token) > 2)
    corpus_terms = {token for token, count in frequencies.most_common(40) if count >= 2}
    return explicit | corpus_terms


def _career_bin(year: int | None) -> int:
    return (year // 5) * 5 if year else 0


def _work_terms(work: WorkRecord) -> set[str]:
    terms = tokens(work.title)
    terms.update(*(tokens(keyword) for keyword in work.keywords))
    if work.abstract:
        terms.update(tokens(work.abstract))
    return terms - STOPWORDS
