from __future__ import annotations

from typing import Any

from .models import IdentityCandidate, IdentityDecision, IdentityStatus, ScholarIdentity


def identity_candidate(data: dict[str, Any]) -> IdentityCandidate:
    return IdentityCandidate(**data)


def scholar_identity(data: dict[str, Any]) -> ScholarIdentity:
    return ScholarIdentity(**data)


def identity_decision(data: dict[str, Any]) -> IdentityDecision:
    return IdentityDecision(
        status=IdentityStatus(data["status"]),
        query_name=data["query_name"],
        confidence=data["confidence"],
        margin=data["margin"],
        reasons=list(data.get("reasons") or []),
        identity=scholar_identity(data["identity"]) if data.get("identity") else None,
        candidates=[identity_candidate(item) for item in data.get("candidates") or []],
        requires_review=bool(data.get("requires_review")),
    )
