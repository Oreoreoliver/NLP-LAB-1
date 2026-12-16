"""先在文末找目标题名，再在正文逐页定位编号或作者年份标记。"""
import re

if __package__:
    from .pdf_parser import clean_text
else:
    from pdf_parser import clean_text

HEADING = re.compile(r"(?im)^[ \t]*(?:references|bibliography|参考文献)[ \t]*\r?$")
ENTRY = re.compile(r"(?m)^[ \t]*\[(\d{1,5})\]\s+")
DASH = r"[-–—−]"
ITEM = rf"\d{{1,5}}(?:\s*{DASH}\s*\d{{1,5}})?"
BRACKET = rf"\[\s*{ITEM}(?:\s*[,;]\s*{ITEM})*\s*\]"
GROUP = re.compile(rf"{BRACKET}(?:\s*(?:[,;]|{DASH})?\s*{BRACKET})*")
YEAR = r"(?:19|20)\d{2}[a-z]?"
# ACL 多作者条目以姓名开头，作者列表与年份之间可能换行。
BYLINE = re.compile(
    rf"(?m)^[ \t]*[A-Z][\w'-]*(?: [\w'-]+)*? (?P<surname>[\w'-]+),\s+"
    rf"[^.]+?\s+and\s+[^.]+?\.\s+(?P<year>{YEAR})\.\s+"
)
# 姓在前、名缩写的条目，如 Chen, L.; Tan, B.; and Yu, K. 2018c.
INITIALS_BYLINE = re.compile(
    rf"(?m)^[ \t]*(?P<surname>[A-Z][\w'-]+),\s+[A-Z]\."
    rf"(?:[,;]\s+(?:and\s+)?[\w'-]+,\s+[A-Z]\.){{2,}}\s+"
    rf"(?P<year>{YEAR}|\({YEAR}\))\.\s+"
)


def title_key(text):
    return re.sub(r"[\W_]+", "", clean_text(text).casefold())


def author_year_references(pages, heading_end, title):
    title = clean_text(title).rstrip(".") + "."
    markers = []
    matches = []
    for page, text in enumerate(pages, 1):
        refs = text[max(heading_end, 0):]
        heading_end -= len(text) + 1
        for entry in (*BYLINE.finditer(refs), *INITIALS_BYLINE.finditer(refs)):
            year = entry["year"].strip("()")
            marker = f"{entry['surname']} et al. {year}"
            markers.append(marker)
            actual = clean_text(refs[entry.end():])[:len(title)]
            if actual.casefold() == title.casefold():
                matches.append({
                    "status": "matched", "marker": marker, "locator": {"page": page},
                    "excerpt": clean_text(entry[0]) + " " + actual,
                })
    # 题名唯一仍可能有同姓同年的另一篇论文，正文缩写无法区分。
    return [ref for ref in matches if markers.count(ref["marker"]) == 1]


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
    if not entries and key:
        matches = author_year_references(pages, heading.end(), title)
    if len(matches) != 1:
        reason = "多个条目匹配，需复核" if matches else "未能按题名和引用标记唯一匹配文末条目"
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


def author_year_grouped(text, match):
    if len(re.findall(YEAR, match[0])) > 1 or re.search(r"\d{4}[a-z],\s*[a-z]\b", match[0]):
        return True
    before, after = text[:match.start()], text[match.end():]
    # 括号中并列多篇，或叙述式引用由 and 连接。
    left = before[before.rfind("(") + 1:]
    right = after.split(")", 1)[0]
    if before.rfind("(") > before.rfind(")") and "(" not in match[0]:
        if re.search(rf"\b{YEAR}\b", left + " " + right):
            return True
    return bool(re.match(rf"[,;] {YEAR}\b| and [\w'-]+(?: et al\.)? \({YEAR}\)", after)
                or re.search(rf"\({YEAR}\) and $", before))


def locate(pages, title, pair_key):
    ref, body, reason = match_reference(pages, title)
    if not ref:
        return {"status": "unmatched", "reason": reason}, [], "reference_not_matched"
    marker = ref["marker"]
    numeric = marker.startswith("[")
    if numeric:
        number = int(marker[1:-1])
        pattern = GROUP
    else:
        author, year = marker.rsplit(" ", 1)
        # 2018a,b 同时指向 2018a 和 2018b，必须保留整个标记。
        if year[-1].isalpha():
            year = rf"{year[:4]}(?:[a-z],\s*)*{year[-1]}(?:,\s*[a-z]\b)*"
        pattern = re.compile(rf"\b{re.escape(author)}(?:,? {year}\b| \({year}(?:[,;] {YEAR})*\))")
        pair_key += "-AY"
    hits = []
    for page, text in enumerate(body, 1):
        for match in pattern.finditer(text):
            if numeric:
                ids = numbers(match[0])
                if number not in ids:
                    continue
                grouped = len(ids) > 1
            else:
                grouped = author_year_grouped(text, match)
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
