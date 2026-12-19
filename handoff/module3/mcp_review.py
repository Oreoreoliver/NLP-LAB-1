"""把模块三任务绑定到一个已收尾的检索轮次。所有文件均写在本轮 module3_mcp 目录。"""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sqlite3
from uuid import uuid4

from .classifier import check, validate_reply, verify_source
from .fulltext_tools import FulltextTools
from .main import locate_in_text
from .pdf_parser import parse_pdf


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    pending = path.with_name(uuid4().hex + ".tmp")
    try:
        pending.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def lines(path, records):
    with path.open("w", encoding="utf-8") as stream:
        for row in records:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def checked_pdf(folder, info):
    name = info["local_file"]
    check(Path(name).name == name and name.lower().endswith(".pdf"), "PDF 文件名无效")
    path = (folder / name).resolve()
    check(path.parent == folder.resolve() and path.is_file(), "PDF 不在指定目录")
    check(sha256(path.read_bytes()).hexdigest() == info["sha256"], "PDF 指纹变化，停止核查")
    return path


class Review:
    """状态以论文对隔离。读上下文和提交都使用已归档的同一版 PDF。"""

    def __init__(self, run, download):
        self.run = run
        self.folder = run / "module3_mcp"
        self.state_file = self.folder / "state.json"
        result = run / "result"
        self.stage = load(run / "status.json")["status"]
        check(self.stage in ("complete", "partial"), "请先完成上游检索")
        queue = load(result / "05_citing_candidates.json")
        check(isinstance(queue, list) and all(
            isinstance(g, dict) and (isinstance(g.get("fulltext_handoff"), list)
                                     or g.get("status") == "query_failed") for g in queue),
            "需要分阶段检索生成的 fulltext_handoff")
        digest = sha256()
        for name in ("01_identity.json", "04_selected_works.json", "05_citing_candidates.json",
                     "11_citation_relations.json"):
            p = result / name
            if p.is_file():
                digest.update(name.encode())
                digest.update(p.read_bytes())
        scope = digest.hexdigest()
        self.state = (load(self.state_file) if self.state_file.exists() else
                      {"run_id": run.name, "scope": scope, "items": {}, "calls": []})
        check(self.state["run_id"] == run.name and self.state["scope"] == scope,
              "上游交接文件已变化，不能混用不同轮次的正文证据")
        self.items = self.state["items"]
        self.tools = FulltextTools(dsh_run=run, pdf_dir=run / "pdf", download=download,
                                   cache_dir=self.folder / "cache")
        self.folder.mkdir(exist_ok=True)

    def _archive(self, row, directory):
        info = row["fulltext"]
        if info["status"] != "parsed":
            return
        src = checked_pdf(directory, info)
        dest = self.folder / info["local_file"]
        if dest.exists() and sha256(dest.read_bytes()).hexdigest() != info["sha256"]:
            dest = self.folder / (info["sha256"] + ".pdf")
        if not dest.exists():
            shutil.copyfile(src, dest)
        info["local_file"] = dest.name
        checked_pdf(self.folder, info)

    def _item(self, task_id):
        check(task_id in self.tools._pairs, "任务不在本轮交接队列")
        return self.items.get(task_id)

    def _located(self, task_id):
        item = self._item(task_id)
        check(item and item["located"], "请先调用 locate_citation")
        return item

    def _next_batch(self, limit):
        # 只在固定交接顺序上计算进度，续跑时由已保存的逐处判读恢复批次。
        groups = {}
        for key, pair in self.tools._pairs.items():
            groups.setdefault(pair["target_work_id"], []).append(key)
        progress = []
        tasks = []
        for target, keys in groups.items():
            supported = low_yield = start = 0
            budget = min(len(keys), 100)
            reason = "queue_exhausted" if budget == len(keys) else "budget_exhausted"
            while start < budget:
                end = min(budget, start + (15 if start else 30))
                gained = 0
                for key in keys[start:end]:
                    item = self.items.get(key)
                    located = bool(item and item["located"])
                    hits = item["row"]["occurrences"] if located else []
                    if not located or len(item["submitted"]) < len(hits):
                        tasks.append({"task_id": key, "located": located,
                                      "submitted": len(item["submitted"]) if item else 0})
                    if any(hit.get("classification", {}).get("status") == "accepted" for hit in hits):
                        gained += 1
                supported += gained
                if tasks:
                    reason = "in_progress"
                    break
                start = end
                low_yield = low_yield + 1 if gained < 2 else 0
                if supported >= 30:
                    reason = "evidence_target"
                    break
                if low_yield >= 2:
                    reason = "low_yield"
                    break
            progress.append({"target_work_id": target, "queue_size": len(keys), "batch_end": end,
                             "supported_pairs": supported, "status": reason})
            if tasks:
                break
        return {"total": len(self.tools._pairs), "tasks": tasks[:limit], "progress": progress,
                "next_offset": None, "retrieval_status": self.stage}

    def tasks(self, offset, limit, adaptive=False):
        if adaptive:
            check(offset == 0, "自适应核查从已保存进度续跑，请使用 offset=0")
            return self._next_batch(limit)
        page = self.tools.list_fulltext_tasks(offset, limit)
        for task in page["tasks"]:
            item = self.items.get(task["task_id"])
            task["located"] = bool(item and item["located"])
            task["submitted"] = len(item["submitted"]) if item else 0
        return {**page, "retrieval_status": self.stage}

    def fetch(self, task_id):
        item = self._item(task_id)
        if not item or (not item["located"] and item["row"]["fulltext"]["status"] != "parsed"):
            row, directory = self.tools._read(task_id, locate=False)
            self._archive(row, directory)
            item = {"row": row, "located": False, "reads": {}, "submitted": {}, "expanded": []}
            self.items[task_id] = item
        info = item["row"]["fulltext"]
        if info["status"] == "parsed":
            checked_pdf(self.folder, info)
        return {"task_id": task_id, "fulltext": info}

    def locate(self, task_id, compact=False):
        self.fetch(task_id)
        item = self.items[task_id]
        row = item["row"]
        if not item["located"]:
            if row["fulltext"]["status"] == "parsed":
                pages, actual = parse_pdf(checked_pdf(self.folder, row["fulltext"]))
                check(actual["sha256"] == row["fulltext"]["sha256"], "PDF 指纹不符")
                locate_in_text(row, pages)
            item["located"] = True
        result = {"task_id": task_id, "citation_context": row["citation_context"],
                  "occurrences": [{k: hit[k] for k in ("evidence_key", "marker", "locator", "attribution_status")}
                                  for hit in row["occurrences"]]}
        if compact:
            for index, hit in enumerate(result["occurrences"], 1):
                hit["evidence_key"] = f"E{index:02d}"
            for field in ("fulltext", "reference_match"):
                result[field] = {k: v for k, v in row[field].items()
                                 if k in ("status", "reason", "marker", "locator", "version")}
            return result
        return {**result, "fulltext": row["fulltext"], "reference_match": row["reference_match"],
                "citation_relation": row.get("citation_relation")}

    def review(self, task_id, reason, max_versions, compact=False):
        from .decision_trace import follow_up
        item = self._located(task_id)
        check(not item["submitted"], "已提交判读，禁止换版覆盖")
        row = item["row"]
        check("followup" not in row, "已执行补查，请调用 locate_citation 查看当前证据")
        if row["fulltext"]["status"] == "parsed":
            checked_pdf(self.folder, row["fulltext"])
        row, directory, expanded = follow_up(self.tools._pairs[task_id], row, self.folder,
                                             self.tools.pdf_dir, self.tools._downloader,
                                             max_versions=max_versions)
        self._archive(row, directory)
        item.update(row=row, expanded=expanded, reads={})
        row["decision_trace"].append({
            "policy": "mcp_request", "run_id": self.run.name, "trigger": "调用方请求证据补查",
            "action": "review_citation", "reason": reason, "result": row["followup"]["stop_code"],
            "checked_at": now()})
        result = self.locate(task_id, compact)
        if compact:
            return {**result, "followup": {"stop_code": row["followup"]["stop_code"]}}
        return {**result, "followup": row["followup"], "decision_trace": row["decision_trace"]}

    def _resolve_key(self, item, evidence_key):
        for index, hit in enumerate(item["row"]["occurrences"], 1):
            if evidence_key in (f"E{index:02d}", hit["evidence_key"]):
                return hit["evidence_key"]
        raise ValueError("证据编号不属于该论文对")

    def _context(self, item, evidence_key, radius):
        row = item["row"]
        checked_pdf(self.folder, row["fulltext"])
        verified = verify_source(row, self.folder, radius=radius)
        return next(t for t in verified if t["evidence_key"] == evidence_key)

    def read(self, task_id, evidence_key, radius):
        item = self._located(task_id)
        key = self._resolve_key(item, evidence_key)
        context = self._context(item, key, radius)
        digest = item["row"]["fulltext"]["sha256"]
        item["reads"][key] = digest
        return {"task_id": task_id, "sha256": digest, "radius": radius, **context, "evidence_key": evidence_key}

    def record(self, task_id, evidence_key, expected_sha256, quote, attribution, labels, reason, needs_followup,
               group_labels=None):
        item = self._located(task_id)
        submitted_key = evidence_key
        evidence_key = self._resolve_key(item, evidence_key)
        check(item["reads"].get(evidence_key) == expected_sha256, "请先读取当前版本的引文上下文并核对指纹")
        row = item["row"]
        check(row["fulltext"].get("sha256") == expected_sha256, "版本已变化")
        context = self._context(item, evidence_key, 280)
        reply = dict(evidence_key=evidence_key, quote=quote, attribution=attribution, labels=labels,
                     reason=reason, needs_followup=needs_followup)
        if group_labels:
            reply["group_labels"] = group_labels
        answer = validate_reply(context, json.dumps(reply, ensure_ascii=False))
        old = item["submitted"].get(evidence_key)
        check(old is None or old == reply, "同一证据已有不同判读，禁止覆盖")
        hit = next(h for h in row["occurrences"] if h["evidence_key"] == evidence_key)
        hit.update(answer)
        item["submitted"][evidence_key] = reply
        if all(h.get("classification", {}).get("status") == "accepted" for h in row["occurrences"]):
            row["citation_context"]["status"] = "reviewed"
        return {"task_id": task_id, "evidence_key": submitted_key, "labels": answer["labels"],
                "status": answer["classification"]["status"], "duplicate": old is not None}

    def finish(self, reason):
        rows = []
        pending = accepted = manual = no_hits = 0
        for key in self.tools._pairs:
            item = self.items.get(key)
            if not item or not item["located"]:
                continue
            row = deepcopy(item["row"])
            if row["fulltext"]["status"] == "parsed":
                checked_pdf(self.folder, row["fulltext"])
            no_hits += int(not row["occurrences"])
            for hit in row["occurrences"]:
                status = hit.get("classification", {}).get("status")
                pending += int(status is None)
                accepted += int(status == "accepted")
                manual += int(status == "needs_review")
            rows.append(row)
        total = len(self.tools._pairs)
        summary = {"run_id": self.run.name, "reason": reason, "total_pairs": total,
                   "processed_pairs": len(rows), "unprocessed_pairs": total - len(rows),
                   "pairs_without_hits": no_hits, "pending_occurrences": pending,
                   "accepted": accepted, "needs_review": manual, "retrieval_status": self.stage,
                   "status": "partial" if len(rows) < total or pending or self.stage != "complete"
                             else "review_needed" if manual or no_hits else "complete"}
        for row in rows:
            row["decision_trace"].append({
                "run_id": self.run.name, "policy": "mcp_request", "trigger": "本轮核查收尾",
                "action": "finish_fulltext_review", "reason": reason, "result": summary["status"],
                "checked_at": now()})
        # 每次导出独立快照。未访问的论文对只计入缺口，不伪造证据记录。
        export = self.folder / "exports" / uuid4().hex
        export.mkdir(parents=True)
        for row in rows:
            info = row["fulltext"]
            if info["status"] == "parsed":
                path = checked_pdf(self.folder, info)
                if not (export / path.name).exists():
                    shutil.copyfile(path, export / path.name)
                checked_pdf(export, info)
        lines(export / "citation_evidence.jsonl", rows)
        lines(export / "decision_trace.jsonl", ({**step, "run_id": self.run.name,
              "target_work_id": row["target_work_id"], "citing_work_id": row["citing_work_id"]}
              for row in rows for step in row["decision_trace"]))
        lines(export / "followup_contexts.jsonl", (c for i in self.items.values() for c in i["expanded"]))
        lines(export / "tool_calls.jsonl", self.state["calls"])
        save(export / "summary.json", summary)
        return {**summary, "export_dir": str(export), "evidence_path": str(export / "citation_evidence.jsonl")}


