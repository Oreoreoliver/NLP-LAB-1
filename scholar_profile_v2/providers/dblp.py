from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

from ..http_client import CachedHttpClient
from ..models import AuthorRecord, IdentityCandidate, WorkRecord
from ..utils import canonical_url, content_id, normalize_doi, normalize_text


@dataclass(slots=True)
class DblpPerson:
    candidate: IdentityCandidate
    works: list[WorkRecord] = field(default_factory=list)
    external_urls: list[str] = field(default_factory=list)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _element_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return html.unescape("".join(element.itertext())).strip()


def _pid_from_url(url: str) -> str | None:
    match = re.search(r"/pid/(.+?)(?:\.html|\.xml)?(?:[?#]|$)", url)
    return match.group(1).strip("/") if match else None


def _external_url_rank(url: str) -> tuple[int, str]:
    host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
    if host.endswith(".edu") or ".ac." in host:
        return (0, url)
    if any(item in host for item in ("orcid.org", "wikipedia.org", "scholar.google.", "genealogy.math")):
        return (3, url)
    return (1, url)


class DblpProvider:
    SEARCH_URL = "https://dblp.org/search/author/api"

    def __init__(self, http: CachedHttpClient):
        self.http = http

    def search_authors(self, name: str, limit: int = 10) -> list[IdentityCandidate]:
        data = self.http.get_json(
            self.SEARCH_URL,
            params={"q": name, "h": limit, "format": "json"},
        )
        hits = _as_list(data.get("result", {}).get("hits", {}).get("hit"))
        candidates: list[IdentityCandidate] = []
        for hit in hits:
            info = hit.get("info", {}) if isinstance(hit, dict) else {}
            display_name = info.get("author")
            url = canonical_url(info.get("url"))
            if not isinstance(display_name, str) or not url:
                continue
            pid = _pid_from_url(url)
            if not pid:
                continue
            aliases = [str(alias) for alias in _as_list(info.get("aliases", {}).get("alias"))]
            candidates.append(
                IdentityCandidate(
                    provider="dblp",
                    provider_id=pid,
                    display_name=display_name,
                    aliases=aliases,
                    homepage=url,
                    metadata={
                        "dblp_url": url,
                        "search_score": hit.get("@score"),
                    },
                )
            )
        return candidates

    def get_person(self, pid: str, max_works: int | None = None) -> DblpPerson:
        pid = pid.strip().removeprefix("https://dblp.org/pid/").removesuffix(".html").removesuffix(".xml")
        xml_url = f"https://dblp.org/pid/{quote(pid, safe='/')}.xml"
        response = self.http.get(xml_url)
        try:
            root = ET.fromstring(response.body)
        except ET.ParseError as error:
            raise ValueError(f"Invalid DBLP XML for {pid}: {error}") from error

        display_name = root.attrib.get("name") or pid.rsplit("/", 1)[-1]
        aliases: list[str] = []
        external_urls: list[str] = []
        works: list[WorkRecord] = []

        person_record = root.find("person")
        if person_record is not None:
            names = [_element_text(node) for node in person_record.findall("author")]
            if names:
                display_name = names[0]
                aliases.extend(name for name in names[1:] if name)
            for node in person_record.findall("url"):
                normalized = canonical_url(_element_text(node))
                if normalized and "dblp.org" not in normalized:
                    external_urls.append(normalized)

        for record in root.findall("r"):
            if max_works is not None and len(works) >= max_works:
                break
            publication = next(iter(record), None)
            if publication is None:
                continue
            title = _element_text(publication.find("title"))
            if not title:
                continue
            year_text = _element_text(publication.find("year"))
            year = int(year_text) if year_text.isdigit() else None
            authors = [
                AuthorRecord(name=_element_text(node))
                for node in publication.findall("author")
                if _element_text(node)
            ]
            doi: str | None = None
            source_urls: list[str] = []
            arxiv_id: str | None = None
            for node in publication.findall("ee"):
                value = _element_text(node)
                normalized = canonical_url(value)
                if normalized:
                    source_urls.append(normalized)
                if "doi.org/" in value.casefold():
                    doi = normalize_doi(value)
                arxiv_match = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#]+?)(?:\.pdf)?$", value, re.I)
                if arxiv_match:
                    arxiv_id = arxiv_match.group(1)
            dblp_key = publication.attrib.get("key")
            landing = next((url for url in source_urls if "doi.org/" in url), None)
            canonical_id = (
                f"doi:{doi}"
                if doi
                else f"dblp:{dblp_key}"
                if dblp_key
                else content_id("work", title, str(year))
            )
            venue = _element_text(publication.find("journal")) or _element_text(publication.find("booktitle"))
            works.append(
                WorkRecord(
                    work_id=canonical_id,
                    title=title,
                    year=year,
                    work_type=publication.tag,
                    venue=venue or None,
                    authors=authors,
                    doi=doi,
                    dblp_key=dblp_key,
                    arxiv_id=arxiv_id,
                    landing_page_url=landing,
                    source_urls=source_urls,
                    provenance={
                        "title": [{"provider": "dblp", "url": xml_url}],
                        "authors": [{"provider": "dblp", "url": xml_url}],
                        "year": [{"provider": "dblp", "url": xml_url}],
                    },
                )
            )

        external_urls = sorted(set(external_urls), key=_external_url_rank)
        candidate = IdentityCandidate(
            provider="dblp",
            provider_id=pid,
            display_name=display_name,
            aliases=sorted(set(aliases)),
            homepage=external_urls[0] if external_urls else f"https://dblp.org/pid/{pid}",
            works_count=len(works),
            metadata={
                "dblp_url": f"https://dblp.org/pid/{pid}",
                "xml_url": xml_url,
                "external_urls": sorted(set(external_urls)),
            },
        )
        return DblpPerson(candidate, works, external_urls)
