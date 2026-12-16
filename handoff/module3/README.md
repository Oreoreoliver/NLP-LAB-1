# 模块三 · 引用原文核查与生态影响调查

模块三回答两个问题。一是后续论文在哪一页引用了代表作，原文支持怎样的判断。二是外部项目如何使用代表作的代码、模型或数据，哪些结论能追溯到项目自身的说明。

[仓库首页](../../README.md) · [检索交接](../../README.md#4-第三块如何接产物) · [联合 MCP](../../integrations/FULLTEXT_MCP.md) · [报告与星图](../module4/README.md) · [评测协议](../../evaluation/PROTOCOL.md)

| 输入 | 处理单位 | 交付给模块四的材料 |
| --- | --- | --- |
| 同轮检索队列和引用论文 PDF | 一对代表作与引用论文，可含多处引文 | `citation_evidence.jsonl`、对应版本的 PDF、可选的 `decision_trace.jsonl` |
| 代表作、外部项目及项目原文 | 一项可以查证的外部影响 | 与同轮选篇匹配的 `ecosystem_evidence.jsonl`。搜索候选和预览案例单独保存 |
| 正式评测前的原始材料 | 每对论文一个 `case_id` | 报告的 `ledger.jsonl`、`sources/` 和模块三的初始 `contexts.jsonl` |

**验证范围**　已覆盖本地 PDF 核查、联合 MCP 离线回放、公开项目检索和 MetaSQL 固定提交复核。模块三的真实 DSH 自主补查、真实单轮模型调用和三组正式评测仍待验证。仓库首页的历史检索结果属于上游。试跑材料一律排除在正式统计之外。

## 运行入口

下列命令的工作目录是仓库根目录。依赖见 [requirements.txt](../../requirements.txt)，本地联调使用 Python 3.11。预检使用 `asyncio.timeout`，需要 Python 3.11 或更高版本。检索依赖 [scholar_profile_v2](../../scholar_profile_v2/) 已随仓库提供。

### 离线复现

```powershell
python -B handoff/module3/pipeline.py --follow-up
python -B integrations/fulltext_demo.py
python -B integrations/fulltext_preflight.py
```

| 入口 | 生成目录 | 验收依据 |
| --- | --- | --- |
| 批处理 | `runs/offline/<时间>/` | `module3/` 中的证据和规则补查记录，`report/report.html` 与 `report/dashboard/index.html` |
| [联合回放](../../integrations/FULLTEXT_DEMO.md) | `runs/fulltext_demo/<时间>/` | 上游摘要 1 次、正文工具 9 次。两个短引均匹配 PDF，保留两处待复核，正式论文对为 0 |
| [联调预检](../../integrations/FULLTEXT_PREFLIGHT.md) | `runs/preflight/<时间>/` | 联合服务握手、6 类标签、3 种评测条件、A/B 练习页、`smoke.json` 和上游检索提示词。默认使用最近一次验收通过的回放 |

内置 [AgentGraph 样例](../pilot/openalex_retrieval.json) 对应 `W2882101086-W2946824041`。第 13 页文末条目 `[20]` 指向目标论文，第 2 页和第 3 页均与其他文献合引。两处命中只能证明引用出现，暂不能把整组贡献归给目标论文。

### 模型和网络依赖

| 运行方式 | DeepSeek | 输入及输出 |
| --- | --- | --- |
| 真实 DSH 检索和正文核查 | 需要 | DSH 驱动模型选择工具、判断证据和说明补查或停止理由。MCP 服务执行工具，保存状态和证据 |
| `classify.py --live` | 需要 | Python 按引文片段直接请求模型，核验回复并写入逐处判读和调用日志 |
| `pipeline.py`、`--dsh-run`、`--follow-up`、`classify.py` 默认模式、离线回放、预检、标注和评分 | 无需 | 读取已有材料。规则、格式校验和统计在本地完成 |
| `--download`、生态搜索或复核的 `--online` | 无需 | 访问公开 PDF、GitHub 或 Hugging Face。是否取得可用材料取决于网络、权限和来源内容 |

真实检索使用的 `OPENALEX_API_KEY` 服务于文献元数据和引用检索。联合服务优先采用环境变量，也支持仓库根目录的本地 `.env`。DSH 按[项目启动约定](../../README.md#2-单仓库安装与启动)使用当前终端的 `DEEPSEEK_API_KEY`。预检只检查配置是否存在，不验证余额、模型可用性或网络权限。密钥不进入输入文件、日志示例或 Git。

## 从检索队列到正文证据

### 输入约定

单独输入支持一个 JSON 对象或对象数组。以下示例只描述字段结构。

```json
{
  "target_work_id": "W100",
  "target_title": "Example target paper",
  "fulltext_handoff": [{"citing_work_id": "W200"}],
  "candidates": [
    {"citing_work_id": "W200", "title": "Example citing paper", "authors": [], "locations": []}
  ],
  "important_scholar_citations": []
}
```

- 按 `(target_work_id, citing_work_id)` 去重。详情先查同组 `candidates`，再查 `important_scholar_citations`，取首次出现的记录。缺少详情会中止。不同代表作被同一论文引用时分别保留。
- 独立读取缺少 `fulltext_handoff` 的旧输入时回退到 `candidates`。显式空数组代表没有任务。`outside_budget` 不自动进入队列。MCP 要求分阶段交接数组，正常检索组必须带 `fulltext_handoff`。
- 只有输入名为 `05_citing_candidates.json` 时才读取同目录的 `11_citation_relations.json`。两个文件必须来自同一轮。本人和原作合作者的署名标记可以同时成立。未发现重合不证明引用独立。
- `--dsh-run` 接收 `runs/dsh/<run_id>/`，路径止于运行目录。建报表使用 `status.json` 和 `result/` 下的 `input.json`、`01_identity.json`、`04_selected_works.json`、`05_citing_candidates.json`。该模式沿用同轮学者和选篇。

下例的 `$runDir` 指向已完成检索的实际目录。独立 JSON 和 DSH 目录是两种可选入口。

```powershell
python -B handoff/module3/pipeline.py --input runs/demo/05_citing_candidates.json --pdf-dir runs/demo/pdf --scholar-id A123
python -B handoff/module3/pipeline.py --dsh-run $runDir --pdf-dir "$runDir/pdf"
```

### 版本、引文和补查

1. **取得全文**。优先按引用论文短 ID 匹配 `W200.pdf`，再按 `locations` 里的 arXiv 编号匹配。相同编号优先较高版本。`--download` 允许在本地缺失或不可读时使用缓存及受支持的公开来源。默认缓存为 `runs/cache/module3/<WID>/`，包含 PDF 和 `source.json`。每对最多尝试 4 个去重来源，每个地址最多跳转 3 次，单份 PDF 上限 30 MiB。下载器每个主机每秒最多一次请求，连接和读取超时分别为 5 秒和 20 秒。有效缓存优先复用，独立复验可指定新的 `--cache-dir`。
2. **定位原文**。在独立成行的参考文献标题后按题名匹配唯一条目，再在文献表之前查找正文标记。支持数字编号、范围编号及部分作者年份格式。同姓同年歧义、跨页文献条目、没有文本层的扫描件可能需要人工判断。未实现 OCR。
3. **复核证据**。重新解析 PDF，核对 SHA-256、标记、页码、偏移及短引。页码从 1 开始，`offset` 从 0 开始，按规范化页内文本计数。原文改变后旧的 `evidence_key` 不能单独证明仍是同一处引文。
4. **按需补查**。`--follow-up` 开启有界规则补查。合引在同页把短引前后各 280 字符扩到各 800 字符。缺全文、未匹配文献或未定位正文时，按现有证据尝试题名或其他版本。只在证据完整度提高时换版。默认额外检查 2 个版本，`--max-versions` 范围为 0 至 4。版本疑点本身不构成合并依据。

单项 CLI 支持 `list`、`fetch`、`locate`、`context`、`review`。以下编号取自内置样例。其他输入使用本轮返回的 `task_id` 和 `evidence_key`。

```powershell
python -B -m handoff.module3.fulltext_tools list
python -B -m handoff.module3.fulltext_tools locate --task-id W2882101086-W2946824041
python -B -m handoff.module3.fulltext_tools context --task-id W2882101086-W2946824041 --evidence-key W2882101086-W2946824041-001
python -B -m handoff.module3.fulltext_tools review --task-id W2882101086-W2946824041
```

Python 接口可在同一实例中按指纹复查片段。下面的示例读取样例第一页任务，批量分页使用 `next_offset`，单页上限为 100 对。

```python
from handoff.module3.fulltext_tools import FulltextTools

tools = FulltextTools()
for task in tools.list_fulltext_tasks()["tasks"]:
    key = task["task_id"]
    paper = tools.locate_citation(key)
    for hit in paper["occurrences"]:
        passage = tools.read_citation_context(
            key, hit["evidence_key"], expected_sha256=paper["fulltext"]["sha256"]
        )
        print(passage["page"], passage["marker"], passage["grouped"])
```

单项命令之间不保存会话。`context` 可用 `--expected-sha256` 限定版本，`--radius` 范围为 0 至 2000。批量归档使用 `pipeline.py`。同一运行中的多步判读由下面的 MCP 服务管理。

## 引用性质与 DSH 对接

### 两条判读路径

**联合服务**。项目原补丁 `integrations/dsh.patch.yml` 只注册上游检索工具。要在 DSH 中继续核查正文，启动时选用 [dsh_fulltext.patch.yml](../../integrations/dsh_fulltext.patch.yml)，两份补丁择一。预检生成的 `retrieval_prompt.txt` 只要求上游检索，便于先冻结材料。真实正文核查还需要在提示中指定同一轮 `run_id` 和核查范围。

| 阶段 | MCP 工具 | 状态约束 |
| --- | --- | --- |
| 列队与读取 | `list_fulltext_tasks`、`fetch_fulltext`、`locate_citation` | 运行编号为 32 位小写十六进制，检索状态为 `complete` 或 `partial`。按 `next_offset` 翻页。本地 PDF 属于该轮 `pdf/`，联网下载需显式启用 |
| 补查与复核 | `review_citation`、`read_citation_context` | 每对最多补查一轮，必须先定位并在提交判读前补查。补查后重新读取当前版本的上下文和指纹 |
| 提交与收尾 | `record_citation_evidence`、`finish_fulltext_review` | 逐处提交含完整标记的连续短引、归因、标签、理由和补查标记。相同请求重试不重复计数，冲突结论拒绝覆盖 |

每次收尾在 `runs/dsh/<run_id>/module3_mcp/exports/<快照编号>/` 生成独立快照。未处理、未判读或上游未完成的任务会保留缺口。已处理但存在歧义或无正文命中时可返回 `review_needed`。具体工具约束见 [MCP 接口](../../integrations/FULLTEXT_MCP.md)。

**单轮分类**。下列两条命令只定位和复核，不调用 API。

```powershell
python -B handoff/module3/main.py
python -B handoff/module3/classify.py
```

`main.py` 默认写入 `runs/module3/pilot/citation_evidence.jsonl` 或 `runs/module3/offline/citation_evidence.jsonl`。重复运行会重写同名文件，空队列不写入。`classify.py` 默认读取前者并在 `handoff/pilot/` 查找 PDF。其他批次需同时指定 `--input` 和对应的 `--pdf-dir`。

`classify.py --live` 会产生模型用量。脚本用 OpenAI Python SDK 请求 DeepSeek，按环境变量、根目录 `.env`、交互式隐藏输入的顺序读取密钥。模型名由 `--model` 控制，代码默认值为 `deepseek-flash`，本仓库尚未实测该配置的在线可用性。每处引文单独请求，提交题名、编号、标记、页码、短引和上下文。默认 `--max-calls 2`，任务数超限时整批不发请求。该限制只适用于此脚本。

批处理结果可直接作为独立分类的输入。下例的 `$batch` 指向一轮 `runs/offline/<时间>/module3`。以下命令只生成核验后的 `contexts.jsonl`，追加 `--live` 才会发送模型请求。

```powershell
python -B handoff/module3/classify.py --input "$batch/citation_evidence.jsonl" --pdf-dir $batch
```

完成核验且存在可分类片段时，离线输出位于 `runs/module3/classification/check-<时间>/`。在线模式写入 `live-<时间>/`，另存 `calls.jsonl` 和补充了逐处判断的 `citation_evidence.jsonl`。

### 判读与日志

六个标签为方法采用 `method_adoption`、资源复用 `resource_reuse`、原作扩展 `extension`、正面评价 `positive_evaluation`、背景提及 `background_mention`、局限批评 `limitation_criticism`。同一处可多选。归因不清时保留 `uncertain` 和空标签。合引的建议标签不计作已确认结论。

| 记录 | 能说明什么 |
| --- | --- |
| `decision_trace.jsonl` | `trigger`、`action`、`reason`、`result` 记录触发条件与结果。`rule_based_v1` 表示程序规则，`mcp_request` 表示调用方提出的请求 |
| `tool_calls.jsonl` | MCP 快照内成功的工具请求。仅凭这些记录无法判断调用方是模型还是回放脚本 |
| `runs/module3/classification/live-<时间>/calls.jsonl` | 独立单轮脚本保存的响应、用量或错误。HTTP 401、402、403、429 会中止后续请求，已写日志与完成的论文对数量可能不同 |
| 真实 DSH 会话记录 | 判断模型是否依据中间证据自主扩读、换版或停止，需按同轮 `run_id`、任务、证据位置、理由和结果与工具记录相互核对 |

## 论文之外的影响

| 入口 | 输入及用途 | 统计范围 |
| --- | --- | --- |
| [生态清单](ECOSYSTEM.md) | `ecosystem.py` 复核联合回放，重建带社区收录的预览报告。`--dsh-run` 对正式选篇生成 `selection.json` 和调查页 | 清单收录仅说明论文被列出 |
| [项目搜索](ECOSYSTEM_SEARCH.md) | `ecosystem_search.py` 默认复查已有摘录。`--online` 查询 GitHub、Hugging Face 并归档 README 和卡片，`--limit` 限制每个平台的搜索返回量 | 已有来源和关联模型另计。`candidates.jsonl` 全部待复核，关键词命中不足以证明复用 |
| [案例复核](ECOSYSTEM_REVIEW.md) | `ecosystem_review.py` 重放完整联网试跑。`--online` 额外固定 MetaSQL 提交并核实原文和源码链接 | 预览只写 `case_preview.jsonl`。正式导出另需 `--online --dsh-run` 并通过学者身份、选篇与队列检查 |

```powershell
python -B handoff/module3/ecosystem.py
python -B handoff/module3/ecosystem_search.py --online --limit 2
python -B handoff/module3/ecosystem_review.py --online
```

以上第一条使用已通过的联合回放。后两条访问公开网站。输出依次位于 `runs/ecosystem/`、`runs/ecosystem_search/` 和 `runs/ecosystem_review/` 的独立时间目录。复核默认读取最近一轮完整的联网试跑，可用 `--scan` 指定。

**案例边界**　AgentGraph 试跑核查的是《Structured Dialogue Policy with Graph Neural Networks》。MetaSQL 的代码复用证据指向另一篇论文 LGESQL。旧候选中的作者编号和项目配置不同，复核保留二者及论文首页、教师主页的核对依据。`commit_verified` 只表示项目来源已核实。正式选篇未包含 LGESQL 时，该案例只能单列为补充材料。

## 模块四与评测交接

| 字段或文件 | 读取约定 |
| --- | --- |
| `citation_evidence.jsonl` | 每行一对论文。`target_work_id` 与 `citing_work_id` 联合标识。对数、独立引用论文数和引文处数分开统计 |
| `author_overlap`、`citation_relation` | 本人姓名列表可能为空或未知。合作者、时间及版本线索按同轮关系文件解释 |
| `fulltext` | `parsed`、`unavailable`、`unreadable` 区分已解析、未取得和解析失败。`local_file` 相对证据文件目录解析。归档时保留原 PDF、`sha256`、版本及来源 |
| `reference_match`、`citation_context` | 文末条目与正文命中分别核查。未匹配条目、未找到正文、合引归因不明分别记录，不能据此判定负面引用 |
| `occurrences[]` | `evidence_key`、`marker`、`locator`、`excerpt` 定位逐处证据。模块四生成最终 `evidence_id`。判读读取逐处 `classification.status`，区分 `accepted`、`needs_review`、`invalid_response` 和 `request_failed` |
| `contexts.jsonl`、`followup_contexts.jsonl` | 前者保存当前选定版本的基础上下文，后者保存补查时扩读的内容。发生换版后，前者也可能与最初输入不同 |
| `ecosystem_evidence.jsonl` | 只放已核查且符合范围的外部证据。正式报告可能自动读取正文证据同目录的该文件，显式 `--ecosystem-input` 优先。若提供 `related_evidence_id`，需指向同一代表作下由模块四确认的正文证据 |

### 报告与评测的顺序

1. 上游检索收尾后先固定原始版本。生成评测初始材料时，批处理不启用 `--follow-up`。保留 `report/ledger.jsonl`、`report/sources/`、`module3/contexts.jsonl`。按[双人标注协议](../../evaluation/PROTOCOL.md)选取样本，使用 `evaluation/prepare.py freeze --module3-contexts` 连接逐处上下文。
2. A、B 各自独立标注再仲裁。正式评测用同一批论文对、初始材料、模型版本与标签定义。`full` 允许证据驱动的补查，`single_pass` 只做一次阅读，`no_evidence_followup` 关闭证据触发的补查。
3. 三组分别保存真实模型输出、工具次数和可得的 token 用量。评分器读取 `model_runs/` 下按论文对组织的日志。独立脚本的逐片段 `calls.jsonl` 不能直接替代逐例对照日志。详见[评分入口](../../evaluation/README.md)。
4. 判读完成后，以实际导出的证据重建[模块四报告](../module4/README.md)。下例中 `$evidencePath` 来自同轮 MCP 收尾返回的 `evidence_path`，`$reportDir` 为新的报告目录。

```powershell
python -B handoff/module4/build_report.py --dsh-run $runDir --input $evidencePath --include-pdfs --dashboard --output-dir $reportDir
```

初始材料冻结示例中，`$initial` 指向补查前的正式批处理目录，`$freezeDir` 是尚不存在的评测目录。示例使用全部正式论文对。子集评测可将账本换成同目录的 `sample.jsonl`。

```powershell
python -B evaluation/prepare.py freeze --ledger "$initial/report/ledger.jsonl" --module3-contexts "$initial/module3/contexts.jsonl" --output-dir $freezeDir
```

**对接风险**　独立分类脚本不自动复制 PDF。仅转交 JSONL 会导致报告无法按页复核，需将同版 PDF 与证据放在同一目录并核对指纹。复制或改名内置样例可能改变路径推断的 `source_kind`，`offline` 不能证明属于正式样本。仓库默认忽略 `runs/`，代码提交不包含运行证据。

## 代码索引

### 正文、分类与归档

| 文件 | 职责 |
| --- | --- |
| [pipeline.py](pipeline.py) | 批量编排，归档本轮 PDF 和上下文，调用模块四构建报告与星图 |
| [main.py](main.py) | 加载全文、检查作者重合，完成本地定位并写出初始证据 |
| [input_loader.py](input_loader.py) | 统一 OpenAlex 编号，关联候选详情、关系记录和本地 PDF，按论文对去重 |
| [downloader.py](downloader.py) | 选择公开链接，限制站点、跳转和大小，校验版本并管理下载缓存 |
| [pdf_parser.py](pdf_parser.py) | 逐页提取与规范化 PDF 文本，记录页数、版本、解析器和指纹 |
| [citation_locator.py](citation_locator.py) | 匹配文末条目，解析编号或作者年份标记，提取页码、偏移与连续短引 |
| [fulltext_tools.py](fulltext_tools.py) | 单对任务、批量迭代和命令行接口，复核原文与当前版本 |
| [decision_trace.py](decision_trace.py) | 按证据缺口执行有界补查，记录版本变化、扩读量和停止理由 |
| [classifier.py](classifier.py) | 定义六类标签和提示词，复核证据，发起单次分类请求并检查返回格式与原文 |
| [classify.py](classify.py) | 控制离线检查和在线分类，处理密钥、请求上限、错误日志和逐对汇总 |
| [mcp_review.py](mcp_review.py) | 管理同轮读写和交接指纹，校验提交、阻止冲突覆盖、生成收尾快照 |

### 联合服务与生态调查

| 文件 | 职责 |
| --- | --- |
| [dsh_mcp.py](../../integrations/dsh_mcp.py) | 上游检索工具服务，维护学者检索轮次、代表作与交接数据 |
| [fulltext_mcp.py](../../integrations/fulltext_mcp.py) | 向上游服务注册 7 个全文工具，也支持独立启动 |
| [联合补丁](../../integrations/dsh_fulltext.patch.yml) · [正文工作流](../../.dsh/skills/citation-fulltext-review/SKILL.md) | 分别配置 stdio 服务入口与 DSH 正文核查、提交和收尾顺序 |
| [fulltext_demo.py](../../integrations/fulltext_demo.py) | 在临时目录构造试跑队列，通过 MCP 通信并验收证据、报告和星图数据 |
| [fulltext_preflight.py](../../integrations/fulltext_preflight.py) | 检查本地协议和评测接口，生成独立标注练习与检索配置 |
| [ecosystem.py](ecosystem.py) | 校验项目和关联论文，区分收录与待查线索，生成调查页 |
| [ecosystem_sources.py](ecosystem_sources.py) | 请求公开项目与卡片，归档网络响应及文档，记录失败和限流 |
| [ecosystem_search.py](ecosystem_search.py) | 合并候选，匹配题名和附近用词，生成可复查的线索表与页面 |
| [ecosystem_review.py](ecosystem_review.py) | 按缓存重放请求，核对 MetaSQL 提交与 LGESQL 链接，检查正式选篇归属 |
| [线索样例](ecosystem_leads_pilot.jsonl) · [案例资料](metasql_case.json) | 分别保存 DDPT 间接线索和 MetaSQL 复用案例的来源、短引及结论边界 |

### 测试与复现范围

```powershell
python -B -m unittest discover -s handoff/module3/tests
python -B -m unittest discover -s tests -p "test_fulltext*.py"
python -B -m unittest discover -s tests -p test_local_retrieval.py
```

| 测试文件 | 主要检查项 |
| --- | --- |
| [test_module3.py](tests/test_module3.py) | 真实 PDF、数字标记、作者年份歧义、缺失及损坏文件 |
| [test_relations.py](tests/test_relations.py) | 署名关系、冲突数据和报告字段 |
| [test_downloader.py](tests/test_downloader.py) | 本地优先、缓存、版本冲突和异常响应 |
| [test_fulltext_tools.py](tests/test_fulltext_tools.py) | 任务分页、上下文、指纹和批处理一致性 |
| [test_decision_trace.py](tests/test_decision_trace.py) | 规则补查、版本切换、停止条件与报告留痕 |
| [test_classifier.py](tests/test_classifier.py) | 模拟模型回复、短引核验、异常与归因约束 |
| [test_ecosystem.py](tests/test_ecosystem.py) | 项目去重、候选归属和试跑隔离 |
| [test_ecosystem_search.py](tests/test_ecosystem_search.py) | 模拟平台查询、限流、卡片及原文归档 |
| [test_ecosystem_review.py](tests/test_ecosystem_review.py) | 缓存一致性、固定提交、选篇绑定与正式输出字段 |
| [test_local_retrieval.py](../../tests/test_local_retrieval.py) | 模拟上游检索与跨模块交接 |
| [test_fulltext_mcp.py](../../tests/test_fulltext_mcp.py) | 工具注册、真实 stdio 通信、状态与异常提交 |
| [test_fulltext_demo.py](../../tests/test_fulltext_demo.py) | 回放报告、统计隔离、原文链接及决策完整性 |
| [test_fulltext_preflight.py](../../tests/test_fulltext_preflight.py) | 练习数据隔离、原始上下文、配置和脱敏 |

测试中的网络和模型响应可由本地样本模拟。正式模型的正确率、调用量和补查收益以冻结样本上的实际运行记录为准。
