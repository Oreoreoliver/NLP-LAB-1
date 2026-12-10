# 学者引用调研智能体 · 检索模块交接

本仓库交付课程项目的前两个模块。输入目标学者和调查重点，输出身份核验、可归属的论文目录、代表作，以及供正文调查使用的后续引用候选。已跑通 DeepSeek Harness（DSH）分阶段调用，模型在同名消歧、代表作选择和引用作者头衔补查三个环节作决定。第三模块接手下载和定位正文中的引用，第四模块据此整理证据和报告。

## 1. 当前框架与流程

- **智能体运行时**使用 DSH `0.2.2-rc.5`。项目 [Skill](.dsh/skills/scholar-citation-retrieval/SKILL.md) 指示模型如何读工具返回、选下一步，并提交理由。
- **工具与状态**由 [MCP 适配层](integrations/dsh_mcp.py) 和 [分阶段检索](staged_retrieval.py) 实现。[DSH 补丁](integrations/dsh.patch.yml) 通过 stdio 启动 Python MCP 服务。工具沿同一个 `run_id` 传递状态，检查阶段、候选 ID 和核验预算，把结果保存为 JSON。
- **数据与规则**复用 Scholars-Profiles 的身份消歧、书目和缓存能力。项目补充逐篇归属核验、代表作打分、OpenAlex 反向引用检索、版本合并与头衔核验。其中 DBLP、ORCID、OpenAlex 和 Crossref 提供书目与身份线索，引用作者的荣誉来源由模型在检索之后现场发现，程序再核对原页面。
- **基线入口** [run_retrieval.py](run_retrieval.py) 可脱离模型运行，按确定性规则完成检索，适合隔离排查数据和工具。后续集成可以直接消费输出 JSON。

```mermaid
flowchart TD
    A["用户给定姓名、线索、调查重点和数量上限"] --> B["resolve_identity · 返回身份结果或候选冲突"]
    B --> C{"身份已确认？"}
    C -->|否| D{"模型选择补查策略或停止"}
    D -->|补查| E["check_identity · 查主页、出版记录或候选 ORCID"]
    E --> C
    D -->|停止| K["finish_scholar_retrieval · 保存停止理由与当前进度"]
    C -->|是| F["list_representative_candidates · 核验归属并列出得分"]
    F --> G["模型选篇并给出逐篇理由 → select_representatives"]
    G -->|有入选论文| H["search_citing_works · 查询、合并版本、初排"]
    G -->|无可选论文| K
    H --> I{"列出全池作者，模型判断哪些值得查"}
    I -->|核验| J["web_search → verify_discovered_honor · 发现并查证官方来源"]
    J --> I
    I -->|收尾| K
    K --> L["保存产物与决策记录，按 run_id 查询"]
    L -->|任一路线索可用| M["交接第三块 · 全文优先论文与重要学者引用，合并去重后定位原文"]
```

## 2. 工具、实现与判分

DSH 展示的工具名带 `mcp__nlp_lab__` 前缀。下表用注册时的短名。

