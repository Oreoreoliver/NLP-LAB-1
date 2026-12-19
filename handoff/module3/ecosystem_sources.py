"""只读取 GitHub 公共 README 和 Hugging Face 模型卡、数据集卡。"""
import base64
from hashlib import sha256
import json
import re
import time
from urllib.parse import urlsplit, urlencode

import requests

from .classifier import check
from .mcp_review import now

GH = "https://api.github.com"
GH_RAW = "https://raw.githubusercontent.com"
HF = "https://huggingface.co"
PROVIDERS = ("github", "models", "datasets")
MAX_BYTES = 2 * 1024 * 1024


def slug(name, provider):
    check(provider in PROVIDERS and isinstance(name, str), "平台或项目编号无效")
    parts = name.split("/")
    check(len(parts) == 2 or (provider != "github" and len(parts) == 1), "项目层级无效")
    check(all(re.fullmatch(r"[\w.-]{1,128}", p, re.ASCII) and p not in (".", "..")
              for p in parts), "项目编号无效")
    return name


def resource(provider, name):
    slug(name, provider)
    prefix = {"github": "https://github.com/", "models": HF + "/", "datasets": HF + "/datasets/"}
    return prefix[provider] + name


def seed_project(row):
    """沿用 6.1 的 GitHub 文件路径和提交，不直接请求输入 URL。"""
    url = urlsplit(row["source_url"])
    check(url.scheme == "https" and url.netloc == "github.com", "需要 GitHub 来源")
    parts = url.path.strip("/").split("/")
    check(len(parts) >= 5 and parts[2] == "blob", "缺少 GitHub 来源位置")
    name = slug("/".join(parts[:2]), "github")
    check(resource("github", name).casefold() == row["resource_url"].rstrip("/").casefold(),
          "来源与资源仓库不符")
    return {"provider": "github", "name": name, "revision": parts[3],
            "path": "/".join(parts[4:]), "seed": row}


def get_bytes(url):
    check(url.startswith((GH + "/", GH_RAW + "/", HF + "/")), "不支持的请求域名")
    # 不使用本机 .netrc 或环境代理中的认证信息，不跟随重定向。
    with requests.Session() as client:
        client.trust_env = False
        with client.get(url, headers={"User-Agent": "NLP-course-ecosystem/1.0"},
                        timeout=(5, 12), stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError("HTTP " + str(response.status_code))
            data = bytearray()
            for chunk in response.iter_content(32768):
                data.extend(chunk)
                check(len(data) <= MAX_BYTES, "响应超过 2 MiB")
            return bytes(data)


class Sources:
    def __init__(self, folder, fetch=None):
        self.folder = folder
        self.fetch = fetch or get_bytes
        self.log = []
        self.blocked = set()

    def request(self, url, action):
        host = urlsplit(url).hostname
        event = {"at": now(), "action": action, "url": url}
        self.log.append(event)
        if host in self.blocked:
            event.update(status="skipped", reason="本站先前返回 403 或 429")
            raise ValueError(event["reason"])
        try:
            if self.fetch is get_bytes and len(self.log) > 1:
                time.sleep(0.6)
            raw = self.fetch(url)
        except (requests.RequestException, ValueError) as error:
            reason = str(error) if type(error) is ValueError else type(error).__name__
            if reason in ("HTTP 403", "HTTP 429"):
                self.blocked.add(host)
            event.update(status="failed", reason=reason)
            raise ValueError(reason) from error
        digest = self.archive(raw)
        event.update(status="received", sha256=digest, size=len(raw))
        return raw

    def archive(self, data):
        digest = sha256(data).hexdigest()
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / (digest + ".bin")
        if not path.exists():
            path.write_bytes(data)
        check(sha256(path.read_bytes()).hexdigest() == digest, "缓存校验失败")
        return digest

    def search(self, provider, term, limit):
        check(provider in PROVIDERS and 1 <= limit <= 5, "搜索参数无效")
        if provider == "github":
            q = '"' + term.replace('"', ' ') + '" in:readme fork:false'
            url = GH + "/search/repositories?" + urlencode({"q": q, "per_page": limit})
        else:
            url = HF + "/api/" + provider + "?" + urlencode({"search": term, "limit": limit})
        obj = json.loads(self.request(url, "search_" + provider))
        if provider == "github":
            check(isinstance(obj, dict) and not obj.get("incomplete_results"), "GitHub 搜索不完整")
            obj = obj.get("items")
        check(isinstance(obj, list), "检索结果格式不匹配")
        found = []
        for item in obj[:limit]:
            check(isinstance(item, dict), "项目条目格式不匹配")
            if item.get("private") or item.get("fork"):
                continue
            name = item.get("full_name") if provider == "github" else item.get("id") or item.get("modelId")
            entry = {"provider": provider, "name": slug(name, provider)}
            if provider == "github" and item.get("default_branch"):
                entry["default_branch"] = item["default_branch"]
            if provider != "github" and re.fullmatch(r"[a-f0-9]{40}", str(item.get("sha"))):
                entry["revision"] = item["sha"]
            found.append(entry)
        return found

    def document(self, project):
        provider, name = project["provider"], project["name"]
        home = resource(provider, name)
        rev = project.get("revision") or "main"
        check(re.fullmatch(r"[\w.-]+", rev, re.ASCII) and rev not in (".", ".."), "版本无效")
        if provider == "github":
            base = GH + "/repos/" + name
            path = project.get("path")
            if path:
                check(all(re.fullmatch(r"[\w.-]+", x, re.ASCII) and x not in (".", "..")
                          for x in path.split("/")) and path.split("/")[-1].lower() == "readme.md",
                      "只允许读取 README.md")
                url = base + "/contents/" + path + "?" + urlencode({"ref": rev})
            else:
                url = base + "/readme"
            try:
                response = self.request(url, "github_readme")
            except ValueError:
                # 搜索与内容 API 的额度独立。仅对搜索返回的公开默认分支读取原文。
                branch = project.get("default_branch")
                if path or not branch or "api.github.com" not in self.blocked:
                    raise
                check(re.fullmatch(r"[\w.-]+", branch, re.ASCII) and branch not in (".", ".."), "分支无效")
                raw = self.request(f"{GH_RAW}/{name}/{branch}/README.md", "github_raw_readme")
                link = f"{home}/blob/{branch}/README.md"
            else:
                obj = json.loads(response)
                check(isinstance(obj, dict) and obj.get("encoding") == "base64"
                      and isinstance(obj.get("content"), str), "README 内容不可用")
                raw = base64.b64decode("".join(obj["content"].split()), validate=True)
                if path:
                    check(obj.get("path") == path, "README 路径不符")
                    link = home + "/blob/" + rev + "/" + path
                else:
                    link = obj.get("html_url")
                    check(isinstance(link, str) and link.casefold().startswith(home.casefold() + "/blob/")
                          and not any(c.isspace() for c in link), "README 来源不符")
        else:
            raw = self.request(home + "/raw/" + rev + "/README.md", provider + "_card")
            link = home + "/blob/" + rev + "/README.md"
        text = raw.decode("utf-8-sig")
        check(text.strip() and "\x00" not in text and
              not re.match(r"\s*<(?:!doctype\s+html|html)\b", text, re.I), "无法读取文档正文")
        return text, {"source_url": link, "sha256": self.archive(raw), "checked_at": now()[:10]}

