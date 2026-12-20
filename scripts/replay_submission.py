"""Verify a course submission and rebuild module four offline from its final export."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def file_hash(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def within(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"Invalid record path: {name}")
    return path


def verify(records):
    manifest = json.loads((records / "manifest.json").read_text(encoding="utf-8-sig"))
    for key in ("run_id", "final_export"):
        if not re.fullmatch("[a-f0-9]{32}", manifest[key]):
            raise ValueError(f"Invalid {key}")
    run = within(records, Path("runs/dsh") / manifest["run_id"])
    checked = {}
    snapshot = "module3_mcp/exports/" + manifest["final_export"] + "/"
    export_files = {}
    for entry in manifest["files"]:
        target = within(run, entry["stored"])
        if target not in checked:
            checked[target] = file_hash(target)
        if target.stat().st_size != entry["size"] or checked[target] != entry["sha256"]:
            raise ValueError(f"Damaged record: {entry['path']}")
        if entry["path"].startswith(snapshot):
            rel = entry["path"][len(snapshot) :]
            if not rel or Path(rel).name != rel or rel in (".", ".."):
                raise ValueError(f"Unexpected snapshot entry: {rel}")
            export_files[rel] = target
    if not {"summary.json", "citation_evidence.jsonl", "decision_trace.jsonl"} <= export_files.keys():
        raise ValueError("Final review export is incomplete")
    summary = json.loads(export_files["summary.json"].read_text(encoding="utf-8"))
    if (
        summary.get("run_id") != manifest["run_id"]
        or summary.get("unprocessed_pairs") != 0
        or summary.get("pending_occurrences") != 0
    ):
        raise ValueError("The selected snapshot is not the final export for this run")
    print(f"Verified {len(manifest['files'])} record paths, {len(checked)} stored files.")
    return run, export_files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path, help="Directory containing manifest.json")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "runs" / "reproduced",
        help="Parent of the new report/ directory",
    )
    parser.add_argument("--verify-only", action="store_true", help="Verify files without rebuilding")
    args = parser.parse_args()
    records = args.records.resolve()
    out = args.output.resolve() / "report"
    run, files = verify(records)
    if args.verify_only:
        return
    if out.exists() or out.is_relative_to(records):
        parser.error("Choose a new output outside the submitted records with --output")
    out.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(prefix="evidence-", dir=out.parent) as tmp:
        source = Path(tmp)
        for name, path in files.items():
            shutil.copyfile(path, source / name)
        subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                str(ROOT / "handoff/module4/build_report.py"),
                "--dsh-run",
                str(run),
                "--input",
                str(source / "citation_evidence.jsonl"),
                "--output-dir",
                str(out),
                "--dashboard",
                "--include-pdfs",
                "--brief",
            ],
            cwd=ROOT,
            check=True,
        )
    expected = run / "report"
    mismatch = []
    line_endings = []
    for f in expected.rglob("*"):
        if not f.is_file():
            continue
        other = out / f.relative_to(expected)
        if not other.is_file() or file_hash(f) != file_hash(other):
            if (
                other.is_file()
                and f.suffix != ".pdf"
                and f.read_bytes().replace(b"\r\n", b"\n") == other.read_bytes().replace(b"\r\n", b"\n")
            ):
                line_endings.append(str(f.relative_to(expected)))
            else:
                mismatch.append(str(f.relative_to(expected)))
    if mismatch:
        raise SystemExit("Rebuilt files differ from the archived report: " + ", ".join(mismatch))
    if line_endings:
        print("Content verified. Different line endings only:", ", ".join(line_endings))
    else:
        print("All archived report files match by SHA-256.")
    print(out / "report.html")
    print(out / "dashboard/index.html")


if __name__ == "__main__":
    main()
