from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class IdentityStatus(str, Enum):
    ACCEPTED = "accepted"
    AMBIGUOUS = "ambiguous"
    NOT_FOUND = "not_found"


@dataclass(slots=True)
class IdentityHints:
    affiliation: str | None = None
    research_topics: list[str] = field(default_factory=list)
    homepage: str | None = None
    candidate_dblp_pid: str | None = None
    dblp_pid: str | None = None
    openalex_id: str | None = None
    orcid: str | None = None


@dataclass(slots=True)
class IdentityCandidate:
    provider: str
    provider_id: str
    display_name: str
    aliases: list[str] = field(default_factory=list)
    affiliations: list[str] = field(default_factory=list)
    concepts: list[str] = field(default_factory=list)
    homepage: str | None = None
    orcid: str | None = None
    works_count: int | None = None
    cited_by_count: int | None = None
    score: float = 0.0
    score_breakdown: dict[str, float] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ScholarIdentity:
    display_name: str
    aliases: list[str] = field(default_factory=list)
    affiliations: list[str] = field(default_factory=list)
    concepts: list[str] = field(default_factory=list)
    homepage: str | None = None
    dblp_pid: str | None = None
    dblp_url: str | None = None
    openalex_id: str | None = None
    orcid: str | None = None
    provider_records: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class IdentityDecision:
    status: IdentityStatus
    query_name: str
    confidence: float
    margin: float
    reasons: list[str]
    identity: ScholarIdentity | None = None
    candidates: list[IdentityCandidate] = field(default_factory=list)
    requires_review: bool = False


@dataclass(slots=True)
class AuthorRecord:
    name: str
    openalex_id: str | None = None
    orcid: str | None = None
    position: str | None = None
    corresponding: bool | None = None


@dataclass(slots=True)
class WorkRecord:
    work_id: str
    title: str
    year: int | None = None
    work_type: str | None = None
    venue: str | None = None
    authors: list[AuthorRecord] = field(default_factory=list)
    doi: str | None = None
    dblp_key: str | None = None
    openalex_id: str | None = None
    semantic_scholar_id: str | None = None
    arxiv_id: str | None = None
    abstract: str | None = None
    keywords: list[str] = field(default_factory=list)
    conclusion: str | None = None
    cited_by_count: int | None = None
    is_open_access: bool | None = None
    open_access_url: str | None = None
    landing_page_url: str | None = None
    source_urls: list[str] = field(default_factory=list)
    provenance: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    selection_score: float = 0.0
    selection_reasons: list[str] = field(default_factory=list)
