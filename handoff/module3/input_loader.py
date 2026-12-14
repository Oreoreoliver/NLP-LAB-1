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


def load_pairs(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    groups = [data] if isinstance(data, dict) else data
    seen = set()
    for group in groups:
        target = work_id(group["target_work_id"])
        title = group.get("target_title")
        if not title or not title.strip():
            raise ValueError(f"{target} 缺少题名，无法匹配参考文献")
        # 正式队列只给 ID 和筛选标志，要回到两个候选列表中查找论文详情。
        records = {}
        for field in ("candidates", "important_scholar_citations"):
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
            }


def find_pdf(pair, directory):
    """先按引用论文的 W ID 找文件，再匹配 OpenAlex 给出的 arXiv 编号。"""
    directory = Path(directory)
    named = directory / (short_id(pair["citing_work_id"]) + ".pdf")
    if named.is_file():
        return named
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