| 工具 | 怎么实现 | 规则与模型选择 |
| --- | --- | --- |
| `resolve_identity` | 从项目 JSON 或内联姓名、机构和主页建立运行，调用上游消歧，返回候选及冲突理由 | 两种输入方式二选一。普通身份判定查看最高分与前两名分差，默认阈值分别为 0.88 和 0.10。已验证的稳定 ID 或出版证据也参与判定。身份待定时，工具返回可执行的下一步。 |
| `check_identity` | `homepage_publications` 从公开主页取实验室线索，沿 Crossref 出版记录、ORCID、OpenAlex 核对；`candidate_orcid` 另外用模型指定候选的 ORCID 约束这条证据链 | 姓名、学校与实验室需落在同一作者署名，至少两个不同 DOI 支持唯一 ORCID，才能用其回查 OpenAlex。模型选择策略和理由，每次运行最多三次补查，同一策略与候选组合只能尝试一次。证据不足时继续保留待核验状态。 |
| `list_representative_candidates` | 合并论文目录，逐篇检查已确认的 DBLP 作者书目、作者公开 ORCID 作品 DOI，或输入配置中的人工核验记录 | 只有归属核验通过且有 OpenAlex Work ID 的论文能参与。已知 DOI 可补查 Work ID。可要求每篇达到最低候选量，按版本合并后的候选数量判定。工具返回排序后的短名单、分项、摘要摘录及年份，短名单最多 `max(12, representative_limit)` 篇。 |
| `select_representatives` | 接收模型选定的 Work ID 及逐篇理由，保存代表作 | 校验 ID 来自本轮短名单、无重复且不超上限。模型可依据调查重点、主题和时期选择低于排在前面的论文。固定分数和用户调查重点分别提供给模型。 |
| `search_citing_works` | 用 OpenAlex `referenced_works:<代表作 Work ID>` 找后续引用，按年份和文献类型筛选，合并版本，保存原始候选池和初排 | 池较大时约三分之一容量留给近期论文，其余来自高被引记录。返回全文优先前 K 条和预算外记录，整个已检索池均可继续核验作者。 |
| `list_citing_author_leads` | 一次返回所有代表作在相关性和作者学术记录排序下的首屏线索，保留各自名次 | 避免只在部分代表作中展开发表记录。模型可从不同代表作挑选实际作者，再用窄查询看其论文和历史机构。 |
| `list_citing_authors` | 全池按 OpenAlex ID 批量取档案，ORCID 相同时合并记录。分页呈现论文、署名机构、学术记录和查证状态 | 支持按相关性或 OpenAlex h-index 查看。模型综合主题、关联论文数、学术记录和身份线索选择查证对象。 |
| `plan_citing_author_search` | 按该引用作者真正署名的机构查 OpenAlex，拿到机构域名并生成姓名与荣誉检索式 | 每轮现场计算，供 DSH 的 `web_search` 查作者档案与获奖报道。 |
| `read_citing_author_source` | 读取模型在本轮搜索找到的真实 URL，返回原文证据块和 `source_ref` | 发布方、重定向、HTTP、预览及 PDF 正文均在这一步检查。未取得可信原文时返回下一步动作。读取动作及其内容保存在 `08_citing_source_reads.json`。 |
| `verify_citing_author_evidence` | 提交本次运行里读取的 `source_ref` 和原文块 ID；身份别名可另附本轮已读取的机构人物档案 | 再核对正文指纹、相关证据与作者归属，通过后才写入荣誉和分数。 |
| 兼容入口 `verify_discovered_honor` | 模型用实际作者姓名和机构搜索，从搜索结果选择网页，提交查询词、URL、头衔、年份和理由。工具打开网页复核 | 核对官方域名和作者身份，优先用 ORCID。可用署名或历史机构官网，也可用经 OpenAlex 或 ROR 确认域名的颁奖机构官网。颁奖机构页面需提供匹配的 ORCID 或在获奖人条目明确写出吻合的机构。核验更新排名与重要学者引用清单。可以用 `citation_screening.honor_verification_limit` 显式限制本轮打开的查证网页数。省略时没有固定网页数上限。 |
| `record_citing_author_search` | 记录模型搜索后找不到可靠来源、或搜索服务不可用 | 区分已搜索未证实与尚未搜索，持久化查询词和原因。 |
| `verify_citing_author` | 兼容显式配置的已有官方来源 | 仍可用于查一条已配置的来源。样例默认通过搜索发现来源。 |
| `finish_scholar_retrieval` | 保存模型的停止理由和交接路径 | 允许带着待核验或缺失结果收尾，交接以实际阶段和文件为准。`complete` 表示本轮检索收尾。 |
| `get_retrieval_summary` | 按 `run_id` 读既有状态、计数和文件路径 | 只读取产物，不重新检索。 |
| `run_scholar_retrieval` | 一次调用执行 CLI 基线，按确定性规则串起已有步骤 | 可用于工具与数据层排查。基线按年份分段和主题覆盖补充代表作选择，分阶段入口才会为选篇逐篇记录模型理由。 |

**身份候选分。** 上游加权项为姓名相似 .68、规范化姓名完全相同 .10、跨源一致性 .08、合并记录 .06、机构 .08、主题 .05、主页 .12、ORCID 匹配 .12、显式 DBLP/OpenAlex ID 匹配 .20，总分封顶 1。显式提供且匹配的稳定 ID 使候选分至少为 .99，最终接受还要经过身份核验规则。

**代表作分。** `0.50 × 主题相关性 + 0.30 × 被引强度 + 0.15 × 元数据完整性 + 0.05 × 通讯作者标记`。主题分看论文词项覆盖研究线索及已核验书目的主题词。被引强度为 `ln(1 + 本文被引数) / ln(1 + 最高被引数)`，全为零时得 0。元数据项依次检查摘要 .45、关键词 .25、DOI 或 OpenAlex ID .15、开放链接 .15。通讯作者项取该论文是否有任意作者被标为通讯作者。详见 [代表作打分](representative_selection.py)。

