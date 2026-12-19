"""默认只检查本地证据。仅 --live 调用 DeepSeek。"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import sys

if __package__:
    from .classifier import check, request_model, validate_reply, verify_source
else:
    from classifier import check, request_model, validate_reply, verify_source

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "runs/module3/pilot/citation_evidence.jsonl"


def prepare(rows, pdf_dir):
    tasks = {}
    pairs = set()
    for row in rows:
        pair = (row["target_work_id"], row["citing_work_id"])
        check(pair not in pairs, "存在重复论文对")
        pairs.add(pair)
        if not row["occurrences"]:
            continue
        check(row["fulltext"]["status"] == "parsed", "未解析全文却出现引用片段")
        for task in verify_source(row, pdf_dir):
            key = task["evidence_key"]
            check(key not in tasks, "证据编号重复")
            tasks[key] = task
    return tasks


def classify_row(row, tasks, client, model, log):
    result = deepcopy(row)
    for index, hit in enumerate(result["occurrences"], 1):
        key = hit["evidence_key"]
        task = dict(tasks[key], evidence_key=f"E{index:02d}")
        event = {"evidence_key": key, "model_key": task["evidence_key"], "model": model, "page": task["page"],
                 "started_at": datetime.now(timezone.utc).isoformat()}
        try:
            response = request_model(client, model, task)
            event["response"] = response.model_dump(mode="json")
            check(response.choices and response.choices[0].finish_reason == "stop",
                  "模型输出不完整")
            hit.update(validate_reply(task, response.choices[0].message.content))
            event["status"] = hit["classification"]["status"]
        except (ValueError, TypeError, KeyError) as exc:
            event.update(status="invalid_response", error=type(exc).__name__)
        except Exception as exc:
            # 不打印 SDK 异常正文，防止将请求头和密钥写入日志。
            event.update(status="request_failed", error=type(exc).__name__,
                         http_status=getattr(exc, "status_code", None))
        if event["status"] in ("invalid_response", "request_failed"):
            hit.update(labels=[], attribution_status="pending_review",
                       reason="模型请求或回复校验失败，保留待核查。",
                       classification={"status": event["status"], "needs_followup": True})
        log.write(json.dumps(event, ensure_ascii=False) + "\n")
        log.flush()
        print(key, event["status"], hit["labels"])
        if event.get("http_status") in (401, 402, 403, 429):
            raise RuntimeError(f"接口返回 HTTP {event['http_status']}，已停止后续请求，请检查调用日志。")
    hits = result["occurrences"]
    if hits:
        status = "not_checked"
        if all(h["classification"]["status"] == "accepted" for h in hits):
            status = "reviewed"
        elif all(h["attribution_status"] == "grouped_attribution_ambiguous" for h in hits):
            status = "grouped_attribution_ambiguous"
        result["citation_context"]["status"] = status
    return result


def live_client():
    from dotenv import dotenv_values
    from openai import OpenAI
    key = os.getenv("DEEPSEEK_API_KEY") or dotenv_values(ROOT / ".env").get("DEEPSEEK_API_KEY")
    if not key and sys.stdin.isatty():
        key = getpass.getpass("输入 DeepSeek API Key（隐藏输入，仅本次使用）: ")
    check(key and key.strip(), "缺少 DEEPSEEK_API_KEY。去掉 --live 可离线核验。")
    return OpenAI(api_key=key.strip(), base_url="https://api.deepseek.com",
                  timeout=60.0, max_retries=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT)
    parser.add_argument("--pdf-dir", type=Path, default=ROOT / "handoff/pilot")
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--live", action="store_true", help="发送题名和引用附近的文本，按 API 用量计费")
    parser.add_argument("--max-calls", type=int, default=2, help="超过上限时整批停止，默认 2")
    args = parser.parse_args()
    check(args.input.is_file(), "找不到输入，请先运行 handoff/module3/main.py 或传入 --input")
    rows = [json.loads(line) for line in args.input.read_text(encoding="utf-8-sig").splitlines()
            if line.strip()]
    check(rows, "输入文件为空")
    tasks = prepare(rows, args.pdf_dir)
    for task in tasks.values():
        print(f"核验通过 第{task['page']}页 {task['marker']}  {task['evidence_key']}")
    print(f"共 {len(rows)} 对论文，{len(tasks)} 处引文，未定位 {sum(not r['occurrences'] for r in rows)} 对。")
    if not tasks:
        print("无可分类的正文证据，未调用 API。")
        return 0
    if args.live:
        check(len(tasks) <= args.max_calls, "超出 --max-calls 上限，未调用 API。")
        client = live_client()
    mode = "live" if args.live else "check"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out = ROOT / "runs/module3/classification" / f"{mode}-{stamp}"
    out.mkdir(parents=True)
    print("结果目录", out)
    with (out / "contexts.jsonl").open("x", encoding="utf8") as preview:
        for task in tasks.values():
            preview.write(json.dumps(task, ensure_ascii=False) + "\n")
    if not args.live:
        print("仅核对原文并生成 contexts.jsonl。未分类，API 调用次数为 0。")
        return 0
    errors = 0
    with client, (out / "calls.jsonl").open("x", encoding="utf8") as log, \
            (out / "citation_evidence.jsonl").open("x", encoding="utf8") as output:
        for row in rows:
            result = classify_row(row, tasks, client, args.model, log)
            output.write(json.dumps(result, ensure_ascii=False) + "\n")
            output.flush()
            errors += sum(h["classification"]["status"] in ("request_failed", "invalid_response")
                          for h in result["occurrences"])
    print(f"尝试调用 {len(tasks)} 次，失败或不合格 {errors} 次。请复核 calls.jsonl。")
    return 1 if errors else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as error:
        sys.exit(f"停止运行：{error}")
