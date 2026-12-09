# 学者引用调研智能体 · 检索模块交接

本仓库交付课程项目的前两个模块。输入目标学者和调查重点，输出身份核验、可归属的论文目录、代表作，以及供正文调查使用的后续引用候选。已跑通 DeepSeek Harness（DSH）分阶段调用，模型在同名消歧、代表作选择和引用作者头衔补查三个环节作决定。第三模块接手下载和定位正文中的引用，第四模块据此整理证据和报告。

## 1. 当前框架与流程

- **智能体运行时**使用 DSH `0.2.2-rc.5`。项目 [Skill](.dsh/skills/scholar-citation-retrieval/SKILL.md) 指示模型如何读工具返回、选下一步，并提交理由。
- **工具与状态**由 [MCP 适配层](integrations/dsh_mcp.py) 和 [分阶段检索](staged_retrieval.py) 实现。[DSH 补丁](integrations/dsh.patch.yml) 通过 stdio 启动 Python MCP 服务。工具沿同一个 `run_id` 传递状态，检查阶段、候选 ID 和核验预算，把结果保存为 JSON。
- **数据与规则**复用 Scholars-Profiles 的身份消歧、书目和缓存能力。项目补充逐篇归属核验、代表作打分、OpenAlex 反向引用检索、版本合并与头衔核验。其中 DBLP、ORCID、OpenAlex 和 Crossref 提供书目与身份线索，头衔以配置允许的官方公告为证据。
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
    H --> I{"模型判断是否值得查引用作者的获奖公告"}
    I -->|核验| J["verify_citing_author · 查官方证据，证实则重排原候选池"]
    J --> I
    I -->|收尾| K
    K --> L["保存产物与决策记录，按 run_id 查询"]
    L -->|候选队列可用| M["交接正文核查 · 定位引用及其作用或评价"]
