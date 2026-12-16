# 学者引用调研智能体

从学者身份核验、代表作筛选和后续引用检索，到正文定位、引用性质判读与报告生成。点击星图中的引用论文可查看原文、页码、归因依据和作者荣誉来源。

## 离线试跑

在仓库根目录使用 Python 3.10+。内置样例包含一份真实 PDF，可直接运行。

```shell
python -m pip install pypdf==7.3.1 beautifulsoup4
python -B handoff/module3/pipeline.py
```

打开命令输出的 `report/dashboard/index.html`，点击 AgentGraph，可核对第 2、3 页两处成组引文和第 13 页参考条目。样例排除在正式统计之外。每次运行默认新建 `runs/offline/<时间>/`，其中 `module3/` 保存本次 PDF、逐对证据和逐处上下文，`report/` 保存报告、星图、证据账本和覆盖统计。

已有检索结果时，将引用论文按 OpenAlex 短 ID 命名为 `W数字.pdf`，放入同一目录。以下两种输入任选其一，按实际路径替换。

```shell
python -B handoff/module3/pipeline.py --dsh-run runs/dsh/<run_id> --pdf-dir runs/pdf
python -B handoff/module3/pipeline.py --input runs/demo/05_citing_candidates.json --pdf-dir runs/pdf --scholar-id A123
```

离线流程核对原文和位置，保留缺全文的论文对。引用性质待判读，合引归属不清时保留待复核状态。在线分类、已判读证据回填及双人标注分别见[模块三](handoff/module3/README.md)、[模块四](handoff/module4/README.md)和[评测协议](evaluation/PROTOCOL.md)。[并行开发资料包](handoff/PARALLEL_DEV_GUIDE.md)

## 1. 框架与工具

