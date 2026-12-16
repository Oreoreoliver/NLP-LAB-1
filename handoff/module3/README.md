# 模块三｜论文正文引用定位与分类

模块三接收模块二筛选出的「代表作 × 后续引用论文」，从后续论文的 PDF 中找到引用位置和原文，向模块四提供可回查的证据。代码位于 `handoff/module3/`。

**当前范围**：本地 PDF 定位、公开 PDF 补取、可选的证据触发规则补查、原文复核和单轮模型分类。下载和离线复核都不需要 DeepSeek API Key。在线分类已通过模拟接口测试，尚未验证真实模型调用。DSH 自主补查及生态影响调查的自动化仍待接入。

| 对接方 | 交接内容 | 关键约定 |
| --- | --- | --- |
| 模块二 → 模块三 | `05_citing_candidates.json`、可选的 `11_citation_relations.json` 及可选的本地 PDF | `fulltext_handoff` 决定处理范围，论文详情来自同组候选列表 |
| 模块三 → 模块四 | `citation_evidence.jsonl` | 每行一对论文，`occurrences` 保存这对论文的全部正文引用位置 |
| 模块三与 DSH | 已有上下文、六类标签和回复校验逻辑 | 当前 `--live` 直接调用模型，未经过 DSH，不能作为自主决策记录 |

## 代码索引

| 文件 | 主要职责 |
| --- | --- |
| [decision_trace.py](decision_trace.py) | 检查版本和题名线索、比较可核查证据、扩读合引，保存动作与停止依据。 |
| [fulltext_tools.py](fulltext_tools.py) | 按本轮论文对列举任务、获取全文、定位引用、复核指定上下文。批量与单项操作共享同一套文件获取和定位逻辑。 |
| [pipeline.py](pipeline.py) | 从检索 JSON 或 DSH 运行目录读取队列，默认复核本地 PDF，可选补取公开全文，生成证据、上下文、报告与星图。 |
| [downloader.py](downloader.py) | 从 OpenAlex 的位置记录构造候选地址，校验下载及跳转，验证可提取文本后保存 PDF 和来源记录。 |
| [main.py](main.py) | 定位入口。`load_fulltext()` 负责读取 PDF 和核对作者，`locate_in_text()` 负责定位，`analyze()` 保留原来的离线调用方式。缺少 PDF 或解析失败时仍保留该论文对。 |
| [input_loader.py](input_loader.py) | `load_pairs()` 统一 OpenAlex ID、连接交接队列与论文详情、按论文对去重。`load_relations()` 关联署名和版本记录。`find_pdf()` 通过引用论文 ID 或 arXiv 编号匹配本地文件。 |
| [pdf_parser.py](pdf_parser.py) | `parse_pdf()` 逐页提取文本，记录 SHA-256、页数、解析器和可识别的 arXiv 版本。`clean_text()` 统一字符、空白和跨行断词。 |
| [citation_locator.py](citation_locator.py) | `match_reference()` 在文末按题名匹配唯一条目。`numbers()` 解析单个、成组及范围编号。`locate()` 仅在参考文献标题之前查找引文，调用 `excerpt_for()` 提取短引。 |
| [classify.py](classify.py) | 分类入口。`prepare()` 检查论文对、证据编号和原文，默认导出上下文。`--live` 下由 `live_client()` 建立连接，`classify_row()` 逐处请求、记录响应并汇总状态。 |
| [classifier.py](classifier.py) | 定义六类标签和提示词。`verify_source()` 重读 PDF 并复核证据，`request_model()` 发送单次请求，`validate_reply()` 检查返回格式、编号、短引和标签，保留待复核项。 |
| [tests/test_decision_trace.py](tests/test_decision_trace.py) | 覆盖规则补查、换版边界、错误版本拒绝、停止条件、报告留痕和关闭补查的对照流程。 |
| [tests/test_fulltext_tools.py](tests/test_fulltext_tools.py) | 覆盖 12 项工具接口测试，包括 DSH 队列范围、分页、上下文半径、证据错配、换版检测与批处理一致性。 |
| [tests/test_module3.py](tests/test_module3.py) | 覆盖真实样例、编号变化、作者年份歧义、范围引用、文末误匹配、缺失或损坏的 PDF 以及构造的交接队列。 |
| [tests/test_classifier.py](tests/test_classifier.py) | 覆盖多标签、异常回复、证据篡改、指纹变化、归因不明和请求失败。接口通过内存模拟，不访问外部模型。 |
| [tests/test_downloader.py](tests/test_downloader.py) | 用真实 PDF 和模拟 HTTP 响应覆盖本地优先、下载与缓存、异常回退、版本冲突及报告生成。 |
| [tests/test_relations.py](tests/test_relations.py) | 检查跨代表作配对、旧样例回退、关系冲突及报告字段。 |