```

## 2. 工具、实现与判分

DSH 展示的工具名带 `mcp__nlp_lab__` 前缀。下表用注册时的短名。

| 工具 | 怎么实现 | 规则与模型选择 |
| --- | --- | --- |
| `resolve_identity` | 从项目 JSON 或内联姓名、机构和主页建立运行，调用上游消歧，返回候选及冲突理由 | 两种输入方式二选一。普通身份判定查看最高分与前两名分差，默认阈值分别为 0.88 和 0.10。已验证的稳定 ID 或出版证据也参与判定。身份待定时，工具返回可执行的下一步。 |
| `check_identity` | `homepage_publications` 从公开主页取实验室线索，沿 Crossref 出版记录、ORCID、OpenAlex 核对；`candidate_orcid` 另外用模型指定候选的 ORCID 约束这条证据链 | 姓名、学校与实验室需落在同一作者署名，至少两个不同 DOI 支持唯一 ORCID，才能用其回查 OpenAlex。模型选择策略和理由，每次运行最多三次补查，同一策略与候选组合只能尝试一次。证据不足时继续保留待核验状态。 |
| `list_representative_candidates` | 合并论文目录，逐篇检查已确认的 DBLP 作者书目、作者公开 ORCID 作品 DOI，或输入配置中的人工核验记录 | 只有归属核验通过且有 OpenAlex Work ID 的论文能参与。已知 DOI 可补查 Work ID。可要求每篇达到最低候选量，按版本合并后的候选数量判定。工具返回排序后的短名单、分项、摘要摘录及年份，短名单最多 `max(12, representative_limit)` 篇。 |
| `select_representatives` | 接收模型选定的 Work ID 及逐篇理由，保存代表作 | 校验 ID 来自本轮短名单、无重复且不超上限。模型可依据调查重点、主题和时期选择低于排在前面的论文。固定分数和用户调查重点分别提供给模型。 |
| `search_citing_works` | 用 OpenAlex `referenced_works:<代表作 Work ID>` 找后续引用，按年份和文献类型筛选，合并版本，保存原始候选池和初排 | 池较大时约三分之一容量留给近期论文，其余来自高被引记录。返回前 K 条、预算外记录和可补查的作者及公告。对于候选作者，`possible_entries_if_confirmed` 给出证实头衔时可能进入前 K 的论文。 |
| `verify_citing_author` | 模型选一篇代表作、一个候选作者和一条已返回的公告。工具核对公告标题姓名、奖项、年份和论文署名机构，排除可辨别的同名歧义 | 已核验头衔关联到作者 ORCID 或 OpenAlex ID。配置限制不同公告页数量，同一页可核验不同作者，调用预算为页数的两倍。证实后对同一个候选池重排，保存变化。`no_verified_match` 表示查过的公告未提供可采信的证据。 |
| `finish_scholar_retrieval` | 保存模型的停止理由和交接路径 | 允许带着待核验或缺失结果收尾，交接以实际阶段和文件为准。`complete` 表示本轮检索收尾。 |
| `get_retrieval_summary` | 按 `run_id` 读既有状态、计数和文件路径 | 只读取产物，不重新检索。 |
| `run_scholar_retrieval` | 一次调用执行 CLI 基线，按确定性规则串起已有步骤 | 可用于工具与数据层排查。基线按年份分段和主题覆盖补充代表作选择，分阶段入口才会为选篇逐篇记录模型理由。 |

**身份候选分。** 上游加权项为姓名相似 .68、规范化姓名完全相同 .10、跨源一致性 .08、合并记录 .06、机构 .08、主题 .05、主页 .12、ORCID 匹配 .12、显式 DBLP/OpenAlex ID 匹配 .20，总分封顶 1。显式提供且匹配的稳定 ID 使候选分至少为 .99，最终接受还要经过身份核验规则。

**代表作分。** `0.50 × 主题相关性 + 0.30 × 被引强度 + 0.15 × 元数据完整性 + 0.05 × 通讯作者标记`。主题分看论文词项覆盖研究线索及已核验书目的主题词。被引强度为 `ln(1 + 本文被引数) / ln(1 + 最高被引数)`，全为零时得 0。元数据项依次检查摘要 .45、关键词 .25、DOI 或 OpenAlex ID .15、开放链接 .15。通讯作者项取该论文是否有任意作者被标为通讯作者。详见 [代表作打分](representative_selection.py)。

**引用候选分。** `0.70 × 标题与摘要相关性 + 0.15 × 开放全文线索 + 0.15 × 发表前已核验头衔`。相关性按代表作词项覆盖算，词在候选池越少见权重越高，代表作标题词权重加倍，命中候选标题计全分、只命中摘要计 .65。开放 PDF、开放落地页、无开放线索分别计 1、.5、0。荣誉年份须早于候选发表年份才加分，同年或更晚只记录。平分时按候选自身被引次数降序，再按 Work ID。版本合并优先用相同 ID 或 DOI，跨 ID 的预印本和发表版还需规范化标题相同、第一作者稳定 ID 一致且年份相距至多两年，主记录保留发表版和其他版本链接。详见 [引用候选筛选](citation_screening.py)。

## 3. 真实运行中的模型决策

以下来自 DSH 实跑 `780d287f7e0d4636b7e217ddf1cacdc5`。用户任务是用 `lu_chen_low_clues.json` 调查上海交大 Lu Chen，重点为**任务型对话与图结构建模**，取 3 篇代表作，各取 5 条候选。工具输入和返回经过节选，模型原话来自模型实际提交的 `reason` 字段。结果为 3 篇代表作、15 条引用候选、6 条持久化决策记录。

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

### 3.3 核验引用作者的头衔：公告是什么，为什么要查？

这里的“公告”是学校或学术机构公开发布的获奖消息。本次的 `announcement-1` 是 [honor_announcements.json](honor_announcements.json) 中第一条来源的工具编号，对应 Harvard SEAS 在官网发布的 2014 年 ACM Fellow 新闻。它只在**已经找到引用论文之后**使用。问题是“这篇引用论文的作者是否拿过这个头衔，能否把它计入候选排序？” 第 3.1 节确认目标学者 Lu Chen 用的是主页与论文署名。

程序先看引用论文里的作者及署名机构，再用公告标题核对获奖者姓名、头衔和年份。程序当前按**同名、署名机构相符、待核验作者中无同机构同名冲突**这套规则采信；公告本身未提供作者 ORCID。头衔证实且获授年份早于论文发表年份，候选论文的优先分加 0.15。

1. **工具返回。** 对 AgentGraph，`search_citing_works` 把 Michael Mitzenmacher（`a5062318856`）列为待核验候选。其关联论文的最高文本相关性约 0.056，这个数衡量题名和摘要的相似程度。工具给出 Harvard 的两条获奖公告，预估证实后两篇论文可能从第 18、26 位进入第 2、3 位。
2. **模型回复。** 模型提交的关键参数为 `{"target_work_id":"https://openalex.org/W2946824041","author_id":"a5062318856","source_id":"announcement-1"}`，同时在 `reason` 中写道“对最终至多 5 条名单影响最大；但其 max_relevance 仅 0.056，很可能是同名/机构误配，先用公告-1 核实身份再决定是否采信。”
3. **工具结论和名次变化。** 核验返回 `verified`，证据为 Michael Mitzenmacher 获得 2014 年 ACM Fellow，匹配依据为姓名与论文署名机构。前者从 0.189526、18 位升到 0.339526、2 位，Work ID 为 `W4404313088`，题名 *Fast Inference for Augmented Large Language Models*。后者从 0.179448、26 位升到 0.329448、3 位，Work ID 为 `W4412572711`，题名 *Queueing, Predictions, and Large Language Models: Challenges and Open Problems*。两篇各因核验加 0.15，文本相关性分保持原值。[Harvard SEAS 官方公告](https://seas.harvard.edu/news/michael-mitzenmacher-and-stuart-shieber-named-2014-acm-fellows)
4. **模型继续检查并收尾。** 对 ShadowGNN，模型先后用两条公告核查 Naomi Saphra，两次均返回 `no_verified_match`，排名无变化。模型随后调用 `finish_scholar_retrieval`，理由节选为“且剩余可核验作者(Shahout/Lao/Yu)的 possible_entries_if_confirmed 均为空”。工具结束本轮。全文模块仍需定位原文，才能判断两篇新入选论文如何使用或评价代表作。

原运行的 `01_identity_initial.json`、`representative_candidates.json`、`04_selected_works.json` 和 `06_decisions.json` 对应上述三个决策环节。本机 DSH 日志保留工具返回和模型调用参数，运行目录为 `runs/dsh/780d287f7e0d4636b7e217ddf1cacdc5/result/`。README 可以独立阅读，运行目录由工具生成。重新运行的数据、名次和模型选择会随来源及模型响应变化。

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

默认缓存为 `runs/.cache`，可用 `NLP_RETRIEVAL_CACHE` 为 MCP 指定目录。可选配置见 [完整线索样例](lu_chen.json) 和 [弱线索样例](lu_chen_low_clues.json)。两项数量字段为 `representative_limit` 和 `citation_limit`，均表示上限。若规定每篇必须先筛得足量候选，再加 `min_citation_candidates`，其值不能超过单篇候选上限。要复跑第 3 节，把下方最小联调命令中的任务换成“用 scholar-citation-retrieval Skill 和 lu_chen_low_clues.json 调查任务型对话与图结构建模，最多 3 篇代表作，每篇最多 5 条引用候选。使用分阶段工具，按证据决定是否补查身份与头衔，保留理由和产物路径”。

## 5. 产物与最小联调

DSH 文件写到 `runs/dsh/<run_id>/result/`。从最终工具返回的路径进入该目录。CLI 直接写到 `--output-dir` 指定的新目录。

| 文件 | 内容与用法 |
| --- | --- |
| `input.json` | 本轮实际用的身份线索、数量和筛选配置。 |
| `01_identity_initial.json`、`01_identity.json` | 初始歧义快照（触发补查时）和当前身份结果。 |
| `02_work_catalog.json`、`03_attribution.json` | 合并书目、来源诊断和逐篇归属证据；有补充来源时还会生成 `work_attribution_sources.json`。 |
| `representative_candidates.json` | 归属核验后的短名单、评分和覆盖检查。 |
| `04_selected_works.json` | 入选代表作 `works`，含 `openalex_id`、题名、元数据及选篇依据。 |
| `05_citing_candidates.json` | 每篇代表作的 `target_work_id` 及 `candidates`，保留 `citing_work_id`、DOI、`locations`、`version_work_ids`、筛选分、头衔和预算外记录。查找待核验作者看 `authors_needing_review`，重排看 `honor_rank_changes`。 |
| `pool_<WorkID>.json` | 分阶段入口保存的原始候选池与初排名，供同池重排和回查。 |
| `06_decisions.json` | 触发依据、模型提交的逐篇选择与理由、补查来源、结果、排名变化和停止理由。 |

### 5.1 跑 1 篇代表作 × 1 条引用候选

```powershell
npm exec --yes --package=@deepseek-ai/dsh@0.2.2-rc.5 -- dsh headless --patch ./integrations/dsh.patch.yml "用 scholar-citation-retrieval Skill 跑最小交接验证。用 lu_chen.json，重点任务型对话的图结构建模，最多 1 篇代表作、每篇最多 1 条引用候选。使用分阶段 MCP 工具，走到候选队列即可，头衔补查这次可跳过。结束后只报告 run_id、两篇论文的标题和产物路径。"
```

联调已用真实 DSH 模型验证，运行 `a0ca017ed614476aa2715ac73d13bf47` 选中 *Structured Dialogue Policy with Graph Neural Networks*（`W2882101086`），唯一引用候选是 *AgentGraph: Toward Universal Dialogue Management With Structured Deep Reinforcement Learning*（`W2946824041`，DOI `10.1109/TASLP.2019.2919872`）。AgentGraph 在前面的 3×5 运行也作为代表作被追踪。这里它引用了另一篇更早的论文，因此出现在另一组的候选侧。

若要在没有模型调用的情况下检查检索工具，用以下基线命令。重跑时换一个新输出目录。可以用同一命令将上限设为 8 和 10。

```powershell
& $env:NLP_MCP_PYTHON -B run_retrieval.py --profiles-repo $env:NLP_PROFILES_REPO --input lu_chen.json --output-dir runs/handoff-cli-1x1 --representative-limit 1 --citation-limit 1
& $env:NLP_MCP_PYTHON -B -m unittest discover -s tests
```

### 5.2 交给正文模块验收

1. 从 `04_selected_works.json` 读唯一代表作。检查 `05_citing_candidates.json` 中只有一组且 `returned_count` 为 1，`target_work_id` 的尾部与代表作 `openalex_id` 相同。
2. 用该组第一项的 `citing_work_id`、DOI 和 `locations` 寻找可读版本，优先尝试开放 PDF，并记下实际版本和来源。候选的 `version_work_ids` 可用于同一论文的版本回查。
3. 在引用论文的参考文献中确认代表作，再定位正文中的引用标记。按 `target_work_id` 与 `citing_work_id` 保存一条包含来源、页码或小节、原文片段和证据编号的记录。若定位成功，再据原文写一条关于引用作用或评价的结论；缺全文或定位失败时保留具体状态。

交接代码基于已实跑的检索提交 `218da1bedcf27af5a4728e492578db19b6868cd2`。
