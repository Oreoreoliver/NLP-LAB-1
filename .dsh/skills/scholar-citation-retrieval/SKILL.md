---
name: scholar-citation-retrieval
description: 分阶段核验目标学者和引用者身份，选择代表作，检索后续引用候选，并记录每次根据中间证据作出的决定。
---

# 学者引用调研

沿同一个 `run_id` 调用 `mcp__nlp_lab__` 前缀的分阶段工具。用户指定课题案例时可传项目输入文件，例如 `lu_chen_low_clues.json`。其他目标可传姓名、机构和公开主页。把调查重点和数量上限传给工具。

1. 用 `resolve_identity` 获取初步身份。若返回 `identity_review`，读候选与冲突，决定用 `check_identity` 的哪种补查策略，并说明哪条线索有区分度。可查主页与出版记录，也可核验一个候选的 ORCID。证据仍不足且没有有效补查时，按当前状态结束。
2. 身份确认后调用 `list_representative_candidates`。依据用户的调查重点、候选得分、主题或时期覆盖选择论文，用 `select_representatives` 提交论文 ID 和逐篇理由。在用户给出的数量上限内保留有证据的选择。
3. 用 search_citing_works 得到全文优先论文与全池作者初筛覆盖，再用 list_citing_author_leads 一次查看每篇代表作的 relevance 和 academic_record 首屏线索，各篇都给予独立的核验机会。需看论文、ORCID 或机构历史时再用 list_citing_authors 展开，按 next_offset 翻页。基于各位作者关联的主题、论文数、OpenAlex 学术记录和身份线索综合选择。OpenAlex 指标仅用于查证优先级。引用论文是否已排进全文队列、是否可能进前 K 均不作为门槛。
   - 从不同代表作挑真人在引文中的作者。先用 plan_citing_author_search 拿到本轮查出的机构域名，再用 web_search 查该域名的姓名、人物档案和获奖新闻，优先有明确称号的大学新闻或获奖名录。不同作者可分批搜索。先确认名字和来源，再根据实际正文定荣誉与年份。
   - 网页先交给 read_citing_author_source，获得 source_ref 及原文 block IDs。看到明确表明荣誉的标题、段落、表格行或 PDF 条目后，用 verify_citing_author_evidence 提交该 source_ref、证据块和从原文读取的荣誉。原文年份不明确时传 null。完整运行使用这两个步骤。
   - 身份未证实则补找该作者的机构档案。用同一读取工具取得身份页 source_ref；只有在官方档案同时绑定姓名和别名或 ORCID 时，核验时再传 identity_source_ref 和 author_alias。发布方未证实则补上网页真正的发布机构；外部 PDF 要用官网指向文件的链接，传 official_linking_url。读取失败时现场换站点或另一个官方入口。同一可读网页可以选不同证据块核验多项荣誉。只提交已读到的证据，按首次失败的诊断继续，不用搜索结果摘要或经验推断代替正文。
   - 搜过但没有可用来源时调用 record_citing_author_search，保存搜索而未核验的状态。分开报告尚未搜索、已搜索未证实和已核验，不把一次失败表述为没有头衔。查证停止时使用工具返回的覆盖统计说明已看过的作者、实际搜索和实际核验人数，明确用户的要求或实际阻碍。
   - 原文核验通过后工具更新分数与重要学者引用清单，保留时间关系并给不同时间不同加权。用 fulltext_handoff 合并两路结果，每对代表作和引用论文只交接一次。正文中的正面评价、采用和扩展需定位原文。
4. 调用 `finish_scholar_retrieval` 结束本次被引检索，报告确认的学者、所选代表作、全文优先候选数、重要学者引用线索、全池及覆盖人数、证据和产物路径。已有运行可用 `get_retrieval_summary` 查询。

### 论文之外的影响

完整调研时逐篇用代表作的准确题名和 DOI、ACL 编号等检索项目文档、模型卡、数据集页面和社区资源。已确认采用或扩展的论文还可用其方法名追查公开实现。回读项目原文，核对链接、作者和版本。合并同一项目的多处收录，区分社区收录、原团队公开实现、独立复用与实际部署。记录未能继续查证的原因。

将本次核实的记录写到对应正文证据文件旁的 `ecosystem_evidence.jsonl`，每行一条，填写 `run_id`、`target_work_id`、`resource_type`、`resource_url`、`external_user_or_project`、`connection_basis`、`evidence_excerpt`、`source_url`、`checked_at` 和 `allowed_conclusion`。优先链接到固定版本的具体行。若经后续论文建立关联，从本次账本取出支持该关系的 E 编号，写入 `related_evidence_id`，再生成报告并检查 `coverage.json` 的 `ecosystem_impact`。没有可靠证据时报告检索范围及未确认项。

每一步的状态由工具保存。若工具返回无法修复的错误，报告已完成阶段和错误信息，保留已得结果。阅读结构化返回即可；只有用户要求具体原文、版本或逐项证据时，再读取相应 JSON 产物。引用候选和作者头衔用于安排正文核查，引用方式、方法采用或正面评价需要正文证据。
