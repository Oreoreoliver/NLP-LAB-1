"""Freeze selected paper pairs and compare two independent human annotations."""

import argparse
import json
import shutil
import sys
from hashlib import sha256
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dashboard.build_dashboard_data import _read_jsonl, _work_key
from evaluation.evaluate import CONDITIONS, LABEL_NAMES, STATUSES, validate_annotation


def _write_new(path: Path, records: list[dict]) -> None:
    with path.open("x", encoding="utf-8") as output:
        for row in records:
            output.write(json.dumps(row, ensure_ascii=False) + "\n")


def _write_form(directory: Path, filename: str, cases: list[dict], person: str | None = None) -> None:
    template = Path(__file__).with_name("annotate.html").read_text(encoding="utf-8")
    data = json.dumps({"person": person, "cases": cases, "labels": LABEL_NAMES, "statuses": STATUSES},
                      ensure_ascii=False).replace("<", r"\u003c")
    key = sha256(data.encode("utf-8")).hexdigest()
    page = template.replace("<!--draft-key-->", key).replace("<!--annotation-data-->", data)
    with (directory / filename).open("x", encoding="utf-8") as output:
        output.write(page)


def freeze(ledger: Path, directory: Path, *, contexts: Path | None = None) -> int:
    cases = {}
    sources = {}
    coverage = ledger.parent / "coverage.json"
    run_id = None
    if coverage.is_file():
        run_id = json.loads(coverage.read_text(encoding="utf-8")).get("dsh", {}).get("run_id")
    for row in _read_jsonl(ledger):
        if row.get("source_kind") == "pilot" or row.get("is_pilot") is True:
            continue
        target = _work_key(row["target_work_id"])
        citing = _work_key(row["citing_work_id"])
        if not target or not citing:
            raise ValueError("冻结样本需要两篇论文的 OpenAlex ID")
        case_id = f"{target}-{citing}"
        if case_id in cases:
            raise ValueError(f"{case_id} 重复，请按论文对选样")

        fulltext = row["fulltext"]
        material = {key: fulltext[key] for key in ("version", "url", "final_url", "sha256") if fulltext.get(key)}
        audit = row.get("pdf_audit")
        if audit:
            if not audit.get("bundled"):
                raise ValueError(f"{case_id} 缺少已核对版本的 PDF，请检查来源并用 --include-pdfs 重建报告")
            digest = audit["sha256"]
            relative = f"sources/{digest}.pdf"
            source = ledger.parent / relative
            if sha256(source.read_bytes()).hexdigest() != digest:
                raise ValueError(f"{case_id} 的 PDF 已变更")
            sources[relative] = source
            material.update(local_file=relative, sha256=digest)
        if fulltext["status"] == "parsed" and not any(material.get(k) for k in ("local_file", "url", "final_url")):
            raise ValueError(f"{case_id} 缺少原文文件或 URL")
        cases[case_id] = {
            "case_id": case_id, "target_work_id": target, "citing_work_id": citing,
            "target_title": row.get("target_title"), "citing_title": row.get("citing_title"),
            "citing_doi": row.get("citing_doi"), "fulltext": material,
        }
        if run_id:
            cases[case_id]["run_id"] = run_id
    if not cases:
        raise ValueError("没有可冻结的正式论文对")

    if contexts is not None:
        inputs = _read_jsonl(contexts)
        if len(inputs) != len(cases) or {item["case_id"] for item in inputs} != cases.keys():
            raise ValueError("每个正式论文对须有且仅有一份初始上下文")
        for item in inputs:
            key = item["case_id"]
            context = item.get("initial_context")
            if not isinstance(context, str) or not context.strip():
                raise ValueError(f"{key} 缺少初始上下文")
            cases[key]["initial_context_sha256"] = sha256(context.encode("utf-8")).hexdigest()

    directory.mkdir(parents=True, exist_ok=False)
    if contexts is not None:
        (directory / "model_runs").mkdir()
        _write_new(directory / "model_runs/inputs.jsonl", [
            {"case_id": item["case_id"], "initial_context": item["initial_context"]} for item in inputs
        ])
    if sources:
        (directory / "sources").mkdir()
        for relative, source in sources.items():
            shutil.copyfile(source, directory / relative)
    _write_new(directory / "cases.jsonl", list(cases.values()))
    blanks = [{
        "case_id": key, "citation_context_status": None, "labels": [], "usage_known": None,
        "locator_verified": None, "evidence": [],
    } for key in cases]
    for person in ("A", "B"):
        _write_new(directory / f"annotations_{person}.jsonl", blanks)
        _write_form(directory, f"annotate_{person}.html", list(cases.values()), person)
    return len(cases)


def annotated_cases(directory: Path) -> list[dict]:
    cases = _read_jsonl(directory / "cases.jsonl")
    ids = {case["case_id"] for case in cases}
    annotations = {}
    for person in ("A", "B"):
        rows = _read_jsonl(directory / f"annotations_{person}.jsonl")
        indexed = {row.pop("case_id"): row for row in rows}
        if len(rows) != len(indexed) or indexed.keys() != ids:
            raise ValueError(f"标注 {person} 有重复、缺失或额外案例，请与 cases.jsonl 核对")
        for key, entry in indexed.items():
            validate_annotation(entry, f"{key} 标注 {person}")
        annotations[person] = indexed

    drafts = []
    for case in cases:
        key = case["case_id"]
        first, second = annotations["A"][key], annotations["B"][key]
        differences = [field for field in ("citation_context_status", "usage_known", "locator_verified")
                       if first[field] != second[field]]
        if set(first["labels"]) != set(second["labels"]):
            differences.append("labels")
        if first["evidence"] != second["evidence"]:
            differences.append("evidence")
        drafts.append({
            **case, "annotations": {"A": first, "B": second}, "disagreements": differences,
            "adjudication": {"status": "pending", "reason": ""},
            "gold": None if differences else first,
            "predictions": {condition: {} for condition in CONDITIONS},
        })
    return drafts


def compare(directory: Path) -> int:
    drafts = annotated_cases(directory)
    _write_new(directory / "adjudication_draft.jsonl", drafts)
    _write_form(directory, "adjudicate.html", drafts)
    return sum(bool(row["disagreements"]) for row in drafts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze_parser = commands.add_parser("freeze")
    freeze_parser.add_argument("--ledger", type=Path, required=True)
    freeze_parser.add_argument("--contexts", type=Path, help="三组共用的逐例初始上下文 JSONL")
    freeze_parser.add_argument("--output-dir", type=Path, required=True)
    commands.add_parser("compare").add_argument("--dir", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "freeze":
        count = freeze(args.ledger, args.output_dir, contexts=args.contexts)
        print(f"已冻结 {count} 对论文。请分别打开 annotate_A.html 和 annotate_B.html 独立标注。")
    else:
        print(f"有 {compare(args.dir)} 对论文存在分歧。请打开 adjudicate.html 复核并导出仲裁结果。")


if __name__ == "__main__":
    main()
