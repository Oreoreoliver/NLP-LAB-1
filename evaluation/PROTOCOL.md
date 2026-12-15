# 模块四对照评测协议

## 冻结样本

每个 `case_id` 对应一个目标代表作—引用论文对。样本清单固定论文 ID、所读版本、原始全文文件或 URL、页码/章节定位、两名标注者和仲裁后的结论。先冻结样本和原始材料，再运行三种条件。练习 pilot 不进入正式评测。

每名标注者独立保存一份 `annotations_<annotator>.jsonl`。查看分歧后，由成员记录 `adjudicated.jsonl`，保留两份原始标注、仲裁状态、仲裁理由及证据位置。评测指标只读取仲裁文件。

### 操作步骤

1. 在运行三组对照前选定样本，覆盖可定位、合引歧义、仅背景或局限、全文不可得四种情况。将选中的完整账本行另存为同一报告目录下的 `sample.jsonl`。如使用全部论文对，可直接指定 `ledger.jsonl`。有本地 PDF 时构建报告需带 `--include-pdfs`。将各案例的共同输入保存到 `contexts.jsonl`，格式见下方“独立运行记录”。

   ```powershell
   python evaluation/prepare.py freeze --ledger report/<run_id>/sample.jsonl --contexts contexts.jsonl --output-dir evaluation/<run_id>
   ```

   若使用模块三 `classify.py` 导出的逐片段文件，将上方的 `--contexts contexts.jsonl` 替换为 `--module3-contexts runs/module3/classification/<批次>/contexts.jsonl`。程序按账本的证据键、短引和 PDF 页码核对片段，按论文对汇总共同输入。无片段的论文对保留空数组。共同输入包含题名、版本、标签定义、全文获取状态、引用标记、页码、短引和上下文。

2. A 拿 `annotate_A.html`，B 拿 `annotate_B.html`。如有 `sources/`，给两人各附一份，解压后保持它和页面同级。两人分别用浏览器打开自己的页面，点击「冻结 PDF」查看同一版本。填写引用用途、短引和位置，页码填 PDF 从 1 开始的页序，非数字位置按章节记录。完成后点「导出结果」，将下载的 `annotations_A.jsonl` 和 `annotations_B.jsonl` 放回冻结目录，替换同名空白模板。浏览器暂存的草稿只在本机可用。

   手工标注时也可以从各自的页面打开原文，填写配套的空白 JSONL。`cases.jsonl` 由评测组织者保留，其中的 `fulltext_status` 用于核算样本覆盖情况。两份独立标注页只展示论文信息与来源。下面是一行虚构标注。

   ```json
   {"case_id":"W1-W2","citation_context_status":"reviewed","labels":["resource_reuse"],"usage_known":true,"locator_verified":true,"evidence":[{"locator":{"page":3},"excerpt":"We evaluate on the dataset released in [8]."}]}
   ```

   `reviewed` 和 `grouped_attribution_ambiguous` 都要保留原文短引与位置。合引无法归因时，`labels` 填 `[]`，`usage_known` 填 `false`。没取得全文时填 `not_checked`，证据数组为空，无法核验的定位判断填 `null`。

3. 收齐两份文件后，在冻结目录里比较标注。两份文件的行序可以不同。

   ```powershell
   python evaluation/prepare.py compare --dir evaluation/<run_id>
   ```

4. 打开 `adjudicate.html`，对照 A、B 的标注。双方一致时页面会预填答案。有分歧时回查原文，选择「采用 A」或「采用 B」后可继续修改，也可直接填写新判断。记录分歧理由，逐篇勾选确认，导出 `adjudicated.jsonl` 放回冻结目录。

   有冻结 PDF 时，`compare` 先核对文件摘要，再逐条检查两人的短引。双方填了同一个错页也会提示「PDF 定位待复核」。点击同文页码查看上下文，人工确认后再修改仲裁结果并记录理由。页面保留双方原始填写，评分按各组实际提交的页码计算。

   手工仲裁可将 `adjudication_draft.jsonl` 复制为 `adjudicated.jsonl`。保留两人的 `annotations` 和分歧字段 `disagreements`。双方完全一致时预填 `gold`，存在分歧时填写完整 `gold` 和 `adjudication.reason`。逐条复核后将 `adjudication.status` 改成 `confirmed`。

