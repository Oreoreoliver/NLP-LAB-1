# 学者引用调研智能体

课程项目的前两个模块。输入学者线索，输出身份核验记录、论文目录、独立归属证据、代表作和后续引用候选。

## 运行

需要 Python 3.10+ 和 [Scholars-Profiles](https://github.com/Oreoreoliver/Scholars-Profiles) 的独立检出。本项目已用上游提交 `f3af754` 验证。以下命令在本仓库根目录运行。

```powershell
git clone https://github.com/Oreoreoliver/Scholars-Profiles.git ../Scholars-Profiles
git -C ../Scholars-Profiles checkout f3af754
python -m pip install -r ../Scholars-Profiles/xlab/skills/scholar_profile_v2/requirements.txt
python run_retrieval.py --profiles-repo ../Scholars-Profiles --input lu_chen.json --output-dir runs/lu_chen
```

运行目录需要是新目录。可通过环境变量 `OPENALEX_API_KEY` 提供 OpenAlex 密钥。缓存目录默认为 `runs/.cache`，可用 `--cache-dir` 指定。单篇论文的引用候选也可以通过 `python fetch_citing_works.py W2946824041 --limit 5` 查询。

启动时可用 `--representative-limit` 和 `--citation-limit` 覆盖输入 JSON 的数量上限。生成的 `input.json` 会记录实际使用的参数。例如：

```powershell
python run_retrieval.py --profiles-repo ../Scholars-Profiles --input lu_chen.json --output-dir runs/lu_chen_8x10 --representative-limit 8 --citation-limit 10 --min-citation-candidates 10
```

可选的 `--min-citation-candidates` 会先检索并按版本归并，达到指定候选数的已核验论文才参与本次代表作排序。这个选项适合需要固定样本量的运行，也会降低刚发表或覆盖较少的论文的入选机会。省略它时，候选数量是上限，数据库不足时按实际返回。

## 归属核验

复用上游 DBLP、OpenAlex 消歧和书目采集。代表作排序前检查每篇论文的独立归属依据，接受已核实作者的 DBLP 书目条目，或该作者公开 ORCID 作品记录中的自身 DOI。对只在 ORCID 里找到的 DOI 再查 OpenAlex 作品 ID。只有通过归属核验且有 OpenAlex ID 的论文进入本轮排序与引用检索，待核验记录保留在审计文件里。也可通过 `reviewed_work_sources_file` 提供人工核验过的论文证据。程序按已解析的作者 ORCID 和准确的 OpenAlex 作品 ID 匹配，证据可回查原论文作者和机构信息。

`lu_chen.json` 中的身份线索来自[交大教师主页](https://www.cs.sjtu.edu.cn/en/jiaoshiml/chenlu.html)、[DBLP](https://dblp.org/pid/69/157-2.html)、[ORCID](https://orcid.org/0000-0001-8687-4806) 和 [OpenAlex](https://openalex.org/authors/A5100605093)。本地案例中 DBLP 接口返回验证页，公开 ORCID 提供了 6 条独立作品证据。港口调度论文（DOI `10.1016/j.ejor.2006.06.033`）保留为待核验。*AgentGraph* 进入代表作并完成后续引用查询。

代表作打分采用主题相关性 50%、被引情况 30%、元数据完整性 15%、通讯作者标记 5%，并结合发表年份分段和主题覆盖选取。

## 运行记录

| 文件 | 内容 |
| --- | --- |
| `input.json` | 学者线索和取样上限 |
| `01_identity.json` | 身份、消歧理由和候选 |
| `02_work_catalog.json` | 合并后的书目与数据源诊断 |
| `03_attribution.json` | 逐篇归属状态、证据及缺少 OpenAlex ID 的 ORCID DOI |
| `04_selected_works.json` | 代表作、筛选理由及可选的最低候选数核查记录 |
| `05_citing_candidates.json` | 每篇代表作的后续引用候选、查询统计及失败记录 |

## 后续引用候选筛选

- `citation_screening` 可设置候选池上限 `pool_limit`、发表年份范围 `from_year` / `to_year` 和 OpenAlex 文献类型 `work_types`。对引用量超过池上限的代表作，给近期论文预留约三分之一的池容量，其余来自高被引结果。示例每篇最多检索 40 条，送核查 5 篇。
- 相同 OpenAlex ID 或 DOI 的记录合并。不同 ID 的预印本和发表版需要题名一致、第一作者稳定 ID 一致且年份相距不超过两年。优先保留发表版为主记录，保留合并原因、其他版本 ID 和可读链接。
- 采用可解释的候选分数。标题与摘要词项相关性占 70%，开放全文线索占 15%，发表前已获得的已核验作者头衔占 15%。并列时按候选自身被引次数排序。相关性采用代表作词项覆盖，较少见的匹配词与标题匹配权重更高。开放链接是可读性线索。
- `honors_file` 指向相对于输入配置路径的已核验头衔资料，包含作者稳定 ID、荣誉来源和年份。程序自动从引用论文作者名单匹配 ORCID 或 OpenAlex ID。发表后取得的头衔会记录时间关系。未匹配的作者汇总到 `authors_needing_review`，供后续补查官方来源。示例初始资料是人工核实的公开证据。
- 输出保留候选池统计、候选排序依据、预算外论文、版本归并和待核验作者。引用语境和影响结论由正文核查环节处理。本地测试命令为 `python -m unittest discover -s tests`。

## 证据不足时的自动补查

- 用 `lu_chen_low_clues.json` 可测试只给姓名、学校和主页的情况。已有消歧流程返回待核验时，程序从主页提取有学校依据的实验室线索，搜索 Crossref 出版记录。姓名、学校和实验室必须在同一作者署名上匹配，且至少两篇不同 DOI 指向唯一 ORCID。然后按 ORCID 从 OpenAlex 找作者 ID，重新通过消歧流程。存在冲突或证据不足时保留待核验。
- `citation_screening.honor_announcements_file` 配置允许查询的官方公告，`honor_page_limit` 限制每次运行访问的公告数量。只有候选作者尚未核验、引用论文的作者单位落在公告覆盖范围内时才读取公告。当前匹配规则要求标题同时包含完整姓名、奖项和年份，并排除校内同名歧义。读取到新证据后对同一候选池重新排序。
- `01_identity_initial.json` 记录触发补查时的消歧状态，`06_decisions.json` 保存触发条件、所查来源、结果与排名变化。CLI 基线在预算内按确定性规则执行。DSH 可以用下方的分阶段工具选择是否发起补查。头衔发现的覆盖范围取决于配置的官方公告；其它作者继续保留为待核验。

## 接入 DeepSeek Harness

验证使用 DSH `0.2.2-rc.5`，源码标签为 `dsh-v0.2.2-rc.5`。按需将源码检出到课程仓库旁：

```powershell
git clone --branch dsh-v0.2.2-rc.5 --depth 1 https://github.com/deepseek-ai/deepseek-harness.git ../deepseek-harness
```

在本仓库根目录配置并启动。下面用同级目录下的 `Scholars-Profiles`，DSH 运行时通过 npm 获取对应版本：

```powershell
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r integrations/requirements.txt -r ../Scholars-Profiles/xlab/skills/scholar_profile_v2/requirements.txt
$env:NLP_MCP_PYTHON = (Resolve-Path ./.venv/Scripts/python.exe).Path
$env:NLP_PROFILES_REPO = (Resolve-Path ../Scholars-Profiles).Path
npm exec --yes --package=@deepseek-ai/dsh@0.2.2-rc.5 -- dsh headless --patch ./integrations/dsh.patch.yml "加载 scholar-citation-retrieval Skill。用 lu_chen_low_clues.json 调用检索工具，选 3 篇代表作，每篇取 5 条候选，并给出结果路径。"
```

真实模型的 headless 运行默认从启动环境读取 `DEEPSEEK_API_KEY`。Web 版可在 Models 页面保存凭据。若要在 headless 使用已保存的凭据，可给这次启动额外传入包含 `- id: credentials` 和缩进后的 `disabled: false` 的临时补丁。使用 Web 时，将命令中的 `headless` 换成 `web`，去掉任务文字，再在 Web UI 选择本项目目录。配置通过 `--patch` 注入当前启动，Skill 位于 `.dsh/skills/scholar-citation-retrieval/`。

DSH 的 Skill 使用分阶段工具：`resolve_identity` 和 `check_identity` 负责身份候选与按需补查，`list_representative_candidates` 和 `select_representatives` 负责候选与模型选篇，`search_citing_works` 和 `verify_citing_author` 负责初排、作者选择和核验后的重排。`finish_scholar_retrieval` 保存停止原因，`get_retrieval_summary` 查询状态。

模型在工具参数中给出选篇、补查和停止理由。代码约束可选论文 ID、可查公告、核验次数和出版证据。代表作及候选采用同一次运行标识，决策记录写入 `06_decisions.json`。头衔补查覆盖当前配置的公告范围。初排返回可能因头衔核验进入候选名单的论文，模型可据此选择是否查证。原一键 CLI 和 MCP 基线仍可用。

检索产物保存在 `runs/dsh/<run_id>/result/`。这一版 Skill 的交付是代表作、引用候选和补查日志，供后续全文核查使用。
