"""Pack module 4 backend outputs into a script file the dashboard can load from file://."""

from __future__ import annotations

import argparse
import json
import re
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit


DATA_GLOBAL = "MODULE4_DASHBOARD_DATA"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "data" / "dashboard-data.js"
WORK_ID = re.compile(r"(?:https?://(?:openalex\.org|api\.openalex\.org/works)/)?(W[0-9]+)/?", re.I)


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _work_key(value: str) -> str | None:
    match = WORK_ID.fullmatch(value.strip())
    return match[1].upper() if match else None


def version_aliases(groups: list[dict]) -> dict[tuple[str, str], str]:
    """Follow only the version decisions recorded by the retrieval stage, per target."""
    aliases = {}
    for group in groups:
        target = _work_key(group.get("target_work_id") or "")
        if not target:
            continue
        for merge in group.get("version_merges", []):
            merged = _work_key(merge["merged_work_id"])
            retained = _work_key(merge["retained_work_id"])
            if merged and retained and merged != retained:
                aliases[target, merged] = retained
    return aliases


def valid_source_url(url: str | None) -> bool:
    if not isinstance(url, str) or any(char.isspace() for char in url):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


def _sourced_honors(honors: list[dict]):
    for honor in honors:
        if not isinstance(honor, dict) or honor.get("status", "source_verified") != "source_verified":
            continue
        name = honor.get("name") or (honor.get("author") or {}).get("name")
        if not all(isinstance(value, str) and value.strip() for value in (name, honor.get("honor"))):
            continue
        if valid_source_url(honor.get("source_url")):
            yield {**honor, "name": name, "award_year": honor.get("award_year"), "timing": honor.get("timing")}


def _graph_candidates(path: Path, source_kind: str) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    pilot = source_kind == "pilot"
    if not isinstance(data, dict if pilot else list):
        raise ValueError(f"{path} must contain {'one retrieval group' if pilot else 'a list of retrieval groups'}")

    rows = {}
    screening_statuses = {}
    memberships = {
        field: {} for field in ("candidates", "outside_budget", "important_scholar_citations", "fulltext_handoff")
    }
    groups = [data] if pilot else data
    for group in groups:
        target_id = group.get("target_work_id")
        target_key = _work_key(target_id or "")
        if target_key is None:
            continue
        for field, by_target in memberships.items():
            candidates = group.get(field)
            if candidates is None:
                continue
            citing_keys = by_target.setdefault(target_key, set())
            for candidate in candidates:
                citing_id = candidate.get("citing_work_id")
                citing_key = _work_key(citing_id or "")
                if citing_key is None:
                    continue
                citing_keys.add(citing_key)
                if field == "fulltext_handoff":
                    continue
                pair = (target_key, citing_key)
                screening = candidate.get("screening") or {}
                status = screening.get("status")
                if status is not None:
                    screening_statuses.setdefault(pair, status)
                if pair not in rows:
                    score = screening.get("priority_score")
                    if type(score) is not int and not (type(score) is float and isfinite(score)):
                        score = None
                    rows[pair] = {
                        "target_work_id": target_id,
                        "target_title": group.get("target_title"),
                        "citing_work_id": citing_id,
                        "citing_title": candidate.get("title"),
                        "priority_score": score,
                        "publication_year": candidate.get("publication_year"),
                        "source_kind": source_kind,
                        "honors": [],
                        "citing_doi": candidate.get("doi"),
                        "score_contributions": screening.get("score_contributions") or {},
                    }
                if candidate.get("authors"):
                    rows[pair]["citing_authors"] = [author["name"] for author in candidate["authors"] if author.get("name")]
                honors = rows[pair]["honors"]
                for honor in _sourced_honors(candidate.get("honors") or []):
                    if honor not in honors:
                        honors.append(honor)
    for (target, merged), retained in version_aliases(groups).items():
        paper = rows.get((target, retained))
        if paper:
            paper.setdefault("merged_work_ids", []).append(merged)
    for (target_key, citing_key), row in rows.items():
        status = screening_statuses.get((target_key, citing_key))
        if status is None:
            if citing_key in memberships["candidates"].get(target_key, ()):
                status = "selected"
            elif citing_key in memberships["outside_budget"].get(target_key, ()):
                status = "outside_budget"
        row["screening_status"] = status if status in ("selected", "outside_budget") else None
        for field, key in (
            ("important_scholar_citations", "important_scholar_citation"),
            ("fulltext_handoff", "in_fulltext_handoff"),
        ):
            citing_keys = memberships[field].get(target_key)
            row[key] = None if citing_keys is None else citing_key in citing_keys
    return list(rows.values())


def pack(
    data_dir: Path,
    output: Path = DEFAULT_OUTPUT,
    *,
    retrieval_input: Path | None = None,
    pilot_retrieval_input: Path | None = None,
) -> dict:
    if retrieval_input is not None and pilot_retrieval_input is not None:
        raise ValueError("retrieval_input and pilot_retrieval_input are mutually exclusive")

    ledger_path = data_dir / "ledger.jsonl"
    coverage_path = data_dir / "coverage.json"
    ecosystem_path = data_dir / "ecosystem_evidence.jsonl"
    payload = {
        "source": {
            "data_dir": data_dir.name,
            "ledger_file": ledger_path.name,
            "coverage_file": coverage_path.name,
            "ecosystem_file": ecosystem_path.name if ecosystem_path.exists() else None,
        },
        "coverage": json.loads(coverage_path.read_text(encoding="utf-8")),
        "ledger": _read_jsonl(ledger_path),
        "ecosystem": _read_jsonl(ecosystem_path) if ecosystem_path.exists() else [],
        "graph_candidates": [],
    }
    if retrieval_input is not None:
        payload["graph_candidates"] = _graph_candidates(retrieval_input, "formal")
    elif pilot_retrieval_input is not None:
        payload["graph_candidates"] = _graph_candidates(pilot_retrieval_input, "pilot")
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    body = body.replace("</", "<\\/").replace("<!--", "<\\!--")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(f"window.{DATA_GLOBAL} = {body};\n", encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Pack module 4 ledger and coverage for the dashboard")
    parser.add_argument("--data-dir", required=True, type=Path, help="directory with ledger.jsonl and coverage.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    retrieval = parser.add_mutually_exclusive_group()
    retrieval.add_argument("--retrieval-input", type=Path, help="formal 05_citing_candidates.json")
    retrieval.add_argument("--pilot-retrieval-input", type=Path, help="pilot openalex_retrieval.json")
    args = parser.parse_args()
    payload = pack(
        args.data_dir,
        args.output,
        retrieval_input=args.retrieval_input,
        pilot_retrieval_input=args.pilot_retrieval_input,
    )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "ledger_rows": len(payload["ledger"]),
                "ecosystem_rows": len(payload["ecosystem"]),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