## 输入与定位规则

### 模块二的交接数据

`main.py` 接受单个 JSON 对象或对象数组。每组包含 `target_work_id`、非空的 `target_title` 和引用论文列表。以下为简化的接口示例，ID 仅作演示。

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

- **队列范围**：缺少 `fulltext_handoff` 时回退到 `candidates`，显式空数组表示该组没有任务。试跑输入走回退路径，`outside_budget` 不会自动加入。
- **详情连接**：同组按 `citing_work_id` 查找，先查 `candidates`，再查 `important_scholar_citations`。重复 ID 采用首次出现的详情，不合并字段。队列 ID 找不到详情、ID 非法或目标题名为空会中止本批读取。
- **关系文件** 仅当输入名为 `05_citing_candidates.json` 时读取同目录的 `11_citation_relations.json`。两者须来自同一轮检索。独立输入模式会将检索 JSON 和可用的关系文件同时写入输出目录，便于复跑。按两个作品 ID 联合匹配，冲突记录或类型错误会中止。缺少关系或没有该论文对时保留原有学者 ID 匹配。内置样例优先使用 `lu_chen_independent.json`，兼容旧的 `lu_chen.json`。
- **关系含义** `target_author_present` 与 `original_coauthor_present` 分别表示目标学者本人和原作合作者参与署名。两项均为假也无法证明独立引用。`needs_version_check` 和 `possible_other_versions` 仅提供核查线索，只有另有已归并版本或同一作品链接且启用补查时才可能换版。
- **配对与追溯**：输入支持短 ID 或 OpenAlex URL，输出统一为完整 URL。同一引用论文涉及两篇代表作时保留两对。`pipeline.py --dsh-run` 在证据中保留上游 `run_id`。单独的 JSON 输入不推断运行编号，队列标志和荣誉来源由同轮原始数据提供。

### PDF 与引用标记

文件匹配优先使用引用论文的短 ID，例如 `W200.pdf`。找不到时，从 `locations` 的 `pdf_url` 或 `landing_page_url` 提取 arXiv 编号，在同一目录匹配以该编号及可选版本号结尾的文件。同一编号有多个版本时优先选版本号较高的文件。

定位依赖可提取文本和独立成行的参考文献标题（`References`、`Bibliography` 或“参考文献”）。编号制支持 `[20]`、`[19], [20]`、`[18–21]` 等形式。没有方括号编号时，按 ACL 常见多作者条目匹配同页作者列表、年份和完整题名，再查找 `Park et al. (2021)`、`Park et al., 2021` 等标记。同姓同年且缩写冲突时保留未匹配，合引留待复核。扫描件、跨页条目和其他引文格式仍需人工核查。

### Stage 5.1 公开全文补取

`pipeline.py` 默认离线。`--download` 启用后，按本地文件、缓存、公开候选地址的顺序获取引用论文。缺失或无法解析的本地文件才会触发补取。已解析但没有定位到引用时，默认保留原文核查状态，开启规则补查后按下文处理。该流程没有调用分类模型，也没有执行 DSH 自主决策。

| 项目 | 行为 |
| --- | --- |
| 候选地址 | 先检查 `locations[].pdf_url`，再使用落地页。跳过明确标为非开放的记录。支持 arXiv、ACL Anthology、OpenReview，以及列在 `HOSTS` 的其他站点的 PDF 直链。没有抓取任意网页或付费内容。 |
| 下载限制 | 每对论文最多 4 个去重候选，每个地址最多跳转 3 次。仅请求受支持站点的 HTTPS 地址。复用项目的 `HostGate`，单主机每秒最多发起一次。连接超时 5 秒，单次读取超时 20 秒，上限 30 MiB。 |
| 校验 | 文件头、可提取的正文和 SHA-256。若 arXiv 首页可识别版本，则核对链接编号以及显式版本号。扫描件不做 OCR，其他站点的论文身份仍需核对。 |
| 缓存 | 默认 `runs/cache/module3/<WID>/`，含 `<WID>.pdf` 和 `source.json`。自定义目录由 `--cache-dir` 指定。缓存按引用论文 ID 复用，有效缓存不会主动检索新版本。需要独立复验时可换空缓存目录。 |
| 输出 | `module3/citation_evidence.jsonl` 的 `fulltext.source` 区分 `local`、`download`、`cache`、`unavailable`。下载记录保留 `url`、`final_url`、`fetched_at`、`location_version` 和 `attempts`。无全文时仍保留论文对。 |
| 复查 | 可解析的 PDF 随本轮证据保存在 `module3/`。分类复核的 `--pdf-dir` 与该目录对应。报告及星图继续调用模块四生成。 |

