# 检索与交接参考

本页保留开发阶段的 1×1、10×10 和大候选池示例。第 14 组提交所用的 10×20 配置及四模块入口见[项目首页](../README.md)。

从学者身份核验、代表作筛选和后续引用检索，到正文定位、引用性质判读与报告生成。点击星图中的引用论文可查看原文、页码、归因依据和作者荣誉来源。

## 离线试跑

在仓库根目录使用 Python 3.10+。内置样例包含一份真实 PDF，可直接运行。

```shell
python -m pip install -r requirements.txt
python -B handoff/module3/pipeline.py
```

打开命令输出的 `report/dashboard/index.html`，点击 AgentGraph，可核对第 2、3 页两处成组引文和第 13 页参考条目。样例排除在正式统计之外。每次运行默认新建 `runs/offline/<时间>/`，其中 `module3/` 保存本次 PDF、逐对证据和逐处上下文，`report/` 保存报告、星图、证据账本和覆盖统计。

已有检索结果时，将引用论文按 OpenAlex 短 ID 命名为 `W数字.pdf`，放入同一目录。以下两种输入任选其一，按实际路径替换。

```shell
python -B handoff/module3/pipeline.py --dsh-run runs/dsh/<run_id> --pdf-dir runs/pdf
python -B handoff/module3/pipeline.py --input runs/demo/05_citing_candidates.json --pdf-dir runs/pdf --scholar-id A123
```

标准输入 `05_citing_candidates.json` 与同轮 `11_citation_relations.json` 放在同一目录时，模块三按代表作和引用论文的 ID 关联署名关系及版本线索。缺少关系文件时仍可读取旧样例。报告与星图区分目标学者本人和原作合作者。未发现重合不能证明引用独立。

如果候选较多且希望先核查已有全文，可以在模块三前运行本地预检。它只把已取得全文、匹配参考文献并定位到正文的引用放入主核查队列。合引仍可进入队列，但保留归因歧义。全文不可得、参考文献未匹配或正文未定位的记录放在 `preflight_deferred_handoff`，不占主队列名额。该步骤不联网、不调用模型，也不把“已定位”判作正面影响。`--pdf-dir` 可放置 `W数字.pdf`，也可包含以论文 W ID 命名的子目录。

```powershell
$runDir = 'runs/dsh/<run_id>'
$preflightDir = "$runDir/preflight/evidence-gated"
python -B handoff/module3/preflight.py --dsh-run $runDir --pdf-dir "$runDir/module3_mcp" --output-dir $preflightDir
python -B handoff/module3/pipeline.py --input "$preflightDir/05_citing_candidates.json" --pdf-dir "$runDir/module3_mcp" --selected-input "$runDir/result/04_selected_works.json"
```

预检会把原始候选和排名留在输入文件中，将未达到主队列证据门槛的已选论文及知名学者引用单列到 `preflight_deferred_handoff`，注明缺口。模块三只处理 `fulltext_handoff` 主队列。完整候选范围仍以原始 DSH 产物为准。

离线流程核对原文和位置，保留缺全文的论文对。引用性质待判读，合引归属不清时保留待复核状态。在线分类和证据回填分别见[模块三](../handoff/module3/README.md)和[模块四](../handoff/module4/README.md)。[并行开发资料包](../handoff/PARALLEL_DEV_GUIDE.md)

加分项三通过 DSH 和 JinmaoAPI 运行 DeepSeek Flash 四组对照，自动核对短引、归因、覆盖和 Token 用量。[运行与复算步骤](../evaluation/README.md)

