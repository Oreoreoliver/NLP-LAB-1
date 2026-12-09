---
name: scholar-citation-retrieval
description: 核验目标学者身份和论文归属，筛选代表作，检索与排序后续引用候选，并给出可追溯的检索和补查记录。
---

# 学者引用调研

使用 `mcp__nlp_lab__run_scholar_retrieval` 执行身份核验、代表作筛选和后续引用检索。已有项目输入文件时传入 `input_config`。陈露老师的低线索示例是 `lu_chen_low_clues.json`。其他学者可传姓名、机构和公开主页。只传已知信息，稳定标识有歧义时请保留待核验状态。

尊重用户给出的 `representative_limit` 和 `citation_limit`。只有用户明确要求每篇达到一定候选数时，才使用 `min_citation_candidates`，并报告样本量不足或筛选门槛带来的范围变化。

工具返回运行状态、样本数和产物路径。查看已有运行时用 `mcp__nlp_lab__get_retrieval_summary`。汇报确认的学者、代表作篇数、后续引用候选数和任何待核验事项。需要说明补查时，以 `06_decisions.json` 中的触发条件、查询来源和结果为依据。有失败或待核验的运行，给出已有产物并说明缺少哪种证据。

本阶段交付引用候选、排序理由、版本链接和核验记录。把候选视为待全文核查材料，正文中的引用目的、方法采用或正面评价需要正文证据。