```shell
python -B handoff/module3/pipeline.py --dsh-run runs/dsh/<run_id> --pdf-dir runs/pdf --download
python -B handoff/module3/pipeline.py --input runs/demo/05_citing_candidates.json --download
```

### Stage 5.2 单对论文核查工具

[fulltext_tools.py](fulltext_tools.py) 提供 Python 接口和命令行入口。一个 `FulltextTools` 实例绑定一份检索队列。单项操作返回可以转成 JSON 的字典，默认离线，不触发模型调用，也不修改原始检索记录。批量归档与报告仍由 `pipeline.py` 负责。

| Python 方法 | 命令 | 输出与边界 |
| --- | --- | --- |
| `list_fulltext_tasks(offset=0, limit=20)` | `list` | 列出本轮任务的论文题名、署名重合及版本线索。返回 `total`、`tasks`、`next_offset`。每页 1 至 100 项，列举时不读取 PDF。 |
| `fetch_fulltext(task_id)` | `fetch` | 获取并解析 PDF，返回 `fulltext` 元数据、页数、版本、哈希或失败原因。不会查找正文引用。 |
| `locate_citation(task_id)` | `locate` | 返回参考条目、正文片段及位置，每处命中有唯一的 `evidence_key`。合引保留待复核状态。 |
| `read_citation_context(task_id, evidence_key, radius=280, expected_sha256=None)` | `context` | 复核文件指纹、页码、标记、偏移及短引。只返回指定片段和同页上下文。半径是短引前后各自最多保留的规范化字符数，范围 0 至 2000。 |

```python
from handoff.module3.fulltext_tools import FulltextTools

tools = FulltextTools()  # 内置样例
for task in tools.list_fulltext_tasks()["tasks"]:
    key = task["task_id"]
    row = tools.locate_citation(key)
    for hit in row["occurrences"]:
        context = tools.read_citation_context(
            key, hit["evidence_key"], radius=500, expected_sha256=row["fulltext"]["sha256"]
        )
        print(context["page"], context["marker"], context["grouped"])
```

内置样例对应的命令行调用如下。每条命令独立运行，输出 JSON。

```shell
python -B -m handoff.module3.fulltext_tools list
python -B -m handoff.module3.fulltext_tools fetch --task-id W2882101086-W2946824041
python -B -m handoff.module3.fulltext_tools locate --task-id W2882101086-W2946824041
python -B -m handoff.module3.fulltext_tools context --task-id W2882101086-W2946824041 --evidence-key W2882101086-W2946824041-001 --radius 500
```

- 独立输入用 `--input`，DSH 目录用 `--dsh-run`。后者读取同轮的 01、05 及可用的 11，自动附上 `run_id`，不能另传学者 ID。目录与文件路径由本地调用方配置，单项操作仅接收队列中的编号。
- `task_id` 由代表作 ID 和引用论文 ID 构成。不同运行可能出现同一编号，跨轮关联还需核对 `run_id`。引文编号直接取自 `occurrences`，作者年份制可能含 `-AY-`。
- `--pdf-dir` 指定本地 PDF 目录，`--download` 允许公开下载及缓存。只启用下载时才使用 `--cache-dir`。缺 PDF 时 `fetch` 与 `locate` 保留失败状态，`context` 无法凭空补出原文。
- 同一实例发现同一引用论文的 PDF 指纹改变时停止核查。跨命令复查可给 `context` 传入上次 `fulltext.sha256` 对应的 `--expected-sha256`。单项命令之间不保存会话状态。换版及停止记录见下节。MCP 注册留给后续阶段。
- 扩大上下文仅增加同页文本，不改变证据标签。即使返回 `grouped=true` 的片段包含积极表述，也不能直接认定是对目标论文的评价。

### Stage 5.3 证据触发的规则补查

