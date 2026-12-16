# 模块三 · 论文之外的影响调查

## 文件和输入

| 文件 | 作用 |
| --- | --- |
| `ecosystem.py` | 从已验收的正文试跑读取论文对，核对项目、链接和检索记录，将收录证据送入模块四。正式选篇模式仅生成调查清单。 |
| `ecosystem_leads_pilot.jsonl` | 记录从后续论文追到的项目及模型，包括来源、短引、核查日期和缺少的归因证据。 |
| `tests/test_ecosystem.py` | 覆盖去重、字段错误、轮次隔离、候选归属、输出保护及新建试跑后的报告联调。 |
| `../module4/ecosystem_pilot.jsonl` | 项目已有的两条社区清单记录。仅作只读输入，沿用原始检查日期。 |

## 复现

```powershell
python -B handoff/module3/ecosystem.py
python -B -m unittest discover -s handoff/module3/tests -p test_ecosystem.py -v
```

默认按验收文件修改时间读取最近一轮 `runs/fulltext_demo/` 结果，重新运行 5.5 的证据检查。可通过 `--demo-dir` 指定其他已验收目录。输出保存在新的 `runs/ecosystem/<时间>/`，支持通过 `--output-dir` 另行指定不存在的目录。当前脚本无网络请求，也不调用大模型。

## 数据口径

- `ecosystem_evidence.jsonl` 保存两条社区收录记录。GitHub 以仓库所有者和仓库名去重。遇到同项目不同来源或关联依据时停止，避免静默丢弃信息。结论限定为题名被清单收录。
- `ecosystem_leads.jsonl` 单独保存需核实的项目。后续论文的 OpenAlex 编号与题名需匹配原始候选或预算外结果。预算外候选仍保留原有状态，不会被加入全文交接队列。
- `research_queue.html` 提供论文、仓库、模型和数据集的调查入口，以及待查项目的直接来源。打开外链需要网络。检索链接只用于发现材料。
- `report/` 使用模块四的 `build` 重新生成，保留引文和 PDF。只有收录样例传给 `ecosystem_input`，两条均带有 `source_kind=pilot`。报告中的 `ecosystem_evidence_id` 由模块四生成。待核查线索不进入报告和星图。
- `acceptance.json` 记录来源轮次、收录数、待查线索数、正式计数及 PDF 匹配数。离线检查覆盖记录字段、关联关系和报告数据，无法验证外部页面是否仍可访问。

## DDPT 线索

[目标论文](https://aclanthology.org/C18-1107/)在[后续论文第 2 页](https://aclanthology.org/2022.coling-1.21.pdf#page=2)与多项工作一同列举。[ConvLab-3 的说明](https://github.com/ConvLab/ConvLab-3/blob/master/convlab/policy/vtrace_DPT/README.md)介绍了后续论文的 DDPT，并指向[预训练模型](https://huggingface.co/ConvLab/ddpt-policy-sgd)。记录以 2026-12-16 检查时的公开页面为准，项目分支内容可能改变。这组材料可以定位后续工作的实现，仍缺少将实现归因于目标论文的直接证据。

## 正式选篇与对接

`--dsh-run` 接收以 32 位小写十六进制编号命名且状态为 complete 或 partial 的检索目录。程序读取 `result/04_selected_works.json` 的 works 数组，用 openalex_id、title 生成独立的调查页和 `selection.json`。此模式不导入试跑数据，不生成正式案例。

正式案例应保留同轮 run_id、目标论文编号、资源类型、资源链接、外部使用者或项目、归因依据、来源链接、原文短引、核查日期和结论。由后续论文建立关联时，模块四的 related_evidence_id 要使用同一代表作下已确认的正文证据编号。仅有合引、仓库星标、文献清单或主题相似时，不能据此确认第三方采用了某种方法或复用了代码。

