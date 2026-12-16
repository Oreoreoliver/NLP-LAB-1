"""从检索队列和本地或公开 PDF 生成可离线复核的证据、报告与星图。"""
import argparse
from hashlib import sha256
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from handoff.module3.classify import prepare
from handoff.module3.fulltext_tools import FulltextTools, analyze_pair  # 保留旧的 pipeline.analyze_pair
from handoff.module3.input_loader import relation_path
from handoff.module3.main import PILOT, ROOT
from handoff.module4.build_report import build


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
    parser.add_argument("--follow-up", action="store_true", help="开启由证据触发的规则补查")
    parser.add_argument("--max-versions", type=int, choices=range(5), default=2,
                        help="补查最多检查多少个备选版本，默认 2")
    args = parser.parse_args()
    if args.dsh_run and args.selected_input:
        parser.error("DSH 运行使用同轮选篇记录，请移除 --selected-input")
    try:
        tools = FulltextTools(args.input, dsh_run=args.dsh_run, pdf_dir=args.pdf_dir,
                              scholar_id=args.scholar_id, download=args.download, cache_dir=args.cache_dir)
    except (ValueError, KeyError, OSError) as error:
        parser.error(str(error))
    source_path = tools.source_path
    pilot = tools.pilot
    if pilot and (args.selected_input or args.ecosystem_input):
        parser.error("附加选篇或生态记录需要指定对应的检索输入")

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
    expanded = []
    records = (tools.iter_reviews(max_versions=args.max_versions) if args.follow_up
               else ((row, directory, []) for row, directory in tools.iter_evidence()))
    for row, source_dir, contexts in records:
        expanded.extend(contexts)
        if args.download:
            info = row["fulltext"]
            print(row["citing_work_id"], info.get("source", "unavailable"), info.get("reason", ""))
        filename = row["fulltext"].get("local_file")
        if filename and row["fulltext"]["status"] == "parsed":
            info = row["fulltext"]
            destination = folder / filename
            # 多篇代表作可能选择同一引用论文的不同版本，不能覆盖另一条证据。
            if destination.exists() and sha256(destination.read_bytes()).hexdigest() != info["sha256"]:
                destination = folder / (info["sha256"] + ".pdf")
            if not destination.exists():
                shutil.copyfile(source_dir / filename, destination)
            if sha256(destination.read_bytes()).hexdigest() != info["sha256"]:
                raise ValueError("归档 PDF 与定位时的指纹不一致")
            info["local_file"] = destination.name
        rows.append(row)

    tasks = prepare(rows, folder)
    evidence = folder / "citation_evidence.jsonl"
    outputs = [(evidence, rows), (folder / "contexts.jsonl", tasks.values())]
    if args.follow_up:
        trace = [step for row in rows for step in row["decision_trace"]]
        outputs.extend([(folder / "decision_trace.jsonl", trace),
                        (folder / "followup_contexts.jsonl", expanded)])
        print(f"规则补查记录 {len(trace)} 条，扩读 {len(expanded)} 处。")
        print("决策记录", folder / "decision_trace.jsonl")
    for path, records in outputs:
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