**首次使用**请看[安装与最小联调](#2-单仓库安装与启动)。仅需本仓库和公开软件包。

## 1. 框架与工具

[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（DSH）加载项目的 [Skill](../.dsh/skills/scholar-citation-retrieval/SKILL.md)，通过 [stdio MCP 补丁](../integrations/dsh.patch.yml) 调用 [Python 工具](../integrations/dsh_mcp.py)。[分阶段运行器](../staged_retrieval.py) 沿同一个 `run_id` 保存状态、结果和模型决定。[项目内置模块](../scholar_profile_v2/)负责消歧与书目处理，通过 OpenAlex 检索引用，由模型现场搜索官方来源。

```mermaid
flowchart TD
    A["学者线索、调研重点与数量"] --> B["身份消歧"]
    B --> C{"身份已确认？"}
    C -->|待核验| D["模型选择主页出版记录或候选 ORCID 补查"]
    D --> B
    C -->|确认| E["论文归属核验与候选打分"]
    C -->|证据不足| Z["保存当前进度与停止理由"]
    E --> F["模型选代表作并逐篇说明理由"]
    F --> G["查后续引用、合并版本、初排"]
    G --> H["跨篇复现、学术记录和逐篇相关性生成作者线索"]
    H --> I["模型选人并在本轮搜索官方来源"]
    I --> J["读取网页或 PDF，返回原文块和 source_ref"]
    J --> K{"模型判断受奖人、荣誉与获评年份"}
    K -->|补来源、身份或正文| I
    K -->|提交判断和原文| P{"程序检查来源、引文、年份数字与身份标识"}
    P -->|模型确认且校验通过| L["按荣誉类别与时间关系更新分数"]
    P -->|需补证且有新线索| I
    P -->|未证实| M["保留记录，不加分"]
    K -->|无可用材料| M
    L -->|有待查线索和预算| H
    L --> N["合并全文优先候选与已核验的重要学者引用"]
    M --> N
    N --> O["匹配本地 PDF，定位文末条目和正文引文"]
    O --> P["核对原文与页码，判读引用性质"]
    P --> Q["生成报告与引文星图"]
```

| 工具 | 实现与决定 |
| --- | --- |
| `resolve_identity`、`check_identity` | 从项目内 JSON，或姓名、机构和公开主页建立运行。普通消歧默认检查最高分 0.88、前两名分差 0.10。也可采用已验证的稳定 ID。身份待核验时，模型选择补查策略。主页出版记录路径要求姓名、学校与实验室在同一署名上匹配，且至少两个独立 DOI 指向唯一 ORCID。 |
| `list_representative_candidates`、`select_representatives` | 通过已核验的 DBLP 作者目录、公开 ORCID 作品 DOI 或显式提供的归属审计确认论文。启用 ACL 补查时，先按姓名取同名目录，再通过 DOI 找论文，并核对论文首页的姓名、单位和学院主页个人邮箱。目录中同名不直接算通过。有 OpenAlex Work ID 的已归属论文进入打分短名单。模型按调研重点、方向与时期覆盖选篇，并逐篇提交理由。 |
| `search_citing_works` | 通过 OpenAlex 的 `referenced_works` 查后续引用，应用可选年份和文献类型筛选并归并版本。超过检索上限时，留约三分之一容量给近期论文（最多 100 条），其余来自高被引结果。 |
| `list_investigation_leads` | 从全池按跨篇复现、逐篇 h 指数、全局 h 指数和逐篇相关性四路交替推荐作者，按身份去重，每页 24 人。每批结束用 `offset=0` 刷新重点待查作者、逐篇建议和剩余预算。署名重合不参与选人或提前停止。 |
| `list_citing_author_leads`、`list_citing_authors` | 返回每篇代表作按相关性、作者学术记录排列的首屏线索，支持翻页。作者档案按 OpenAlex ID 批量获取，并用可用的 ORCID 归并。模型结合主题、关联论文数、学术记录与署名机构选人，整个已检索池都可查证。 |
| `plan_citing_author_search`、DSH `web_search` | 工具按论文中的原始署名、署名机构和近期任职线索查机构域名，保存模型的选人理由并生成查询建议。模型在本轮搜索作者档案、大学新闻或颁奖名录。 |
| `read_citing_author_source` | 检查发布方、访问状态和最终地址，读取 HTML 或 PDF，返回 `source_ref` 和原文块编号。页面发布方与颁奖方分别记录。外部附件可沿已确认的官网链接建立出处。失败会返回原因和下一步方向。 |
| `verify_citing_author_evidence` | 模型逐项提交 `source_ref`、`block_ids`、荣誉、年份、理由及结构化 `judgment`。程序回查同轮读取记录和文档指纹，核对原文块、逐字引文、身份标识与年份数字。只有模型判断为 `supported` 且校验通过才更新分数与交接队列。 |
| `record_citing_author_search`、`finish_scholar_retrieval`、`get_retrieval_summary` | 分别记录证据不足的搜索、结束运行、查询进度及文件。`complete` 表示本轮检索阶段收尾。正文状态由第三块回填。 |

工具前缀为 `mcp__nlp_lab__`。`run_scholar_retrieval` 保留确定性基线，`verify_discovered_honor` 和 `verify_citing_author` 保留兼容入口。新会话须先读取来源，再用 `verify_citing_author_evidence` 提交判断，不能直接传网址绕过这一步。

### 一条荣誉如何核验

1. **模型读上下文。** 结合论文署名、机构、ORCID 及页面原文判断是否同一人，区分实际获评、提名和文中提到的其他人。跨段或跨页时要说明为什么这些段落属于同一人。每次只提交一项荣誉，在 `reason` 说明授予关系。原文只确认头衔时，`award_year` 填 `null`。
2. **模型提交 `judgment`。** `recipient_quote` 和 `honor_quote` 各摘录一个所选块中的原文，两处可来自不同块。`identity_reason` 解释身份依据，`year_reason` 解释获评年份或为何未知，`honor_category` 指定计分类别。`verdict` 可取 `supported`、`insufficient` 或 `contradicted`。后两类保留判断并记为未通过。
3. **程序检查可复核的条件。** [校验代码](../semantic_review.py) 比对发布方、最终地址、文档指纹和选块内容，检查引文逐字存在、已填年份出现在所选块中，核对姓名和单位或 ORCID 等身份依据。姓名或单位不一致时，模型按 `fallback.next_action` 补证，身份冲突时拒绝计分。
   - **跨语言姓名。** 模型可用机构主页并列的双语姓名，或从 `language_links` 选择该站其他语言版本。读取新网址会占用原有预算。若另一版同时列出论文署名和荣誉，直接引用该版。若需合并两版证据，程序复核机构、语言切换链接和两边选中的个人机构邮箱。用 `author_alias` 照录原页姓名，另页提交 `identity_source_ref` 和 `judgment.identity_block_ids`。论文列表中的合作者姓名不能充当别名证明。
   - **机构异名。** 对第三方名录中的单位，常规匹配失败后，仅凭引用论文已有的 ROR 编号查询该机构的有效登记名称。要求全称或登记别名与姓名在同一选块，单独的缩写不计。命中的机构编号、登记名和块号可在 `source_check.registered_affiliation` 中回查。
4. **审计一条结论。** 用 `10_identity_evidence.json` 中的 `source_ref` 和 `selected_block_ids` 回查 `08_citing_source_reads.json`。对照 `model_judgment`、`source_check.reason` 和原文，尤其检查并列荣誉的年份及多人名录。程序能确认数字出现，年份究竟修饰哪项荣誉由模型判断，仍可能误读。

### 评分与交接范围

- **代表作参考分**为主题相关性 50%、被引强度 30%、元数据完整性 15%、通讯作者标记 5%。被引强度按对数归一化。元数据检查摘要、关键词、DOI 或 OpenAlex ID、开放链接。通讯作者项表示论文中有人被标记为通讯作者。实际选篇理由见 `04_selected_works.json`。
- **全文优先分**默认由题名与摘要相关性 70%、开放全文线索 15%、已核验作者声望 15% 组成。相关性按代表作词项覆盖，稀有词和题名词权重更高。候选词项只在摘要时折算为 0.65。设加权覆盖率为 `r`，分阶段运行使用 `3r/(1+2r)` 缓解低区间挤压，零覆盖仍为零。该项反映词项重合，无法证明引用的情感倾向。开放 PDF、开放落地页、无开放线索分别计 1、0.5、0。并列时按候选自身被引数和 Work ID 排序。
- **声望贡献**取论文中最高的一项已核验头衔。满分按 100 分表示时，默认在论文发表前获评、同年且先后不明、发表后获评、年份未知的上限分别为 15、13.5、12、12 分。模型根据原文区分类别，学会会士、院士、奖章类（`distinction`）按上限计，其他学术奖项（`other_award`）乘 0.6。两档系数由 `honor_strength` 调节，类别只用于筛选优先级，不能当作学术地位的权威分级。两边有确切日期时按日期比较，网页发布日期另存。缺少已核验证据时暂不加分。权重与折扣可用 `citation_screening.citation_scoring` 调整。
- **原作署名重合**按每一对代表作和引用论文判断。新分阶段运行中，只要 `11` 的 `target_author_present` 或 `original_coauthor_present` 为真，该对的声望贡献就是 0。相关性和全文可用性的计算不变，权重不重新分配。原文证据保留在 `honors`，因此 `author_prestige_status=verified_in_pool` 与 `score_contributions.prestige=0` 可以同时出现。同一篇论文引用另一篇代表作时重新判断。未检测到署名重合不能证明引用独立。
- **重要学者引用清单**保留全检索池中已核验头衔的引用，包括全文优先队列以外的论文。第三块使用 `fulltext_handoff`，它按「代表作、引用论文」去重合并两路结果。

实现参见 [代表作打分](../representative_selection.py)、[引用筛选](../citation_screening.py) 与 [来源核验](../evidence_followup.py)。

### 什么时候继续搜索

模型在全池查证引用者。每批后查看 `list_investigation_leads(offset=0)`。工具按关联代表作数和去重后的引用论文数找出跨篇重点作者。同一篇论文引用多篇代表作只算一篇引用论文。两项都至少为二且身份标识无冲突时，如果没有其他符合条件的人在两项上都不低于该作者并且至少一项更高，就列入重点核验。同等记录全部保留，不预设姓名或人数。

`priority_reviews` 列出尚未查结的重点作者。模型要提交核验判断，或在实际搜索失败后记录查询与理由。打开网页、查看名单或生成计划不算查结。网址紧张时，工具为尚未读取来源的重点作者预留首次读取机会。预算为零时不要求新开网址，未查的作者保留在审计记录中。其余人选由模型结合逐篇建议 `next_leads`、学术记录和相关性继续选择。

`without_verified_evidence` 统计尚无已核实重要学者引用的代表作。署名重合只影响核验后的论文声望加分，`09` 中的 `without_nonoverlap_evidence` 等统计用于报告。若仍有可查的重点作者，收尾会返回 `review_needed`。对其他人选，仍有余量时先审视再决定继续或以 `diminishing_returns`、`blocked` 和具体理由收尾。仅在用户明确要求停止或限制时使用 `user_scope`。

## 2. 单仓库安装与启动

只需检出本仓库。Python 直接导入项目内的 [scholar_profile_v2](../scholar_profile_v2/)，消歧、DBLP、OpenAlex、书目合并和 HTTP 缓存都在这里。源码来源和保留范围见 [模块说明](../scholar_profile_v2/README.md)。运行结果留在本机的 `runs/` 中。

### 安装 Python 依赖

以下命令在 Windows PowerShell 中执行。使用 Python 3.10 或以上版本。已有项目时先切到项目根目录，用 `git pull --ff-only` 拉取更新，跳过前两行。

```powershell
git clone https://github.com/Oreoreoliver/NLP-LAB-1.git
Set-Location NLP-LAB-1
python -m venv .venv
$env:NLP_MCP_PYTHON = (Resolve-Path ./.venv/Scripts/python.exe).Path
& $env:NLP_MCP_PYTHON -m pip install -r requirements.txt
& $env:NLP_MCP_PYTHON -m pip check
& $env:NLP_MCP_PYTHON -B -m unittest discover -s tests
& $env:NLP_MCP_PYTHON -B -m unittest discover -s handoff/module3/tests
```

每次打开新终端，重新设置 `NLP_MCP_PYTHON`。macOS 或 Linux 可用 `python3 -m venv .venv`、`export NLP_MCP_PYTHON="$PWD/.venv/bin/python"`，并将下文的 `& $env:NLP_MCP_PYTHON` 换为 `"$NLP_MCP_PYTHON"`，在项目根目录执行。

### 先做 1×1 联调

只检查第三块能否接通时，运行下面的离线测试。它在临时目录里生成合成输入和 1 对引用，使用本地工具链和模拟网络响应，读取 `04`、`05` 并校验关联，结束后自动清理。无需 API 密钥和 Node.js。

```powershell
& $env:NLP_MCP_PYTHON -B -m unittest discover -s tests -p test_local_retrieval.py -v
```

如需**保留真实的 1×1 产物**，用下面的命令从正式输入生成临时配置，再执行下一节的 DSH 启动命令。该配置把三个数量字段设为 1，并把荣誉网址预算设为 0，以便只交接一对。实际返回量取决于网络与数据覆盖。

```powershell
New-Item -ItemType Directory -Path runs -Force | Out-Null
$cfg = Get-Content -Raw -Encoding utf8 lu_chen_independent.json | ConvertFrom-Json
$cfg.representative_limit = 1
$cfg.citation_limit = 1
$cfg.min_citation_candidates = 1
$cfg.citation_screening.honor_verification_limit = 0
$cfg | ConvertTo-Json -Depth 10 | Set-Content -Encoding ascii runs/smoke.json
$inputFile = 'runs/smoke.json'
```

### 启动分阶段智能体

真实运行需要联网、Node.js 24.9+、npm 和 DeepSeek API 密钥。未配置时可在 PowerShell 7 运行 `$env:DEEPSEEK_API_KEY = Read-Host 'DeepSeek API Key' -MaskInput`，仅在当前终端设置。DSH 启动 stdio 工具时会过滤父进程的密钥变量。建议在仓库根目录运行以下命令，隐藏输入 OpenAlex 密钥，经[官方额度接口](https://help.openalex.org/api/authentication/#keeping-tabs-on-your-usage)验证后写入 Git 忽略的本地 `.env`。该文件为明文，请勿分享。已有终端变量时可用 `--from-env` 导入。随后重启 MCP，直接启动的 Python 服务仍优先使用进程中的 `OPENALEX_API_KEY`。

```powershell
.\.venv\Scripts\python.exe integrations/configure_openalex.py
.\.venv\Scripts\python.exe integrations/configure_openalex.py --check
```

**续跑**时保留原 `run_id` 和 `NLP_RETRIEVAL_CACHE` 目录。调用 `get_retrieval_summary`，遇到 `in_progress` 时传 `wait_seconds=20` 等待。OpenAlex 日额度耗尽会返回 `paused`，同时给出原因、UTC 恢复时间和作者进度。额度恢复或配置好密钥并重启后，确认 `resumable=true`，再用 `resume_tool` 继续。作者查询每批最多 100 个 ID，已完成批次保存在本轮 `author_batches/`，进度见 `author_progress.json`。只有完成作者汇总、核验和检索收尾后才能向下游交接。

**大候选池示例**最多选 10 篇代表作，每篇交接优先排名前 100 的候选，另补入已核实的知名学者引用并去重。单篇演示时，在 `resolve_identity` 中指定 `representative_limit=1`。运行上一节的 1×1 时，保留 `$inputFile = 'runs/smoke.json'`，跳过下面这行。

常规正文核查反复调用 `list_fulltext_tasks(adaptive=true, limit=30)`，处理完返回的任务后从相同参数续跑，直至任务为空。每篇代表作首批 30 篇，后续每批 15 篇。批末累计 30 篇有单篇采信证据、连续两批各新增不足 2 篇、核查满 100 篇或队列用尽时停止。全量任务按原分页接口执行。星图默认显示通过模块四复核的单篇证据，核查详情保留缺口，全部候选包含未处理论文。

```powershell
$inputFile = 'lu_chen_independent.json'
```

两种规模共用如下启动命令。每次生成独立的检索缓存，DSH 通过 npm 启动，无需检出框架源码。

```powershell
$env:NLP_RETRIEVAL_CACHE = Join-Path (Get-Location).Path ("runs/.cache-" + [guid]::NewGuid().ToString("N"))
$prompt = "使用 scholar-citation-retrieval Skill，对 $inputFile 调用 resolve_identity，从头按其数量和预算分阶段运行，保持同一 run_id。只用本轮线索，禁止使用旧运行或预置荣誉。预算为零时跳过荣誉补查。否则现场搜索官网并逐项提交结构化判断，优先完成 priority_reviews，每批刷新全池待查线索。署名重合只影响核验后的计分。最后调用 finish_scholar_retrieval，处理可能的 review_needed，报告 run_id、覆盖和产物路径。"
npm exec --yes --package=@deepseek-ai/dsh@0.2.2-rc.5 -- dsh headless --patch ./integrations/dsh.patch.yml $prompt
```

运行结束后，根据返回的 `run_id` 打开 `runs/dsh/<run_id>/result/`，确认 `04_selected_works.json` 和 `05_citing_candidates.json` 存在，再执行第 4 节的交接检查。需要第三块交接数据时走分阶段工具。`run_retrieval.py` 也可以单独运行确定性检索基线，适合诊断书目与初排，不执行模型查证与两路合并。

### 运行参数

| 配置 | 作用 |
| --- | --- |
| `representative_limit`、`citation_limit` | 代表作数和每篇优先候选的上限 |
| `min_citation_candidates` | 选篇前检查版本合并后至少有多少条候选，不能大于 `citation_limit` |
| `citation_screening.pool_limit`、`discovery_limit` | 初检上限和选篇后扩展检索上限。本例为 100 和 200 |
| `citation_screening.honor_verification_limit` | 不同来源网址的预算，访问失败也占用，同一网址多项主张只计一次。本例为 40，不限制作者人数 |
| `publication_sources` | 本例用 `acl_anthology` 补查论文首页与机构信息 |

[正式输入](../lu_chen_independent.json)只提供目标学者公开线索和调研参数，不提供代表作、引用作者、荣誉或核验网址。也可用[低线索示例](../lu_chen_low_clues.json)测试同名消歧。证据不足时允许停在身份待核验状态。

## 3. 陈露独立 10×10 实跑

2026-12-16，运行 `bcc317f9082b4e5da8e222aba10b7a6d`，上海交通大学 Lu Chen，OpenAlex `A5100605093`。下表取自迁移前最后一次完整独立运行。整理交付版时，原先由外部目录导入的代码迁入本仓库。新运行的选篇、来源与访问情况可能变化。

| 项目 | 结果 |
| --- | --- |
| 书目与引用 | 10 篇代表作，匹配 990 对引用，实际取得 925 对，合并版本后 908 对 |
| 作者 | 3,464 位，取得 3,426 份档案，展示 181 位，实际搜索 27 位 |
| 官方来源 | 尝试 40 个网址，39 个确认发布方，26 个取得可读正文 |
| 核验 | 18 人提交 33 次判断，17 人共 27 项通过，其中 12 项有获评年份 |
| 优先队列 | 100 对，其中 88 对未见原作署名重合 |
| 重要学者引用 | 90 对，其中 30 对未见原作署名重合，覆盖 9 篇代表作 |
| 全文交接 | 两路重合 33 对，合并为 157 对，涉及 129 篇不同的引用论文 |

### 一次真实的模型决定

1. 模型从跨 2 篇代表作出现、h 指数 146 的作者线索中选择 Tat-Seng Chua。用 `"Tat-Seng Chua" "Singapore National Academy of Science" site:nus.edu.sg` 搜到[新加坡国立大学新闻](https://news.nus.edu.sg/nus-researchers-honoured-with-snas-fellowships/)。
2. 工具返回 `source_ref=3c63396ac816407894b7c200798a8c2e`。模型看到 `b3` 的名单、`b11` 的姓名标题和 `b14` 的授予说明。它判断姓在前的名称对应同一位学者，所选块未提供明确年份。以下为该次调用的字段节选。

```json
{
  "block_ids": ["b3", "b11", "b14"],
  "honor": "SNAS Fellow",
  "award_year": null,
  "judgment": {
    "verdict": "supported",
    "recipient_quote": "Professor Chua Tat Seng",
    "honor_quote": "Prof Chua has been elected as SNAS Fellow",
    "year_reason": "该新闻页面块未显示具体年份，无法从原文确认获评年份，故年份传 null。",
    "honor_category": "distinction"
  }
}
```

3. 程序核对本轮来源、姓名和任职机构后返回 `verified`，对应 4 对未见原作署名重合的引用。模型解释里还提到 ORCID，但本页没有抽取到相应链接。以实际校验字段 `identity_basis` 为准，避免把解释中的编号一致当作官网证据。

### 找到的来源和剩余缺口

- [上海交大英文新闻](https://en.sjtu.edu.cn/news-events/news/2434)确认俞凯为 2026 IEEE Fellow。关联的 60 对引用均与原作署名重合，声望加分均为零，仍全部保留在交接中。
- Philip S. Yu 的 UIC 页面多次返回 403，模型换到[清华大学新闻](https://www.bnrist.tsinghua.edu.cn/info/1107/2558.htm)，分别核验 ACM 和 IEEE Fellow，年份留空。
- [微软研究院主页](https://www.microsoft.com/en-us/research/people/jfgao/)可读，但引用池中有三位与 Microsoft 关联的 Jianfeng Gao，ORCID 不同。提交的三项头衔均因身份歧义未通过。
- 最后缺口为多轮 Text-to-SQL 论文 `W3174921180`。模型又查了 6 位作者，仍缺少未见署名重合的荣誉证据。网址预算用完后收尾。这些统计用于安排核查顺序，不能直接证明正面影响。

## 4. 第三块如何接产物

运行目录为 `runs/dsh/<run_id>/result/`，`finish_scholar_retrieval` 返回实际路径。文件由运行生成。

| 文件 | 用途 |
| --- | --- |
| `input.json`、`01_identity.json` | 实际配置和目标学者身份。出现歧义时另有 `01_identity_initial.json`。 |
| `02_work_catalog.json`、`03_attribution.json`、`representative_candidates.json` | 合并书目、逐篇归属证据、短名单及分项得分。 |
| `04_selected_works.json` | 代表作 `works`，含 `openalex_id`、题名和逐篇选篇依据。 |
| `05_citing_candidates.json` | 第三块主入口。每组含 `target_work_id`、`target_title`、`candidates`、`important_scholar_citations`、`fulltext_handoff`。候选详情含 `citing_work_id`、`doi`、`locations`、`version_work_ids`、`honors`、`screening`。 |
| `06_decisions.json`、`07_author_screening.json`、`08_citing_source_reads.json` | 模型决定、作者覆盖与官网原文块。用 `source_ref` 对齐决定和读取证据。论文正文链接从论文详情取用。 |
| `09_author_investigation.json` | 全池作者线索、选人计划、来源预算、停止理由及交接校验数量。`overlap_bonus_excluded` 表示本轮是否启用署名重合不加分规则。`progress` 记录收尾时的未覆盖代表作与未查线索，`stop_basis` 记录收尾依据。线索数与实际搜索人数分开统计。 |
| `10_identity_evidence.json` | 逐次主张、原文块编号、发布方、身份与核验结论。新会话另存 `model_judgment`，便于对照模型判断与程序校验结果。只读网页但未提交的记录查 `08`。 |
| `11_citation_relations.json` | 以同一对 ID 查看自引、原作合作者重合、年份倒挂和疑似多版本标记。标记基于已有元数据，未见重合不能证明独立。早于正式出版可能对应预印本，留给正文环节查证。 |
| `pool_<WorkID>.json` | 每篇代表作的原始引用池和初排，用于追溯版本与重排。 |

### 读取交接队列

第三块只需原来的 `04` 和 `05`。如需区分目标学者参与、原作合作者重合和未见署名重合，可按 `(target_work_id, citing_work_id)` 关联 `11` 中的 `target_author_present` 与 `original_coauthor_present`。同一对可能两个标记都为真，统计时可优先计入目标学者参与组。新增的 `09` 至 `11` 均为可选审计文件。分阶段运行收尾时使用 [交接校验函数](../investigation.py) 检查代表作关联、两路标记、重复对和详情字段。

遍历每组的 `fulltext_handoff`，用 `citing_work_id` 在同组的 `candidates` 与 `important_scholar_citations` 找详情。`fulltext_priority` 表示是否在全文优先队列，`important_scholar_citation` 表示是否关联已核验头衔。同一论文可能引用不同代表作，应按两对分别核查。

将下面的路径替换为实际结果目录。1×1 联调应返回一对，陈露示例返回 157 对。

```powershell
$env:NLP_RESULT_DIR = (Resolve-Path 'runs/dsh/<run_id>/result').Path
@'
import json
import os
from pathlib import Path

result = Path(os.environ["NLP_RESULT_DIR"])
selected = json.loads((result / "04_selected_works.json").read_text(encoding="utf-8"))
groups = json.loads((result / "05_citing_candidates.json").read_text(encoding="utf-8"))
targets = {work["openalex_id"] for work in selected["works"]}
pairs = {}
for group in groups:
    target = group["target_work_id"]
    assert target.rsplit("/", 1)[-1] in targets
    records = {
        work["citing_work_id"]: work
        for field in ("candidates", "important_scholar_citations")
        for work in group.get(field, [])
    }
    for entry in group.get("fulltext_handoff", []):
        citing_id = entry["citing_work_id"]
        pair = (target, citing_id)
        assert pair not in pairs
        pairs[pair] = {"flags": entry, "paper": records[citing_id]}
print(f"{len(targets)} representatives, {len(pairs)} citing pairs")
if pairs:
    first = next(iter(pairs.values()))
    print(first["paper"]["title"], first["flags"], first["paper"]["locations"])
'@ | & $env:NLP_MCP_PYTHON -B -
```

### 核查正文并回填

要让 DSH 接着核查正文，使用[联合补丁](../integrations/dsh_fulltext.patch.yml)替换第 2 节启动命令中的 `./integrations/dsh.patch.yml`，并在提示中指定「检索收尾后用 citation-fulltext-review 核查同一 run_id 的全文队列，允许获取公开 PDF，逐处判读并返回 finish_fulltext_review 的 evidence_path」。[联合 MCP 说明](../integrations/FULLTEXT_MCP.md)

在项目根目录填写本轮运行目录和导出的证据路径，生成报告与星图。已核实的 `ecosystem_evidence.jsonl` 可以放在正文证据同目录，或用 `--ecosystem-input` 指定。

```powershell
$runDir = 'runs/dsh/<run_id>'
$evidencePath = "$runDir/module3_mcp/exports/<快照编号>/citation_evidence.jsonl"
& $env:NLP_MCP_PYTHON -B handoff/module4/build_report.py --dsh-run $runDir --input $evidencePath --include-pdfs --output-dir "$runDir/report"
```

已有 MCP 快照时，可用当前定位器离线重放。程序核对运行编号和原始 PDF 指纹，只沿用标记、页码、偏移、原文和合引状态一致的片段判读。新增片段保留待核查状态。报告将已处理但未定位的论文单列为预检暂缓，尚未处理的任务仍计入待回传。展开“全文交接”可查看原因并跳转星图。

```powershell
python -B handoff/module4/build_report.py --dsh-run $runDir --input $evidencePath --replay --include-pdfs --brief --output-dir "$runDir/report-replay"
```

1. 用 `locations` 的开放 PDF 或落地页、DOI、`version_work_ids` 找可读版本，记录实际使用的 URL 和版本。
2. 在引用论文的参考文献里用代表作 DOI 或题名确认条目，再定位对应的正文引文标记。以 `(target_work_id, citing_work_id)` 关联，一对可保存多处原文。
3. 每条证据记录证据编号、使用版本或 URL、页码或小节、引文标记和原文片段。基于原文标注背景提及、正面评价、方法采用或扩展等作用。缺全文、未定位、正文不足以判断时分别保存状态。最小验收要求能从一对论文的记录回查一处原文和对应判断。
