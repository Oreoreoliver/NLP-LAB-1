"""Check quoted text against the exact PDF supplied with a review."""

import re
import unicodedata
from hashlib import sha256
from pathlib import Path

from honor_documents import pdf_pages


def pdf_page(locator) -> int | None:
    value = locator.get("page") if isinstance(locator, dict) else locator
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value)
    return None


def normalized_pages(payload: bytes) -> dict[int, str]:
    pages = {}
    for number, text in pdf_pages(payload):
        # Match module 3's Unicode normalization before joining split words (e.g. ﬁ → fi).
        text = unicodedata.normalize("NFKC", text)
        pages[number] = "".join(text.split())
        # Module 3 joins words split across lines. Older excerpts retain the hyphen.
        joined = re.sub(r"(?<=[a-z])-\s*\n\s*(?=[a-z])", "", text)
        if joined != text:
            # Whitespace-free quotes cannot span the boundary between the two readings.
            pages[number] += "\n" + "".join(joined.split())
    return pages


def check_excerpt(pages: dict[int, str], page: int | None, excerpt: str) -> dict:
    # The pilot uses leading/trailing ellipses for clipping. Preserve internal punctuation.
    quote = "".join(unicodedata.normalize("NFKC", excerpt.strip().strip("…")).split())
    if not quote:
        return {"status": "empty", "message": "缺少可回查短引"}
    if page in pages and quote in pages[page]:
        return {"status": "matched", "page": page, "message": f"短引已匹配 PDF 第 {page} 页"}

    # Other occurrences help a reviewer locate the quote, but never validate the submitted page.
    matches = [number for number, text in pages.items() if quote in text]
    if page is None:
        if not matches:
            return {"status": "not_found", "message": "PDF 中未匹配到短引"}
        status, message = "text_only", "短引可在 PDF 中找到，章节或段落待人工复核"
    elif page not in pages:
        status, message = "invalid_page", f"第 {page} 页超出 PDF 范围"
    elif not pages[page]:
        status, message = "unreadable", f"第 {page} 页未提取到文字"
    else:
        status, message = "not_found", f"第 {page} 页未匹配到短引"
    return {"status": status, "message": message, "matching_pages": matches}


def pdf_check_html(check: dict, url: str | None) -> str:
    message = check["message"]
    if url and check["status"] == "matched":
        return f'<a href="{url}#page={check["page"]}">{message} ↗</a>'
    if check.get("matching_pages"):
        pages = [f'<a href="{url}#page={page}">第 {page} 页 ↗</a>' if url else f"第 {page} 页"
                 for page in check["matching_pages"]]
        message += " · 相同文字见" + "、".join(pages)
    return f"<span>{message}</span>"


def check_pdf(row: dict, input_dir: Path, copy_dir: Path | None) -> None:
    fulltext = row["fulltext"]
    local_file = fulltext.get("local_file")
    if not local_file or Path(local_file).suffix.lower() != ".pdf" or fulltext.get("status") != "parsed":
        return

    path = (input_dir / local_file).resolve()
    audit = {"needs_review": True}
    row["pdf_audit"] = audit
    if not path.is_relative_to(input_dir) or not path.is_file():
        audit.update(status="missing", message="输入目录内缺少所读 PDF")
        return
    payload = path.read_bytes()
    digest = sha256(payload).hexdigest()
    audit["sha256"] = digest
    if fulltext.get("sha256") and digest != fulltext["sha256"].lower():
        audit.update(status="hash_mismatch", message="PDF 与记录的 SHA-256 不符")
        return

    pages = normalized_pages(payload)
    if not pages:
        audit.update(status="unreadable", message="本地 PDF 无法解析")
        return

    audit["status"] = "parsed"
    checks = []
    reference = row["reference_match"]
    if reference.get("excerpt"):
        page = pdf_page(reference.get("locator"))
        if page is None:
            page = pdf_page(reference.get("page"))
        audit["reference"] = check_excerpt(pages, page, reference["excerpt"])
        checks.append(audit["reference"])
    for item in row["occurrences"]:
        item["pdf_check"] = check_excerpt(pages, item["pdf_page"], item["excerpt"] or "")
        checks.append(item["pdf_check"])
    audit["needs_review"] = any(check["status"] != "matched" for check in checks)
    if copy_dir is not None:
        copy_dir.mkdir(parents=True, exist_ok=True)
        (copy_dir / f"{digest}.pdf").write_bytes(payload)
        audit["bundled"] = True
