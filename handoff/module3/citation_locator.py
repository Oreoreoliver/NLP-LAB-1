"""先在文末找目标题名，再在正文逐页定位该编号，保留整组引文。"""
import re

from pdf_parser import clean_text

HEADING = re.compile(r"(?im)^[ \t]*(?:references|bibliography|参考文献)[ \t]*\r?$")
ENTRY = re.compile(r"(?m)^[ \t]*\[(\d{1,5})\]\s+")
DASH = r"[-–—−]"
ITEM = rf"\d{{1,5}}(?:\s*{DASH}\s*\d{{1,5}})?"
BRACKET = rf"\[\s*{ITEM}(?:\s*[,;]\s*{ITEM})*\s*\]"
GROUP = re.compile(rf"{BRACKET}(?:\s*(?:[,;]|{DASH})?\s*{BRACKET})*")


def title_key(text):
    return re.sub(r"[\W_]+", "", clean_text(text).casefold())


def match_reference(pages, title):
    raw = "\n".join(pages)
    heading = HEADING.search(raw)
    if not heading:
        return None, [], "未识别到参考文献标题"
    bibliography = raw[heading.end():]
    entries = list(ENTRY.finditer(bibliography))
    matches = []
    key = title_key(title)
    for i, entry in enumerate(entries):
        end = entries[i + 1].start() if i + 1 < len(entries) else len(bibliography)
        excerpt = clean_text(bibliography[entry.start():end])
        if not key or key not in title_key(excerpt):
            continue
        offset = heading.end() + entry.start()
        page = 1
        for text in pages:
            if offset < len(text) + 1:
                break
            offset -= len(text) + 1
            page += 1
        matches.append({
            "status": "matched", "marker": f"[{entry[1]}]",
            "locator": {"page": page}, "excerpt": excerpt[:600],
        })
    if len(matches) != 1:
        reason = "多个条目匹配，需复核" if matches else "未找到题名匹配的编号条目"
        return None, [], reason
    # 最后一页可能同时有正文和参考文献，按标题的真实位置截断。
    body = []
    remaining = heading.start()
    for text in pages:
        if remaining <= 0:
            break
        body.append(clean_text(text[:remaining]))
        remaining -= len(text) + 1
    return matches[0], body, None


def numbers(marker):
    # 将 [8]–[10] 和 [8–10] 统一处理。
    text = re.sub(rf"\]\s*{DASH}\s*\[", "-", marker)
    values = set()
    for start, end in re.findall(rf"(\d+)(?:\s*{DASH}\s*(\d+))?", text):
        low, high = int(start), int(end or start)
        if low <= high <= low + 1000:
            values.update(range(low, high + 1))
    return values


def excerpt_for(text, match):
    """优先保留完整句子，避免从单词中间截断。"""
    start, end = match.span()
    breaks = [m.end() for m in re.finditer(r"(?<!e\.g\.)(?<!i\.e\.)(?<=[.!?])\s+(?=[A-Z])", text)]
    left = max((b for b in breaks if b <= start), default=0)
    right = next((b for b in breaks if b >= end), len(text))
    if start - left > 220:
        left = max(left, text.rfind(" ", 0, start - 185) + 1)
    if right - end > 220:
        space = text.find(" ", end + 185)
        if space != -1:
            right = min(right, space)
    return text[left:right].strip()


def locate(pages, title, pair_key):
    ref, body, reason = match_reference(pages, title)
    if not ref:
        return {"status": "unmatched", "reason": reason}, [], "reference_not_matched"
    number = int(ref["marker"][1:-1])
    hits = []
    for page, text in enumerate(body, 1):
        for match in GROUP.finditer(text):
            ids = numbers(match[0])
            if number not in ids:
                continue
            grouped = len(ids) > 1
            excerpt = excerpt_for(text, match)
            hits.append({
                "evidence_key": f"{pair_key}-{len(hits) + 1:03d}",
                "marker": match[0], "locator": {"page": page, "offset": match.start()},
                "excerpt": excerpt, "attribution_status": (
                    "grouped_attribution_ambiguous" if grouped else "pending_review"
                ),
                "labels": [],
                "reason": "多篇文献共同出现，需进一步核实归因。" if grouped else "已定位，待核查引用性质。",
            })
    if not hits:
        return ref, hits, "citation_not_located"
    if all(x["attribution_status"] == "grouped_attribution_ambiguous" for x in hits):
        return ref, hits, "grouped_attribution_ambiguous"
    return ref, hits, "not_checked"
