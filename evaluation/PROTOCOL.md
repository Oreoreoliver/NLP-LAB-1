# 模块四对照评测协议

## 冻结样本

每个 `case_id` 对应一个目标代表作—引用论文对。样本清单固定论文 ID、所读版本、原始全文文件或 URL、页码/章节定位、两名标注者和仲裁后的结论。先冻结样本和原始材料，再运行三种条件。练习 pilot 不进入正式评测。

每名标注者独立保存一份 `annotations_<annotator>.jsonl`。查看分歧后，由成员记录 `adjudicated.jsonl`，保留两份原始标注、仲裁状态、仲裁理由及证据位置。评测指标只读取仲裁文件。

## 三种条件

- `full`：完整流程，允许模型依据中间证据追加检索、扩读或停止。
- `single_pass`：同一模型仅基于冻结的初始输入完成一次判断，不使用后续工具结果。
- `no_evidence_followup`：使用同一模型和初始材料，但关闭由中间证据触发的补查流程。

三种条件必须使用相同样本、初始上下文、模型版本和标签定义。记录每个案例的模型版本、提示版本、工具调用数、输入/输出 token 数；不可取得 token 数时保留 null。

## JSONL 记录

仲裁文件每行包含：

```json
{
  "case_id": "case-001",
  "target_work_id": "W-target",
  "citing_work_id": "W-citing",
  "gold": {
    "citation_context_status": "reviewed",
    "labels": ["method_adoption"],
    "usage_known": true,
    "locator_verified": true
  },
  "predictions": {
    "full": {
      "citation_context_status": "reviewed",
      "labels": ["method_adoption"],
      "usage_known": true,
      "locator_verified": true,
      "model_version": "",
      "prompt_version": "",
      "tool_calls": 0,
      "input_tokens": null,
      "output_tokens": null
    },
    "single_pass": {},
    "no_evidence_followup": {}
  }
}
```

`citation_context_status` 使用并行开发指南的枚举。`labels` 允许六种引用性质多标签。全文不可得或无法定位时，`usage_known` 应为 false，`labels` 应为空。成组引用归因不明时不得预测目标作品的方法采用或正面评价。

## 报告指标

- 每个条件报告纳入案例数、状态准确数/总数及各状态的混淆计数。
- 只在 gold 与预测都可判定用途的案例上计算引用标签 micro precision、recall 和 F1，并同时展示正确标签数与标签判断总数。
- 对 gold `usage_known=false` 的案例，报告保留未知数/总数及错误确定率。
- 定位判断以仲裁给出明确 `locator_verified` 布尔值的案例为分母。仲裁缺失或为 `null` 时排除该项，仲裁明确而预测缺失时计为错误。
- 报告工具调用、输入 token、输出 token 的总数与可统计案例数。缺失成本数据不当作 0。
- 展示错误案例的 `case_id` 与 gold/prediction 差异，不能仅给汇总分数。

样本量较小时只描述本批样本结果，不外推到其他学者或学科。