**全文优先分。** 分阶段运行默认按 `0.70 × 标题与摘要相关性 + 0.15 × 开放全文线索 + 0.15 × 已核验作者声望` 排序。相关性按代表作词项覆盖，稀有词权重较高，代表作标题词加倍；匹配候选标题计全分，只匹配摘要计 .65。候选缺摘要时记录 `abstract_available`。开放 PDF、开放落地页、无开放线索分别计 1、.5、0。平分时按候选自身被引次数降序，再按 Work ID。相同 ID 或 DOI 的版本归并，跨 ID 的预印本和发表版需满足标题、第一作者稳定 ID 和年份条件。CLI 基线使用其原确定性评分。

**时间与声望。** 对每位获验证的作者，只取最有权重的一条头衔；论文取作者中的最大值。默认时间系数依次为发表前 1、同年无法区分先后 .9、发表后 .8、时间未知 .8，对应 15、13.5、12、12 个百分点。年份相同且两个确切日期都有证据时，按日期比较。获评与公告日期分别保存。未找到证据的声望贡献暂为零，状态为 `no_verified_evidence`。权重和时间折扣可用 `citation_screening.citation_scoring.weights` 与 `citation_screening.citation_scoring.award_timing` 调整，分值和生效配置随运行输出。

**作者查证。** 从全引用池批量筛查作者。OpenAlex 收录的论文数、被引与 h-index 只提供搜索线索。模型在不同作者之间先展开，再按证据补查。同一位作者已核实一项荣誉后，仍可提交其他有日期或影响评分的官方荣誉，保留全部来源。工具分别记录初步候选页返回范围、实际搜索人数和核验人数。默认样例无需预置人名、公告或荣誉名单，正式荣誉的名称来自官方页面。完整运行先读取来源，再选择原文证据提交核验。保持 `important_scholar_citations` 独立输出，全文队列之外的已核验引用仍可进入 `fulltext_handoff`。以代表作和引用论文 ID 去重。正面评价、采用与扩展由第三块依据引用原文判断。

**来源打不开时。** 核验工具保留可用的 HTTP 错误信息，并根据本轮作者姓名、论文署名及历史机构、ORCID 和待证实的荣誉生成备用搜索方向。模型可换到大学获奖新闻、教师主页或另一份官方获奖名录，并继续打开原页核证。相同网页无需重新提交。只找到搜索摘要、身份仍有冲突，或用户配置的查证额度耗尽时，保留待核验并记录实际阻碍。

**来源核验诊断。** `source_check` 记录发布域名、最终地址、HTTP 状态、文档类型、可读性和拒绝原因。把颁奖机构和页面发布机构分开提交。机构官网指向公开附件时，用 `official_linking_url` 核对外链来历。PDF 读取正文并保存页码；预览壳和空响应单独标记。网页含获奖名单时，从匹配的同一行读取获奖人、奖项、等级和授予年份。如果正文使用简写或不同语言的姓名，可提交同时绑定两种姓名的机构人物页。`honor_sources` 汇总不同来源数、可确认为官方的来源数、已读到正文的来源数和各类核验结果。

## 3. 真实运行中的模型决策

第 3.1–3.3 节来自早期 DSH 实跑 `780d287f7e0d4636b7e217ddf1cacdc5`。用户任务是用 `lu_chen_low_clues.json` 调查上海交大 Lu Chen，重点为**任务型对话与图结构建模**，取 3 篇代表作，各取 5 条候选。工具输入和返回经过节选，模型原话来自模型实际提交的 `reason` 字段。结果为 3 篇代表作、15 条引用候选、6 条持久化决策记录。

### 3.1 确认目标学者：从同分候选转向论文署名

这个环节要找的是**上海交大做对话研究的 Lu Chen 的 OpenAlex 作者档案**。输入文件给了姓名、学校和主页线索，没有提供目标作者的 ORCID 或 OpenAlex ID。

1. **第一次成功的搜索返回了 10 个候选，排在最前面的两人同分。** 两人各得 0.860，所以前两名分差为 0.000。最高分低于 0.880 的接受门槛，分差也低于 0.100 的区分门槛。当时 DBLP 响应无法解析，工具返回 `identity_review`，等待补查。

   | 初搜位置 | OpenAlex 作者档案 | 得分 | 记录中的方向 |
   | --- | --- | --- | --- |
   | 1 | Chen Lü（`A5100605099`） | 0.860 | 故障诊断 |
   | 2 | Luonan Chen（`A5012283696`） | 0.860 | 生物信息学 |

   最后确认的作者 ID `A5100605093` 没出现在这 10 个候选里。在原名单中比较这两个人，无法找到目标作者。

