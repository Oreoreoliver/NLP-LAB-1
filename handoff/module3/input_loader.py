"""读取 OpenAlex 试跑结果和 DSH 交接队列。"""
import json
import re
from pathlib import Path


def short_id(value):
    return str(value).strip().rstrip("/").split("/")[-1].upper()


def work_id(value):
    key = short_id(value)
    if not re.fullmatch(r"W\d+", key):
        raise ValueError(f"无效的 OpenAlex 论文 ID: {value}")
    return "https://openalex.org/" + key


def relation_path(path):
    """仅对标准交接文件查找同轮关系，避免将样例误配到另一批数据。"""
    source = path.with_name("11_citation_relations.json")
    return source if path.name == "05_citing_candidates.json" and source.is_file() else None


def load_relations(path):
    """按论文对索引，避免不同代表作共享判断。"""
    source = relation_path(path)
    if source is None:
        return {}
    rows = json.loads(source.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list):
        raise ValueError(f"{source.name} 应为数组")
    index = {}
    for position, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"{source.name} 第 {position} 项应为对象")
        key = work_id(row.get("target_work_id")), work_id(row.get("citing_work_id"))
        for flag in ("target_author_present", "original_coauthor_present", "needs_version_check"):
            if flag in row and not isinstance(row[flag], bool):
                raise ValueError(f"{source.name} 第 {position} 项的 {flag} 应为布尔值")
        relation = dict(row, target_work_id=key[0], citing_work_id=key[1])
        if key in index and index[key] != relation:
            raise ValueError(f"{source.name} 对同一论文对给出了冲突的关系记录：{key}")
        index[key] = relation
    return index


def load_pairs(path):
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    relations = load_relations(path)
    groups = [data] if isinstance(data, dict) else data
    seen = set()
    for group in groups:
        target = work_id(group["target_work_id"])
        title = group.get("target_title")
        if not title or not title.strip():
            raise ValueError(f"{target} 缺少题名，无法匹配参考文献")
        # 正式队列只给 ID 和筛选标志，要回到两个候选列表中查找论文详情。
        records = {}
        for field in ("candidates", "important_scholar_citations", "fulltext_handoff"):
            for item in group.get(field, []):
                key = work_id(item["citing_work_id"])
                records.setdefault(key, item)
        queue = group.get("fulltext_handoff", group.get("candidates", []))
        for entry in queue:
            citing = work_id(entry["citing_work_id"])
            if (target, citing) in seen:
                continue
            if citing not in records:
                raise ValueError(f"{target} 的交接队列缺少 {citing} 对应的论文详情")
            seen.add((target, citing))
            yield {
                "target_work_id": target,
                "target_title": title,
                "citing_work_id": citing,
                "paper": records[citing],
                "citation_relation": entry.get("citation_relation") or relations.get((target, citing)),
            }


def find_pdf(pair, directory):
    """先按引用论文的 W ID 找文件，再匹配 OpenAlex 给出的 arXiv 编号。"""
    directory = Path(directory)
    named = directory / (short_id(pair["citing_work_id"]) + ".pdf")
    if named.is_file():
        return named
    nested = directory / short_id(pair["citing_work_id"]) / named.name
    if nested.is_file():
        return nested
    for location in pair["paper"].get("locations") or []:
        for field in ("pdf_url", "landing_page_url"):
            url = location.get(field) or ""
            match = re.search(r"arxiv\.org/(?:pdf|abs)/(\d{4}\.\d{4,5})", url, re.I)
            if not match:
                continue
            identifier = re.escape(match[1])
            pattern = rf"(?<!\d){identifier}(?:v(\d+))?\.pdf$"
            found = []
            for path in directory.glob("*.pdf"):
                result = re.search(pattern, path.name, re.I)
                if result:
                    found.append((int(result[1] or 0), path))
            if found:
                return max(found)[1]
    return None
