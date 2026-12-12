# 对照评测

先用 `prepare.py freeze` 生成两份独立标注表，收齐后用 `prepare.py compare` 列出分歧并生成仲裁草稿。命令及填写示例见 [双人标注步骤](PROTOCOL.md#操作步骤)。

评分输入为仲裁完成的 `adjudicated.jsonl`。每行一个冻结样本，至少包含 `case_id`、`gold`，以及 `predictions.full`、`predictions.single_pass`、`predictions.no_evidence_followup`。

```powershell
python evaluation/evaluate.py `
  --input evaluation/<run_id>/adjudicated.jsonl `
  --output-dir evaluation/<run_id>/results
```

每个条件报告实际使用的模型版本、提示版本及对应案例数。结果同时写入 `evaluation.json`、`evaluation.md` 和 `evaluation.html`。输入文件中的 `source_kind: "pilot"` 或 `is_pilot: true` 案例会被排除。标签 micro 指标只使用 gold 和预测均标为 `usage_known: true` 的案例。缺失成本不计为零，所有分母为零的指标显示为 `null`。小样本结果只描述本批冻结案例。

验证命令：

```powershell
python -B -m unittest tests.test_evaluation
python -B -m unittest discover -s tests
```