2. **模型决定利用主页找论文署名。** 工具允许模型检查某个候选的 ORCID、沿主页查出版记录，或停止。模型调用了 `check_identity(strategy="homepage_publications")`，理由里写道“因此唯一有区分度的外部线索是配置给出的主页 https://coai-sjtu.github.io/”。该主页给了工具更具体的检索条件：上海交大 **X-LANCE Lab**。

3. **工具用论文署名确定 ORCID，再用 ORCID 找到新的作者档案。** 例如，Crossref 的 DOI `10.1145/3616855.3635753` 记录在同一位作者名下列出 `Lu Chen`、`X-LANCE lab, Shanghai Jiao Tong University` 和 ORCID `0000-0001-8687-4806`。本次共有 5 个不同 DOI 支持这同一个 ORCID，超过工具要求的至少 2 个。ORCID 是跨论文使用的研究者标识。工具拿它查 OpenAlex，得到此前未出现的 `A5100605093`，并校验返回的姓名和 ORCID 一致。身份状态变为 `identity_confirmed`，模型随后请求这个作者的论文目录。

这里的判断过程可以回查 `01_identity_initial.json`、`06_decisions.json` 里的 `publisher_evidence` 和最终的 `01_identity.json`。首次成功搜索之前，模型曾因同时传配置文件和内联姓名而收到参数错误，那次没有产生候选。重试只传了 `{"input_config":"lu_chen_low_clues.json"}`，所以输出中的 `research_focus` 为空，模型仍沿用会话中的调查重点。

### 3.2 读取候选与得分 → 选出三篇代表作

工具返回 10 篇候选及各自的年份、刊会、被引数、分项和摘要摘录。下表展示其中四篇，以及模型调用 `select_representatives` 提交的选择和理由片段。

| 模型收到的候选 | 固定分 / 被引数 | 模型实际选择 |
| --- | --- | --- |
| AgentGraph，`W2946824041` | 0.887712 / 52 | 入选。理由含“任务型对话与图结构建模两条主线交汇的核心工作”。 |
| Structured Dialogue Policy with Graph Neural Networks，`W2882101086` | 0.867792 / 37 | 入选。理由含“方法提出—通用化扩展”。 |
| DFM，`W4411965829` | 0.811904 / 12 | 未入选。模型在 ShadowGNN 的理由中写道“但发表过新、引用信号弱”。 |
| ShadowGNN，`W3170698273` | 0.747175 / 81 | 入选。理由含“补充图结构建模轴线的独立高影响力代表”。 |

ShadowGNN 的固定分排第六。模型提交的是第一、第二和第六名，并逐篇写明用途，体现了本次调查重点对最终选篇的影响。

### 3.3 旧版实跑记录：用预置公告核验引用作者

这里的“公告”是学校或学术机构公开发布的获奖消息。本次的 `announcement-1` 是 [honor_announcements.json](honor_announcements.json) 中第一条来源的工具编号，对应 Harvard SEAS 在官网发布的 2014 年 ACM Fellow 新闻。它只在**已经找到引用论文之后**使用。问题是“这篇引用论文的作者是否拿过这个头衔，能否把它计入候选排序？” 第 3.1 节确认目标学者 Lu Chen 用的是主页与论文署名。

程序先看引用论文里的作者及署名机构，再用公告标题核对获奖者姓名、头衔和年份。该次运行按**同名、署名机构相符、待核验作者中无同机构同名冲突**这套规则采信；公告本身未提供作者 ORCID。头衔证实且获授年份早于论文发表年份，候选论文的优先分加 0.15。

