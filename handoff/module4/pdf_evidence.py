"""Check quoted text against the exact PDF supplied with a review."""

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
    return {number: "".join(text.split()) for number, text in pdf_pages(payload)}


def check_excerpt(pages: dict[int, str], page: int | None, excerpt: str) -> dict:
    # The pilot uses leading/trailing ellipses for clipping. Preserve internal punctuation.
    quote = "".join(excerpt.split()).strip("…")
    if not quote:
        return {"status": "empty", "message": "缺少可回查短引"}
    if page is None:
        if any(quote in text for text in pages.values()):
            return {"status": "text_only", "message": "短引可在 PDF 中找到，章节或段落待人工复核"}
        return {"status": "not_found", "message": "PDF 中未匹配到短引"}
    if page not in pages:
        return {"status": "invalid_page", "message": f"第 {page} 页超出 PDF 范围"}
    if not pages[page]:
        return {"status": "unreadable", "message": f"第 {page} 页未提取到文字"}
    if quote not in pages[page]:
        return {"status": "not_found", "message": f"第 {page} 页未匹配到短引"}
    return {"status": "matched", "page": page, "message": f"短引已匹配 PDF 第 {page} 页"}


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
