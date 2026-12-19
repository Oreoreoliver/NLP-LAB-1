"""Expose the course retrieval pipeline over MCP stdio."""

import asyncio
from dataclasses import asdict, is_dataclass
from datetime import date
from enum import Enum
import json
import os
from pathlib import Path
import re
import sys
from typing import Annotated, Literal
from uuid import uuid4

from dotenv import dotenv_values
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from staged_retrieval import StagedRun, author_screening_coverage, dynamic_honor_coverage, honor_source_coverage
RUNS = ROOT / "runs" / "dsh"
MCP = FastMCP("nlp-lab")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def run_summary(run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("run_id must come from a retrieval tool")
    run_dir = RUNS / run_id
    result = run_dir / "result"
    state = read_json(run_dir / "status.json")
    if state is None:
        raise ValueError("run not found")
    identity = read_json(result / "01_identity.json") or {}
    selected = read_json(result / "04_selected_works.json") or {}
    queues = read_json(result / "05_citing_candidates.json") or []
    decisions = read_json(result / "06_decisions.json") or []
    substantive = [row for row in decisions if row["action"] not in {"review_citing_author_page", "read_citing_author_source"}]
    honor_checks = [row for row in decisions if row["action"] == "verify_discovered_honor"]
    investigation = read_json(result / "09_author_investigation.json") or {}
    return {
        "run_id": run_id,
        "status": state["status"],
        "nonoverlap_coverage": {k: v for k, v in investigation.get("progress", {}).items()
                                if k not in {"next_leads", "unsearched_options_by_target"}},
        "stop_basis": investigation.get("stop_basis"),
        "identity_status": identity.get("status"),
        "scholar": (identity.get("identity") or {}).get("display_name"),
        "representative_count": len(selected.get("works", [])),
        "citing_candidate_count": sum(row.get("returned_count", 0) for row in queues),
        "representatives": [{
            "title": row.get("target_title"),
            "work_id": row["target_work_id"],
            "status": row.get("status", "retrieved"),
            "candidates": row.get("returned_count", 0),
            "unique_count": row.get("unique_count"),
            "pool_count": row.get("pool_count"),
            "important_scholar_citations": len(row.get("important_scholar_citations", [])),
            "fulltext_handoff": len(row.get("fulltext_handoff", [])) if "fulltext_handoff" in row else None,
        } for row in queues],
        "decisions": [{
            "stage": row["stage"], "action": row["action"], "outcome": row["outcome"],
            "target_work_id": row.get("target_work_id"), "reason": row.get("reason"),
        } for row in substantive[:12]],
        "decision_count": len(substantive),
        "author_screening": author_screening_coverage(read_json(result / "07_author_screening.json") or {}, decisions),
        "dynamic_honor_coverage": dynamic_honor_coverage(honor_checks),
        "honor_sources": honor_source_coverage(honor_checks),
        "source_reads": honor_source_coverage([row for row in decisions if row["action"] == "read_citing_author_source"]),
        "artifacts": {file.name: file.relative_to(ROOT).as_posix()
                      for file in sorted(result.glob("*.json"))},
    }


@MCP.tool()
async def run_scholar_retrieval(
    input_config: str = "",
    scholar_name: str = "",
    affiliation: str = "",
    homepage: str = "",
    representative_limit: int = 3,
    citation_limit: int = 5,
    min_citation_candidates: int = 0,
) -> dict:
    """Run identity resolution, representative selection, and forward-citation screening.

    Supply a project-relative JSON input_config or scholar_name, affiliation and homepage.
    Return a run ID, verified identity status, candidate counts, and artifact paths.
    """
    if not 1 <= representative_limit <= 100 or not 1 <= citation_limit <= 100:
        raise ValueError("representative_limit and citation_limit must be between 1 and 100")
    if not 0 <= min_citation_candidates <= citation_limit:
        raise ValueError("min_citation_candidates must be between zero and citation_limit")
    if input_config and any((scholar_name, affiliation, homepage)):
        raise ValueError("use either input_config or inline scholar information")
    if not input_config and not all((scholar_name.strip(), affiliation.strip(), homepage.strip())):
        raise ValueError("provide input_config or a scholar name, institution, and homepage")
    if homepage and not homepage.startswith(("https://", "http://")):
        raise ValueError("homepage must be a public HTTP(S) URL")

    run_id = uuid4().hex
    run_dir = RUNS / run_id
    if input_config:
        path = (ROOT / input_config).resolve()
        if not path.is_relative_to(ROOT) or path.suffix.lower() != ".json" or not path.is_file():
            raise ValueError("input_config must be an existing JSON file inside the project")
    else:
        path = run_dir / "input_request.json"
    run_dir.mkdir(parents=True, exist_ok=False)
    if not input_config:
        path.write_text(json.dumps({
            "name": scholar_name,
            "hints": {"affiliation": affiliation, "homepage": homepage},
        }, ensure_ascii=False), encoding="utf-8")

    args = [
        sys.executable, str(ROOT / "run_retrieval.py"),
        "--input", str(path), "--output-dir", str(run_dir / "result"),
        "--cache-dir", (os.environ.get("NLP_RETRIEVAL_CACHE") or str(ROOT / "runs" / ".cache")),
        "--representative-limit", str(representative_limit), "--citation-limit", str(citation_limit),
        "--min-citation-candidates", str(min_citation_candidates),
    ]
    child = await asyncio.create_subprocess_exec(
        *args, cwd=ROOT, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    status = {"status": "failed"}
    try:
        stdout, stderr = await asyncio.wait_for(child.communicate(), timeout=300)
        (run_dir / "stderr.log").write_bytes(stderr)
        if child.returncode in (0, 2):
            try:
                status = {"status": json.loads(stdout)["status"]}
            except (ValueError, KeyError, TypeError):
                pass
    except TimeoutError:
        status = {"status": "timeout"}
    except asyncio.CancelledError:
        status = {"status": "cancelled"}
        raise
    finally:
        if child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
            await child.wait()
        (run_dir / "status.json").write_text(json.dumps(status), encoding="utf-8")
    return run_summary(run_id)


@MCP.tool()
def get_retrieval_summary(run_id: str) -> dict:
    """Read the summary and artifact locations for an existing retrieval run."""
    return run_summary(run_id)


class RepresentativeChoice(BaseModel):
    work_id: Annotated[str, Field(pattern=r"^W[0-9]+$")]
    reason: Annotated[str, Field(min_length=1, max_length=500)]


def domain_json(value):
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, Enum):
        return value.value
    raise TypeError(f"{type(value).__name__} is not serializable")


def write_run_json(path, data):
    pending = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        pending.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=domain_json) + "\n", encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def staged_run(run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("use a run_id issued by resolve_identity")
    directory = RUNS / run_id
    cache = Path(os.environ.get("NLP_RETRIEVAL_CACHE") or ROOT / "runs/.cache")
    return StagedRun(directory, cache, write_run_json)


def run_stage(run_id, operation, *args):
    run = staged_run(run_id)
    if not run.state_path.is_file():
        raise ValueError("use a run_id issued by resolve_identity")
    with run.exclusive():
        return getattr(run, operation)(*args)


def decision_reason(reason):
    if not reason.strip() or len(reason) > 500:
        raise ValueError("provide a brief decision reason of up to 500 characters")
    return reason.strip()


@MCP.tool()
async def resolve_identity(
    input_config: str = "",
    scholar_name: str = "",
    affiliation: str = "",
    homepage: str = "",
    representative_limit: int | None = None,
    citation_limit: int | None = None,
    min_citation_candidates: int | None = None,
    research_focus: str = "",
) -> dict:
    """Start a staged investigation; return identity evidence, ambiguities and next actions."""
    if input_config and any((scholar_name, affiliation, homepage)):
        raise ValueError("use either input_config or inline scholar information")
    if input_config:
        path = (ROOT / input_config).resolve()
        if not path.is_relative_to(ROOT) or path.suffix.lower() != ".json" or not path.is_file():
            raise ValueError("input_config must be an existing JSON file inside the project")
        config, input_dir = read_json(path), path.parent
    else:
        if not all((scholar_name.strip(), affiliation.strip(), homepage.strip())):
            raise ValueError("provide input_config or a scholar name, institution, and homepage")
        if not homepage.startswith(("https://", "http://")):
            raise ValueError("homepage must be a public HTTP(S) URL")
        config, input_dir = {
            "name": scholar_name, "hints": {"affiliation": affiliation, "homepage": homepage}
        }, ROOT
    for key, override, default in (
        ("representative_limit", representative_limit, 3), ("citation_limit", citation_limit, 5),
        ("min_citation_candidates", min_citation_candidates, 0),
    ):
        config[key] = config.get(key, default) if override is None else override
    if any(type(config[key]) is not int or not 1 <= config[key] <= 100
           for key in ("representative_limit", "citation_limit")):
        raise ValueError("representative_limit and citation_limit must be from 1 to 100")
    minimum = config["min_citation_candidates"]
    if type(minimum) is not int or not 0 <= minimum <= config["citation_limit"]:
        raise ValueError("min_citation_candidates must be between zero and citation_limit")
    if research_focus:
        config["research_focus"] = decision_reason(research_focus)
    run = staged_run(uuid4().hex)
    return await asyncio.to_thread(run.start, config, input_dir)


@MCP.tool()
async def check_identity(run_id: str, strategy: Literal["homepage_publications", "candidate_orcid"],
                         reason: str, candidate_id: str = "") -> dict:
    """Choose one follow-up for an ambiguous scholar. candidate_orcid needs a returned candidate_id."""
    if strategy == "homepage_publications" and candidate_id:
        raise ValueError("candidate_id is only used with candidate_orcid")
    return await asyncio.to_thread(run_stage, run_id, "check_identity", strategy,
                                   decision_reason(reason), candidate_id)


@MCP.tool()
async def list_representative_candidates(run_id: str) -> dict:
    """Get a shortlist of attributed works, scores, years and abstracts for a confirmed scholar."""
    return await asyncio.to_thread(run_stage, run_id, "list_representative_candidates")


@MCP.tool()
async def select_representatives(run_id: str, choices: list[RepresentativeChoice]) -> dict:
    """Commit model-selected representative works with a reason for each returned work ID."""
    selected = [{"work_id": choice.work_id, "reason": decision_reason(choice.reason)} for choice in choices]
    return await asyncio.to_thread(run_stage, run_id, "select", selected)


@MCP.tool()
async def search_citing_works(run_id: str) -> dict:
    """Fetch and initially rank citing works; return optional author and source choices for follow-up."""
    return await asyncio.to_thread(run_stage, run_id, "search")


@MCP.tool()
async def verify_citing_author(run_id: str, target_work_id: str, author_id: str,
                              source_id: str, reason: str) -> dict:
    """Check one returned author and official-source option, then rerank using verified evidence."""
    return await asyncio.to_thread(run_stage, run_id, "verify_honor", target_work_id,
                                   author_id, source_id, decision_reason(reason))


@MCP.tool()
async def list_citing_authors(run_id: str, target_work_id: str,
                             offset: Annotated[int, Field(ge=0)] = 0,
                             order: Literal["relevance", "academic_record"] = "relevance") -> dict:
    """Page through all authors, including works outside the reading queue. Use both orderings for coverage."""
    return await asyncio.to_thread(run_stage, run_id, "list_citing_authors", target_work_id, offset, order)


@MCP.tool()
async def list_investigation_leads(run_id: str, offset: Annotated[int, Field(ge=0)] = 0) -> dict:
    """At offset 0 review non-overlap evidence gaps and live next_leads. Page through the full pool and URL budget."""
    return await asyncio.to_thread(run_stage, run_id, "investigation_leads", offset)


@MCP.tool()
async def list_citing_author_leads(run_id: str) -> dict:
    """Compare both author rankings for every representative work in one compact review."""
    return await asyncio.to_thread(run_stage, run_id, "author_review_overview")


@MCP.tool()
async def plan_citing_author_search(run_id: str, target_work_id: str, author_id: str, reason: str = "") -> dict:
    """Get runtime identity anchors and institution-scoped web queries before choosing award terms."""
    return await asyncio.to_thread(run_stage, run_id, "plan_author_search", target_work_id, author_id, reason)


@MCP.tool()
async def read_citing_author_source(
    run_id: str, target_work_id: str, author_id: str, source_url: str, search_query: str,
    publishing_organization: str = "", awarding_organization: str = "", official_linking_url: str = "",
) -> dict:
    """Read a URL found during this run and return original evidence blocks or a specific next action."""
    return await asyncio.to_thread(
        run_stage, run_id, "read_author_source", target_work_id, author_id, source_url,
        decision_reason(search_query), publishing_organization, awarding_organization, official_linking_url,
    )


class HonorJudgment(BaseModel):
    """The model evaluates the connection between recipient, distinction and year."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    verdict: Literal["supported", "insufficient", "contradicted"]
    recipient_quote: str = Field(max_length=300, description="Exact name as printed in a selected block, preserving order. Empty only for unresolved claims.")
    honor_quote: str = Field(max_length=600, description="Short verbatim phrase in one selected block supporting the distinction. Do not translate or reword it.")
    identity_reason: str = Field(min_length=1, max_length=500, description="Explain the link to this citing author using the provided identity anchors, and any homonym risks.")
    year_reason: str = Field(min_length=1, max_length=500, description="Explain which text dates this award or why the year is unknown.")
    honor_category: Literal["distinction", "other_award"] = Field(description="Society Fellow, academy member or medal vs other academic award.")
    identity_block_ids: list[str] = Field(default_factory=list, description="Only for an additional identity_source_ref, cite name and alias blocks on that official profile.")


@MCP.tool()
async def verify_citing_author_evidence(
    run_id: str, source_ref: str, block_ids: list[str], honor: str,
    award_year: Annotated[int, Field(ge=1900, le=2100)] | None, reason: str,
    judgment: HonorJudgment, identity_source_ref: str = "", author_alias: str = "",
) -> dict:
    """Submit your semantic judgment about one claim. Use verbatim quotes. Explain why the honor belongs to the recipient in reason. Include every supporting block (name, affiliation, title, year). A null year remains unknown. Unresolved verdicts never score."""
    return await asyncio.to_thread(
        run_stage, run_id, "verify_author_evidence", source_ref, block_ids, decision_reason(honor),
        award_year, decision_reason(reason), identity_source_ref, author_alias, judgment.model_dump(),
    )


@MCP.tool()
async def verify_discovered_honor(
    run_id: str, target_work_id: str, author_id: str, source_url: str,
    honor: str, award_year: Annotated[int, Field(ge=1900, le=2100)] | None,
    search_query: str, reason: str, awarding_organization: str = "", award_date: date | None = None,
    publishing_organization: str = "", official_linking_url: str = "",
    author_alias: str = "", identity_source_url: str = "",
) -> dict:
    """Legacy sessions only. New runs must use read_citing_author_source and verify_citing_author_evidence."""
    return await asyncio.to_thread(
        run_stage, run_id, "verify_discovered_honor", target_work_id, author_id,
        source_url, decision_reason(honor), award_year, decision_reason(search_query), decision_reason(reason),
        awarding_organization.strip(), award_date.isoformat() if award_date else None,
        publishing_organization.strip(), official_linking_url.strip(), author_alias.strip(), identity_source_url.strip(),
    )


@MCP.tool()
async def record_citing_author_search(
    run_id: str, target_work_id: str, author_id: str, search_query: str,
    outcome: Literal["no_reliable_source", "search_unavailable"], reason: str,
) -> dict:
    """Keep a record when web search for a pool author cannot supply a reliable page for verification."""
    return await asyncio.to_thread(
        run_stage, run_id, "record_author_search", target_work_id, author_id,
        decision_reason(search_query), outcome, decision_reason(reason),
    )


@MCP.tool()
async def finish_scholar_retrieval(
    run_id: str, reason: str,
    stop_basis: Literal["auto", "diminishing_returns", "blocked", "user_scope"] = "auto",
) -> dict:
    """Finish or review unused budget and non-overlap leads. review_needed means the run is still open.
    Use user_scope only if the user explicitly limited or cancelled investigation. After review, continue
    searching or explicitly justify diminishing_returns or blocked using the remaining opportunities.
    """
    result = await asyncio.to_thread(run_stage, run_id, "finish", decision_reason(reason), stop_basis)
    return result if isinstance(result, dict) else run_summary(run_id)


if __name__ == "__main__":
    # DSH 启动的 stdio 服务可能没有继承终端的环境变量。
    if key := dotenv_values(ROOT / ".env").get("OPENALEX_API_KEY"):
        os.environ.setdefault("OPENALEX_API_KEY", key)
    MCP.run(transport="stdio")
