"""Opt-in independent attribution from a faculty page and ACL paper front matter."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from pypdf import PdfReader
from pypdf.errors import PyPdfError


def compact(value):
    return re.sub(r"\W+", "", value.casefold())


def faculty_address(html, homepage, name):
    page = BeautifulSoup(html, "html.parser")
    text = page.get_text(" ", strip=True)
    if compact(name) not in compact(text):
        return None
    domain = (urlsplit(homepage).hostname or "").lower()
    # Stop before the site's general contact address or footer.
    sections = [node for node in page.select("div,section,article,main") if "@" in node.get_text()
                and compact(name) in compact(node.get_text())]
    if sections:
        text = min((n.get_text(" ", strip=True) for n in sections), key=len)
    labelled = re.findall(r"(?:e-?mail|邮箱)\s*[:：]\s*([\w.+-]+@[\w.-]+\.[a-zA-Z]{2,})", text, re.I | re.ASCII)
    if labelled:
        text = " ".join(labelled)
    addresses = {a.casefold() for a in re.findall(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", text, re.ASCII)
                 if ("." + domain).endswith("." + a.split("@")[1].lower())}
    if len(addresses) == 1:
        return addresses.pop()


def author_proof(front, name, affiliation, email):
    # Grouped addresses such as {user1,user2}@dept.edu are common in proceedings.
    front = re.split(r"\babstract\b", front, maxsplit=1, flags=re.I)[0][:2500]
    if compact(name) not in compact(front) or not affiliation or compact(affiliation) not in compact(front):
        return False
    user, domain = email.split("@")
    text = re.sub(r"\s*([{},@])\s*", r"\1", front.casefold())
    if re.search(r"(?<![a-z0-9_.+-])" + re.escape(email) + r"(?![a-z0-9.-])", text):
        return True
    return any(user in group.split(",") for group in re.findall(
        r"\{([^{}@]+)\}@" + re.escape(domain) + r"(?![a-z0-9.-])", text))


def supplement_acl(args, ctx, catalog, records, diagnostics):
    hints = args.input_data["hints"]
    name, homepage = args.input_data["name"], hints.get("homepage", "")
    slug = re.sub("[^a-z0-9]+", "-", name.casefold()).strip("-")
    directory = f"https://aclanthology.org/people/{slug}/unverified/"
    report = {"provider": "acl_anthology", "directory": directory, "checks": []}
    diagnostics.append(report)
    try:
        faculty = ctx.http.get(homepage, max_bytes=2_000_000)
        email = faculty_address(faculty.text, faculty.url, name)
        if not email:
            report["error"] = "no_unique_institutional_address"
            return
        page = BeautifulSoup(ctx.http.get(directory).text, "html.parser")
    except (ctx.http_error, ValueError) as error:
        report["error"] = type(error).__name__
        return
    urls = {}
    for link in page.select('a[href$=".pdf"]'):
        code = urlsplit(link["href"]).path.strip("/")[:-4]
        if re.fullmatch(r"(?:[A-Z]\d{2}-\d+|\d{4}\.[\w.-]+\.\d+)", code):
            urls[ctx.normalize_doi("10.18653/v1/" + code)] = f"https://aclanthology.org/{code}.pdf"
    missing = sorted(urls.keys() - records.keys())
    report["directory_dois"] = len(urls)
    candidates = []
    for start in range(0, len(missing), 20):
        batch = missing[start:start + 20]
        try:
            payload = ctx.http.get_json(f"{ctx.openalex.BASE_URL}/works", params=ctx.openalex._params({
                "filter": "doi:" + "|".join(batch), "per_page": len(batch)}))
            for row in payload["results"]:
                work = ctx.openalex._work(row)
                if work.doi in batch and (work.cited_by_count or 0) >= args.input_data.get("min_citation_candidates", 0):
                    candidates.append(work)
        except (ctx.http_error, ValueError, KeyError) as error:
            report.setdefault("lookup_errors", []).append(type(error).__name__)

    def check(work):
        url = urls[work.doi]
        try:
            pdf = ctx.http.get(url, max_bytes=12_000_000)
            front = PdfReader(BytesIO(pdf.body)).pages[0].extract_text()
            if author_proof(front, name, hints.get("affiliation", ""), email):
                return "verified"
            return "front_matter_mismatch"
        except (ctx.http_error, OSError, PyPdfError, IndexError, ValueError, KeyError) as error:
            return type(error).__name__

    candidates.sort(key=lambda w: (-(w.cited_by_count or 0), w.doi))
    with ThreadPoolExecutor(max_workers=4) as executor:
        for work, status in zip(candidates, executor.map(check, candidates)):
            report["checks"].append({"doi": work.doi, "status": status})
            if status == "verified":
                catalog.append(work)
                records[work.doi] = [{"provider": "acl_anthology", "url": urls[work.doi],
                                      "page": 1, "faculty_page": faculty.url, "doi": work.doi,
                                      "match": "name_affiliation_and_faculty_email"}]
