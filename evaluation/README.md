# 对照评测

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
