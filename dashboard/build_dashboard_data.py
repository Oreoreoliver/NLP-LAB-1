"""Pack module 4 backend outputs into a script file the dashboard can load from file://."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


DATA_GLOBAL = "MODULE4_DASHBOARD_DATA"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "data" / "dashboard-data.js"


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def pack(data_dir: Path, output: Path = DEFAULT_OUTPUT) -> dict:
    ledger_path = data_dir / "ledger.jsonl"
    coverage_path = data_dir / "coverage.json"
    ecosystem_path = data_dir / "ecosystem_evidence.jsonl"
    payload = {
        "source": {
            "data_dir": str(data_dir),
            "ledger_file": ledger_path.name,
            "coverage_file": coverage_path.name,
            "ecosystem_file": ecosystem_path.name if ecosystem_path.exists() else None,
        },
        "coverage": json.loads(coverage_path.read_text(encoding="utf-8")),
        "ledger": _read_jsonl(ledger_path),
        "ecosystem": _read_jsonl(ecosystem_path) if ecosystem_path.exists() else [],
    }
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    body = body.replace("</", "<\\/").replace("<!--", "<\\!--")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(f"window.{DATA_GLOBAL} = {body};\n", encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Pack module 4 ledger and coverage for the dashboard")
    parser.add_argument("--data-dir", required=True, type=Path, help="directory with ledger.jsonl and coverage.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    payload = pack(args.data_dir, args.output)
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
