"""模块三的有界规则补查。只在显式开启时运行，不提交模型标签。"""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from itertools import islice
from pathlib import Path
import re

from .citation_locator import HEADING, locate, title_key
from .classifier import verify_source
from .downloader import PdfDownloader, candidates
from .input_loader import short_id
from .main import locate_in_text
from .pdf_parser import parse_pdf


POLICY = "rule_based_v1"
BASE_RADIUS = 280
EXPANDED_RADIUS = 800
GROUPED = "grouped_attribution_ambiguous"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _rank(row):
    """只比较可核查的证据，不按正负标签挑版本。"""
    if row["occurrences"]:
        return 3
    if row["reference_match"]["status"] == "matched":
        return 2
    return int(row["fulltext"]["status"] == "parsed")


def _problem(row):
    return ("正文缺失或不可读", "未匹配到唯一参考条目", "仅找到参考条目，正文无引文", "已有正文引文")[_rank(row)]


def _title_probe(row, folder):
    """只把题名命中当作补查线索，不产生正文证据。"""
    info = row["fulltext"]
    pages, actual = parse_pdf(folder / info["local_file"])
    if actual["sha256"] != info["sha256"]:
        raise ValueError("补查前 PDF 指纹发生变化")
    key = title_key(row["target_title"])
    found = []
    for number, raw in enumerate(pages, 1):
        heading = HEADING.search(raw)
        text = raw[:heading.start()] if heading else raw
        if key and key in title_key(text):
            found.append(number)
        if heading:
            return found, True
    return found, False


def _alternatives(pair, info, directory, downloader):
    """只使用本篇已归并的 ID、同一 arXiv 编号及交接数据中的受支持链接。"""
    paper = pair["paper"]
    ids = {short_id(value) for value in paper.get("version_work_ids") or []}
    ids.add(short_id(pair["citing_work_id"]))
    links = list(candidates(paper))
    arxiv = {url.rsplit("/", 1)[1].split("v")[0] for url, _ in links
             if url.startswith("https://arxiv.org/pdf/")}
    for path in sorted(directory.glob("*.pdf"), key=lambda p: p.name):
        if path.is_symlink() or not path.is_file() or path.name == info.get("local_file"):
            continue
        if re.fullmatch(r"W[0-9]+", path.stem.upper()) and path.stem.upper() in ids:
            yield path, None
            continue
        match = re.search(r"(?<!\d)(\d{4}\.\d{4,5})(?:v\d+)?$", path.stem, re.I)
        if match and match[1] in arxiv:
            yield path, None
    if downloader:
        tried = {a.get("url") for a in info.get("attempts", [])}
        tried.update((info.get("url"), info.get("final_url")))
        for url, version in links:
            if url not in tried:
                yield url, version


def _get_version(pair, candidate, version, downloader):
    if isinstance(candidate, Path):
        return candidate, {"source": "local"}
    # 不污染主缓存。不同链接分别缓存，仍共享原有站点限速器。
    key = sha256(candidate.encode()).hexdigest()
    client = PdfDownloader(downloader.cache_dir / "versions" / key)
    client.gates = downloader.gates
    location = {"pdf_url": candidate, "version": version}
    return client.fetch({**pair, "paper": {**pair["paper"], "locations": [location]}})


def _inspect(row, path, acquisition, seen):
    try:
        pages, info = parse_pdf(path)
    except Exception as error:
        return None, "候选 PDF 不可读（" + type(error).__name__ + "）"
    # 文件名中的 arXiv 编号或版本与首页明确冲突时，不能用于换版。
    expected = re.search(r"(?<!\d)(\d{4}\.\d{4,5}(?:v\d+)?)$", path.stem, re.I)
    if expected and info["version"].startswith("arXiv:"):
        actual = info["version"].split(":", 1)[1].lower()
        if expected[1].lower() not in (actual, actual.split("v")[0]):
            return None, "文件名中的 arXiv 编号或版本与 PDF 不一致"
    digest = info["sha256"]
    if acquisition.get("sha256", digest) != digest:
        raise ValueError("备选 PDF 的下载指纹与解析指纹不同")
    if digest in seen:
        return None, "相同 PDF 指纹，跳过重复版本"
    seen.add(digest)
    info.update(acquisition)
    info["checked_at"] = _now()
    if info["version"] == "local" and acquisition.get("url"):
        info["version"] = acquisition.get("location_version") or "unknown"
    other = {**row, "fulltext": info, "decision_trace": [], "citation_context": {"status": "not_checked"},
             "occurrences": [], "reference_match": {"status": "not_checked"}}
    locate_in_text(other, pages)
    return other, _problem(other)


