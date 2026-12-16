from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    try:
        return max(minimum, float(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True, slots=True)
class HostPolicy:
    concurrency: int
    requests_per_second: float


@dataclass(slots=True)
class PipelineConfig:
    output_dir: Path
    cache_dir: Path
    request_timeout_seconds: int = 30
    request_retries: int = 3
    cache_ttl_seconds: int = 30 * 24 * 3600
    identity_accept_threshold: float = 0.88
    identity_margin_threshold: float = 0.10
    max_identity_candidates: int = 10
    max_works: int = 5000
    openalex_api_key: str | None = None
    contact_email: str | None = None
    user_agent: str = "XLab-ScholarProfile/2.0"
    host_policies: dict[str, HostPolicy] = field(default_factory=dict)

    @classmethod
    def from_env(
        cls,
        output_dir: Path,
        cache_dir: Path | None = None,
    ) -> "PipelineConfig":
        output_dir = output_dir.resolve()
        resolved_cache = cache_dir if cache_dir is not None else output_dir.parent / ".cache"

        contact = os.environ.get("SCHOLAR_PROFILE_CONTACT_EMAIL") or os.environ.get("UNPAYWALL_EMAIL")
        user_agent = "XLab-ScholarProfile/2.0"
        if contact:
            user_agent += f" (mailto:{contact})"

        return cls(
            output_dir=output_dir,
            cache_dir=resolved_cache.resolve(),
            request_timeout_seconds=_env_int("SCHOLAR_PROFILE_HTTP_TIMEOUT", 30),
            request_retries=_env_int("SCHOLAR_PROFILE_HTTP_RETRIES", 3, minimum=0),
            identity_accept_threshold=_env_float("SCHOLAR_PROFILE_IDENTITY_THRESHOLD", 0.88),
            identity_margin_threshold=_env_float("SCHOLAR_PROFILE_IDENTITY_MARGIN", 0.10),
            max_identity_candidates=_env_int("SCHOLAR_PROFILE_IDENTITY_CANDIDATES", 10),
            max_works=_env_int("SCHOLAR_PROFILE_MAX_WORKS", 5000),
            openalex_api_key=os.environ.get("OPENALEX_API_KEY"),
            contact_email=contact,
            user_agent=user_agent,
            host_policies={
                "dblp.org": HostPolicy(
                    _env_int("SCHOLAR_PROFILE_DBLP_CONCURRENCY", 2),
                    _env_float("SCHOLAR_PROFILE_DBLP_RPS", 0.5),
                ),
                "api.openalex.org": HostPolicy(4, 5.0),
                "api.crossref.org": HostPolicy(3, 3.0),
                "api.semanticscholar.org": HostPolicy(2, 1.0),
                "api.unpaywall.org": HostPolicy(2, 1.0),
                "export.arxiv.org": HostPolicy(1, 0.33),
                "arxiv.org": HostPolicy(2, 1.0),
                "default": HostPolicy(3, 2.0),
            },
        )