批量入口为 `pipeline.py --follow-up`。不带该参数时沿用 Stage 5.2 的初始定位流程。单项入口为 `FulltextTools.review_citation(task_id, max_versions=2)`，返回 `evidence` 和 `followup_contexts`。原来的四个单项接口仍读取初始材料。切换版本后，复查以本次归档的文件和指纹为准。

```shell
python -B handoff/module3/pipeline.py --follow-up
python -B -m handoff.module3.fulltext_tools review --task-id W2882101086-W2946824041
python -B handoff/module3/pipeline.py --dsh-run runs/dsh/<run_id> --pdf-dir runs/pdf --download --follow-up --max-versions 2
```

| 触发条件 | 处理动作 | 停止依据 |
| --- | --- | --- |
| 全文不可读或缺失 | 从上游已归并 ID 和同一 arXiv 编号查找本地版本。仅在 `--download` 下补试未尝试的公开地址 | 候选用尽或达到上限时保留未取得全文的结果 |
| 未匹配参考条目或正文标记 | 在初始 PDF 中按规范化题名补查，识别到参考文献边界时排除文末，再对允许的候选重新定位 | 题名只作为线索。保留找不到参考条目与只匹配到参考条目两种状态 |
| 找到正文合引 | 重查 PDF 指纹、原文、页内偏移，每处同页范围从前后各 280 字符扩大到 800 字符 | 只扩读一轮，仍需人工判断归因。标签保持为空 |
| 已有可定位的单独引用 | 保存证据和页码 | 等待分类，停止继续寻找版本 |

- `--max-versions` 的有效范围为 0 到 4，默认 2，限制初次获取之后额外尝试的候选数。设为 0 仍可执行题名补查和合引扩读。关闭整个补查流程时省略 `--follow-up`。
- 备选 PDF 优先按本地文件名顺序核查，其次按原始检索链接顺序核查。不同下载入口使用独立缓存。相同指纹跳过，明确冲突的 arXiv 版本拒绝采用。证据完整度依次为无可读全文、可读全文、唯一参考条目、正文引用。仅当完整度提高时才换版，论文对 ID 不变。出现正文引用后停止继续换版。
- `version_work_ids` 来自上游同一作品的归并记录。`possible_other_versions` 只表示待核实的线索，不单独作为换版依据。额外核查不会消除原有的年份或版本疑点。
- `decision_trace` 含 `trigger`、`action`、`reason`、`result`，同轮 DSH 输入还保留 `run_id`。最后一条 `stop` 给出 `stop_code`。规则来源为 `rule_based_v1`，不会触发 DeepSeek 请求。这里的步骤条数不等于模型或 MCP 工具调用数。
- 对照评测需要冻结同一批输入、初始 PDF 与模型设置。换版后的输出可与初始材料不同，`followup.initial_sha256` 可用于核对初始 PDF。单轮模型分类仍使用原有上下文，不会自动将扩读文本发给模型。真实 DSH 决策日志和模型消融实验需在后续阶段单独采集。

| 本次运行目录下的文件 | 用途 |
| --- | --- |
| `module3/citation_evidence.jsonl` | 最终选用的证据、决策数组和 `followup` 摘要 |
| `module3/decision_trace.jsonl` | 启用补查后每个步骤一行，可按代表作 ID、引用论文 ID 和运行编号追溯 |
| `module3/contexts.jsonl` | 最终 PDF 上按默认范围复核的基础上下文 |
| `module3/followup_contexts.jsonl` | 本轮额外扩读的文本、页码、证据编号、指纹和新增字符数，无合引则为空 |
| `report/decision_trace.jsonl` | 模块四按账本汇总的决策记录，报告和星图可显示这些步骤 |

内置 AgentGraph 样例可复现两次同页扩读和一次停止。该样例标记为 `pilot`，不进入正式统计。

## 运行接口

命令以仓库根目录为工作目录。项目基线为 Python 3.10+，定位和离线核验依赖 `pypdf`。在线分类另用 `openai`、`python-dotenv`，模拟接口测试使用 `openai` 和 `httpx`。[根依赖清单](../../requirements.txt) 覆盖检索、正文分类和模拟测试，[MCP 依赖清单](../../integrations/requirements.txt) 引用同一份版本。

