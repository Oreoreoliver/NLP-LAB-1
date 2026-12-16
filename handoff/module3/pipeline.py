"""从检索队列和本地或公开 PDF 生成可离线复核的证据、报告与星图。"""
import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

if __package__:
    from .classify import prepare
    from .input_loader import load_pairs, relation_path
    from .main import PILOT, ROOT, analyze, pilot_scholar_id
else:
    from classify import prepare
    from input_loader import load_pairs, relation_path
    from main import PILOT, ROOT, analyze, pilot_scholar_id

if not __package__:
    sys.path.insert(0, str(ROOT))
from handoff.module4.build_report import build


def analyze_pair(pair, pdf_dir, scholar_id, pilot, downloader=None):
    """本地优先，返回证据和实际 PDF 所在目录。下载不会改写用户提供的 PDF。"""
    row = analyze(pair, pdf_dir, scholar_id, pilot)
    local = row["fulltext"]
    if local["status"] == "parsed":
        local["source"] = "local"
        return row, pdf_dir
    if downloader is None:
        return row, pdf_dir

    path, acquisition = downloader.fetch(pair)
    if path is None:
        if local["status"] == "unreadable":
            acquisition["reason"] = local["reason"] + "；" + acquisition["reason"]
        local.update(acquisition)
        return row, pdf_dir

    downloaded = analyze(pair, path.parent, scholar_id, pilot)
    info = downloaded["fulltext"]
    if info.get("sha256") != acquisition["sha256"]:
        local.update(source="unavailable", reason="缓存 PDF 在解析时变化或不可读",
                     attempts=acquisition["attempts"])
        return row, pdf_dir
    info.update(acquisition)
    if info["version"] == "local":
        info["version"] = info.get("location_version") or "unknown"
    if local["status"] == "unreadable":
        info["local_error"] = local["reason"]
    return downloaded, path.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--input", type=Path, help="单组或多组检索 JSON，默认使用仓库样例")
    source.add_argument("--dsh-run", type=Path, help="含 result 和 status.json 的 DSH 运行目录")
    parser.add_argument("--pdf-dir", type=Path, help="默认使用检索文件所在目录")
    parser.add_argument("--scholar-id", help="目标学者 OpenAlex ID，DSH 运行自动读取")
    parser.add_argument("--selected-input", type=Path, help="与独立检索 JSON 对应的选篇文件")
    parser.add_argument("--ecosystem-input", type=Path, help="同轮生态影响记录 JSONL")
    parser.add_argument("--output-dir", type=Path, help="新建输出目录，默认 runs/offline/<时间>")
    parser.add_argument("--download", action="store_true", help="本地缺失或不可读时，从支持的公开站点补取 PDF")
    parser.add_argument("--cache-dir", type=Path, default=ROOT / "runs/cache/module3",
                        help="--download 使用的 PDF 缓存目录")
    args = parser.parse_args()
    downloader = None
    if args.download:
        if __package__:
            from .downloader import PdfDownloader
        else:
            from downloader import PdfDownloader
        downloader = PdfDownloader(args.cache_dir)
    source_path = args.input or PILOT
    scholar_id = args.scholar_id
    if args.dsh_run:
        if scholar_id or args.selected_input:
            parser.error("DSH 运行直接使用本轮学者和选篇记录，请移除 --scholar-id 和 --selected-input")
        result = args.dsh_run / "result"
        source_path = result / "05_citing_candidates.json"
        identity = json.loads((result / "01_identity.json").read_text(encoding="utf-8"))
        scholar_id = identity["identity"].get("openalex_id")
    pilot = source_path.resolve() == PILOT.resolve()
    if pilot:
        if args.selected_input or args.ecosystem_input:
            parser.error("附加选篇或生态记录需要指定对应的检索输入")
        scholar_id = scholar_id or pilot_scholar_id()

    pdf_dir = args.pdf_dir or source_path.parent
    output = args.output_dir or ROOT / "runs/offline" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if output.exists():
        parser.error(f"目录已存在，请指定新的 --output-dir，保留已有核查结果：{output}")
    folder = output / "module3"
    folder.mkdir(parents=True)
    retrieval = None
    if not pilot and not args.dsh_run:
        groups = json.loads(source_path.read_text(encoding="utf-8-sig"))
        if isinstance(groups, dict):
            groups = [groups]
        retrieval = output / "05_citing_candidates.json"
        retrieval.write_text(json.dumps(groups, ensure_ascii=False, indent=2), encoding="utf-8")
        relations = relation_path(source_path)
        if relations:
            shutil.copyfile(relations, output / relations.name)

    rows = []
    for pair in load_pairs(retrieval or source_path):
        row, source_dir = analyze_pair(pair, pdf_dir, scholar_id, pilot, downloader)
        if downloader:
            info = row["fulltext"]
            print(pair["citing_work_id"], info["source"], info.get("reason", ""))
        if args.dsh_run:
            row["run_id"] = args.dsh_run.resolve().name
        filename = row["fulltext"].get("local_file")
        if filename and row["fulltext"]["status"] == "parsed" and not (folder / filename).exists():
            shutil.copyfile(source_dir / filename, folder / filename)
        rows.append(row)

    tasks = prepare(rows, folder)
    evidence = folder / "citation_evidence.jsonl"
    for path, records in ((evidence, rows), (folder / "contexts.jsonl", tasks.values())):
        with path.open("w", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    report = output / "report"
    build(evidence, report, retrieval_input=retrieval, dsh_run=args.dsh_run,
          selected_input=args.selected_input, ecosystem_input=args.ecosystem_input,
          pilot_retrieval_input=PILOT if pilot else None, with_dashboard=True, include_pdfs=True)
    print(f"{len(rows)} 对论文，定位并复核 {len(tasks)} 处引文原文。引用性质待判读。")
    print("报告", report / "report.html")
    print("星图", report / "dashboard/index.html")


if __name__ == "__main__":
    main()
