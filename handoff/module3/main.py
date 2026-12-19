"""模块三第一阶段：离线提取正文证据，不调用模型或外部 API。"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from .citation_locator import locate
    from .input_loader import find_pdf, load_pairs, short_id
    from .pdf_parser import parse_pdf
else:
    from citation_locator import locate
    from input_loader import find_pdf, load_pairs, short_id
    from pdf_parser import parse_pdf

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / "handoff" / "pilot" / "openalex_retrieval.json"


def pilot_scholar_id():
    for name in ("lu_chen_independent.json", "lu_chen.json"):
        path = ROOT / name
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8-sig"))["hints"].get("openalex_id")
    return None


def load_fulltext(pair, directory, scholar_id, is_pilot):
    """组装论文对并解析文件。缺全文或文件损坏时保留记录。"""
    paper = pair["paper"]
    authors = paper.get("authors") or []
    relation = pair.get("citation_relation")
    # 保留旧接口的本人姓名列表，合作者和其他身份标识仅由关系记录表达。
    overlap = None
    if (relation or {}).get("target_author_present") is False:
        overlap = []
    elif scholar_id:
        overlap = [a["name"] for a in authors if isinstance(a, dict)
                   and a.get("name") and short_id(a.get("id")) == short_id(scholar_id)]
        if not overlap and (relation or {}).get("target_author_present"):
            overlap = None  # 可能通过 ORCID 或其他 OpenAlex 身份命中，无法确定显示名
    row = {
        "citation_relation": relation,
        "source_kind": "pilot" if is_pilot else "offline",
        "target_work_id": pair["target_work_id"], "target_title": pair["target_title"],
        "citing_work_id": pair["citing_work_id"], "citing_title": paper.get("title"),
        "citing_doi": paper.get("doi"), "citing_authors": authors,
        "author_overlap": overlap, "fulltext": {
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "unavailable", "url": None, "final_url": None,
            "version": None, "parser": None,
        },
        "reference_match": {"status": "not_checked"}, "occurrences": [],
        "citation_context": {"status": "not_checked"},
        "decision_trace": [],
    }
    path = find_pdf(pair, directory)
    if not path:
        row["fulltext"]["reason"] = "本地未找到匹配的 PDF，尚未尝试在线获取"
        return row, []
    try:
        pages, info = parse_pdf(path)
    except Exception as exc:
        # 批量读取时，单个损坏的 PDF 不能中断其他论文对。
        row["fulltext"].update(status="unreadable", local_file=path.name,
                               reason=f"{type(exc).__name__}: {exc}")
        return row, []
    row["fulltext"].update(info)
    return row, pages


def locate_in_text(row, pages):
    """给新建的证据行补上引用位置，不重复读取 PDF。"""
    if row["fulltext"]["status"] != "parsed":
        return row
    key = short_id(row["target_work_id"]) + "-" + short_id(row["citing_work_id"])
    include_named = any(hit.get("named_mention") for hit in row["occurrences"])
    reference, hits, status = locate(pages, row["target_title"], key, include_named=include_named)
    row["reference_match"] = reference
    if reference["status"] == "matched" and not reference["marker"].startswith("["):
        row["decision_trace"].append({
            "trigger": "参考文献未使用方括号编号",
            "action": "按完整题名、首作者姓氏和年份补查正文",
            "reason": "文末条目与作者年份标记均唯一匹配",
            "result": f"标记 {reference['marker']}，正文定位 {len(hits)} 处",
        })
    row["occurrences"] = hits
    row["citation_context"]["status"] = status
    return row


def analyze(pair, directory, scholar_id, is_pilot):
    """保留原有单对论文的离线接口。"""
    return locate_in_text(*load_fulltext(pair, directory, scholar_id, is_pilot))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=PILOT, help="OpenAlex 或 DSH 的 JSON 文件")
    parser.add_argument("--pdf-dir", type=Path, help="默认使用输入文件所在目录")
    parser.add_argument("--scholar-id", help="目标学者 OpenAlex ID，用于检查共同作者")
    parser.add_argument("--output", type=Path, help="指定 JSONL 输出路径")
    args = parser.parse_args()
    is_pilot = args.input.resolve() == PILOT.resolve()
    directory = args.pdf_dir or args.input.parent
    tag = "pilot" if is_pilot else "offline"
    output = args.output or ROOT / "runs" / "module3" / tag / "citation_evidence.jsonl"
    if output.suffix.lower() != ".jsonl" or output.resolve() == args.input.resolve():
        parser.error("请选择独立的 .jsonl 输出文件")
    scholar_id = args.scholar_id
    if is_pilot and not scholar_id:
        scholar_id = pilot_scholar_id()
    rows = []
    for pair in load_pairs(args.input):
        row = analyze(pair, directory, scholar_id, is_pilot)
        rows.append(row)
        info, ref = row["fulltext"], row["reference_match"]
        print(row["target_title"], "->", row["citing_title"])
        print("PDF:", info["status"], info.get("page_count", 0), "页", info.get("reason", ""))
        if ref["status"] == "matched":
            print("参考文献: 第", ref["locator"]["page"], "页", ref["marker"])
        for hit in row["occurrences"]:
            print("正文: 第", hit["locator"]["page"], "页", hit["marker"])
        print("核查状态:", row["citation_context"]["status"], ref.get("reason", ""))
    if not rows:
        print("交接队列为空，未写入文件。")
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"共 {len(rows)} 对论文，已保存至 {output}")


if __name__ == "__main__":
    main()
