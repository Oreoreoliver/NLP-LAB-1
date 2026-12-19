"""按论文对查询全文、引用位置及已复核上下文，不调用分类模型。"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from handoff.module3.classifier import verify_source
from handoff.module3.input_loader import find_pdf, load_pairs, short_id
from handoff.module3.main import PILOT, ROOT, load_fulltext, locate_in_text, pilot_scholar_id


def task_key(pair):
    return short_id(pair["target_work_id"]) + "-" + short_id(pair["citing_work_id"])


def _acquire(pair, pdf_dir, scholar_id, pilot, downloader=None):
    """本地优先，返回证据、页文本和实际 PDF 所在目录。下载不会改写用户提供的 PDF。"""
    row, pages = load_fulltext(pair, pdf_dir, scholar_id, pilot)
    local = row["fulltext"]
    if local["status"] == "parsed":
        local["source"] = "local"
        path = find_pdf(pair, pdf_dir)
        return row, pages, path.parent if path else pdf_dir
    if downloader is None:
        return row, pages, pdf_dir

    path, acquisition = downloader.fetch(pair)
    if path is None:
        if local["status"] == "unreadable":
            acquisition["reason"] = local["reason"] + "；" + acquisition["reason"]
        local.update(acquisition)
        return row, pages, pdf_dir

    downloaded, downloaded_pages = load_fulltext(pair, path.parent, scholar_id, pilot)
    info = downloaded["fulltext"]
    if info.get("sha256") != acquisition["sha256"]:
        local.update(source="unavailable", reason="缓存 PDF 在解析时变化或不可读",
                     attempts=acquisition["attempts"])
        return row, pages, pdf_dir
    info.update(acquisition)
    if info["version"] == "local":
        info["version"] = info.get("location_version") or "unknown"
    if local["status"] == "unreadable":
        info["local_error"] = local["reason"]
    return downloaded, downloaded_pages, path.parent


def analyze_pair(pair, pdf_dir, scholar_id, pilot, downloader=None):
    """兼容 Stage 5.1 的批处理和已有调用方。"""
    row, pages, directory = _acquire(pair, pdf_dir, scholar_id, pilot, downloader)
    return locate_in_text(row, pages), directory


class FulltextTools:
    """每个实例对应一份检索队列。工具调用只接受该队列中的任务编号。"""

    def __init__(self, input_path=None, *, dsh_run=None, pdf_dir=None, scholar_id=None,
                 download=False, cache_dir=None):
        if dsh_run is not None and (input_path is not None or scholar_id is not None):
            raise ValueError("DSH 模式使用同轮队列与学者身份，不接受其他输入或学者 ID")
        self.run_id = None
        if dsh_run is not None:
            run = Path(dsh_run).resolve()
            self.run_id = run.name
            result = run / "result"
            input_path = result / "05_citing_candidates.json"
            identity = json.loads((result / "01_identity.json").read_text(encoding="utf-8-sig"))
            scholar_id = identity["identity"].get("openalex_id")
        self.source_path = Path(input_path or PILOT).resolve()
        self.pilot = self.source_path == PILOT.resolve()
        self.scholar_id = scholar_id or (pilot_scholar_id() if self.pilot else None)
        self.pdf_dir = Path(pdf_dir or self.source_path.parent).resolve()
        self._pairs = {task_key(p): p for p in load_pairs(self.source_path)}
        self._fingerprints = {}
        self._downloader = None
        if download:
            from handoff.module3.downloader import PdfDownloader
            self._downloader = PdfDownloader(cache_dir or ROOT / "runs/cache/module3")

    def list_fulltext_tasks(self, offset=0, limit=20):
        """只读交接数据，分页返回任务。列队列时不下载、不解析 PDF。"""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("offset 须为非负整数，limit 须为 1 到 100 的整数")
        tasks = []
        for key in list(self._pairs)[offset:offset + limit]:
            pair = self._pairs[key]
            relation = pair.get("citation_relation") or {}
            tasks.append({
                "task_id": key, "target_title": pair["target_title"],
                "citing_title": pair["paper"].get("title"),
                "needs_version_check": relation.get("needs_version_check"),
                "target_author_present": relation.get("target_author_present"),
                "original_coauthor_present": relation.get("original_coauthor_present"),
            })
        end = offset + len(tasks)
        return {"run_id": self.run_id, "pilot": self.pilot, "total": len(self._pairs),
                "next_offset": end if end < len(self._pairs) else None, "tasks": tasks}

    def _read(self, task_id, *, locate):
        if task_id not in self._pairs:
            raise ValueError("任务编号不在本轮全文核查队列中")
        pair = self._pairs[task_id]
        row, pages, folder = _acquire(pair, self.pdf_dir, self.scholar_id,
                                      self.pilot, self._downloader)
        if self.run_id:
            row["run_id"] = self.run_id
        # 同一篇引用论文可能涉及多篇代表作，复用的文件必须一致。
        digest = row["fulltext"].get("sha256")
        if digest:
            previous = self._fingerprints.setdefault(row["citing_work_id"], digest)
            if previous != digest:
                raise ValueError("同一轮中的 PDF 指纹发生变化，请先核实版本并重新创建工具实例")
        if locate:
            locate_in_text(row, pages)
        return row, folder

    def fetch_fulltext(self, task_id):
        """检查本地文件或按配置下载。只返回元数据，不把整篇论文放进结果。"""
        row, _ = self._read(task_id, locate=False)
        return {"task_id": task_id, "run_id": self.run_id, "source_kind": row["source_kind"],
                "fulltext": row["fulltext"]}

    def locate_citation(self, task_id):
        """返回与批处理证据相同的结构，包括未匹配、未定位或缺全文的记录。"""
        row, _ = self._read(task_id, locate=True)
        return {"task_id": task_id, **deepcopy(row)}

    def read_citation_context(self, task_id, evidence_key, *, radius=280, expected_sha256=None):
        """对指定片段重读 PDF，校验指纹、原文和页内位置，返回本页上下文。"""
        if type(radius) is not int or not 0 <= radius <= 2000:
            raise ValueError("上下文半径须为 0 到 2000 的整数")
        if not evidence_key or not evidence_key.startswith(task_id + "-"):
            raise ValueError("证据编号与任务不匹配")
        row, folder = self._read(task_id, locate=True)
        info = row["fulltext"]
        if info["status"] != "parsed":
            raise ValueError(info.get("reason") or "全文不可读")
        if expected_sha256 is not None and info["sha256"] != expected_sha256:
            raise ValueError("PDF 指纹与指定证据版本不符")
        if not any(h["evidence_key"] == evidence_key for h in row["occurrences"]):
            raise ValueError("该论文对没有指定的证据编号")
        verified = verify_source(row, folder, radius=radius)
        hit = next(item for item in verified if item["evidence_key"] == evidence_key)
        return {"task_id": task_id, "run_id": self.run_id, "source_kind": row["source_kind"],
                "sha256": info["sha256"], "radius": radius, **hit}

    def _review(self, task_id, max_versions):
        from handoff.module3.decision_trace import follow_up
        if type(max_versions) is not int or not 0 <= max_versions <= 4:
            raise ValueError("备选版本上限须为 0 至 4 的整数")
        row, folder = self._read(task_id, locate=True)
        return follow_up(self._pairs[task_id], row, folder, self.pdf_dir,
                         self._downloader, max_versions=max_versions)

    def review_citation(self, task_id, *, max_versions=2):
        """补查单对论文，返回决策和扩读文本。原有四个接口仍读取初始材料。"""
        row, _, contexts = self._review(task_id, max_versions)
        return {"task_id": task_id, "evidence": row, "followup_contexts": contexts}

    def iter_reviews(self, *, max_versions=2):
        """批处理入口，同时返回选定版本所在目录，便于归档。"""
        for task_id in self._pairs:
            yield self._review(task_id, max_versions)

    def iter_evidence(self):
        """供 pipeline 逐对复制 PDF，路径仅在本地批处理中使用。"""
        for task_id in self._pairs:
            yield self._read(task_id, locate=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("list", "fetch", "locate", "context", "review"))
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--input", type=Path)
    source.add_argument("--dsh-run", type=Path)
    parser.add_argument("--pdf-dir", type=Path)
    parser.add_argument("--scholar-id")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--task-id", help="list 返回的 task_id")
    parser.add_argument("--evidence-key", help="locate 返回的 evidence_key")
    parser.add_argument("--radius", type=int, default=280)
    parser.add_argument("--expected-sha256", help="限定引用证据所用 PDF 的指纹")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--max-versions", type=int, choices=range(5), default=2,
                        help="review 额外检查的候选版本数，默认 2")
    args = parser.parse_args()
    if args.action != "list" and not args.task_id:
        parser.error("该操作需要 --task-id")
    if args.action == "context" and not args.evidence_key:
        parser.error("读取原文需要 --evidence-key")
    try:
        tools = FulltextTools(args.input, dsh_run=args.dsh_run, pdf_dir=args.pdf_dir,
                              scholar_id=args.scholar_id, download=args.download, cache_dir=args.cache_dir)
        if args.action == "list":
            result = tools.list_fulltext_tasks(args.offset, args.limit)
        elif args.action == "fetch":
            result = tools.fetch_fulltext(args.task_id)
        elif args.action == "review":
            result = tools.review_citation(args.task_id, max_versions=args.max_versions)
        elif args.action == "locate":
            result = tools.locate_citation(args.task_id)
        else:
            result = tools.read_citation_context(args.task_id, args.evidence_key, radius=args.radius,
                                                 expected_sha256=args.expected_sha256)
    except (ValueError, OSError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