def follow_up(pair, initial, folder, pdf_dir, downloader=None, *, max_versions=2):
    """保留原论文对，有限次检查其他版本，复查合引。返回最终证据、所在目录与扩读文本。"""
    if type(max_versions) is not int or not 0 <= max_versions <= 4:
        raise ValueError("备选版本上限须为 0 至 4 的整数")
    row = deepcopy(initial)
    folder = Path(folder)
    steps = row["decision_trace"]
    identity = {k: row[k] for k in ("target_work_id", "citing_work_id", "source_kind", "run_id") if k in row}
    for index, step in enumerate(steps, 1):
        step.update(identity, policy=POLICY, step=index, code="author_year_lookup")
    start = len(steps)
    contexts = []
    checked = 0
    original = initial["fulltext"]
    seen = {original.get("sha256")}
    hints = row.get("citation_relation") or {}

    def record(code, trigger, action, reason, result, **details):
        steps.append({**identity, "policy": POLICY, "step": len(steps) + 1, "code": code,
                      "trigger": trigger, "action": action, "reason": reason, "result": result,
                      "checked_at": _now(), "sha256": row["fulltext"].get("sha256"), **details})

    if original.get("attempts") or original.get("local_error"):
        record("acquisition", "本地全文缺失或不可读", "核对全文获取记录",
               "保留下载入口和失败原因", original.get("reason") or "已获取可解析的 PDF",
               attempts=original.get("attempts", []), local_error=original.get("local_error"))
    if hints.get("needs_version_check") or hints.get("possible_other_versions"):
        record("version_hint", "上游存在版本或年份疑点", "保留版本线索",
               "可能相关的论文 ID 尚未确认属于同一作品", "不据此合并论文，留待核对",
               possible_other_versions=hints.get("possible_other_versions") or [])

    if not row["occurrences"]:
        if original["status"] == "parsed":
            pages, boundary = _title_probe(row, folder)
            outcome = f"题名线索出现在第 {pages} 页" if pages else "未检出完整题名"
            if not boundary:
                outcome += "，无法确定参考文献边界"
            record("search_title", _problem(row), "按规范化完整题名补查",
                   "题名线索只能供人工复核，不能代替引文定位", outcome,
                   pages=pages, bibliography_boundary=boundary)
        alternatives = _alternatives(pair, original, Path(pdf_dir), downloader)
        for candidate, version in islice(alternatives, max_versions):
            checked += 1
            path, acquisition = _get_version(pair, candidate, version, downloader)
            name = candidate.name if isinstance(candidate, Path) else candidate
            other, outcome = (None, acquisition.get("reason")) if path is None else _inspect(
                row, path, acquisition, seen)
            better = other is not None and _rank(other) > _rank(row)
            record("switch_version" if better else "check_version", _problem(row),
                   "核查备选版本 " + name, "仅在可复核证据增加时切换版本",
                   outcome + ("，采用此版本" if better else "，保留原版本"),
                   candidate=name, candidate_sha256=other["fulltext"]["sha256"] if other else None,
                   attempts=acquisition.get("attempts", []))
            if better:
                row, folder = other, path.parent
                for existing in row["decision_trace"]:
                    steps.append({**existing, **identity, "policy": POLICY,
                                  "step": len(steps) + 1, "code": "author_year_lookup"})
                row["decision_trace"] = steps
                if row["occurrences"]:
                    break

    grouped = [h for h in row["occurrences"] if h["attribution_status"] == GROUPED]
    named = []
    if grouped:
        pages, actual = parse_pdf(folder / row["fulltext"]["local_file"])
        if actual["sha256"] != row["fulltext"]["sha256"]:
            raise ValueError("补查前 PDF 指纹发生变化")
        pair_key = short_id(row["target_work_id"]) + "-" + short_id(row["citing_work_id"])
        _, hits, _ = locate(pages, row["target_title"], pair_key, include_named=True)
        named = [hit for hit in hits if hit.get("named_mention")]
        if named:
            row["occurrences"].extend(named)
            row["citation_context"]["status"] = "not_checked"
            record("named_mentions", "原合引无法拆分", "查找正文中独立指名的完整句",
                   "按题名中的专名检索，排除文末条目与含正式引文的句子",
                   f"新增 {len(named)} 条待判读证据，保留原合引",
                   evidence_keys=[hit["evidence_key"] for hit in named])
        wide = {t["evidence_key"]: t for t in verify_source(row, folder, radius=EXPANDED_RADIUS)}
        for hit in grouped:
            key = hit["evidence_key"]
            after = wide[key]
            left = after["excerpt_offset"]
            right = len(after["context"]) - left - len(after["excerpt"])
            increase = max(0, left - BASE_RADIUS) + max(0, right - BASE_RADIUS)
            contexts.append({**after, **identity, "radius": EXPANDED_RADIUS,
                             "sha256": row["fulltext"]["sha256"], "added_chars": increase})
            record("expand_context", f"第 {after['page']} 页 {after['marker']} 为合引",
                   f"同页上下文从前后各 {BASE_RADIUS} 字符扩至 {EXPANDED_RADIUS} 字符",
                   "检查附近是否存在可单独归因的说明",
                   f"新增 {increase} 个字符，保留合引待复核状态",
                   evidence_key=key, page=after["page"], added_chars=increase)

    if not row["occurrences"]:
        stop = ("missing_fulltext", "reference_unmatched", "citation_not_located")[_rank(row)]
        if not max_versions:
            reason = "本轮未启用备选版本检查"
        else:
            reason = "已达备选版本上限" if checked >= max_versions else "没有更多可核查的备选版本"
        result = "证据不足，转人工复核"
    elif named:
        stop, reason, result = "named_review", "已找到独立指名的候选句", "逐句判读，合引仍待复核"
    elif grouped:
        stop, reason, result = "grouped_review", "已完成一次同页扩读，规则无法确认单独归因", "保留合引，转人工复核"
    else:
        stop, reason, result = "ready_for_classification", "已定位正文，无需继续查找版本", "等待引用性质判读"
    if hints.get("needs_version_check") or hints.get("possible_other_versions"):
        result += "，另需人工核对版本疑点"
    record("stop", _problem(row), "停止本轮规则补查", reason, result, stop_code=stop)
    row["followup"] = {"policy": POLICY, "stop_code": stop, "versions_checked": checked,
                       "initial_sha256": original.get("sha256"), "initial_status": original["status"],
                       "initial_local_file": original.get("local_file"), "initial_version": original.get("version"),
                       "initial_url": original.get("final_url") or original.get("url"),
                       "contexts_checked": len(contexts),
                       "steps_added": len(steps) - start, "max_versions": max_versions}
    return row, folder, contexts
