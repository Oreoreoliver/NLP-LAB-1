"""Build a portable module-four report from a single handoff."""

import argparse
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from dashboard.build_dashboard_data import _read_jsonl
from evaluation.evaluate import CONDITIONS, build as evaluate
from handoff.module4.build_report import _pair_key, _read_input, build


REPORT_CODE = (
    "citation_screening.py", "honor_documents.py",
    "handoff/module4/build_report.py", "handoff/module4/report.css", "handoff/module4/pdf_evidence.py",
    "dashboard/build_dashboard_data.py", "dashboard/app.js", "dashboard/index.html", "dashboard/styles.css",
    "dashboard/constellation.webp",
    "dashboard/vendor/tabler/LICENSE", "dashboard/vendor/tabler/tabler.min.css",
    "evaluation/evaluate.py", "evaluation/prepare.py", "evaluation/annotate.html",
    "evaluation/PROTOCOL.md", "evaluation/README.md",
)
RUN_FILES = (
    "input.json", "01_identity.json", "01_identity_initial.json", "02_work_catalog.json",
    "03_attribution.json", "04_selected_works.json", "05_citing_candidates.json", "06_decisions.json",
    "07_author_screening.json", "08_citing_source_reads.json", "representative_candidates.json",
    "work_attribution_sources.json", "honors_sources.json",
)
PRIVATE_FIELD = re.compile(
    r'"(?:[\w-]*api[_-]?key|authorization|access_token|password)"\s*:\s*"[^"]+|[?&](?:api_key|access_token)=[^&"\s]+',
    re.IGNORECASE,
)


def _copy(source: Path, destination: Path) -> None:
    if source.suffix in (".json", ".jsonl") and PRIVATE_FIELD.search(source.read_text(encoding="utf-8")):
        raise ValueError(f"{source.name} 含有凭据字段，请先清理输入副本")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def _copy_reviews(source: Path, inputs: Path) -> Path:
    copied = inputs / source.name
    _copy(source, copied)
    for row in _read_input(copied):
        if any(not (change.get("reason") or "").strip() for change in row.get("manual_corrections", [])):
            raise ValueError(f"{_pair_key(row)} 的人工修正缺少理由")
        name = row["fulltext"].get("local_file")
        if not name:
            continue
        path = (source.parent / name).resolve()
        if Path(name).is_absolute() or not path.is_relative_to(source.parent.resolve()):
            raise ValueError(f"原文文件须位于证据目录内：{name}")
        if path.is_file() and path.suffix.lower() in (".pdf", ".html", ".txt"):
            _copy(path, inputs / name)
    return copied


def _include_evaluation(source: Path, folder: Path, ledger: Path, run_id: str) -> None:
    for name in ("cases.jsonl", "annotations_A.jsonl", "annotations_B.jsonl", "adjudicated.jsonl"):
        _copy(source / name, folder / name)
    if (source / "model_runs").is_dir():
        for name in ("inputs", *CONDITIONS):
            relative = f"model_runs/{name}.jsonl"
            _copy(source / relative, folder / relative)
    reviews = {_pair_key(row): row for row in _read_jsonl(ledger)}
    adjudicated = {row["case_id"]: row for row in _read_jsonl(folder / "adjudicated.jsonl")}
    for case in _read_jsonl(folder / "cases.jsonl"):
        final = adjudicated.get(case["case_id"], {})
        if not final.get("adjudication"):
            raise ValueError(f"{case['case_id']} 缺少仲裁记录")
        if case.get("run_id", run_id) != run_id or final.get("run_id") != case.get("run_id"):
            raise ValueError(f"{case['case_id']} 的评测运行与报告不一致")
        row = reviews.get(_pair_key(case))
        material = case["fulltext"]
        if not row or any(row["fulltext"].get(k) != material.get(k) for k in ("version", "url", "final_url")):
            raise ValueError(f"{case['case_id']} 的论文对或所读版本与报告不一致")
        if "fulltext_status" in case and row["fulltext"].get("status") != case["fulltext_status"]:
            raise ValueError(f"{case['case_id']} 的全文获取状态与报告不一致")
        audit = row.get("pdf_audit", {})
        if bool(material.get("local_file")) != bool(audit.get("bundled")):
            raise ValueError(f"{case['case_id']} 的本地原文与冻结材料不一致")
        digest = audit.get("sha256") or row["fulltext"].get("sha256")
        if material.get("sha256") != digest:
            raise ValueError(f"{case['case_id']} 的冻结摘要与报告不一致")
        if material.get("local_file"):
            relative = f"sources/{digest}.pdf"
            if material.get("local_file") != relative or hashlib.sha256((source / relative).read_bytes()).hexdigest() != digest:
                raise ValueError(f"{case['case_id']} 的冻结 PDF 与报告不一致")
            _copy(source / relative, folder / relative)
    evaluate(folder / "adjudicated.jsonl", folder / "results")