[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（DSH）加载项目的 [Skill](.dsh/skills/scholar-citation-retrieval/SKILL.md)，通过 [stdio MCP 补丁](integrations/dsh.patch.yml) 调用 [Python 工具](integrations/dsh_mcp.py)。[分阶段运行器](staged_retrieval.py) 沿同一个 `run_id` 保存状态、结果和模型决定。检索复用 [Scholars-Profiles](https://github.com/Oreoreoliver/Scholars-Profiles) 的消歧与书目处理能力，通过 OpenAlex 检索引用，由模型现场搜索官方来源。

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
    G --> H["按相关性与学术记录呈现作者线索"]
    H --> I["模型选人并在本轮搜索官方来源"]
    I --> J["读取网页或 PDF，返回原文块和 source_ref"]
    J --> K{"证据是否充足？"}
    K -->|补来源、身份或正文| I
    K -->|提交原文块| L["核验身份、荣誉及时间，更新分数"]
    K -->|缺证据，收尾| M["记录已搜索未证实"]
    L --> N["合并全文优先候选与已核验的重要学者引用"]
    M --> N
    N --> O["匹配本地 PDF，定位文末条目和正文引文"]
    O --> P["核对原文与页码，可逐处分类并复核合引"]
    P --> Q["按论文对汇总证据，生成报告与引文星图"]
```

| 工具 | 实现与决定 |
| --- | --- |
| `resolve_identity`、`check_identity` | 从项目内 JSON，或姓名、机构和公开主页建立运行。普通消歧默认检查最高分 0.88、前两名分差 0.10。也可采用已验证的稳定 ID。身份待核验时，模型选择补查策略。主页出版记录路径要求姓名、学校与实验室在同一署名上匹配，且至少两个独立 DOI 指向唯一 ORCID。 |
| `list_representative_candidates`、`select_representatives` | 通过已核验的 DBLP 作者目录、公开 ORCID 作品 DOI 或显式提供的归属审计确认论文。有 OpenAlex Work ID 的已归属论文进入打分短名单。模型按调研重点、方向与时期覆盖选篇，并逐篇提交理由。 |
| `search_citing_works` | 通过 OpenAlex 的 `referenced_works` 查后续引用，应用可选年份和文献类型筛选并归并版本。引用量超过候选池上限时，约三分之一容量留给近期论文，其余来自高被引结果。 |
| `list_citing_author_leads`、`list_citing_authors` | 返回每篇代表作按相关性、作者学术记录排列的首屏线索，支持翻页。作者档案按 OpenAlex ID 批量获取，并用可用的 ORCID 归并。模型结合主题、关联论文数、学术记录与署名机构选人，整个已检索池都可查证。 |
| `plan_citing_author_search`、DSH `web_search` | 工具按论文中的实际作者与署名机构查机构域名并生成查询建议。模型在本轮搜索作者档案、大学新闻或颁奖名录。 |
| `read_citing_author_source` | 检查发布方、访问状态和最终地址，读取 HTML 或 PDF，返回 `source_ref` 和原文块编号。页面发布方与颁奖方分别记录。外部附件可沿已确认的官网链接建立出处。失败会返回原因和下一步方向。 |
| `verify_citing_author_evidence` | 模型提交当轮 `source_ref`、原文块 ID、荣誉和能证实的年份。程序校验正文指纹、证据归属及荣誉主张，之后更新荣誉、分数和交接队列。身份别名可附当轮读取的机构档案作证。 |
| `record_citing_author_search`、`finish_scholar_retrieval`、`get_retrieval_summary` | 分别记录证据不足的搜索、结束运行、查询进度及文件。`complete` 表示本轮检索阶段收尾。正文状态由第三块回填。 |

工具前缀为 `mcp__nlp_lab__`。`run_scholar_retrieval` 保留确定性基线，`verify_discovered_honor` 和 `verify_citing_author` 保留兼容入口。正式独立运行走读取、选原文块和核验的分阶段路径。

### 评分与交接范围

- **代表作参考分**为主题相关性 50%、被引强度 30%、元数据完整性 15%、通讯作者标记 5%。被引强度按对数归一化。元数据检查摘要、关键词、DOI 或 OpenAlex ID、开放链接。通讯作者项表示论文中有人被标记为通讯作者。实际选篇理由见 `04_selected_works.json`。
- **全文优先分**默认由题名与摘要相关性 70%、开放全文线索 15%、已核验作者声望 15% 组成。相关性按代表作词项覆盖，稀有词和题名词权重更高。候选词项只在摘要时折算为 0.65。开放 PDF、开放落地页、无开放线索分别计 1、0.5、0。并列时按候选自身被引数和 Work ID 排序。
- **声望贡献**取论文中最高的一项已核验头衔。默认在论文发表前获评加 15 分，同年且先后不明加 13.5 分，发表后获评或时间未知加 12 分。两边有确切日期时按日期比较，网页发布日期另存。缺少已核验证据时暂不加分。权重与折扣可用 `citation_screening.citation_scoring` 调整。
- **重要学者引用清单**保留全检索池中已核验头衔的引用，包括全文优先队列以外的论文。第三块使用 `fulltext_handoff`，它按「代表作、引用论文」去重合并两路结果。

实现参见 [代表作打分](representative_selection.py)、[引用筛选](citation_screening.py) 与 [来源核验](evidence_followup.py)。

## 2. 启动与复现

以下命令在本仓库根目录的 Windows PowerShell 中执行。需要 Python 3.10+、Node.js 24.9+ 和 npm。本轮验收使用 DSH `0.2.2-rc.5` 和 Scholars-Profiles `f3af754`。

```powershell
git clone https://github.com/Oreoreoliver/Scholars-Profiles.git ../Scholars-Profiles
git -C ../Scholars-Profiles checkout f3af754
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r integrations/requirements.txt -r ../Scholars-Profiles/xlab/skills/scholar_profile_v2/requirements.txt
$env:NLP_MCP_PYTHON = (Resolve-Path ./.venv/Scripts/python.exe).Path
$env:NLP_PROFILES_REPO = (Resolve-Path ../Scholars-Profiles).Path
```

若当前终端尚未配置 `DEEPSEEK_API_KEY`，可在 PowerShell 7 用 `$env:DEEPSEEK_API_KEY = Read-Host 'DeepSeek API Key' -MaskInput` 输入。OpenAlex 密钥可通过 `OPENALEX_API_KEY` 提供。DSH 的 MCP 服务还支持在项目根目录的本地 `.env` 中填写 `OPENALEX_API_KEY=个人密钥`，重启服务后生效，已有环境变量优先。已有上游检出时，把 `NLP_PROFILES_REPO` 指向对应目录。

`runs/` 是本地运行目录。新检出时，先生成俞凯的输入，再启动独立会话。

```powershell
New-Item -ItemType Directory -Path runs -Force | Out-Null
@'
{
  "name": "Kai Yu",
  "hints": {
    "affiliation": "Shanghai Jiao Tong University",
    "homepage": "https://x-lance.sjtu.edu.cn/~kaiyu/",
    "dblp_pid": "197/1322-4",
    "openalex_id": "A5043098653",
    "orcid": "0000-0002-7102-9826",
    "research_topics": ["speech recognition", "speech synthesis", "spoken language processing", "task-oriented dialogue", "multimodal language models"]
  },
  "research_focus": "Speech recognition, speech synthesis, spoken dialogue, and multimodal language intelligence across major stages of the scholar's career",
  "representative_limit": 10,
  "citation_limit": 10,
  "min_citation_candidates": 10,
  "citation_screening": { "pool_limit": 40 }
}
'@ | Set-Content -Encoding ascii runs/kai_yu_10x10.json

$env:NLP_RETRIEVAL_CACHE = Join-Path (Get-Location).Path ("runs/.cache-independent-" + [guid]::NewGuid().ToString("N"))
$prompt = '用 scholar-citation-retrieval Skill 独立跑 runs/kai_yu_10x10.json。选 10 篇代表作，每篇 10 条优先引用候选。按实际作者现场搜索官方来源，先读取原文，再提交原文块核验。只使用当轮找到的来源，收尾时报告 run_id、覆盖和核验结果。'
npm exec --yes --package=@deepseek-ai/dsh@0.2.2-rc.5 -- dsh headless --patch ./integrations/dsh.patch.yml $prompt
```

`representative_limit` 与 `citation_limit` 分别是代表作和单篇优先候选的上限。`min_citation_candidates` 设为 10 时，选篇前先检查版本归并后是否足够十条。`pool_limit` 约束每篇检索范围。实际返回量取决于数据覆盖。

做 **1×1 最小联调**时，把三个数量字段设为 `1`，并将提示中的数量改为 1。要让交接严格只有一对，可在该次联调中跳过作者荣誉补查。测试命令为 `& $env:NLP_MCP_PYTHON -B -m unittest discover -s tests`。

## 3. 实跑示例 · 俞凯独立 10×10

| 项目 | 本轮实际结果 |
| --- | --- |
| 运行 | `004cd6f83511475b9923da3b3bd09c0e`，冻结代码 `f4eb13e`，新 DSH 会话和空缓存 |
| 检索 | 确认上海交大俞凯（`A5043098653`）。10 篇代表作，每篇 10 条全文优先候选 |
| 作者覆盖 | 全池 1,184 位，取得 1,169 份 OpenAlex 档案。两种排序首屏返回 205 位去重作者。实际搜索 10 位 |
| 来源与核验 | 23 个不同网址，19 个确认官方发布方，12 个取得可读正文。6 位作者共提交 9 次带原文块的核验，5 位通过 |
| 第三块交接 | 优先候选 100 条，已核验头衔的引用线索 21 条，两路重叠 15 条，合并交接 106 条 |

### 模型实际怎么找、怎么验

1. 对音频描述综述 `W4387609319` 的引用作者 Wenwu Wang（`a5100676721`），模型搜索 `"Wenwu Wang" "IEEE Fellow" Surrey`，再用 `read_citing_author_source` 读取当轮找到的萨里大学公告。工具返回 `source_ref=561f68ea6a654a4096b2699229650434` 和原文块。
2. 模型在 `verify_citing_author_evidence` 提交 `block_ids=["b6","b2"]`、`honor="IEEE Fellow"`、`award_year=2026`。这两块分别定位获奖人与生效时间，工具核对发布方、正文指纹和身份后返回 `verified`。按 `source_ref` 可把 `06_decisions.json` 中的决定与 `08_citing_source_reads.json` 中的原文对上。[萨里大学公告](https://www.surrey.ac.uk/news/two-surrey-professors-elected-ieee-fellows-2026)
3. 对 Maarten de Rijke，模型用 `site:uva.nl "Maarten de Rijke" fellow award` 找到学校新闻。第一次提交 `b1`、`b2`、`b4` 并填 2024 年，工具返回 `claim_not_supported`。模型在同一会话里改用能直接确认本人头衔的标题与导语 `b1`、`b2`，将 `award_year` 留为 `null`。头衔随后通过核验，产物保留年份未知。[阿姆斯特丹大学公告](https://ivi.uva.nl/news/2025/maarten-de-rijke-becomes-acm-fellow-one-of-the-most-prestigious-recognitions-in-the-computing-field)

### 通过与待查

| 通过的作者 | 本轮确认的荣誉 | 官方来源 |
| --- | --- | --- |
| Gaël Richard | 2020 年 Grand Prix IMT–Académie des Sciences | [Télécom Paris 人物档案](https://www.telecom-paris.fr/gael-richard) |
| Wenwu Wang | 2026 年 IEEE Fellow | [萨里大学公告](https://www.surrey.ac.uk/news/two-surrey-professors-elected-ieee-fellows-2026) |
| 钱彦旻 | 2025 年上海交通大学睿远青年科技奖 | [上海交大 AudioCC 人物档案](https://audiocc.sjtu.edu.cn/en/members/yanmin.qian) |
| Shinji Watanabe | 2023 年 IEEE Fellow | [卡内基梅隆大学公告](https://www.cs.cmu.edu/news/2022/2023-ieee-fellows) |
| Maarten de Rijke | ACM Fellow，获评年份未确认 | [阿姆斯特丹大学公告](https://ivi.uva.nl/news/2025/maarten-de-rijke-becomes-acm-fellow-one-of-the-most-prestigious-recognitions-in-the-computing-field) |

| 已搜索未证实的作者 | 本轮卡点 |
| --- | --- |
| Haizhou Li | 部分学校页返回空正文或访问错误，本轮未取得可用于提交核验的充分证据。 |
| Björn Wolfgang Schuller | 慕尼黑工业大学页面可读，实际提交未通过身份绑定核验。 |
| Mark D. Plumbley | 教职链接转到人员总览，本轮未从返回页面取得该人的荣誉原文。 |
| Philip S. Yu | 两个 UIC 页面分别返回 502 和 403。 |
| Dong Yu | 本轮提交的 IEEE SPS 栏目未能建立发布方证据。 |

来源读取阶段有 4 次 HTTP 失败、3 次空响应、4 次发布方未确认。9 次原文核验中有 3 次身份未证实、1 次获评时间未获支持，统计包含后来补证通过的作者。另有 1,174 位作者本轮未搜索。

## 4. 第三块如何接产物

运行目录为 `runs/dsh/<run_id>/result/`，`finish_scholar_retrieval` 返回实际路径。文件由运行生成。

| 文件 | 用途 |
| --- | --- |
| `input.json`、`01_identity.json` | 实际配置和目标学者身份。出现歧义时另有 `01_identity_initial.json`。 |
| `02_work_catalog.json`、`03_attribution.json`、`representative_candidates.json` | 合并书目、逐篇归属证据、短名单及分项得分。 |
| `04_selected_works.json` | 代表作 `works`，含 `openalex_id`、题名和逐篇选篇依据。 |
| `05_citing_candidates.json` | 第三块主入口。每组含 `target_work_id`、`target_title`、`candidates`、`important_scholar_citations`、`fulltext_handoff`。候选详情含 `citing_work_id`、`doi`、`locations`、`version_work_ids`、`honors`、`screening`。 |
| `06_decisions.json`、`07_author_screening.json`、`08_citing_source_reads.json` | 模型决定、作者覆盖与官网原文块。用 `source_ref` 对齐决定和读取证据。论文正文链接从论文详情取用。 |
| `pool_<WorkID>.json` | 每篇代表作的原始引用池和初排，用于追溯版本与重排。 |

### 读取交接队列

遍历每组的 `fulltext_handoff`，用 `citing_work_id` 在同组的 `candidates` 与 `important_scholar_citations` 找详情。`fulltext_priority` 表示是否在全文优先队列，`important_scholar_citation` 表示是否关联已核验头衔。同一论文可能引用不同代表作，应按两对分别核查。例如本轮 `W3132550238` 同时出现在 `W2810350850` 和 `W3049278490` 的交接中。

将下面的路径替换为实际结果目录。1×1 联调应返回一对，俞凯示例返回 106 对。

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

1. 用 `locations` 的开放 PDF 或落地页、DOI、`version_work_ids` 找可读版本，记录实际使用的 URL 和版本。
2. 在引用论文的参考文献里用代表作 DOI 或题名确认条目，再定位对应的正文引文标记。以 `(target_work_id, citing_work_id)` 关联，一对可保存多处原文。
3. 每条证据记录证据编号、使用版本或 URL、页码或小节、引文标记和原文片段。基于原文标注背景提及、正面评价、方法采用或扩展等作用。缺全文、未定位、正文不足以判断时分别保存状态。最小验收要求能从一对论文的记录回查一处原文和对应判断。