5. 三组分别运行并保存原始输出。仲裁文件保留草稿的空 `predictions`。按 [评测命令](README.md) 评分时，程序按 `case_id` 自动关联运行记录。冻结和比较命令均保留已有文件，重做时使用新的冻结目录。

## 三种条件

- `full`：完整流程，允许模型依据中间证据追加检索、扩读或停止。
- `single_pass`：同一模型仅基于冻结的初始输入完成一次判断，不使用后续工具结果。
- `no_evidence_followup`：使用同一模型和初始材料，但关闭由中间证据触发的补查流程。

三种条件必须使用相同样本、初始上下文、模型版本和标签定义。记录每个案例的模型版本、提示版本、工具调用数、输入/输出 token 数；不可取得 token 数时保留 null。

## 独立运行记录

`contexts.jsonl` 每行给出一对论文的共同初始材料。案例编号按代表作 ID、连字符、引用论文 ID 拼接。下面是虚构的格式示例。

```json
{"case_id":"W1-W2","initial_context":"目标论文 W1，引用论文 W2。\n初始片段：We reuse the dataset from [8]."}
```

`initial_context` 保存实际送入模型的公共材料全文，包括初始候选、版本、可见片段和标签定义。各组专属指令由 `prompt_version` 区分。冻结后，`cases.jsonl` 记录逐例 SHA-256，`model_runs/inputs.jsonl` 保存共同输入。运行模型时只分发共同输入和约定的原始材料。标注、仲裁和其他组的输出仅供事后复核。

分别将三组运行日志保存为 `model_runs/full.jsonl`、`model_runs/single_pass.jsonl` 和 `model_runs/no_evidence_followup.jsonl`。每组每个案例一行，顺序任意。下面是一条模拟单轮阅读记录。

```json
{"case_id":"W1-W2","condition":"single_pass","initial_context":"目标论文 W1，引用论文 W2。\n初始片段：We reuse the dataset from [8].","model_version":"example-model","prompt_version":"single-v1","tool_calls":0,"followup_calls":0,"followup_sources":[],"input_tokens":null,"output_tokens":null,"raw_output":"{\"citation_context_status\":\"reviewed\",\"usage_known\":true,\"labels\":[\"resource_reuse\"],\"locator_verified\":null,\"evidence\":[{\"excerpt\":\"We reuse the dataset from [8].\",\"locator\":{\"section\":\"Methods\"}}]}"}
```

- 在发起调用时记录实际请求的 `initial_context`，在收到回答时保存模型返回的 JSON 对象原文到字符串 `raw_output`。使用 JSON 序列化写出整行。评分按解码后的初始材料逐字比较，保留空格和换行差异。无法解析的输出会提示案例和条件。
- `tool_calls` 是总工具调用量，`followup_calls` 是其中由中间证据触发的补查次数。单轮阅读两项均为 0，关闭补查组的 `followup_calls` 为 0。完整流程在 `followup_sources` 中保留本次补查实际新增的 URL。仅扩读已取得的材料时该列表可以为空。
- 评分页列出三组日志与共同输入的链接、核对案例数和补查总量。逐例回查中的“查看三组共同输入”展示核对过的初始材料原文和 SHA-256 摘要，补查来源另列。核对范围限于提供的运行记录。

## 旧版汇总记录

已有手工汇总数据可沿用不带 `--contexts` 的冻结命令，直接在仲裁记录填写三组预测。报告会标明“未核对三组运行的初始上下文”。两种输入方式使用相同的评分口径。

以下示例说明评分所用的字段。手工填写另两个条件时，使用与 `full` 相同的字段结构。通过上方命令生成的草稿还含原始标注、仲裁记录及证据，填写时一并保留。

