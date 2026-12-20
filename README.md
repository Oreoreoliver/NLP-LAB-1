# 学者引用调研智能体

上海交通大学自然语言处理课程设计，第 14 组。系统从目标学者的公开线索出发，追踪代表作在后续研究中的实际用途。读者可以从引文星图回查具体论文、证据片段、页码和来源。

| 目的 | 入口 |
| --- | --- |
| 无密钥试用 | 安装依赖后运行 `& $py -X utf8 -B handoff/module3/pipeline.py`。内置 1 对样例，可定位两处合引，未计入正式结果。 |
| 离线重建正式报告 | [归档回放脚本](scripts/replay_submission.py) 读取提交材料中的 10×20 快照。 |
| 从头调查陈露老师 | [四模块启动器](scripts/run_chen_10x20.py) 使用 [10×20 输入](examples/lu_chen_10x20.json) 和 [完整提示词](examples/prompt_10x20.txt)。 |
| 复算对照实验 | [消融复算脚本](scripts/check_ablation.py) 读取两份结果 JSON。 |

## 四个模块如何协作

DSH（DeepSeek Harness）加载两份 Skill，通过 [联合 MCP 服务](integrations/fulltext_mcp.py) 调用 24 个工具。前后模块按同一 `run_id` 和论文标识关联。

1. **确认作者和代表作。** [检索 Skill](.dsh/skills/scholar-citation-retrieval/SKILL.md) 指导模型在同名候选间补查主页、论文首页或 ORCID。程序合并书目并初排。模型在归属明确、引用量达标的候选中兼顾不同研究方向和阶段。
2. **发现后续引用和重要引用者。** 按代表作检索引用论文并合并版本。模型依据跨篇引用、h 指数及主题选择待核验作者，搜索学会、高校等官方来源。程序核验原文、身份标识和时间。主题相关性、全文可得性、已核实的声望分别占优先分的 70%、15%、15%。署名重合的作者仍核查，排序时不加声望分。
3. **核查正文。** [全文 Skill](.dsh/skills/citation-fulltext-review/SKILL.md) 调用[模块三](handoff/module3/README.md)，获取全文、匹配文末条目、定位正文引文。模型判断是否扩读或换版，按原句和页码提交判读。当前复现入口遍历完整交接清单。
4. **回查原件并生成报告。** [模块四](handoff/module4/README.md) 核对 PDF 指纹、短引与页码，输出中文报告和交互式星图。重要学者署名仅用于筛查，正向结论需有相应原文。论文外的生态证据单列。

## 安装环境