def dispatch(runs, run_id, operation, *, download=False, **kwargs):
    """只允许固定工具和本轮文件。串行化同一 run_id 的并发调用。"""
    check(re.fullmatch(r"[0-9a-f]{32}", run_id), "run_id 必须来自上游检索")
    check(operation in {"tasks", "fetch", "locate", "read", "review", "record", "finish"}, "未知操作")
    if "reason" in kwargs:
        check(kwargs["reason"].strip() and len(kwargs["reason"]) <= 500, "理由须为 1 至 500 字符")
    root = Path(runs).resolve()
    run = (root / run_id).resolve()
    check(run.parent == root and run.name == run_id and (run / "status.json").is_file(), "检索运行不存在")
    for name in ("result", "pdf", "module3_mcp"):
        check((run / name).resolve().parent == run, "运行目录越界")
    lock = sqlite3.connect(run / "stages.sqlite3", timeout=120)
    try:
        lock.execute("BEGIN IMMEDIATE")
        review = Review(run, download)
        review.state["calls"].append({"run_id": run_id, "at": now(), "operation": operation,
                                      "download": download, "arguments": kwargs})
        result = getattr(review, operation)(**kwargs)
        save(review.state_file, review.state)
        return {"run_id": run_id, **result}
    finally:
        lock.close()

