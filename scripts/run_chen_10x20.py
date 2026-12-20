"""Local launcher for a fresh 10 x 20 investigation. Uses the project's DSH and skills."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
import warnings
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
DSH = RUNS / "dsh"
JOBS = RUNS / "chen10x20"
CONFIG = ROOT / "examples" / "lu_chen_10x20.json"
VERSION = "0.2.2-rc.5"


def load(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def dump(p, v):
    q = p.with_suffix(".tmp")
    q.write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf-8")
    q.replace(p)


def redacted(s):
    for key in ("DEEPSEEK_API_KEY", "OPENALEX_API_KEY"):
        if os.getenv(key):
            s = s.replace(os.environ[key], "[redacted]")
    s = re.sub(r"(?i)(api[_-]?key=|bearer\s+|sk-)[\w.-]{12,}", r"\1[redacted]", s)
    return s


def render_prompt(input_config, run_id=None):
    name = "prompt_resume.txt" if run_id else "prompt_10x20.txt"
    template = (ROOT / "examples" / name).read_text(encoding="utf-8-sig").rstrip("\n")
    return template.replace("{input_config}", input_config).replace("{run_id}", run_id or "")


def dispatch_bin():
    node = shutil.which("node")
    if not node:
        raise SystemExit("Node.js not found")
    # Use the verified CLI version if available in the local npm cache.
    home = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "npm-cache" / "_npx"
    for pkg in sorted(home.glob("*/node_modules/@deepseek-ai/dsh/package.json")):
        m = load(pkg)
        if m.get("name") == "@deepseek-ai/dsh" and m.get("version") == VERSION:
            return [node, str(pkg.parent / "lib" / "bin.js")]
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise SystemExit("npm not found")
    return [npm, "exec", "--yes", "--package=@deepseek-ai/dsh@" + VERSION, "--", "dsh"]


def summary(run):
    a = {}
    if (run / "status.json").is_file():
        a["retrieval"] = load(run / "status.json").get("status")
    if (run / "author_progress.json").is_file():
        a["authors"] = load(run / "author_progress.json")
    if a.get("retrieval") == "paused":
        state = load(run / "status.json")
        a["pause"] = {k: state.get(k) for k in ("reason", "retry_at", "resume_tool")}
    b = run / "result"
    if (b / "04_selected_works.json").exists():
        a["selected"] = len(load(b / "04_selected_works.json").get("works", []))
    if (b / "05_citing_candidates.json").exists():
        groups = load(b / "05_citing_candidates.json")
        a["queued"] = sum(len(x.get("fulltext_handoff", [])) for x in groups)
    if (b / "08_citing_source_reads.json").exists():
        a["sources"] = len(load(b / "08_citing_source_reads.json"))
    f = run / "module3_mcp" / "state.json"
    if f.exists():
        items = load(f)["items"].values()
        a.update(
            located_tasks=sum(bool(x.get("located")) for x in items),
            judged=sum(len(x.get("submitted", {})) for x in items),
        )
    return a


def check_match(path, config):
    try:
        conf = load(path / "result" / "input.json")
        return all(
            conf.get(k) == config[k]
            for k in (
                "name",
                "representative_limit",
                "citation_limit",
                "min_citation_candidates",
                "hints",
            )
        ) and all(
            conf["citation_screening"].get(k) == v for k, v in config["citation_screening"].items()
        )
    except (OSError, KeyError, ValueError):
        return False


def refresh(folder, job):
    if not job.get("run_id"):
        runs = [
            p.name
            for p in DSH.glob("*")
            if re.fullmatch("[a-f0-9]{32}", p.name)
            and p.name not in job["existing"]
            and check_match(p, load(folder / "input.json"))
        ]
        if len(runs) == 1:
            job["run_id"] = runs[0]
    if job.get("run_id"):
        try:
            job["progress"] = summary(DSH / job["run_id"])
        except (OSError, ValueError, KeyError):
            pass
    job["updated"] = datetime.now().isoformat(timespec="seconds")
    dump(folder / "launch.json", job)


def status(folder, job):
    print("Job:", folder, flush=True)
    print(
        json.dumps(
            {k: v for k, v in job.items() if k not in ("existing",)}, ensure_ascii=False, indent=2
        ),
        flush=True,
    )
    if job.get("run_id"):
        print("Output:", DSH / job["run_id"], flush=True)


def main():
    os.chdir(ROOT)
    py = Path(sys.executable)
    if not py.exists():
        raise SystemExit("Python not found")
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--status",
        action="store_true",
        help="Show latest local job and progress, no network or model calls",
    )
    ap.add_argument(
        "--ask-key",
        action="store_true",
        help="Prompt for DeepSeek API key with input hidden, only for this process",
    )
    ap.add_argument(
        "--check",
        action="store_true",
        help="Check the 10x20 configuration and combined MCP without calling a model",
    )
    ap.add_argument("--resume", metavar="JOB")
    ap.add_argument("--print-prompt", action="store_true", help="Output the prompt without calling DSH")
    arg = ap.parse_args()
    if arg.print_prompt:
        print(render_prompt(CONFIG.relative_to(ROOT).as_posix()))
        return
    if arg.status:
        entries = sorted(JOBS.glob("*/launch.json"))
        if not entries:
            print("尚未启动")
            return
        f = entries[-1]
        x = load(f)
        if x.get("run_id"):
            x["progress"] = summary(DSH / x["run_id"])
        status(f.parent, x)
        diag = f.parent / ("diagnostics-" + str(x["attempt"]) + ".log")
        if (
            diag.is_file()
            and "MISSING_CREDENTIAL" in diag.read_text(encoding="utf8", errors="replace")
            and x["state"] == "incomplete"
        ):
            print("MISSING_CREDENTIAL: use --ask-key in your own terminal. No automatic retry.")
        return
    if arg.check:
        if arg.resume or arg.ask_key:
            raise SystemExit("Use --check alone")
        conf = load(CONFIG)
        expected = {"representative_limit": 10, "citation_limit": 20, "min_citation_candidates": 10}
        screen = {"pool_limit": 40, "discovery_limit": 200, "honor_verification_limit": 60}
        if (
            not all(conf.get(k) == v for k, v in expected.items())
            or conf.get("citation_screening") != screen
        ):
            raise SystemExit("Unexpected input limits")
        if not (ROOT / "integrations/dsh_fulltext.patch.yml").exists():
            raise SystemExit("Missing joint patch")
        print(
            "Lu Chen 10x20, 40/200 discovery, 60 URLs. Both skills, full handoff, report and dashboard."
        )
        subprocess.run(
            [str(py), "-X", "utf8", "-B", "integrations/fulltext_mcp.py", "--check"], check=True
        )
        print("DSH", VERSION, "is configured. This offline check does not test credentials.")
        return
    # DSH filters sensitive parent environment variables when spawning stdio MCP.
    sys.path.insert(0, str(ROOT))
    from integrations.configure_openalex import budget, file_key

    key = file_key()
    if key:
        if not budget(key):
            raise SystemExit("OpenAlex 额度用尽，保留原任务，待恢复后再继续。")
    elif os.environ.get("OPENALEX_API_KEY"):
        raise SystemExit(
            "DSH 会过滤终端密钥。先运行 .\\.venv\\Scripts\\python.exe integrations/configure_openalex.py --from-env"
        )
    else:
        print("警告：项目 .env 无 OpenAlex 密钥，本次将使用匿名额度。", flush=True)
    if arg.ask_key:
        if not sys.stdin.isatty():
            raise SystemExit("--ask-key requires an interactive terminal")
        from getpass import GetPassWarning, getpass

        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            try:
                secret = getpass("DeepSeek API Key (hidden, only for this run): ").strip()
            except GetPassWarning:
                raise SystemExit("Hidden input not available. Use an interactive terminal.") from None
        if not secret:
            raise SystemExit("No key supplied")
        os.environ["DEEPSEEK_API_KEY"] = secret
        del secret
    if arg.resume:
        if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{8}", arg.resume):
            raise SystemExit("Invalid job name")
        folder = JOBS / arg.resume
        job = load(folder / "launch.json")
        if not job.get("run_id") or job["state"] in ("running", "complete"):
            raise SystemExit("Cannot resume this job")
        cfg = load(folder / "input.json")
        if not re.fullmatch("[0-9a-f]{32}", job["run_id"]):
            raise SystemExit("Invalid run ID")
        if not check_match(DSH / job["run_id"], cfg):
            raise SystemExit("Wrong run")
    else:
        cfg = load(CONFIG)
        c = cfg["citation_screening"]
        if [
            cfg["representative_limit"],
            cfg["citation_limit"],
            cfg["min_citation_candidates"],
            c["pool_limit"],
            c["discovery_limit"],
            c["honor_verification_limit"],
        ] != [10, 20, 10, 40, 200, 60]:
            raise SystemExit("Unexpected run settings")
        if "honors_file" in c or "honor_announcements_file" in c:
            raise SystemExit("Unexpected evidence seed")
        folder = JOBS / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True, exist_ok=False)
        dump(folder / "input.json", cfg)
        job = {
            "existing": [p.name for p in DSH.glob("*") if p.is_dir()],
            "attempt": 0,
            "job": folder.name,
            "started": datetime.now().isoformat(timespec="seconds"),
        }
    env = os.environ.copy()
    env.update(
        NLP_MCP_PYTHON=str(py),
        NLP_RETRIEVAL_CACHE=str(folder / "cache"),
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    job.pop("error", None)
    job.update(state="starting", attempt=job["attempt"] + 1)
    attempt = job["attempt"]
    cmd = dispatch_bin() + [
        "headless",
        "--patch",
        "./integrations/dsh_fulltext.patch.yml",
        "--permission-mode",
        "workspace-write",
        "--json",
        "-",
    ]
    where = (folder / "input.json").relative_to(ROOT).as_posix()
    task = render_prompt(where, job.get("run_id") if arg.resume else None)
    (folder / f"task-{attempt}.txt").write_text(task, encoding="utf8")
    refresh(folder, job)
    print("Launch:", folder, flush=True)
    proc = subprocess.Popen(
        cmd, cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    job.update(state="running", pid=proc.pid)

    def pump(stream, name):
        with (folder / f"{name}-{attempt}.log").open("w", encoding="utf8") as file:
            for line in stream:
                message = redacted(line.decode("utf8", "replace"))
                file.write(message)
                file.flush()

    threads = [
        threading.Thread(target=pump, args=(stream, kind), daemon=True)
        for stream, kind in [(proc.stdout, "events"), (proc.stderr, "diagnostics")]
    ]
    for th in threads:
        th.start()
    proc.stdin.write(task.encode("utf8"))
    proc.stdin.close()
    try:
        last = None
        while proc.poll() is None:
            refresh(folder, job)
            label = (job.get("run_id"), json.dumps(job.get("progress", {}), ensure_ascii=False))
            if last != label:
                print(job["updated"], label[0] or "Starting DSH", label[1], flush=True)
                last = label
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                continue
        for th in threads:
            th.join(8)
        refresh(folder, job)
        job.update(state="incomplete", dsh_exit=proc.returncode)
        diag = folder / f"diagnostics-{attempt}.log"
        if diag.is_file() and "MISSING_CREDENTIAL" in diag.read_text(encoding="utf8", errors="replace"):
            job["error"] = "MISSING_CREDENTIAL: set DeepSeek API Key locally or run with --ask-key"
        if job.get("run_id"):
            run = DSH / job["run_id"]
            shots = sorted(
                (run / "module3_mcp" / "exports").glob("*/summary.json"), key=lambda p: p.stat().st_mtime
            )
            if shots:
                summary_path = shots[-1]
                snap = load(summary_path)
                job["snapshot"] = {
                    k: snap.get(k)
                    for k in (
                        "total_pairs",
                        "processed_pairs",
                        "unprocessed_pairs",
                        "pending_occurrences",
                        "accepted",
                        "needs_review",
                        "status",
                    )
                }
                report = run / "report"
                if (
                    not report.exists()
                    and snap.get("processed_pairs")
                    and not snap.get("unprocessed_pairs")
                    and not snap.get("pending_occurrences")
                ):
                    subprocess.run(
                        [
                            str(py),
                            "-X",
                            "utf8",
                            "-B",
                            "handoff/module4/build_report.py",
                            "--dsh-run",
                            str(run),
                            "--input",
                            str(summary_path.with_name("citation_evidence.jsonl")),
                            "--include-pdfs",
                            "--dashboard",
                            "--brief",
                            "--output-dir",
                            str(report),
                        ],
                        env=env,
                        check=True,
                    )
                if all(
                    (report / f).is_file()
                    for f in ("report.html", "dashboard/index.html", "coverage.json")
                ):
                    job["report"] = str(report)
                    if (
                        proc.returncode == 0
                        and snap.get("total_pairs")
                        and not snap.get("unprocessed_pairs")
                        and not snap.get("pending_occurrences")
                        and job["progress"].get("retrieval") == "complete"
                    ):
                        job["state"] = "complete"
    finally:
        if job["state"] == "running":
            job["state"] = "interrupted"
        refresh(folder, job)
        status(folder, job)
    if job["state"] != "complete":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
