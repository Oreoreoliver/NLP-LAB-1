# 对照评测

## DeepSeek Flash 四组对照

[首轮消融实验总结与逐项诊断](ablations/LGESQL-Flash-消融实验总结.md)

在本机项目根目录打开 PowerShell。使用桌面版 DSH 的命令行和凭据服务，模型为 JinmaoAPI 的 `DeepSeek-V4.1-Flash-1214`，各组推理等级均为 High。启动命令会下载所需公开 PDF 并产生模型费用。

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m evaluation.flash_experiment
```

同一命令可续跑，已完成批次直接复用。加 `--check` 仅检查路由配置与候选名单，加 `--score` 仅复算已完成结果。新一轮输出至 `runs/flash-lgesql-v2/report.html`。首轮归档存在且名单一致时复用冻结 PDF 和原有缺口。复算首轮请用 `--score --output-dir runs/flash-lgesql`。各目录保留名单、PDF、证据快照、工具调用、DSH 会话编号、原始回答、Token 和逐篇评分。命令行默认位置为 `D:\DSH\resources\runtime\cli\bin\dsh.cmd`，可用环境变量 `DSH_CLI` 指定。

实验复用本地 DSH 轮次 `b0898971337140cb8ebf9eb00b169ed5` 的 LGESQL 候选池和关系记录。固定检索与代表作选择，比较引用筛选、补查与判读。以 199 篇去重候选为共同起点，A、B、D 使用原交接名单的 51 篇，C 从按 OpenAlex ID 排序的候选中等额随机抽取 51 篇，种子为 42，重合 9 篇。

| 组 | 输入与工具 | 对照 |
| --- | --- | --- |
| A | 直接给出初始正文短引、标记、页码，每批单轮判读 | 单轮基线 |
| B | 调用 MCP 读取核验后的上下文，关闭补查 | 与 D 比较补查 |
| C | 随机名单，开放上下文与补查工具 | 与 D 比较筛选 |
| D | 优先名单，开放上下文与补查工具 | 完整核查流程 |

脚本先用模块三冻结初始版本和一次规则补查。初次仅取首个受支持来源，补查最多检查两个备选版本，并对合引扩读。复测时按批次给模型短编号，映射表存于批次文件，原文存于 raw。仅在有独立指名候选句或换版新证据时调用补查工具。A、B、D 按原始证据编号做配对，新增候选另计。无正文命中的论文保留在分母，跳过模型判读。Token 统计为成功批次的 DSH 步骤用量。自动指标核对指定页和证据格式，语义分类准确率需另行标注。

早期[定位器消融与本地小模型预实验](ablations/lu-chen-lgesql-b089-preflight/README.md)单独归档。

## 有人工仲裁时的评测

先用 `prepare.py freeze` 生成两份离线标注页，分别发给 A 和 B，并附上同级的 `sources/`（如有）。用两人导出的 JSONL 替换同名空白文件，再用 `prepare.py compare` 生成 `adjudicate.html`，复核后导出仲裁文件。命令及填写示例见 [双人标注步骤](PROTOCOL.md#操作步骤)。

评分入口为仲裁完成的 `adjudicated.jsonl`。使用 `--contexts` 冻结后，在同目录的 `model_runs/` 中分别保存三组原始运行日志。评分时自动按案例编号读取模型回答并核对共同输入，原始仲裁文件只读。字段见 [独立运行记录](PROTOCOL.md#独立运行记录)。旧版手工填写的 `predictions` 仍可单独评分。

```powershell
python evaluation/evaluate.py `
  --input evaluation/<run_id>/adjudicated.jsonl `
  --output-dir evaluation/<run_id>/results
```

每个条件报告实际使用的模型版本、提示版本及对应案例数。结果同时写入 `evaluation.json`、`evaluation.md` 和 `evaluation.html`。输入文件中的 `source_kind: "pilot"` 或 `is_pilot: true` 案例会被排除。标签 micro 指标只使用 gold 和预测均标为 `usage_known: true` 的案例。缺失成本不计为零，所有分母为零的指标显示为 `null`。小样本结果只描述本批冻结案例。

打开 `results/evaluation.html`，先比较三组的整例一致数和已知用途覆盖，再看微平均 F1。展开「样本与仲裁」检查四种情形的覆盖情况，点击分歧案例即可并排查看两人的原始判断、短引和定位，再核对仲裁理由。

「样本与仲裁」还列出仲裁短引的提交数、可按页核对数和匹配数。点击指定页未匹配的案例编号可回查原文。对应统计保存在 `evaluation.json` 的 `gold_pdf_quotes`，与三组模型的短引统计独立计算。

在「逐例对照」中展开一组比较，点击仅一方符合仲裁的案例编号，查看同一篇论文的三组判断和原文。括号内显示完整流程实际记录的补查次数。对应案例清单见 `evaluation.json` 中的 `paired_exact_match`。

点击“错误案例”下的编号，可对照仲裁与三组实际提交的短引。点“指定页未匹配”旁的编号可检查错页。匹配成功的短引可直接跳转到冻结 PDF 对应页，分享时保留冻结目录及 `sources/`。各字段填写方式和分母见 [评测协议](PROTOCOL.md#报告指标)。

验证命令：

```powershell
python -B -m unittest tests.test_evaluation
python -B -m unittest discover -s tests
```
