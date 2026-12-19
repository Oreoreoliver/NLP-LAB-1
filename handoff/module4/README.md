# 模块四后端

`build_report.py` 将模块三证据 JSONL 汇总为证据账本、覆盖统计和中文 HTML 报告。

调研从 DeepSeek Harness（DSH）开始。按[项目启动说明](../../README.md#2-启动与复现)配置环境后，在 DSH 提示中给出学者姓名、机构或主页、研究重点与数量上限，也可以引用输入 JSON。检索结束时，DSH 返回 `run_id` 和产物路径。将下方 `<run_id>` 替换为实际编号。

### 拿到 DSH 运行目录后

模块三读取 `05_citing_candidates.json` 的 `fulltext_handoff` 核查原文。此时模块四可以直接预览检索队列。

```powershell
python handoff/module4/build_report.py --dsh-run runs/dsh/<run_id> --output-dir runs/preview/<run_id>
```

打开 `runs/preview/<run_id>/dashboard/index.html`。页面顶部可以切换代表作，检索失败、成功但零候选、候选待核查分别显示。预览时证据账本为空。报告逐篇列出检索来源、日期、命中数、候选池大小、去重和交接数量。

打开「覆盖统计」查看代表作的来源范围。选篇前若设置了 `min_citation_candidates`，报告和星图会按 `04_selected_works.json` 中的逐篇预查结果分别列出达标、未达标和查询失败数。门槛采用上游实际返回的候选数。点击星图中心可查看当前代表作的模型选择理由、引用分布，并按用途进入具体论文。

### 收到模块三核查结果后

将本轮的 `citation_evidence.jsonl` 和所读 PDF 按 `fulltext.local_file` 放在同一交接目录。模块三的 `supported` 片段须通过 `classification.status=accepted` 且无需补查，账本保留分类原文和理由。已定位但仍有未决片段的论文对沿用 `not_checked`，逐处统计通过核验的标签，正文定位按一篇计。候选标签仅供复核。

```powershell
python handoff/module4/build_report.py `
  --input handoff/module3/citation_evidence.jsonl `
  --dsh-run runs/dsh/<run_id> `
  --decision-input handoff/module3/decision_trace.jsonl `
  --ecosystem-input handoff/module3/ecosystem_evidence.jsonl `
  --include-pdfs `
  --output-dir report/<run_id>
```

打开输出目录里的 `report.html` 或 `dashboard/index.html`。从报告目录选中代表作，点击摘要中的证据编号查看原文和位置，点击“星图定位”打开同一处引文。星图详情里的证据编号可跳回报告。若该论文有决策记录，摘要中的“查看核查决策”会展开对应过程。分享时复制整个输出目录。

在“覆盖统计”或报告中展开“全文交接”，可按代表作查看待回传论文和队列外记录，点击题名进入星图。仅当提供了 `fulltext_handoff`，`coverage.json` 的 `handoff_by_work` 才按去重后的论文对列出交接数、队列内回传数、待回传 ID 和队列外 ID。缺全文的核查记录也计入回传。队列外记录单列，练习数据排除。没有正文片段的记录可以按论文对定位。核查材料缺少作者时，报告另行注明检索记录中的作者。

在报告或星图中展开“缺少这段原文，结论会怎样？”，可查看仅移除当前证据记录后，同一论文对的其余已确认片段还能支持哪些判断。账本的 `without_passage` 保存这项推演，实际统计始终采用全部核实证据。报告摘要和星图中心标出正向引用中有作者重合记录的篇数。未登记重合的论文仍需核实团队关系。

`--dsh-run` 指向含 `status.json` 和 `result/` 的目录。程序从同一轮读取冻结输入、身份、代表作和检索结果，在 `coverage.json` 的 `dsh` 字段记录学者、运行编号、检索状态、年份、文献类型和数量限制。接入时核对选篇与检索的代表作集合，并核对正文、生态证据的目标 ID 及其已填写的 `run_id`。缺少 `run_id` 时只能核对作品归属。单独提供 `--selected-input`、`--retrieval-input` 的用法适用于手头只有部分文件的情况。

### 归档交付与复现

在 Git 工作树中运行下面的命令。模块三目录提供 `citation_evidence.jsonl` 和相对路径指向的原文。如果同目录有 `decision_trace.jsonl` 或 `ecosystem_evidence.jsonl`，一并归档。评测完成前可省略 `--evaluation-dir`。

```powershell
python handoff/module4/package.py `
  --dsh-run runs/dsh/<run_id> `
  --module3 handoff/module3 `
  --evaluation-dir evaluation/<run_id> `
  --output runs/delivery/<run_id>.zip
```

解压后打开根目录的 `index.html`。可直接浏览 `report/` 下的原始报告和星图，或展开“复现命令与代码版本”，在解压目录用 `code/` 内的脚本从缓存输入重建到 `reproduced/`。离线浏览无需安装 Python。重建脚本使用归档时实际安装的依赖版本。

- `dsh/<run_id>/` 保留运行状态、冻结输入、身份与选篇、检索候选池、决策和来源等阶段文件。`inputs/` 保留模块三原始交接和对应的本地 PDF、HTML 或文本。
- `evaluation/` 包含冻结样本、两份独立标注、仲裁与三组预测、原文和重新计算的指标。归档时核对样本与报告的论文对、版本、PDF 摘要、已有运行编号和原始标注。
- `manifest.json` 列出运行编号、归档时 Git HEAD、Python 版本、复现命令和其他文件的 SHA-256。每次归档指定新文件名，已生成的 ZIP 会保留。归档只收录模块四复现材料，课程设计 PDF、答辩幻灯片和完整智能体仓库另行提交。

用开发包生成可转交的练习 ZIP 时运行 `python handoff/module4/package.py --pilot --output runs/delivery/pilot.zip`。该包的首页标明试跑，正式统计为零。

### 试跑开发包

```powershell
python handoff/module4/build_report.py --input handoff/pilot/citation_context_pilot.json --pilot-retrieval-input handoff/pilot/openalex_retrieval.json --ecosystem-input handoff/module4/ecosystem_pilot.jsonl --dashboard --include-pdfs --output-dir runs/module4-pilot
```

在星图中心点击“代表作”，进入“论文之外的影响”。试跑用两份 GitHub 文献清单演示社区收录，证据链接固定到 README 的具体提交和行号。Graph4NLP 在两个分类中列出同一论文，样例按一个项目记录一次。两份清单均只证明收录，论文题名和发表年份可核对 [ACL Anthology](https://aclanthology.org/C18-1107/)。

### PDF 原文回查

模块三可在 `fulltext.local_file` 填写相对证据文件所在目录的 PDF 路径，可用同目录或子目录，并在 `fulltext.sha256` 记录所读版本的摘要。对于状态为 `parsed` 的本地 PDF，构建时自动核对已提供的摘要、正文短引和参考文献短引。页码按 PDF 文件从 1 起算，正文用 `locator.page`，参考文献可用 `locator.page` 或 `page`。匹配忽略排版空白及短引首尾的省略号 `…`。

文件缺失、解析失败、摘要冲突或参考文献短引不符时，该论文对的标签暂缓确认。正文错页或短引不符只影响对应片段。仅给章节或段落且全文能找到短引时，沿用模块三的归因判断，位置留待人工复核。以上待查记录都能在看板中筛选“PDF 待复核”。未声明本地 PDF 的记录沿用模块三提交的证据。

PDF 在两个英文小写字母之间以连字符换行时，报告和评测都接受保留连字符或按模块三规则拼合单词的短引。行内连字符仍须匹配。指定页未找到短引或缺少数字页码时，报告和看板列出同一 PDF 中包含相同文字的页码。携带 PDF 时可以直接跳转。这些页码仅供人工复核，原始定位和指定页匹配统计均按提交内容记录。

`coverage.json` 的 `pdf_excerpt_matches` 按片段统计，分母为正式记录中的全部非空正文短引，分子为在指定页找到的条数。文字匹配与贡献归因分别记录。添加 `--include-pdfs` 会把核对版本后可解析的 PDF 复制到 `sources/`，报告和随附看板可直接跳到匹配页。试跑时打开 AgentGraph，点击正文第 2 页和参考文献第 13 页即可复核。

### 其他输入

记录已内嵌 `decision_trace` 时可省略 `--decision-input`。独立 JSONL 每行包含论文对 ID 和一步决策的 `trigger`、`action`、`reason`、`result`。合并结果保存在 `decision_trace.jsonl`。在证据记录的 `manual_corrections` 数组中单列人工修正及其 `reason`。

`--selected-input` 可选，接收同一 DSH 运行的 `04_selected_works.json`，报告将呈现代表作的选篇理由。`coverage.json` 的 `provenance` 记录输入文件名、pilot 过滤规则、正式论文对数、代表作 ID 和全文检查日期；未提供的来源信息显示为未提供，不从其他字段推测。

`--ecosystem-input` 可选，接收模块三的生态影响 JSONL。每行支持 `target_work_id`、`resource_type`、`resource_url`、`external_user_or_project`、`connection_basis`、`evidence_excerpt`、`checked_at`、`allowed_conclusion`，并保留其他来源字段。可额外提供 `source_url` 或 `evidence_url` 作为证据来源链接。生态证据独立输出到 `ecosystem_evidence.jsonl`，自动生成的 `ecosystem_evidence_id` 基于完整记录稳定生成。`coverage.json` 中分别报告生态记录数和关联代表作数。没有生态输入时输出空 JSONL，不显示生态案例。

正式报告默认读取正文输入同目录的 `ecosystem_evidence.jsonl`，显式指定的 `--ecosystem-input` 优先。自动读取时核对代表作及已有的运行编号。经后续论文追到实现时，可在 `related_evidence_id` 填入同一代表作已确认的正文证据编号。报告和看板将链接到该处原文，缺少对应依据的记录会注明排除原因。

只有上述八项完整且资源地址、已填写的证据来源均为有效 HTTP(S) 链接的正式记录进入 `record_count`。原文就在资源页时可省略证据来源。可选的 `target_url` 指向代表作原文，省略时根据有效的 OpenAlex 作品 ID 链接到论文记录。报告和看板按规范化代表作 ID 归组，通过同一条 `X-` 编号双向定位。星标、派生仓库和下载量作为传播指标单列。链接可访问性和语义归因由模块三核查。

练习样例和材料不全的记录保留在输出中，`exclusion_reason` 说明原因，`excluded_count` 汇总排除数量。只有同时指定 `--pilot-retrieval-input` 时，材料完整且与该试跑代表作匹配的练习记录才以 `pilot_preview` 展示。正式统计始终排除练习记录。

加分项三独立归档 [Flash 四组对照](../../evaluation/README.md)，运行 `python -B -m evaluation.flash_experiment --score` 即可复算。上文归档参数 `--evaluation-dir` 只适用于人工仲裁数据。

有人工标注时按 [对照评测协议](../../evaluation/PROTOCOL.md) 评估冻结后的仲裁 JSONL：

```powershell
python evaluation/evaluate.py `
  --input evaluation/<run_id>/adjudicated.jsonl `
  --output-dir evaluation/<run_id>/results
```

评测输出 `evaluation.json`、`evaluation.md` 和 `evaluation.html`，分别保留机器可读指标及可浏览结果。报告逐条件列出状态混淆、标签正确判断数/总数与准确率、标签 micro P/R/F1、未知保留与错误确定、定位准确、可用成本合计和错误案例。多标签按集合比较，标签顺序不构成差异。缺失成本的总数为 `null`，并附可统计案例数。无符合条件的样本时指标为 `null` 或零分母，不作跨样本推断。pilot 记录会被排除。

本地验证 pilot 时，把 `--input` 指向 `handoff/pilot/citation_context_pilot.json`。pilot 会显示在账本与报告中，并从正式覆盖统计中排除。

新版模块三的 `citation_relation` 保存每对论文的署名关系与版本线索。证据账本按版本保留 `citation_relations` 数组，`overlap_labels` 分别标明目标学者本人或原作合作者。同一条引用即使两项都命中也只计一次署名重合。旧数据仍可通过 `author_overlap` 提供本人姓名。缺少关系记录或没有匹配到署名均不足以证明引用独立。

每行输入按 `target_work_id`、`citing_work_id` 表示一个论文对。支持并保留 `target_title`、`citing_title`、`citing_doi`、`citing_authors`、`author_overlap`、`fulltext`、`reference_match`、`citation_context` 和 `occurrences`。每个 occurrence 使用 `evidence_key`、`marker`、`locator`、`excerpt`、`attribution_status`、`labels`、`reason` 和可选 `source_url`。标签采用并行开发指南中的六种枚举值。缺少全文或未定位的论文对可以将 `occurrences` 设为空数组，模块四不会伪造证据片段。

`--retrieval-input` 接收 DSH 的 `05_citing_candidates.json`，将 `candidates`、`outside_budget`、`important_scholar_citations` 的论文对合并去重。队列回传数取正式账本与 `fulltext_handoff` 的交集。未提供队列时，显示观测记录数和未知分母。显式空队列的分母是 0。

提交用的 `evidence.json` 可用标准 JSON 阅读器打开。其 `papers` 数组按论文对保存原文片段、证据编号、核查状态、核查决策与人工修正，`ecosystem` 数组保存外部影响证据及排除原因。报告和看板的账本提供完整文件链接。程序还输出 `ledger.jsonl`、`coverage.json`、`report.html`、`decision_trace.jsonl` 和 `ecosystem_evidence.jsonl`。覆盖统计按不同的目标代表作—引用论文对计数。全文尝试、可读、参考文献匹配和正文定位分别以实际进入上一阶段的论文对为分母。同一对论文的多个 occurrence 在账本和报告中分别保留，但标签覆盖只计一次。正文 `evidence_id` 由规范化论文对和 `evidence_key` 确定性生成。

运行测试：

```powershell
python -B -m unittest tests.test_module4_reporting
python -B -m unittest discover -s tests
```

## 交互看板

### 分类依据

星图按论文对分四组，优先展示单独归因的证据。正向影响与报告的 `outcome=positive` 一致。其余论文中，能单独确认背景提及或局限讨论的归入“背景或局限”，只有整组性质可判定的归入“仅有合引”，缺乏可判定片段的归入“证据不足”。同时含单独与共同归因的论文只计一次，展开详情可查看全部片段。老师的虚构示例中，E01–E03 为正向影响，E04、E05 为背景或局限，E06 为证据不足。

老师的《著名学者引用智能体设计》第二节规定核验边界，第三节的 E01–E06 是虚构的验收示例。看板按下面的维度组合筛选，每篇代表作分别计数。对同一篇后续论文，两个性质都成立时可以在两类中各看到一次。

| 想问的问题 | 判定依据 |
| --- | --- |
| 为什么追踪这篇代表作？ | 前期智能体结合调查重点、候选分、主题与时期覆盖，保存逐篇入选理由。候选分涉及主题相关性、被引情况、元数据完整度和通讯作者线索。在报告中查本次运行的 `04_selected_works.json`。 |
| 为什么先读这篇后续论文？ | 引用候选按主题相关性、开放全文线索和已核验声望排序，分项贡献以本次检索记录为准。图上距离表示阅读优先级。常规筛选区分优先候选和常规预算外，正式交接还合并重要学者线索，同篇可同时命中两路。 |
| 谁参与了引用论文？ | 用授奖组织或机构资料核实作者身份和具体头衔，保留来源和授予时间。老师举例包括诺贝尔奖、图灵奖、国内外院士、国际学术组织 Fellow，也允许有依据的领域学者或团队。看板展示实际取得的头衔；团队知名度、机构声望和个人评价都需要各自的证据。 |
| 正文怎样使用或评价代表作？ | 模块三的六类为**方法采用、资源复用、基于原作扩展、明确正面评价、背景提及、局限讨论**。按可定位且能归因的原文确认。仅用数据集只记资源复用；单纯比较结果不足以判定正面评价或局限。背景与局限保留供核查。 |
| 查到了哪一步？ | 按全文、参考文献匹配、正文定位和归因记录区分。检索候选、缺全文、未定位、合引归属不明都可说明调查进度。课堂示例 E05 有原文支持“背景提及”，E06 缺全文，用途仍未知。 |

引用论文索引中的“按引用结论筛选”直接对应老师的六个示例。E01 同时要求引用论文有已核验头衔的署名作者，且正文确认方法采用和明确正面评价。E02 查基于原作扩展；E03 查资源复用且尚未确认方法采用或扩展；E04 查负向评价或局限讨论；E05 要求背景提及是唯一已确认的性质；E06 要求有全文不可得记录。缺少核查记录和合引归因不明均可单独查看。选择“全部正向影响证据”会保留有采用、扩展、资源复用或明确正面评价证据的论文。同一论文兼有局限和实质采用时，两处均可查到。

引用作者头衔按来源核验，发表后才获奖的作者应注明获奖时点；通讯作者身份、所属团队及个人评价需另查原文。结果按代表作与引用论文的配对计数，筛选项之间可以重叠。[仓库智能体工作流](../../.dsh/skills/scholar-citation-retrieval/SKILL.md) · [代表作筛选](../../representative_selection.py) · [候选排序](../../citation_screening.py) · [模块三证据约定](../PARALLEL_DEV_GUIDE.md)

仓库记录的俞凯检索中，100 条常规优先候选和 21 条重要学者线索有 15 条重合，合并后交接 106 对。这说明“常规预算外”和“已进全文交接”可以同时成立。旧版开发包没有交接清单，因此它能验证常规优先和预算外筛选，实际交接数仍未知。[前期检索记录](../../README.md)

### 课程文末参考项目的取舍

| 资料 | 可以借鉴的做法 |
| --- | --- |
| [SciCite](https://aclanthology.org/N19-1361/) | 用引文语境识别背景、方法、结果比较。课程把方法采用和资源复用分开，另查扩展与评价，保留六类多标签。 |
| [GROBID](https://grobid.readthedocs.io/en/latest/Introduction/) | 把正文引文标记关联到文末条目。核查时可依次查看所读版本、目标条目、正文位置和上下文；同一标记指向多篇时仍需判断贡献归属。 |
| [PaperQA2](https://github.com/Future-House/paper-qa) · [OpenScholar](https://github.com/AkariAsai/OpenScholar) | 前者先取相关片段再综合答案，后者提供生成后引文归属核对。对应到课程报告，每项实质判断应能沿证据编号回到所读论文，核对原句是否支撑结论。 |
| [STORM](https://github.com/stanford-oval/storm) | 用材料触发下一轮追问。例如合引无法归因时，下一步可查方法段或实验段；过程记录应写清触发问题、实际动作及读到的结果。 |
| [Semantic Scholar](https://api.semanticscholar.org/api-docs/graph) · [OpenAlex](https://help.openalex.org/api/) · [arXiv](https://info.arxiv.org/help/api/user-manual.html) | 引用接口可找后续论文，Semantic Scholar 在有数据时还可返回语境和意图线索；OpenAlex 稳定 ID 可用于绑定论文对，arXiv 版本号可用于复核同一版正文和页码。 |

以上是对课程参考资料的设计取舍。当前开发包的实际数据来自 OpenAlex，示例正文来自 arXiv v1，解析使用 pypdf。

### 离线浏览

首页从引用候选总数引出各类核查结果。每个分支在起点占的宽度表示该类论文占比，末端标注篇数。点击分类进入筛选后的星图，点击“探索星图”查看全部候选。多篇代表作可在总览或图谱中切换，点击“阅读报告”跳到对应章节。

点击右上角“全屏演示”进入课堂展示。中心是目标代表作，外围每个节点对应一篇引用候选。越靠近中心，正文核查优先级越高。没有分值时等距排列。点选节点、标签或列表中的论文查看原文证据。桌面端可以直接点另一颗星切换论文，也可以用左右方向键按筛选后的列表顺序讲解，按 Esc 返回列表。

论文索引可按题名、作者、头衔、证据编号、DOI 或 OpenAlex 作品 ID 检索。点“知名学者参与的正向引用”可查看正向影响中的相关论文。打开论文详情，展开“查看核验依据”可阅读来源短引。若 DSH 的 `06_decisions.json` 中有与该身份来源匹配的成功核验记录，还会显示智能体选取理由和原文段落编号。

生成报告时，模块四按同一代表作下的 `version_merges` 合并预印本与出版版，保留各处引文，一篇只计一次。两个版本的 ID 都能查到该论文。如果两份记录的全文、参考文献匹配或引用语境核查结果冲突，需由模块三指定实际核查的版本后再构建。

页面控件使用本地的 Tabler 1.8.2。复制看板时请连同 `dashboard/vendor/` 一起复制。论文索引与关系图的联动参考了 [Connected Papers 的 DeepFruits 示例](https://www.connectedpapers.com/main/9397e7acd062245d37350f5c05faf56e9cfae0d6/DeepFruits:-A-Fruit-Detection-System-Using-Deep-Neural-Networks/graph) 和 [Litmaps 示例工作区](https://app.litmaps.com/seed/1987150718)。[Tabler 地图布局](https://preview.tabler.io/map-fullsize.html) · [本地许可证](../../dashboard/vendor/tabler/LICENSE)

```powershell
python dashboard/build_dashboard_data.py --data-dir report/<run_id> `
  --retrieval-input runs/dsh/<run_id>/result/05_citing_candidates.json
```

默认写入 `dashboard/data/dashboard-data.js`。随后直接用浏览器打开 `dashboard/index.html`（`file://` 即可，无需本地服务）。`--output` 可指定其他文件名，页面用 `?data=<相对路径>` 加载。

生成的数据文件属于运行产物，不提交到仓库。开发验证时先用 pilot 构建并打包到单独文件，再带参数打开页面：

```powershell
python handoff/module4/build_report.py `
  --input handoff/pilot/citation_context_pilot.json `
  --output-dir report/pilot-dev
python dashboard/build_dashboard_data.py `
  --data-dir report/pilot-dev `
  --pilot-retrieval-input handoff/pilot/openalex_retrieval.json `
  --output dashboard/data/pilot-dev-data.js
```

```text
dashboard/index.html?data=data/pilot-dev-data.js
```

两个打包参数对应不同来源。`--pilot-retrieval-input` 将整份检索数据标记为练习样例，包括仅在候选池出现的论文。省略检索输入时仍可浏览账本中已有的论文对，核查优先分显示为未知。星图包括预算之外的候选；正式覆盖数和分母以报告输出的 `coverage.json` 为准。

用开发包验收时可以沿着以下路径操作。

1. 用当前代码重新生成开发包星图，确认共有 33 篇候选。样例只有合引，默认视图提示暂无可单独归因的证据。选择“待核实”，只剩 AgentGraph。
2. 打开 AgentGraph，核对证据编号 `E-2F2A7F6DC590`。正文第 2 页同时引用 [19]、[20]，参考文献第 13 页将 [20] 对应到目标代表作。该片段无法单独确认目标论文的方法被采用。
3. 关闭详情，点击“全部候选”。打开其余任意一颗星，论文尚待正文核查。切到仅正式来源时，此开发包应显示零篇。
4. 查看覆盖统计，对照 `report/pilot-dev/coverage.json` 的正式论文对数和未知分母。正式运行中的外部影响记录可与 `ecosystem_evidence.jsonl` 核对。

账本的 `labels` 保留模块三提交的标签，`confirmed_labels` 保存可单独归因的已确认标签。合引的 `classification.group_labels` 经过同样的原文和位置核查后写入片段的 `group_labels`，仅用于展示整组语境。`proposed_labels` 只保留为建议。报告按单篇归因统计，仅有合引、缺少可归因证据或尚有引文待核且未确认正向影响的论文计入“用途未知”。

打包脚本测试：

```powershell
python -B -m unittest tests.test_dashboard_data
```