| 功能 | 命令 |
| --- | --- |
| 从样例生成离线报告与星图 | `python -B handoff/module3/pipeline.py`，依赖见[离线试跑](../../README.md#离线试跑) |
| 样例定位 | `python -B handoff/module3/main.py` |
| 离线核验与上下文导出 | `python -B handoff/module3/classify.py` |
| 单轮在线分类（产生 API 费用） | `python -B handoff/module3/classify.py --live` |
| 模块三测试 | `python -B -m unittest discover -s handoff/module3/tests -v` |

**自定义输入示例**。以下两条命令使用同一批 PDF 和同一份定位结果，路径与学者 ID 为示例。若输入是上文的示例 JSON 且目录中没有 `W200.pdf`，定位结果为 `unavailable`，分类阶段没有可处理的片段。

```shell
python -B handoff/module3/main.py --input runs/demo/05_citing_candidates.json --pdf-dir runs/demo/pdf --scholar-id A123 --output runs/demo/citation_evidence.jsonl
python -B handoff/module3/classify.py --input runs/demo/citation_evidence.jsonl --pdf-dir runs/demo/pdf
```

`main.py` 的 `--input` 是检索 JSON，默认 PDF 目录是该文件的父目录。`classify.py` 的 `--input` 是定位 JSONL，默认 PDF 目录固定为 `handoff/pilot/`。两个脚本不会自动共享命令行参数。

在线分类模式通过 OpenAI SDK 请求 DeepSeek。代码默认模型为 `deepseek-flash`，可用 `--model` 指定。密钥来源依次为环境变量 `DEEPSEEK_API_KEY`、仓库根目录的 `.env`、交互式隐藏输入。每处引用发送一次题名、证据编号、页码、标记、短引和前后各最多 280 个字符。默认 `--max-calls 2`，超限时整批不发请求，SDK 自动重试关闭。

## 产物与字段

下列路径均相对于 `runs/module3/`。JSONL 使用 UTF-8，每行一个独立 JSON 对象。

| 路径 | 每行含义与用途 |
| --- | --- |
| `pilot/citation_evidence.jsonl` | 默认样例的定位结果，每行一对论文，未进行语义分类 |
| `offline/citation_evidence.jsonl` | 其他检索输入的默认定位结果，`--output` 可指定独立路径 |
| `classification/check-<时间>/contexts.jsonl` | 离线核验通过的模型输入，每行一处引文，不包含分类结论 |
| `classification/live-<时间>/contexts.jsonl` | 本批计划发送的引文及上下文 |
| `classification/live-<时间>/calls.jsonl` | 每次请求的响应、用量或错误信息，按 `evidence_key` 关联 |
| `classification/live-<时间>/citation_evidence.jsonl` | 在线分类后的论文对记录，保留初始证据并补充逐处判断 |

**同名文件的区别**：定位版适合核对覆盖率、页码和原文；在线版才可能含有 `occurrences[].classification`。当一批数据完全没有可分类片段时，分类入口直接结束，不生成本批目录。定位版仍保留缺失全文等记录。

### 模块四读取约定

| 字段 | 含义与统计口径 |
| --- | --- |
| `target_work_id`、`citing_work_id` | 联合标识一对论文。论文对数、去重后引用论文数和引文片段数分别统计。 |
| `author_overlap` | 仅保留按目标学者 ID 匹配的本人姓名。上游明确未发现本人署名或本地未匹配时为空数组，缺乏身份信息或无法确定本人姓名时可为 `null`。 |
| `citation_relation` | 记录同一论文对的本人署名、原作合作者署名、重合标识符、年份和版本线索。无匹配记录时为 `null`。 |
| `fulltext.status` | `parsed` 表示成功提取文本，`unavailable` 表示未取得可用全文，`unreadable` 表示解析失败。失败原因在 `fulltext.reason`。 |
| `fulltext.local_file`、`sha256`、`version` | 标明实际 PDF 和版本。离线读取时 `final_url` 可为空，无法识别 arXiv 版本时 `url` 也可为空。 |
| `reference_match` | `status` 为 `not_checked`、`unmatched` 或 `matched`。匹配成功时含参考文献编号 `marker`、文末页码 `locator.page` 和条目短引 `excerpt`。 |
| `occurrences[]` | 正文片段列表。每处含 `evidence_key`、整组 `marker`、`locator`、`excerpt`、`attribution_status`、`labels` 和 `reason`。页码从 1 开始，`offset` 是规范化页内文本从 0 开始的字符位置，不是 PDF 坐标。 |
| `citation_context.status` | 论文对级别的核查状态。文末未匹配为 `reference_not_matched`，只找到文末条目为 `citation_not_located`，全部片段均成组且归因不明为 `grouped_attribution_ambiguous`。在线结果全部通过校验才为 `reviewed`，其余情况可能为 `not_checked`。 |
| `occurrences[].classification` | 在线模式的逐处结果。`accepted` 表示通过程序校验，`needs_review` 表示待复核，`invalid_response` 和 `request_failed` 分别表示回复不合格和请求失败。 |

引用性质允许多选。六类标签为 `method_adoption`（方法采用）、`resource_reuse`（资源复用）、`extension`（扩展）、`positive_evaluation`（正面评价）、`background_mention`（背景提及）和 `limitation_criticism`（局限或批评）。

**空标签不等于背景提及。** 统计依据是单处引文的 `labels` 和核查状态。模型建议保存在 `classification.proposed_labels`，成组引文、归因不确定或需要补查时不写入有效标签。程序校验只能检查格式、短引和标签一致性，不能保证语义判断正确。

## 对接风险与处理边界

| 场景 | 对接影响 |
| --- | --- |
| 同一批输入被重复运行 | 定位程序会重写同一路径，空队列则保留旧文件。跨批次按上游 `run_id` 分目录保存可避免误读。仓库默认忽略 `runs/`，仅克隆代码不会获得运行产物。 |
| 样例被复制或改名 | `source_kind` 按输入路径区分 `pilot` 和 `offline`。改名后的样例可能标成 `offline`，该值不能证明数据来自正式运行。 |
| 旧样例与正式字段混用 | `citation_context_pilot.json` 使用 `citation_marker`、`page` 和 `grouped_citation_attribution_ambiguous`。当前 JSONL 使用 `occurrences[].marker`、`occurrences[].locator.page` 和 `grouped_attribution_ambiguous`。两种格式不宜直接拼接。 |
| PDF 版本、解析器或切句逻辑变化 | 核验会重建参考文献和片段，带引文的记录只要指纹、编号、位置、顺序或短引不一致就会在请求前停止。原始 JSONL 和原版 PDF 需要配套归档。 |
| 多次运行或多处引用 | `evidence_key` 由两篇论文的短 ID 和片段序号构成，定位顺序变化可能导致编号变化。模块四在冻结批次内映射最终 `evidence_id`，例如 `E001`。 |
| 同一论文对既有成功片段又有待复核片段 | 总状态可能仍为 `not_checked`。看板逐处显示 `classification.status`，避免遗漏已核查片段或把失败计为负面引用。 |
| 在线批次中断 | HTTP 401、402、403、429 会中止后续请求，日志可能已有记录而当前论文对尚未写出。完整性以输入、输出论文对和调用日志三方核对为准。 |
| 与现有 DSH/MCP 串联 | `pipeline.py --dsh-run` 读取同一轮选篇、学者身份和队列，并给每对记录附上 `run_id`。作者年份补查写入 `decision_trace`，属于离线规则执行记录。DSH 自主决策需另行记录。 |

## 样例与验证范围

[试跑数据](../pilot/openalex_retrieval.json) 中，目标论文 `W2882101086` 被 `W2946824041` 引用。对 [AgentGraph 预印本](../pilot/agentgraph_arxiv_1905.11259v1.pdf) 的离线核验得到 **1 对论文、2 处正文引用**。

| PDF 页码 | 标记 | 解释 |
| --- | --- | --- |
| 13 | `[20]` | 目标论文的参考文献条目，不计入正文片段数 |
| 2 | `[19], [20]` | 两篇工作共同被列为早期版本的来源 |
| 3 | `[8]–[10], [13], [20], [35]–[37]` | 目标论文与多篇工作一同列举 |

两处均保留成组归因不明状态。引用论文作者中包含目标学者 Lu Chen，样例不计为独立外部认可，也不进入正式统计。[人工整理的试跑记录](../pilot/citation_context_pilot.json) 仅作对照，包含第 2 页示例，程序不从中读取定位答案。

当前验证覆盖单对工具与批处理结果的一致性、真实 PDF 的离线定位、模拟 HTTP 下载与缓存复用、模拟上游生成的 DSH 交接、署名关系和版本线索传递、报告生成及模拟模型回复。上游交接约定见 [并行开发指南](../PARALLEL_DEV_GUIDE.md)，项目级运行方式见 [仓库 README](../../README.md)。
