# 模块四后端

`build_report.py` 将模块三证据 JSONL 汇总为证据账本、覆盖统计和中文 HTML 报告。

```powershell
python handoff/module4/build_report.py `
  --input handoff/module3/citation_evidence.jsonl `
  --retrieval-input runs/dsh/<run_id>/result/05_citing_candidates.json `
  --output-dir report/<run_id>
```

按 [对照评测协议](../../evaluation/PROTOCOL.md) 评估冻结后的仲裁 JSONL：

```powershell
python evaluation/evaluate.py `
  --input evaluation/<run_id>/adjudicated.jsonl `
  --output-dir evaluation/<run_id>/results
```

评测输出 `evaluation.json`、`evaluation.md` 和 `evaluation.html`，分别保留机器可读指标及可浏览结果。报告逐条件列出状态混淆、标签 micro P/R/F1、未知保留与错误确定、定位准确、可用成本合计和错误案例。缺失成本的总数为 `null`，并附可统计案例数。无符合条件的样本时指标为 `null` 或零分母，不作跨样本推断。pilot 记录会被排除。

本地验证 pilot 时，把 `--input` 指向 `handoff/pilot/citation_context_pilot.json`。pilot 会显示在账本与报告中，并从正式覆盖统计中排除。

每行输入按 `target_work_id`、`citing_work_id` 表示一个论文对。支持并保留 `target_title`、`citing_title`、`citing_doi`、`citing_authors`、`author_overlap`、`fulltext`、`reference_match`、`citation_context` 和 `occurrences`。每个 occurrence 使用 `evidence_key`、`marker`、`locator`、`excerpt`、`attribution_status`、`labels`、`reason` 和可选 `source_url`。标签采用并行开发指南中的六种枚举值。缺少全文或未定位的论文对可以将 `occurrences` 设为空数组，模块四不会伪造证据片段。

`--retrieval-input` 接收 DSH 的 `05_citing_candidates.json`，统计 `candidates`、`important_scholar_citations` 的论文对并去重，再统计 `fulltext_handoff` 队列。省略该参数时，检索池和队列分母显示为未知，不从正文证据反推上游候选数。

输出文件为 `ledger.jsonl`、`coverage.json` 和 `report.html`。覆盖统计按不同的目标代表作—引用论文对计数。全文尝试、可读、参考文献匹配和正文定位分别以实际进入上一阶段的论文对为分母。同一对论文的多个 occurrence 在账本和报告中分别保留，但标签覆盖只计一次。`evidence_id` 由论文对和 `evidence_key` 确定性生成。

运行测试：

```powershell
python -B -m unittest tests.test_module4_reporting
python -B -m unittest discover -s tests
```
