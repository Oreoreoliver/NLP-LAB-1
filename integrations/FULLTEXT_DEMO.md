# 联合 MCP 离线验收

本例验证上游检索摘要、模块三全文工具、模块四调研报告和星图能否传递同一组证据。依赖合并后的检索模块、模块四、仓库内的 pilot 文件和 Stage 5.4 联合服务。沿用项目虚拟环境。

## 文件

| 文件 | 用途 |
| --- | --- |
| `integrations/fulltext_demo.py` | 在临时目录中按检索接口组织已有样例，经 stdio 调用联合服务，输出试跑证据和报告，检查统计、决策、PDF 页码链接与星图数据。 |
| `tests/test_fulltext_demo.py` | 覆盖完整回放、禁止覆盖目录、样例误计、决策丢失与 PDF 链接损坏。 |

## 复现

在仓库根目录运行下列命令。默认输出到 `runs/fulltext_demo/<时间>/`，也可用 `--output-dir` 指定尚不存在的目录。

```powershell
python -B integrations/fulltext_demo.py
python -B -m unittest discover -s tests -p test_fulltext_demo.py -v
```

上游 pilot 未带分阶段交接队列，脚本从已有检索结果和核查样例还原一对论文的 fulltext_handoff。子进程的运行目录仅指向临时目录。上游工具 get_retrieval_summary 读取该轮摘要，模块三的 7 个工具共执行 9 次。两处合引经过同页扩读后仍需人工复核，确认标签保持为空。

## 输出与判定

- `acceptance.json` 仅在验收通过时写入。预期共 10 次 MCP 调用，模型调用 0 次，PDF 匹配 2 处，待复核 2 处，确认 0 处，正式论文对 0 对。
- `session.json` 包含工具清单、调用顺序和模拟上游摘要。摘要中的文件路径来自临时目录，仅供识别来源。
- `module3/` 存放标记为 pilot 的论文对证据、PDF、补查上下文、决策、正文工具调用日志和摘要。各记录保留关联用的临时 run_id。
- `report/report.html` 和 `report/dashboard/index.html` 可本地打开。报告原文链接分别指向第 2、3 页，PDF 阅读器对页码锚点的支持可能有差异。星图自动检查覆盖入口和数据中的证据编号，页面交互由浏览器验证。
- 验收以仓库当前样例为基准。页码、引用数量或歧义状态变化时会停止回放。正式轮次应使用 `FULLTEXT_MCP.md` 中的联合服务和同轮检索结果。

## 统计边界

本例使用本地 PDF、合成的交接队列和脚本指定的保守判读。没有执行在线检索、DeepSeek 推理或 DSH 自主决策。调用日志仅记录工具请求。试跑的临时 run_id 不可用于继续正式检索，输出不得作为独立影响力案例或模型评测样本。

