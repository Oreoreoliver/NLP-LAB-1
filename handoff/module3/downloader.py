"""按引用论文 ID 补取公开 PDF。网络只由 pipeline.py 的 --download 开启。"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

if __package__:
    from .input_loader import short_id, work_id
    from .pdf_parser import parse_pdf
else:
    from input_loader import short_id, work_id
    from pdf_parser import parse_pdf


MAX_BYTES = 30 * 1024 * 1024
MAX_SOURCES = 4
MAX_REDIRECTS = 3
CACHE_FIELDS = {"work_id", "url", "final_url", "fetched_at", "sha256", "location_version"}

# 只请求公共文献站点，跳转目标也要逐次验证。避免向报告传递查询串中的密钥。
HOSTS = {
    "arxiv.org", "www.arxiv.org", "export.arxiv.org", "aclanthology.org",
    "openreview.net", "proceedings.mlr.press", "papers.nips.cc",
    "papers.neurips.cc", "proceedings.neurips.cc", "openaccess.thecvf.com",
    "www.jmlr.org", "jmlr.org", "pmc.ncbi.nlm.nih.gov",
    "www.mdpi.com", "mdpi-res.com", "www.vldb.org",
}


def public_url(raw, *, redirect=False):
    """只接受规范的站点与路径。arXiv 的旧 http 摘要页统一转成 HTTPS。"""
    if not isinstance(raw, str) or not raw or len(raw) > 2048:
        return None
    if "\\" in raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        return None
    try:
        url = urlsplit(raw)
    except ValueError:
        return None
    host = url.netloc.lower()
    if host not in HOSTS or url.scheme not in ("http", "https"):
        return None
    if redirect and url.scheme != "https":
        return None
    if host in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
        match = re.fullmatch(r"/(?:abs|pdf)/(\d{4}\.\d{4,5}(?:v\d+)?)(?:\.pdf)?/?", url.path)
        if match:
            return "https://arxiv.org/pdf/" + match[1]
        return None
    if host == "openreview.net" and url.path in ("/forum", "/pdf"):
        paper_id = parse_qs(url.query).get("id", [""])[0]
        if re.fullmatch(r"[\w-]{1,100}", paper_id, re.ASCII):
            return "https://openreview.net/pdf?id=" + paper_id
        return None
    path = url.path
    if host == "www.mdpi.com":
        # Applied Sciences 的出版页使用 ISSN，静态 PDF 按卷号和文章号存放。
        article = re.fullmatch(r"/2076-3417/(\d+)/\d+/(\d+)(?:/pdf)?/?", path)
        if not article:
            return None
        name = f"applsci-{article[1]}-{article[2].zfill(5)}"
        return f"https://mdpi-res.com/d_attachment/applsci/{name}/article_deploy/{name}.pdf"
    if host == "mdpi-res.com" and not path.startswith("/d_attachment/"):
        return None
    if host == "www.vldb.org" and not path.startswith("/pvldb/"):
        return None
    if host == "aclanthology.org" and re.fullmatch(r"/[\w.-]+/?", path) and not path.endswith(".pdf"):
        path = path.rstrip("/") + ".pdf"
    if not path.lower().endswith(".pdf") or not path.startswith("/") or ".." in path.split("/"):
        return None
    return "https://" + host + path


def candidates(paper):
    """先用 OpenAlex 给出的直接链接，再转换支持的落地页，同一地址只试一次。"""
    seen = set()
    for field in ("pdf_url", "landing_page_url"):
        for location in paper.get("locations") or []:
            if not isinstance(location, dict) or location.get("is_oa") is False:
                continue
            url = public_url(location.get(field))
            if url and url not in seen:
                seen.add(url)
                yield url, location.get("version")
                if len(seen) >= MAX_SOURCES:
                    return


def _stream(url, dest, gates):
    from scholar_profile_v2.config import HostPolicy
    from scholar_profile_v2.http_client import HostGate

    for hop in range(MAX_REDIRECTS + 1):
        host = urlsplit(url).hostname
        if host not in gates:
            gates[host] = HostGate(HostPolicy(concurrency=1, requests_per_second=1))
        with gates[host], requests.get(
            url, stream=True, allow_redirects=False, timeout=(5, 20),
            headers={"User-Agent": "NLP-LAB-1/Module3", "Accept": "application/pdf"},
        ) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("Location")
                target = public_url(urljoin(url, location), redirect=True) if location else None
                if not target or target == url or hop == MAX_REDIRECTS:
                    raise ValueError("跳转地址不支持或跳转次数超限")
                url = target
                continue
            if response.status_code != 200:
                raise ValueError(f"HTTP {response.status_code}")
            length = response.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > MAX_BYTES:
                raise ValueError("PDF 超过大小限制")
            with dest.open("wb") as stream:
                for chunk in response.iter_content(chunk_size=65536):
                    if stream.tell() + len(chunk) > MAX_BYTES:
                        raise ValueError("PDF 超过大小限制")
                    stream.write(chunk)
            with dest.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise ValueError("响应缺少 PDF 文件头")
            return url


class PdfDownloader:
    def __init__(self, cache_dir):
        self.cache_dir = Path(cache_dir)
        self.gates = {}

    def fetch(self, pair):
        """返回 (本地文件或 None, 来源记录)。失败时保留每次尝试，继续处理下一对。"""
        key = short_id(work_id(pair["citing_work_id"]))
        folder = self.cache_dir / key
        pdf = folder / (key + ".pdf")
        manifest = folder / "source.json"
        attempts = []
        if pdf.is_file() or manifest.is_file():
            try:
                info = json.loads(manifest.read_text(encoding="utf-8"))
                if (not isinstance(info, dict) or set(info) != CACHE_FIELDS or info["work_id"] != key or
                        any(not info[field] or public_url(info[field]) != info[field]
                            for field in ("url", "final_url")) or
                        pdf.stat().st_size > MAX_BYTES or
                        hashlib.sha256(pdf.read_bytes()).hexdigest() != info.get("sha256")):
                    raise ValueError("缓存内容不匹配")
                return pdf, dict(info, source="cache", attempts=attempts)
            except (OSError, ValueError):
                attempts.append({"source": "cache", "error": "缓存缺失或指纹校验失败"})

        for url, version in candidates(pair["paper"]):
            try:
                folder.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=folder) as tmp:
                    temp = Path(tmp) / pdf.name
                    final = _stream(url, temp, self.gates)
                    try:
                        _, parsed = parse_pdf(temp)
                    except Exception as exc:
                        raise ValueError("PDF 无法提取文本或文件损坏") from exc
                    # PDF 首页能识别 arXiv 编号时，拒绝链接与文件明显冲突的版本。
                    if url.startswith("https://arxiv.org/pdf/") and parsed["version"].startswith("arXiv:"):
                        requested = url.rsplit("/", 1)[-1]
                        actual = parsed["version"].split(":", 1)[1]
                        if requested != actual and requested != actual.split("v")[0]:
                            raise ValueError("arXiv 编号或指定版本与 PDF 不一致")
                    info = {
                        "work_id": key, "url": url, "final_url": final,
                        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "sha256": parsed["sha256"], "location_version": version,
                    }
                    meta = Path(tmp) / manifest.name
                    meta.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
                    temp.replace(pdf)
                    meta.replace(manifest)
                attempts.append({"url": url, "status": "downloaded"})
                return pdf, dict(info, source="download", attempts=attempts)
            except (requests.RequestException, OSError, ValueError) as exc:
                # 网络异常可能含敏感参数，只记录类型及受控错误。
                error = str(exc) if type(exc) is ValueError else type(exc).__name__
                attempts.append({"url": url, "error": error})
        reason = "没有支持的公开 PDF 链接"
        if any("url" in attempt for attempt in attempts):
            reason = "公开 PDF 获取失败，详见 attempts"
        return None, {"source": "unavailable", "attempts": attempts, "reason": reason}