```json
{
  "case_id": "case-001",
  "target_work_id": "W-target",
  "citing_work_id": "W-citing",
  "gold": {
    "citation_context_status": "reviewed",
    "labels": ["method_adoption"],
    "usage_known": true,
    "locator_verified": true,
    "evidence": [{"locator":{"page":3},"excerpt":"We use the method of [8]."}]
  },
  "predictions": {
    "full": {
      "citation_context_status": "reviewed",
      "labels": ["method_adoption"],
      "usage_known": true,
      "locator_verified": true,
      "evidence": [{"locator":{"page":3},"excerpt":"We use the method of [8]."}],
      "model_version": "example-model",
      "prompt_version": "example-full-v1",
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

每组的 `predictions.<条件>.evidence` 填该组实际提交的冻结版本原文短引。页码按 PDF 文件从 1 起算，写入 `locator.page`。仅有章节时填写 `locator.section`，没有短引时填 `[]`。旧记录缺少该字段时，按未提交短引处理。补查取得的其他版本及页码留在补查记录中。仲裁短引只供人工复核，评分程序不会把它复制到任何一组的预测中。

## 报告指标

- 在「样本与仲裁」中查看四种情形。已核查且定位通过要求仲裁状态为 `reviewed`，有证据且 `locator_verified=true`。合引归因不明按仲裁状态计数。仅背景或局限要求已核查且标签非空，全部属于背景提及或局限讨论。三项均以纳入案例为分母，允许重叠。全文不可得按冻结清单中明确记录 `fulltext_status` 的案例计数，仅 `unavailable` 计入分子。旧清单缺少该字段时显示“无冻结获取记录”。
- 评分时按案例编号核对 A、B 的原始文件与仲裁记录，复算两份标注的差异。核查状态、用途是否已知、标签集合或定位判断有任一差异，计入「判断分歧」。判断一致但证据列表不同，计入「仅短引或位置不同」，包括截取范围或排序差异。每例至多计入其中一类。两位标注者的原文可分别回查，模型短引指标只使用模型提交的片段。
- 每个条件报告纳入案例数、状态准确数/总数及各状态的混淆计数。
- 整例一致以全部纳入案例为分母，核查状态、用途是否已知、引用标签集合和可评分的定位判断均与仲裁一致才计入分子。已知用途覆盖的分母为仲裁判定用途已知的案例，分子为其中预测也明确给出用途的案例。
- 逐例对照按案例编号将完整流程分别与单轮阅读、关闭补查比较。每组的四类结果互斥，合计等于纳入案例总数。仅一方符合仲裁时，可回查具体差异和完整流程实际补查次数。两组结果不同的原因仍需结合原始记录判断。
- 只在 gold 与预测都可判定用途的案例上计算引用标签 micro precision、recall 和 F1，并同时展示正确标签数与标签判断总数。
- 对 gold `usage_known=false` 的案例，模型须同时标为未知且未给出具体标签才算保留未知。模型声称用途已知或提交了具体标签，均计入错误确定，每例最多计一次。
- 定位判断以仲裁给出明确 `locator_verified` 布尔值的案例为分母。仲裁缺失或为 `null` 时排除该项，仲裁明确而预测缺失时计为错误。
- PDF 短引匹配按条计数。分母为有可解析冻结 PDF 且提交了数字页码的预测短引，分子为在指定页匹配的条数。超范围页码计为未匹配。评分前核对 PDF 的 SHA-256，匹配时忽略排版空白和片段首尾省略号。缺少页码或 PDF 的情况在逐例回查中显示，另报提交短引的案例数及总条数。文字匹配只核对位置与引文，贡献归因仍由人工仲裁。
- 报告工具调用、输入 token、输出 token 的总数与可统计案例数。缺失成本数据不当作 0。
- 展示错误案例的 `case_id` 与 gold/prediction 差异，不能仅给汇总分数。

样本量较小时只描述本批样本结果，不外推到其他学者或学科。
