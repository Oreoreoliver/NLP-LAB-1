"""Content and structured evidence helpers for official honor sources."""

import io
import re

from bs4 import BeautifulSoup
from pypdf import PdfReader
from pypdf.errors import PdfReadError


def document_format(response):
    payload = getattr(response, "body", None)
    if payload is None:
        payload = response.text.encode("utf-8")
    media_type = getattr(response, "headers", {}).get("content-type", "").split(";", 1)[0].lower()
    if not payload.strip():
        return "empty_document"
    if payload.lstrip().startswith(b"%PDF-"):
        return "pdf"
    if media_type == "application/pdf":
        return "invalid_pdf"
    if media_type and media_type not in {"text/html", "text/plain", "application/xhtml+xml"}:
        return "unsupported_document"
    html = BeautifulSoup(response.text, "html.parser")
    title = html.title.get_text(" ", strip=True).lower() if html.title else ""
    if html.select_one("#viewerContainer, #pdfViewer") and not html.select_one("article p"):
        return "pdf_preview_without_document"
    if title.endswith(".pdf") and html.select_one("iframe, embed[type='application/pdf'], object[type='application/pdf']"):
        return "pdf_preview_without_document"
    return "html"


def pdf_pages(payload):
    try:
        reader = PdfReader(io.BytesIO(payload))
        return [(number, page.extract_text() or "") for number, page in enumerate(reader.pages, 1)]
    except (PdfReadError, OSError, TypeError, ValueError):
        return []


def evidence_year(text, *, table=False):
    if table:
        years = set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", text))
    else:
        years = set(re.findall(
            r"\b(?:class(?: of)?|cohort(?: of)?|effective(?:\s+\w+)?|fellow(?:s|ship)? since|"
            r"awarded in|awarded|for|in)\s+((?:19|20)\d{2})\b|"
            r"(?<!\d)((?:19|20)\d{2})\s*(?:年(?:度)?)",
            text, re.I,
        ))
        years = {value for group in years for value in group if value}
    return int(next(iter(years))) if len(years) == 1 else None


def table_header_role(text):
    key = re.sub(r"[^\w]", "", text.casefold())
    if key in {"award", "awardname", "prize", "honor", "honour", "distinction", "奖项", "獎項", "奖项名称", "獎項名稱", "奖名", "獎名"}:
        return "honor"
    if key in {"name", "recipient", "recipients", "awardee", "awardees", "姓名", "获奖人", "獲獎人", "完成人", "主要完成人"}:
        return "name"
    if key in {"year", "awardyear", "classyear", "获奖年度", "獲獎年度", "年份", "年度", "获奖年份", "獲獎年份"}:
        return "year"
    if key in {"level", "grade", "rank", "role", "获奖等级", "獲獎等級", "等级", "等級", "获奖角色", "获奖级别"}:
        return "role"
    if key in {"institution", "organization", "organisation", "affiliation", "单位", "單位", "机构", "機構", "所在单位"}:
        return "affiliation"
    return ""


def award_table_rows(page):
    """Yield rows bound to headers in the same table."""
    for table in page.select("table"):
        rows = table.find_all("tr", recursive=True)
        active = {}
        for row_number, row in enumerate(rows, 1):
            cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"], recursive=False)]
            if not cells:
                continue
            headers = {kind: index for index, cell in enumerate(cells) if (kind := table_header_role(cell))}
            if {"name", "honor"} <= headers.keys():
                active = headers
                continue
            if active and len(cells) > max(active.values()):
                fields = {kind: cells[index] for kind, index in active.items()}
                yield row_number, fields, " | ".join(cells)
