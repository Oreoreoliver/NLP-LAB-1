"""Expose the course retrieval pipeline over MCP stdio."""

import asyncio
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from mcp.server.fastmcp import FastMCP


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs" / "dsh"
MCP = FastMCP("nlp-lab")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def run_summary(run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("run_id must come from run_scholar_retrieval")
    run_dir = RUNS / run_id
    result = run_dir / "result"
    state = read_json(run_dir / "status.json")
    if state is None:
        raise ValueError("run not found")
    identity = read_json(result / "01_identity.json") or {}
    selected = read_json(result / "04_selected_works.json") or {}
    queues = read_json(result / "05_citing_candidates.json") or []
    decisions = read_json(result / "06_decisions.json") or []
    return {
        "run_id": run_id,
        "status": state["status"],
        "identity_status": identity.get("status"),
        "scholar": (identity.get("identity") or {}).get("display_name"),
        "representative_count": len(selected.get("works", [])),
        "citing_candidate_count": sum(row.get("returned_count", 0) for row in queues),
        "representatives": [{
            "title": row.get("target_title"),
            "work_id": row["target_work_id"],
            "status": row.get("status", "retrieved"),
            "candidates": row.get("returned_count", 0),
        } for row in queues],
        "decisions": [{
            "stage": row["stage"], "action": row["action"], "outcome": row["outcome"],
            "target_work_id": row.get("target_work_id"), "reason": row.get("reason"),
        } for row in decisions[:12]],
        "decision_count": len(decisions),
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

    upstream = Path(os.environ.get("NLP_PROFILES_REPO") or ROOT.parent / "Scholars-Profiles").resolve()
    if not (upstream / "xlab/skills/scholar_profile_v2/scripts/scholar_profile_v2").is_dir():
        raise ValueError("set NLP_PROFILES_REPO to the Scholars-Profiles checkout")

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
        sys.executable, str(ROOT / "run_retrieval.py"), "--profiles-repo", str(upstream),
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


if __name__ == "__main__":
    MCP.run(transport="stdio")