从 [GitHub 仓库](https://github.com/Oreoreoliver/NLP-LAB-1) 取得 `main`。也可解压提交包中的代码副本，直接进入含 `requirements.txt` 的项目根目录。下列命令使用 Windows PowerShell。实跑环境为 Python 3.14.2、Node.js 24.14.0、npm 11.11.0。在线运行使用 DSH 0.2.2-rc.5，要求 Node.js 至少 24.9.0。检索依赖已收入项目，无需另取学者画像仓库。

```powershell
git clone --branch main https://github.com/Oreoreoliver/NLP-LAB-1.git
Set-Location NLP-LAB-1
```

从源码包进入项目根目录时跳过以上两行。以下命令创建独立环境、安装指定版本并检查联合工具服务。

```powershell
python -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install -r requirements.txt
& $py -m pip check
& $py -X utf8 -B scripts/run_chen_10x20.py --check
```

预期输出包含 `Fulltext tools: 7/7 | Total MCP tools: 24`。检查只加载配置和工具，不验证密钥或调用模型。下次新开终端时，在项目根目录重新执行定义 `$py` 的一行即可。其他系统可用虚拟环境中的 `.venv/bin/python` 代替 `& $py`。

## 复现陈露 10×20

### 直接复核提交结果

安装 Python 依赖后即可离线回放，无需 Node.js 和密钥。下面假定解压后的代码目录 `NLP-LAB-1` 与 `02_实验记录` 同级。若使用其他检出位置，把 `$records` 改成实验记录目录的绝对路径。

```powershell
$records = (Resolve-Path '..\02_实验记录').Path
& $py -X utf8 -B scripts/replay_submission.py "$records\01_陈露_10x20"
```

脚本先校验归档，再按索引还原最终快照所需的 PDF，调用模块四从原始判读重建报告和星图，并逐文件比对。结果写入 `runs/reproduced/report/`。可先加 `--verify-only` 只验文件。重复执行请选择新目录，例如在命令末尾加 `--output runs/reproduced_2`。回放不重新搜索、不重新判读，也不会改动提交记录。

### 从头在线运行四个模块

在线执行需要能访问学术数据库、公开网页和论文站点，会消耗 API 额度。确认可用额度后，在同一 PowerShell 窗口执行以下命令。

```powershell
node --version
npm --version
& $py -X utf8 -B integrations/configure_openalex.py
& $py -X utf8 -B scripts/run_chen_10x20.py --ask-key
```

第一处隐藏输入填 OpenAlex 密钥。工具验证后写入本机项目的 `.env`，下次可用 `--check` 检查额度。第二处输入 DeepSeek 密钥，仅本次进程使用。启动器自动调用固定版本的 `@deepseek-ai/dsh` 和 `integrations/dsh_fulltext.patch.yml`。本次运行使用 DeepSeek Flash，日志中的模型标识为 `deepseek-v4-flash`。请勿把密钥写进提示词、命令、报告或版本库。

启动器每次为新任务创建独立缓存。`runs/chen10x20/<job_id>/launch.json` 记录任务状态、尝试次数、进度和对应的 `run_id`。第二个终端可按下列方式查看进度。仅在原进程已退出且任务为 `incomplete` 或 `interrupted`、已有 `run_id` 时使用续跑命令。把占位符替换为任务目录名。

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -X utf8 -B scripts/run_chen_10x20.py --status
& $py -X utf8 -B scripts/run_chen_10x20.py --resume "<job_id>" --ask-key
```

如因 OpenAlex 配额暂停，按记录的 `retry_at` 等待额度恢复，保留原任务。不要并发启动同一调查。状态 `complete` 表示队列已处理并生成报告。最终快照的 `review_needed` 表示仍有证据需要复核，不能将其视为全部核实通过。

### 输入与提示词

复现实验使用 `examples/lu_chen_10x20.json`。输入包含陈露老师的主页、机构、研究方向及公开学者标识。只给目标学者线索，不预置引用者、荣誉和荣誉核验网址。

| 参数 | 本轮值 | 含义 |
| --- | ---: | --- |
| `representative_limit` | 10 | 最多选择的代表作数 |
| `min_citation_candidates` | 10 | 选篇时每篇至少有多少条候选 |
| `citation_screening.pool_limit` | 40 | 选篇预查上限 |
| `citation_screening.discovery_limit` | 200 | 选定后每篇扩展检索上限 |
| `citation_limit` | 20 | 每篇优先送入全文核查的论文数 |
| `citation_screening.honor_verification_limit` | 60 | 全轮不同核验网址预算，访问失败也消耗预算 |

**复现提示词**（精简版）

> 以输入文件中的上海交通大学陈露老师为目标，从头新建一轮调查。用 scholar-citation-retrieval 完成身份消歧、论文归属核查和代表作选择，至多选 10 篇。每篇优先核查 20 篇引用论文，在 60 个网址预算内自主寻找官方来源，交叉核实引用者身份、头衔与获评时间。保留优先名单之外已核实的重要学者引用。仅使用本轮证据，禁止沿用历史名单和网址。在同一 run_id 下用 citation-fulltext-review 关闭自适应截断，遍历所有论文对，逐处核对引文、页码和上下文。证据不足时补查或注明未知。单列论文外的生态证据，最后输出中文报告、证据账本、覆盖统计和交互式引文星图。

执行上述启动命令即可自动发送完整提示词，无需手工再输入。新建和续跑分别读取 `examples/prompt_10x20.txt` 与 `examples/prompt_resume.txt`。启动器将 `{input_config}` 换为当次任务的输入副本路径，将 `{run_id}` 换为原运行编号。可用 `& $py -X utf8 -B scripts/run_chen_10x20.py --print-prompt` 本地预览新建提示词。每次实际发送的文本保存在任务目录的 `task-*.txt`。线上数据库、网页可用性和模型决策会变化，核对固定数字时应使用提交记录。

### 查看输出和复算消融

一次新运行的输出在 `runs/dsh/<run_id>/`。打开 `report/report.html` 查看调研报告，打开 `report/dashboard/index.html` 查看星图，逐条判断见 `report/ledger.jsonl`，统计见 `report/coverage.json`。同一论文引用多篇代表作时会形成多对关系。

如已有提交的专题实验材料，可在项目根目录复算两轮四组结果。脚本从逐篇结果计算正向、过滤、未知以及短引匹配数，并汇总记录中的 Token 用量。

```powershell
$ab = Join-Path $records '02_专题与消融\03_LGESQL四组两轮在线消融实验'
& $py -X utf8 -B scripts/check_ablation.py "$ab\第一轮_results.json" "$ab\第二轮_results.json"
```

该命令只复算归档。原消融使用另一套固定论文样本与 JinmaoAPI 的 DeepSeek-V4.1-Flash-1214（High）。重新在线执行消融还需要原始抽样运行、路由和相应凭据。

## 归档结果与统计口径

本次正式运行编号为 `56aa42f986dd41ef8948428c771f2e8a`。提交的课程材料单独保存运行数据，代码仓库不跟踪下载缓存、配置密钥和大型论文归档。

| 步骤 | 10×20 实跑 |
| --- | --- |
| 去重后的候选 | 875 对代表作与引用论文的组合 |
| 全文核查清单 | 200 对优先候选与 105 对重要学者引用重合 62 对，合计 243 对，涉及 207 篇引用论文 |
| 全文证据 | 124 对取得可读全文，109 对匹配参考文献，70 对定位正文，共 141 处判读 |
| 论文对结论 | 8 对正向，17 对过滤，218 对用途未知 |

应用场景不同，默认配置也不同。上面的 10×20 使用 `examples/lu_chen_10x20.json`。根目录的 `lu_chen_independent.json` 是保留给开发和预检的较大候选池示例。PPT 的 10×10 案例按每篇前 10 计算，交接 157 对，涉及 129 篇论文。

## 开发、测试及其他入口

```powershell
& $py -X utf8 -B -m unittest discover -s tests
& $py -X utf8 -B -m unittest discover -s handoff/module3/tests
```

- [检索工具、决策与交接字段](docs/retrieval.md) 包括先前的 1×1 和 10×10 例子，适合单独调试前两个模块。
- [联合服务与正文工具](integrations/FULLTEXT_MCP.md) 和 [预检](integrations/FULLTEXT_PREFLIGHT.md) 说明自定义调研所需的工具参数。
- [消融设计和盲标协议](evaluation/README.md) 保存专题评测方法。`evaluation/ablations/` 内的历史记录各有独立口径。
- [学者检索模块](scholar_profile_v2/README.md) 说明随仓库提供的检索代码。看板样式许可见 [Tabler LICENSE](dashboard/vendor/tabler/LICENSE)。
