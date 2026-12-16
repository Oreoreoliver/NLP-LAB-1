from __future__ import annotations

from typing import Any, Iterator

from ..config import PipelineConfig
from ..http_client import CachedHttpClient
from ..models import AuthorRecord, IdentityCandidate, WorkRecord
from ..utils import canonical_url, content_id, normalize_doi, normalize_openalex_id, normalize_title


def reconstruct_abstract(index: dict[str, list[int]] | None) -> str | None:
    if not index:
        return None
    positioned: list[tuple[int, str]] = []
    for word, positions in index.items():
        positioned.extend((int(position), word) for position in positions)
    if not positioned:
        return None
    return " ".join(word for _, word in sorted(positioned))


class OpenAlexProvider:
    BASE_URL = "https://api.openalex.org"

    def __init__(self, http: CachedHttpClient, config: PipelineConfig):
        self.http = http
        self.config = config

    def _params(self, values: dict[str, Any] | None = None) -> dict[str, Any]:
        params = dict(values or {})
        if self.config.openalex_api_key:
            params["api_key"] = self.config.openalex_api_key
        if self.config.contact_email:
            params["mailto"] = self.config.contact_email
        return params

    @staticmethod
    def _candidate(record: dict[str, Any]) -> IdentityCandidate:
        institutions = record.get("last_known_institutions") or []
        affiliations = [
            item.get("display_name", "") for item in institutions if item.get("display_name")
        ]
        topics = [
            item.get("display_name", "") for item in (record.get("topics") or [])[:10]
            if item.get("display_name")
        ]
        openalex_id = normalize_openalex_id(record.get("id")) or ""
        return IdentityCandidate(
            provider="openalex",
            provider_id=openalex_id,
            display_name=record.get("display_name") or openalex_id,
            aliases=list(record.get("display_name_alternatives") or []),
            affiliations=affiliations,
            concepts=topics,
            homepage=None,
            orcid=record.get("orcid"),
            works_count=record.get("works_count"),
            cited_by_count=record.get("cited_by_count"),
            metadata={"openalex_url": record.get("id")},
        )

    def search_authors(self, name: str, limit: int = 10) -> list[IdentityCandidate]:
        data = self.http.get_json(
            f"{self.BASE_URL}/authors",
            params=self._params({"search": name, "per-page": limit}),
        )
        return [self._candidate(record) for record in data.get("results", [])]

    def get_author(self, openalex_id: str) -> IdentityCandidate:
        identifier = normalize_openalex_id(openalex_id)
        if not identifier:
            raise ValueError(f"Invalid OpenAlex author ID: {openalex_id}")
        data = self.http.get_json(
            f"{self.BASE_URL}/authors/{identifier}",
            params=self._params(),
        )
        return self._candidate(data)

    def sample_work_keys(self, openalex_id: str, limit: int = 60) -> dict[str, list[str]]:
        identifier = normalize_openalex_id(openalex_id)
        if not identifier:
            return {"dois": [], "titles": []}
        data = self.http.get_json(
            f"{self.BASE_URL}/works",
            params=self._params(
                {
                    "filter": f"authorships.author.id:{identifier}",
                    "per-page": min(100, max(1, limit)),
                    "sort": "publication_date:desc",
                    "select": "doi,title,display_name,publication_year",
                }
            ),
        )
        dois: set[str] = set()
        titles: set[str] = set()
        for record in data.get("results") or []:
            doi = normalize_doi(record.get("doi"))
            if doi:
                dois.add(doi)
            title = normalize_title(record.get("title") or record.get("display_name"))
            year = record.get("publication_year")
            if title:
                titles.add(f"{title}|{year or ''}")
        return {"dois": sorted(dois), "titles": sorted(titles)}

    def iter_works(self, openalex_id: str, max_works: int = 5000) -> Iterator[WorkRecord]:
        identifier = normalize_openalex_id(openalex_id)
        if not identifier:
            return
        cursor = "*"
        yielded = 0
        while cursor and yielded < max_works:
            data = self.http.get_json(
                f"{self.BASE_URL}/works",
                params=self._params(
                    {
                        "filter": f"authorships.author.id:{identifier}",
                        "per-page": min(200, max_works - yielded),
                        "cursor": cursor,
                    }
                ),
            )
            results = data.get("results") or []
            if not results:
                break
            for record in results:
                yield self._work(record)
                yielded += 1
                if yielded >= max_works:
                    return
            next_cursor = (data.get("meta") or {}).get("next_cursor")
            if not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor

    @staticmethod
    def _work(record: dict[str, Any]) -> WorkRecord:
        doi = normalize_doi(record.get("doi"))
        openalex_id = normalize_openalex_id(record.get("id"))
        ids = record.get("ids") or {}
        arxiv_id = ids.get("arxiv")
        if arxiv_id:
            arxiv_id = str(arxiv_id).rsplit("/", 1)[-1]
        title = record.get("title") or record.get("display_name") or "Untitled"
        year = record.get("publication_year")
        canonical_id = (
            f"doi:{doi}"
            if doi
            else f"openalex:{openalex_id}"
            if openalex_id
            else content_id("work", title, str(year))
        )
        authors: list[AuthorRecord] = []
        for authorship in record.get("authorships") or []:
            author = authorship.get("author") or {}
            authors.append(
                AuthorRecord(
                    name=author.get("display_name") or "Unknown",
                    openalex_id=normalize_openalex_id(author.get("id")),
                    orcid=author.get("orcid"),
                    position=authorship.get("author_position"),
                    corresponding=authorship.get("is_corresponding"),
                )
            )
        primary_location = record.get("primary_location") or {}
        source = primary_location.get("source") or {}
        best_oa = record.get("best_oa_location") or {}
        open_access = record.get("open_access") or {}
        oa_url = canonical_url(best_oa.get("pdf_url") or open_access.get("oa_url"))
        landing = canonical_url(best_oa.get("landing_page_url") or primary_location.get("landing_page_url"))
        locations = record.get("locations") or []
        source_urls = []
        for location in locations:
            for key in ("pdf_url", "landing_page_url"):
                url = canonical_url(location.get(key))
                if url and url not in source_urls:
                    source_urls.append(url)
        keywords = [
            item.get("display_name", "") for item in record.get("keywords") or []
            if item.get("display_name")
        ]
        abstract = reconstruct_abstract(record.get("abstract_inverted_index"))
        provenance_url = record.get("id") or "https://openalex.org"
        provenance = {
            "title": [{"provider": "openalex", "url": provenance_url}],
            "authors": [{"provider": "openalex", "url": provenance_url}],
            "cited_by_count": [{"provider": "openalex", "url": provenance_url}],
        }
        if abstract:
            provenance["abstract"] = [{"provider": "openalex", "url": provenance_url}]
        if keywords:
            provenance["keywords"] = [{"provider": "openalex", "url": provenance_url}]
        return WorkRecord(
            work_id=canonical_id,
            title=title,
            year=year,
            work_type=record.get("type"),
            venue=source.get("display_name"),
            authors=authors,
            doi=doi,
            openalex_id=openalex_id,
            arxiv_id=arxiv_id,
            abstract=abstract,
            keywords=keywords,
            cited_by_count=record.get("cited_by_count"),
            is_open_access=open_access.get("is_oa"),
            open_access_url=oa_url,
            landing_page_url=landing,
            source_urls=source_urls,
            provenance=provenance,
        )
