# 模块四后端

`build_report.py` 将模块三证据 JSONL 汇总为证据账本、覆盖统计和中文 HTML 报告。

**从输入到结果。** 调研从 DeepSeek Harness（DSH）开始。按[项目启动说明](../../README.md#2-启动与复现)配置环境后，在 DSH 提示中给出学者姓名、机构或主页、研究重点与数量上限，也可以引用输入 JSON。检索结束时，DSH 返回 `run_id` 和产物路径。模块三从该运行的 `05_citing_candidates.json` 读取 `fulltext_handoff` 并核查原文。拿到模块三交付的证据 JSONL 后，运行下面的命令生成报告，再按本文“交互看板”一节打包并打开页面。当前 DSH Skill 的自动流程到检索交接为止。课程演示如需一次输入后直接获得报告和看板入口，还要在同一运行中串接模块三与模块四。

```powershell
python handoff/module4/build_report.py `
  --input handoff/module3/citation_evidence.jsonl `
  --selected-input runs/dsh/<run_id>/result/04_selected_works.json `
  --retrieval-input runs/dsh/<run_id>/result/05_citing_candidates.json `
  --ecosystem-input handoff/module3/ecosystem_evidence.jsonl `
  --output-dir report/<run_id>
```

`--selected-input` 可选，接收同一 DSH 运行的 `04_selected_works.json`，报告将呈现代表作的选篇理由。`coverage.json` 的 `provenance` 记录输入文件名、pilot 过滤规则、正式论文对数、代表作 ID 和全文检查日期；未提供的来源信息显示为未提供，不从其他字段推测。

`--ecosystem-input` 可选，接收模块三的生态影响 JSONL。每行支持 `target_work_id`、`resource_type`、`resource_url`、`external_user_or_project`、`connection_basis`、`evidence_excerpt`、`checked_at`、`allowed_conclusion`，并保留其他来源字段。可额外提供 `source_url` 或 `evidence_url` 作为证据来源链接。生态证据独立输出到 `ecosystem_evidence.jsonl`，自动生成的 `ecosystem_evidence_id` 基于完整记录稳定生成。`coverage.json` 中分别报告生态记录数和关联代表作数。没有生态输入时输出空 JSONL，不显示生态案例。

报告原样呈现证据支持的 `allowed_conclusion`，不会从下载量、星标等传播数据推断实际采用。

按 [对照评测协议](../../evaluation/PROTOCOL.md) 评估冻结后的仲裁 JSONL：

```powershell
python evaluation/evaluate.py `
  --input evaluation/<run_id>/adjudicated.jsonl `
  --output-dir evaluation/<run_id>/results
```

评测输出 `evaluation.json`、`evaluation.md` 和 `evaluation.html`，分别保留机器可读指标及可浏览结果。报告逐条件列出状态混淆、标签正确判断数/总数与准确率、标签 micro P/R/F1、未知保留与错误确定、定位准确、可用成本合计和错误案例。多标签按集合比较，标签顺序不构成差异。缺失成本的总数为 `null`，并附可统计案例数。无符合条件的样本时指标为 `null` 或零分母，不作跨样本推断。pilot 记录会被排除。

本地验证 pilot 时，把 `--input` 指向 `handoff/pilot/citation_context_pilot.json`。pilot 会显示在账本与报告中，并从正式覆盖统计中排除。

每行输入按 `target_work_id`、`citing_work_id` 表示一个论文对。支持并保留 `target_title`、`citing_title`、`citing_doi`、`citing_authors`、`author_overlap`、`fulltext`、`reference_match`、`citation_context` 和 `occurrences`。每个 occurrence 使用 `evidence_key`、`marker`、`locator`、`excerpt`、`attribution_status`、`labels`、`reason` 和可选 `source_url`。标签采用并行开发指南中的六种枚举值。缺少全文或未定位的论文对可以将 `occurrences` 设为空数组，模块四不会伪造证据片段。

`--retrieval-input` 接收 DSH 的 `05_citing_candidates.json`，统计 `candidates`、`important_scholar_citations` 的论文对并去重，再统计 `fulltext_handoff` 队列。省略该参数时，检索池和队列分母显示为未知，不从正文证据反推上游候选数。

输出文件为 `ledger.jsonl`、`coverage.json`、`report.html` 和 `ecosystem_evidence.jsonl`。覆盖统计按不同的目标代表作—引用论文对计数。全文尝试、可读、参考文献匹配和正文定位分别以实际进入上一阶段的论文对为分母。同一对论文的多个 occurrence 在账本和报告中分别保留，但标签覆盖只计一次。正文 `evidence_id` 由论文对和 `evidence_key` 确定性生成。

运行测试：

```powershell
python -B -m unittest tests.test_module4_reporting
python -B -m unittest discover -s tests
```

## 交互看板

看板以一篇代表作为中心，每个外围节点代表一篇引用候选。越靠近中心，正文核查优先级越高。可以在论文索引中按题名查找候选，也可以直接点图上的节点，查看同一篇论文的归因状态和对应证据。在同一运行中打包模块四输出与 DSH 候选文件，即可离线浏览。

页面控件使用本地的 Tabler 1.8.2。复制看板时请连同 `dashboard/vendor/` 一起复制。论文索引与关系图的联动参考了 [Connected Papers 的 DeepFruits 示例](https://www.connectedpapers.com/main/9397e7acd062245d37350f5c05faf56e9cfae0d6/DeepFruits:-A-Fruit-Detection-System-Using-Deep-Neural-Networks/graph) 和 [Litmaps 示例工作区](https://app.litmaps.com/seed/1987150718)。[Tabler 地图布局](https://preview.tabler.io/map-fullsize.html) · [本地许可证](../../dashboard/vendor/tabler/LICENSE)

```powershell
python dashboard/build_dashboard_data.py --data-dir report/<run_id> `
  --retrieval-input runs/dsh/<run_id>/result/05_citing_candidates.json
```

默认写入 `dashboard/data/dashboard-data.js`。随后直接用浏览器打开 `dashboard/index.html`（`file://` 即可，无需本地服务）。`--output` 可指定其他文件名，页面用 `?data=<相对路径>` 加载。

生成的数据文件属于运行产物，不提交到仓库。开发验证时先用 pilot 构建并打包到单独文件，再带参数打开页面：

```powershell
python handoff/module4/build_report.py `
  --input handoff/pilot/citation_context_pilot.json `
  --output-dir report/pilot-dev
python dashboard/build_dashboard_data.py `
  --data-dir report/pilot-dev `
  --pilot-retrieval-input handoff/pilot/openalex_retrieval.json `
  --output dashboard/data/pilot-dev-data.js
```

```text
dashboard/index.html?data=data/pilot-dev-data.js
```

两个打包参数对应不同来源。`--pilot-retrieval-input` 将整份检索数据标记为练习样例，包括仅在候选池出现的论文。省略检索输入时仍可浏览账本中已有的论文对，核查优先分显示为未知。星图包括预算之外的候选；正式覆盖数和分母以报告输出的 `coverage.json` 为准。

用开发包验收时可以沿着以下路径操作。

1. 打开星图，确认有 33 篇候选。先看核查状态分布，再筛选成组归因歧义，应该只剩 AgentGraph。
2. 点击 AgentGraph，核对账本中的证据编号 `E-2F2A7F6DC590`。正文第 2 页同时引用 [19]、[20]，参考文献第 13 页将 [20] 对应到目标代表作。该片段无法单独确认目标论文的方法被采用。
3. 关闭详情，恢复全部候选。打开其余任意一颗星，论文尚待正文核查。切到仅正式来源时，此开发包应显示零篇。
4. 查看覆盖统计，对照 `report/pilot-dev/coverage.json` 的正式论文对数和未知分母。正式运行中的外部影响记录可与 `ecosystem_evidence.jsonl` 核对。

打包脚本测试：

```powershell
python -B -m unittest tests.test_dashboard_data
```
