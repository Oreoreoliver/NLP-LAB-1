"""按 PDF 文件页序提取文字。页码从 1 开始，保留分行以识别参考文献。"""
import hashlib
import io
import re
import unicodedata

import pypdf


def clean_text(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=[a-z])-\s*\n\s*(?=[a-z])", "", text)
    return " ".join(text.split())


def parse_pdf(path):
    raw = path.read_bytes()
    reader = pypdf.PdfReader(io.BytesIO(raw))
    pages = [(page.extract_text() or "") for page in reader.pages]
    if not any(page.strip() for page in pages):
        raise ValueError("未提取到文字，可能是扫描版 PDF")
    info = {
        "status": "parsed", "parser": f"pypdf {pypdf.__version__}",
        "local_file": path.name, "page_count": len(pages),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "url": None, "final_url": None, "version": "local",
    }
    # 优先从 PDF 首页提取版本号。离线读取不虚构重定向地址。
    arxiv = re.search(r"arXiv:\s*(\d{4}\.\d{4,5}v\d+)", pages[0], re.I)
    if arxiv:
        info["version"] = "arXiv:" + arxiv[1]
        info["url"] = "https://arxiv.org/pdf/" + arxiv[1]
    return pages, info