1. **工具返回。** 对 AgentGraph，`search_citing_works` 把 Michael Mitzenmacher（`a5062318856`）列为待核验候选。其关联论文的最高文本相关性约 0.056，这个数衡量题名和摘要的相似程度。工具给出 Harvard 的两条获奖公告，预估证实后两篇论文可能从第 18、26 位进入第 2、3 位。
2. **模型回复。** 模型提交的关键参数为 `{"target_work_id":"https://openalex.org/W2946824041","author_id":"a5062318856","source_id":"announcement-1"}`，同时在 `reason` 中写道“对最终至多 5 条名单影响最大；但其 max_relevance 仅 0.056，很可能是同名/机构误配，先用公告-1 核实身份再决定是否采信。”
3. **工具结论和名次变化。** 核验返回 `verified`，证据为 Michael Mitzenmacher 获得 2014 年 ACM Fellow，匹配依据为姓名与论文署名机构。前者从 0.189526、18 位升到 0.339526、2 位，Work ID 为 `W4404313088`，题名 *Fast Inference for Augmented Large Language Models*。后者从 0.179448、26 位升到 0.329448、3 位，Work ID 为 `W4412572711`，题名 *Queueing, Predictions, and Large Language Models: Challenges and Open Problems*。两篇各因核验加 0.15，文本相关性分保持原值。[Harvard SEAS 官方公告](https://seas.harvard.edu/news/michael-mitzenmacher-and-stuart-shieber-named-2014-acm-fellows)
4. **模型继续检查并收尾。** 对 ShadowGNN，模型先后用两条公告核查 Naomi Saphra，两次均返回 `no_verified_match`，排名无变化。模型随后调用 `finish_scholar_retrieval`，理由节选为“且剩余可核验作者(Shahout/Lao/Yu)的 possible_entries_if_confirmed 均为空”。工具结束本轮。全文模块仍需定位原文，才能判断两篇新入选论文如何使用或评价代表作。

原运行的 `01_identity_initial.json`、`representative_candidates.json`、`04_selected_works.json` 和 `06_decisions.json` 对应上述三个决策环节。本机 DSH 日志保留工具返回和模型调用参数，运行目录为 `runs/dsh/780d287f7e0d4636b7e217ddf1cacdc5/result/`。README 可以独立阅读，运行目录由工具生成。重新运行的数据、名次和模型选择会随来源及模型响应变化。

### 3.4 早期动态查证实跑：没有预置公告，核验队列外作者

DSH 运行 `0742024a07bd4e6c888c76068caf4890` 只选 AgentGraph 为代表作，引用池为 40 篇，全文优先上限为 1。输入省略了预置公告和头衔配置。这次回归用提示词列举了两位需要验证的作者，模型从全池返回的实际作者中确认对应档案，用 `web_search` 查找官网，再提交发现的 URL 给 `verify_discovered_honor`。

| 模型实际搜索 | 工具核验后的记录 |
| --- | --- |
| `Michael Mitzenmacher Harvard ACM Fellow 2014` | 确认为 2014 年 ACM Fellow。两篇引用论文 `W4404313088` 和 `W4412572711` 分别排第 18、26 位，荣誉早于两篇论文发表。[Harvard SEAS 官方新闻](https://seas.harvard.edu/news/michael-mitzenmacher-and-stuart-shieber-named-2014-acm-fellows) |
| `Maarten de Rijke University of Amsterdam ACM Fellow 2024` | 教师荣誉页的首次查询未获证实。阿姆斯特丹大学实验室新闻明确写出 2024 年，核验成功。论文 `W3047710101`（第 11 位）记录为发表后获得，`W4405945620`（第 30 位）记录为同年。[IRLab 官方新闻](https://irlab.science.uva.nl/2025/02/04/maarten-de-rijke-selected-as-acm-fellow-2024/) |

`candidates` 仍只有原来的 `W7131796026`。上述 4 篇队列外论文进入 `important_scholar_citations`，合并到 `fulltext_handoff` 后共有 5 条可交接线索。这个早期版本的声望证据未进入排序分。当前版本按第 2 节打分；两路的论文都还需要定位正文引用。

### 3.5 评分与作者覆盖的无点名验收

运行 `68c5213d753f46df972b22919fceb09e` 在 AgentGraph 的 40 篇引用池中识别了 132 位作者，批量取得 131 位的 OpenAlex 档案。任务未指定任何待查作者，也未提供公告和荣誉记录。本轮模型实际搜索 11 人，其中 4 人的 6 个页面进入核验工具，核验通过 1 人。仍有 121 人未搜索，另有 10 人已搜索但未证实。

模型从交大实验室官网核验了该作者的 IEEE Fellow 头衔。该页面未提供获评年份，所以按未知时间系数 .8 计分，给 12 篇关联引用记录各增加 0.12，仍以原文核查区分引用作用。[交大实验室官方资料](https://x-lance.sjtu.edu.cn/~kaiyu/index.html)

另一轮独立验收 `245b82d9bd5944e2a2c7927f070f950d` 仍未指定作者。模型搜索了 12 位作者，对其中 9 位提交了 20 次网页核验，确认 Maarten de Rijke 获选 2024 年 ACM Fellow。还有 120 人未搜索，11 人搜索过但未证实。[IRLab 官方新闻](https://irlab.science.uva.nl/2025/02/04/maarten-de-rijke-selected-as-acm-fellow-2024/)

同一套评分另用实际官方页面重验了现有记录，分别得到发表前 0.15、同年 0.135、发表后 0.12 三档贡献。该重验用已知的证据页检查数值；上面的覆盖测试由模型自行选人和找网页。

### 3.6 独立官网备用来源实跑

定向回归 `85cb24188ca145a0b9a0aa1f34335395` 复用已检索的 AgentGraph 引用池，要求模型验证 Michael Mitzenmacher，但没有提供网页 URL。模型先搜索 ACM 获奖档案，提交后收到 `no_verified_match`。工具返回按作者与署名机构生成的检索式，模型改用哈佛工程学院的官网新闻，成功核验 2014 年 ACM Fellow，并记录两条相关引用线索。所有核验来源均由模型在本轮搜索发现。网页返回 HTTP 503 的分支也通过了模拟回归测试。[哈佛官方新闻](https://seas.harvard.edu/news/michael-mitzenmacher-and-stuart-shieber-named-2014-acm-fellows)

### 3.7 多人获奖公告回归

俞凯 10×10 原运行 `d46ddd69636443ed8a55a0b569e85066` 留下了两条漏判的高校公告。旧规则要求获奖人、头衔和年份落在同一个文本块里。修订后，工具在同一篇官方新闻内分别核对标题所指的荣誉、明确把目标学者列为获奖人的段落，以及新闻所述的获评届次或生效年份。三个文本片段分开保存，继续校验官方域名和身份。网页发布日期不作为获评年份。同页仅被引用、致贺或提名的人不会依据这条补查规则获得荣誉。

在只重验这两条来源的独立运行 `81f1b1cd91894c9f8ec45038dbc61da7` 中，Shinji Watanabe（2023 年）和 Wenwu Wang（2026 年）均通过 IEEE Fellow 核验。10 篇代表作维持不变，每篇仍交付 10 条全文优先候选；9 条关联引用记录获得了有出处的头衔证据，去重合并后有 101 条交接记录。[CMU 公告](https://www.cs.cmu.edu/news/2022/2023-ieee-fellows) · [萨里大学公告](https://www.surrey.ac.uk/news/two-surrey-professors-elected-ieee-fellows-2026)

### 3.8 完整调研与同源复核的对照

一次完整重跑 `43e674281a764e18b518c41ebb573e03` 搜到了 Shinji Watanabe 的 ISCA Fellow 新闻，未提交单独检验时用的 IEEE 公告，也未提名 Wenwu Wang 做查证。Wenwu Wang 所关联代表作的作者相关性排序是第 98 位，学术记录排序是第 6 位。上一版模型只为一篇代表作打开过后者。另一处差异是，程序会把确认过一项荣誉的作者移出可核验名单，新版本将核验范围固定为该代表作最初的合格作者池。同一作者可以验证不同荣誉和年份。

新一轮独立运行 `9bd907b9dfc94d22bbd716dfd3f752ea` 对十篇代表作都返回两种排序的首屏，共涉及 205 位去重作者。模型选了其中 11 位搜索，送核验 10 位的 18 个网页，本轮均未通过核验。输出仍是 10×10 条全文优先候选。

同源复核 `d0de58e4234e485286a6cb603f8a3637` 保留上述完整运行的选篇和引用池，把两轮历史会话已发现的三条官方来源重新交给同一个分阶段核验工具。Watanabe 的 ISCA Fellow 及 2023 年 IEEE Fellow 均保留，Wenwu Wang 的 2026 年 IEEE Fellow 也核验通过。全文队列仍为 100 条，共有 9 条带已核验头衔的引用线索，去重后的交接为 101 条。独立运行继续现场发现来源；同源复核用于把查证规则的结果和模型具体搜索到了什么分开比较。

### 3.9 新来源诊断的独立 10×10 验收

俞凯独立运行 `5e1ba9fb78604c56b873cfb67f373365` 从新 DSH 会话、新 HTTP 缓存开始，没有预置引用作者、获奖名录或网页。检索交付十篇代表作、每篇十条全文优先候选。模型搜索 10 位作者，对其中 9 位提交 19 次核验，涉及 18 个不同 URL。14 个 URL 的官方发布方得到确认，8 个取得可读正文。

初跑发现长荣誉名称与标题所用缩写仍可能漏匹配。增加该格式回归后，`85c42cf48efb42bdb54b204706c190c3` 只复核这次独立运行现场发现的可读页面，没有新增或从历史运行填入网址。1 次核验通过，确认 Wenwu Wang 获评 2026 年 IEEE Fellow。其余 18 次提交分别为 6 次访问失败、4 次发布方未确认、4 次身份未确认和 4 次未提取到足以支持主张的证据。7 条引用记录带有已核验头衔，最终交接 101 条。逐条输入和诊断保存在本地复核运行的 `06_decisions.json`。[萨里大学获奖报道](https://www.surrey.ac.uk/news/two-surrey-professors-elected-ieee-fellows-2026)

### 3.10 先读原文、再核验的独立验收

冻结代码 `f4eb13e` 后，新 DSH 会话 `004cd6f83511475b9923da3b3bd09c0e` 使用空缓存重跑俞凯 10×10。输入只含目标学者的线索和选篇参数，未提供引用作者、荣誉、历史网页或公告清单。模型搜索 10 位作者，读取 23 个不同网址，确认 19 个官方发布方，12 个取得可读正文。对 6 位作者提交了 9 次带原文块的核验，5 位在会话结束前通过。每条通过记录均关联同一会话的 `source_ref`、块编号和匹配的正文指纹。

通过的是 Gaël Richard（2020 Grand Prix IMT-Académie des Sciences）、Wenwu Wang（2026 IEEE Fellow）、钱彦旻（2025 睿远青年科技奖）、Shinji Watanabe（2023 IEEE Fellow）和 Maarten de Rijke（ACM Fellow，本轮年份留空）。去重后的交接为 106 条，其中 21 条关联已核验头衔，全文优先队列仍为十篇各十条。

读取环节的 11 次未获得正文分别为 4 次 HTTP 失败、3 次空响应、4 次发布方确认失败。读到原文后的 4 次未通过提交分别为 3 次身份未证实、1 次原文未能支持所提交的荣誉时间。逐条记录保存在本地运行的 `independent-acceptance.md`、`06_decisions.json` 与 `08_citing_source_reads.json`。

## 4. 启动方式

在本仓库根目录运行。需要 Python 3.10+、Node.js/npm。以下为 Windows PowerShell 示例，已检出上游仓库时可直接使用已有目录。验证使用 Scholars-Profiles `f3af754`，DSH 源码标签 `dsh-v0.2.2-rc.5`，运行时由 npm 获取固定版本。

```powershell
git clone https://github.com/Oreoreoliver/Scholars-Profiles.git ../Scholars-Profiles
git -C ../Scholars-Profiles checkout f3af754
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r integrations/requirements.txt -r ../Scholars-Profiles/xlab/skills/scholar_profile_v2/requirements.txt
$env:NLP_MCP_PYTHON = (Resolve-Path ./.venv/Scripts/python.exe).Path
$env:NLP_PROFILES_REPO = (Resolve-Path ../Scholars-Profiles).Path
```

DSH headless 从进程环境读 `DEEPSEEK_API_KEY`。若当前终端尚未配置，可在 PowerShell 7 用 `$env:DEEPSEEK_API_KEY = Read-Host 'DeepSeek API Key' -MaskInput` 输入。OpenAlex 密钥可通过 `OPENALEX_API_KEY` 提供。也可用下方命令启动 Web，在 Models 页面配置凭据，再选择本仓库目录并输入同样任务。

```powershell
npm exec --yes --package=@deepseek-ai/dsh@0.2.2-rc.5 -- dsh web --patch ./integrations/dsh.patch.yml
```

默认缓存为 `runs/.cache`，可用 `NLP_RETRIEVAL_CACHE` 为 MCP 指定目录。可选配置见 [完整线索样例](lu_chen.json) 和 [弱线索样例](lu_chen_low_clues.json)。两项数量字段为 `representative_limit` 和 `citation_limit`，均表示上限。若规定每篇必须先筛得足量候选，再加 `min_citation_candidates`，其值不能超过单篇候选上限。要用当前工具复跑此前的调查主题，把下方最小联调命令中的任务换成“用 scholar-citation-retrieval Skill 和 lu_chen_low_clues.json 调查任务型对话与图结构建模，最多 3 篇代表作，每篇最多 5 条引用候选。使用分阶段工具，按证据决定是否补查身份与头衔，保留理由和产物路径”。

## 5. 产物与最小联调

DSH 文件写到 `runs/dsh/<run_id>/result/`。从最终工具返回的路径进入该目录。CLI 直接写到 `--output-dir` 指定的新目录。

| 文件 | 内容与用法 |
| --- | --- |
| `input.json` | 本轮实际用的身份线索、数量和筛选配置。 |
| `01_identity_initial.json`、`01_identity.json` | 初始歧义快照（触发补查时）和当前身份结果。 |
| `02_work_catalog.json`、`03_attribution.json` | 合并书目、来源诊断和逐篇归属证据；有补充来源时还会生成 `work_attribution_sources.json`。 |
| `representative_candidates.json` | 归属核验后的短名单、评分和覆盖检查。 |
| `04_selected_works.json` | 入选代表作 `works`，含 `openalex_id`、题名、元数据及选篇依据。 |
| `05_citing_candidates.json` | 每篇代表作的 `target_work_id` 及 `candidates`，保留 `citing_work_id`、DOI、`locations`、`version_work_ids`、筛选分、头衔和预算外记录。查找待核验作者看 `authors_needing_review`。`important_scholar_citations` 保留全池中已核验的重要学者引用，`fulltext_handoff` 给出两路去重后的 Work ID 和入选标记，`screening.citation_context_status` 标记仍需正文核查。 |
| `pool_<WorkID>.json` | 分阶段入口保存的原始候选池与初排名，供同池重排和回查。 |
| `06_decisions.json` | 触发依据、模型提交的逐篇选择与理由、补查来源、结果、排名变化和停止理由。 |
| `07_author_screening.json` | 全池作者与引用论文关联、合并标识、OpenAlex 档案及外部查询诊断。运行摘要与决策日志共同说明搜索和核验覆盖。 |

### 5.1 跑 1 篇代表作 × 1 条引用候选

```powershell
npm exec --yes --package=@deepseek-ai/dsh@0.2.2-rc.5 -- dsh headless --patch ./integrations/dsh.patch.yml "用 scholar-citation-retrieval Skill 跑最小交接验证。用 lu_chen.json，重点任务型对话的图结构建模，最多 1 篇代表作、每篇最多 1 条引用候选。使用分阶段 MCP 工具，走到候选队列即可，头衔补查这次可跳过。结束后只报告 run_id、两篇论文的标题和产物路径。"
```

联调已用真实 DSH 模型验证，运行 `a0ca017ed614476aa2715ac73d13bf47` 选中 *Structured Dialogue Policy with Graph Neural Networks*（`W2882101086`），唯一引用候选是 *AgentGraph: Toward Universal Dialogue Management With Structured Deep Reinforcement Learning*（`W2946824041`，DOI `10.1109/TASLP.2019.2919872`）。AgentGraph 在前面的 3×5 运行也作为代表作被追踪。这里它引用了另一篇更早的论文，因此出现在另一组的候选侧。

**独立验证作者查证。** 使用相同入口把任务文字换成「用 lu_chen.json 开始，选 AgentGraph 作唯一代表作，全文优先上限 1。根据全池返回的作者自行选择不同作者现场查证，使用 relevance 和 academic_record 两个查看顺序。报告查过多少作者、证实多少作者、还有多少未查。」这两个数量上限独立于动态查证的覆盖。样例运行不写入任何预先收集的引用者荣誉或公告。`get_retrieval_summary` 的 `author_screening` 区分了档案取得、已搜索、已核验和未搜过；`dynamic_honor_coverage` 显示提交到核验工具的作者数和页面数。

若要在没有模型调用的情况下检查检索工具，用以下基线命令。重跑时换一个新输出目录。可以用同一命令将上限设为 8 和 10。

```powershell
& $env:NLP_MCP_PYTHON -B run_retrieval.py --profiles-repo $env:NLP_PROFILES_REPO --input lu_chen.json --output-dir runs/handoff-cli-1x1 --representative-limit 1 --citation-limit 1
& $env:NLP_MCP_PYTHON -B -m unittest discover -s tests
```

### 5.2 交给正文模块验收

1. 从 `04_selected_works.json` 读唯一代表作。检查 `05_citing_candidates.json` 中只有一组且 `returned_count` 为 1，`target_work_id` 的尾部与代表作 `openalex_id` 相同。
2. 用该组第一项的 `citing_work_id`、DOI 和 `locations` 寻找可读版本，优先尝试开放 PDF，并记下实际版本和来源。候选的 `version_work_ids` 可用于同一论文的版本回查。
3. 正式交接时以每个代表作分组下的 `fulltext_handoff` 为入口，按两个 Work ID 关联 `candidates` 与 `important_scholar_citations` 中的记录。在引用论文的参考文献中确认代表作，再定位正文中的引用标记。按 `target_work_id` 与 `citing_work_id` 保存一条包含来源、页码或小节、原文片段和证据编号的记录。若定位成功，再据原文写一条关于引用作用或评价的结论；缺全文或定位失败时保留具体状态。
