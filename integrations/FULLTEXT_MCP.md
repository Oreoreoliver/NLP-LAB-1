# 模块三与 DSH 的 MCP 接口

此增量包适用于 Stage 5.3 及已内置 scholar_profile_v2 的项目。默认启动入口在已有检索服务上注册 7 个正文工具。旧入口和旧补丁保持原有行为。项目根目录已有的依赖清单覆盖本阶段。

## 文件分工

| 文件 | 功能 |
| --- | --- |
| `integrations/fulltext_mcp.py` | 注册工具、约束参数，在后台线程执行文件读写和解析，支持联合服务与独立服务。 |
| `integrations/dsh_fulltext.patch.yml` | 沿用 nlp_lab 和 stdio 配置，启动新的联合入口。与旧补丁择一使用。 |
| `handoff/module3/mcp_review.py` | 以同一 run_id 管理论文对、快照和引用判读，校验 PDF 指纹和原文。 |
| `handoff/module3/downloader.py` | 仅发起网络请求时导入上游限速组件，离线工具可独立运行。 |
| `.dsh/skills/citation-fulltext-review/SKILL.md` | 定义正文核查、补查与提交判读的调用顺序。 |
| `tests/test_fulltext_mcp.py` | 在临时运行目录中测试真实 MCP stdio 通信、证据校验、异常处理及联合注册。 |

## 无密钥检查

以下命令在仓库根目录的 PowerShell 中运行。第一条检查联合入口，第二条只检查正文入口。第三条使用独立临时目录，不修改真实调研数据。

```powershell
.\.venv\Scripts\python.exe -B integrations/fulltext_mcp.py --check
.\.venv\Scripts\python.exe -B integrations/fulltext_mcp.py --standalone --check
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_fulltext_mcp.py -v
```

两条检查均应显示 Fulltext tools: 7/7。联合检查还会确认 resolve_identity 与 finish_scholar_retrieval 存在。测试在缺少内置 scholar_profile_v2 时会跳过联合注册检查。样例不产生真实 DSH 调研记录。仅执行 `--check` 不会向 DeepSeek 发送请求。

## 输入与存储

- 运行来自已有的分阶段检索，目录为 `runs/dsh/<run_id>/`。接受 32 位小写十六进制 run_id 和 complete、partial 两种上游状态。交接队列、身份和选篇沿用本轮 result 目录。
- 本地 PDF 目录为 `runs/dsh/<run_id>/pdf/`。优先按 W 编号命名，例如 `W2946824041.pdf`。该目录与命令行试跑目录独立。只有显式使用 download=true 才允许尝试公开来源。
- 服务只接收任务编号，不接收模型指定的任意文件路径。状态保存在 `module3_mcp/state.json`，归档的 PDF 直接保存在 `module3_mcp/`。同一轮交接文件变化后拒绝混用旧证据。
- 读取上下文后用返回的 SHA-256 和原文提交。每条提交需通过原有分类校验。完全相同的重试不重复计数，冲突提交拒绝覆盖。补查会使之前的读取失效，已有判读后不允许切换版本。
- finish_fulltext_review 将每次结果写入独立的 `module3_mcp/exports/<快照编号>/`，返回 export_dir 和 evidence_path。包含 citation_evidence.jsonl、decision_trace.jsonl、followup_contexts.jsonl、tool_calls.jsonl、summary.json 以及对应 PDF。调用日志记录本轮已成功完成的工具请求，不统计失败请求或模型 token。该日志不能单独证明调用者为某一模型。

## 工具

| 工具 | 工作 |
| --- | --- |
| list_fulltext_tasks | 默认按 `next_offset` 分页。常规调研使用 `adaptive=true, limit=30, offset=0`，每批完成后重复调用，直至 `tasks` 为空。各代表作的停止原因见 `progress`。 |
| fetch_fulltext | 读取本地 PDF 或按授权下载公开全文，归档后复用。 |
| locate_citation | 定位文末条目与正文引文，返回 evidence_key 和页码。 |
| review_citation | 在提交前有理由地发起一轮规则补查，可指定备选版本上限。 |
| read_citation_context | 校验证据与单页上下文，返回 excerpt、marker、sha256 及页码。 |
| record_citation_evidence | 校验逐字短引、标签、归因和版本。合引保持待复核。 |
| finish_fulltext_review | 导出快照并统计未处理、无命中、待复核及已接受项。 |

## 与现有系统联调

真实 DSH 运行需要已有的模型配置、网络与可用额度。在原项目命令中将 `--patch ./integrations/dsh.patch.yml` 换为 `--patch ./integrations/dsh_fulltext.patch.yml`，沿用原来的 NLP_MCP_PYTHON。不要同时加载两份补丁。检索和正文可以在同一个服务中依次完成。对已有 run_id 的核查应使用上游已收尾的真实运行。

模块四可从导出的 evidence_path 直接建报表。下例中的路径变量来自本轮输出。

```powershell
python -B -c "from pathlib import Path; import sys; from handoff.module4.build_report import build; build(Path(sys.argv[1]), Path(sys.argv[3]), dsh_run=Path(sys.argv[2]), with_dashboard=True, include_pdfs=True)" $evidencePath $runDir $reportDir
```

初始检索完成、正文核查完成、单条标签被接受是三个独立的状态。规则补查保留 rule_based_v1，调用者的理由标为 mcp_request。实际模型运行日志及费用需另存。