def _index_page(title: str, coverage: dict, commands: list[str], revision: str, has_evaluation: bool) -> str:
    links = [("证据与过程记录", "report/evidence.json"), ("覆盖统计", "report/coverage.json")]
    if has_evaluation:
        links.append(("对照评测", "evaluation/results/evaluation.html"))
    links.append(("文件校验清单", "manifest.json"))
    navigation = "".join(f'<a href="{url}">{label}<b>↗</b></a>' for label, url in links)
    if "dsh" in coverage:
        scope = (f'代表作 {len(coverage["dsh"]["works"])} 篇 · '
                 f'核查记录 {coverage["provenance"]["formal_pair_count"]} 对 · '
                 f'正文已定位 {coverage["body_context_located"]["count"]} 对 · '
                 f'有正向影响证据 {coverage["outcomes"]["positive"]} 对')
    else:
        scope = "开发包试跑 · 不计入课程结论"
    replay = html.escape("\n".join(commands))
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>引文星图 · {html.escape(title)}</title>
<link rel="stylesheet" href="report/dashboard/styles.css">
<header class="appbar"><div class="appbar-inner">
<a class="brand" href="index.html"><span aria-hidden="true">&gt;_</span> 引文星图</a>
<nav class="appnav"><a class="appnav-link" href="report/dashboard/index.html#analysis">引用图谱</a>
<a class="appnav-link" href="report/report.html">调研报告 ↗</a></nav></div></header>
<main class="overview"><div class="overview-inner">
<div class="overview-copy">
<div class="eyebrow">学者调研 <span>/ CITATION IMPACT</span></div>
<h1 class="{'long-title' if len(title) > 25 else ''}">{html.escape(title)}</h1>
<p id="overview-result">代表作引用影响力</p><p id="overview-scope">{scope}</p>
<div class="overview-actions"><a href="report/dashboard/index.html#analysis">交互星图　→</a>
<a href="report/report.html">调研报告　↗</a></div></div>
<div class="result-frame"><div class="result-sheet"><h2>调研资料</h2>{navigation}</div></div>
</div></main><footer class="shell">
<details><summary>复现命令与代码版本</summary>
<p>在解压目录中运行以下命令，结果写入 reproduced。原始输出保存在 report。</p>
<pre>{replay}</pre><p>归档时的代码提交 {revision}</p></details></footer></html>"""


def package(output: Path, *, run: Path | None, module3: Path, evaluation_dir: Path | None = None) -> None:
    if evaluation_dir and not run:
        raise ValueError("练习包不能混入正式评测")
    if output.exists():
        raise FileExistsError(f"请为本次归档指定新文件名：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        root = Path(temp) / "bundle"
        inputs, report = root / "inputs", root / "report"
        options = {}
        if run:
            run = run.resolve()
            saved = root / "dsh" / run.name
            _copy(run / "status.json", saved / "status.json")
            for name in RUN_FILES:
                source = run / "result" / name
                if source.is_file():
                    _copy(source, saved / "result" / name)
            for pool in (run / "result").glob("pool_W*.json"):
                _copy(pool, saved / "result" / pool.name)
            options["dsh_run"] = saved
            reviews = _copy_reviews(module3 / "citation_evidence.jsonl", inputs)
            for key, name in (("decision_input", "decision_trace.jsonl"), ("ecosystem_input", "ecosystem_evidence.jsonl")):
                if (module3 / name).is_file():
                    _copy(module3 / name, inputs / name)
                    options[key] = inputs / name
        else:
            pilot = ROOT / "handoff/pilot"
            reviews = _copy_reviews(pilot / "citation_context_pilot.json", inputs)
            options["pilot_retrieval_input"] = inputs / "openalex_retrieval.json"
            _copy(pilot / "openalex_retrieval.json", options["pilot_retrieval_input"])
            options["ecosystem_input"] = inputs / "ecosystem_pilot.jsonl"
            _copy(ROOT / "handoff/module4/ecosystem_pilot.jsonl", options["ecosystem_input"])

        coverage = build(reviews, report, with_dashboard=True, include_pdfs=True, **options)
        if evaluation_dir:
            _include_evaluation(evaluation_dir, root / "evaluation", report / "ledger.jsonl", run.name)
        for name in REPORT_CODE:
            _copy(ROOT / name, root / "code" / name)
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        requirements = [f"{name}=={version(name)}" for name in ("beautifulsoup4", "pypdf")]
        command = ["python code/handoff/module4/build_report.py", f"--input inputs/{reviews.name}"]
        for key, path in options.items():
            command.append(f'--{key.replace("_", "-")} "{path.relative_to(root).as_posix()}"')
        command.append("--dashboard --include-pdfs --output-dir reproduced/report")
        commands = ["python -m pip install " + " ".join(requirements), " ".join(command)]
        if evaluation_dir:
            commands.append("python code/evaluation/evaluate.py --input evaluation/adjudicated.jsonl --output-dir reproduced/results")
        title = coverage["dsh"]["scholar"] if run else _read_input(reviews)[0]["target_title"]
        page = _index_page(title, coverage, commands, revision, evaluation_dir is not None)
        (root / "index.html").write_text(page, encoding="utf-8")
        manifest = {
            "run_id": run.name if run else None, "pilot": run is None, "git_head": revision,
            "python": sys.version.split()[0], "dependencies": requirements, "commands": commands,
            "sha256": {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                       for path in sorted(root.rglob("*")) if path.is_file()},
        }
        (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        archive = Path(temp) / "bundle.zip"
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    bundle.write(path, path.relative_to(root))
        archive.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pilot", action="store_true", help="Package the repository's practice example")
    mode.add_argument("--dsh-run", type=Path, help="DSH run directory")
    parser.add_argument("--module3", type=Path, default=ROOT / "handoff/module3")
    parser.add_argument("--evaluation-dir", type=Path, help="Frozen annotations and adjudicated predictions")
    parser.add_argument("--output", type=Path, required=True, help="New ZIP file")
    args = parser.parse_args()
    package(args.output, run=args.dsh_run, module3=args.module3, evaluation_dir=args.evaluation_dir)
    print(args.output)
