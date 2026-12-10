---
name: scholar-citation-retrieval
description: 分阶段核验目标学者和引用者身份，选择代表作，检索后续引用候选，并记录每次根据中间证据作出的决定。
---

# 学者引用调研

沿同一个 `run_id` 调用 `mcp__nlp_lab__` 前缀的分阶段工具。用户指定课题案例时可传项目输入文件，例如 `lu_chen_low_clues.json`。其他目标可传姓名、机构和公开主页。把调查重点和数量上限传给工具。

1. 用 `resolve_identity` 获取初步身份。若返回 `identity_review`，读候选与冲突，决定用 `check_identity` 的哪种补查策略，并说明哪条线索有区分度。可查主页与出版记录，也可核验一个候选的 ORCID。证据仍不足且没有有效补查时，按当前状态结束。
2. 身份确认后调用 `list_representative_candidates`。依据用户的调查重点、候选得分、主题或时期覆盖选择论文，用 `select_representatives` 提交论文 ID 和逐篇理由。在用户给出的数量上限内保留有证据的选择。
3. 用 search_citing_works 得到全文优先论文与全池作者初筛覆盖，再用 list_citing_author_leads 一次查看每篇代表作的 relevance 和 academic_record 首屏线索，各篇都给予独立的核验机会。需看论文、ORCID 或机构历史时再用 list_citing_authors 展开，按 next_offset 翻页。基于各位作者关联的主题、论文数、OpenAlex 学术记录和身份线索综合选择。OpenAlex 指标仅用于查证优先级。引用论文是否已排进全文队列、是否可能进前 K 均不作为门槛。
   - 先从本轮作者出发，用 plan_citing_author_search 的机构域名、姓名和 ORCID 搜索身份档案与官方新闻，再根据来源正文确定具体荣誉。可以并行搜索不同作者。正式会士、同行评定研究奖等可送核验；职称、普通会员和提名属于其他信息。来源摘要只用于发现链接。
   - verify_discovered_honor 中的 honor 是待核验线索，年份不明确可传 null，工具会从有出处的标题、表格或名录读取日期。awarding_organization 填颁奖机构，publishing_organization 填网页发布机构，两者可不同。第三方 PDF/预览链接须先找到直接 PDF 下载和正式网站上指向该 PDF 的页面，用 official_linking_url 附上官方链接。若正文使用不同语言或简称，只有找到能绑定两个姓名的机构人物档案后，才提交 author_alias 与 identity_source_url。
   - 看 source_check.reason 决定下一步。publisher_unconfirmed 先补发布机构或官网到附件的链路；http_error、empty_document、redirect_not_evidence、pdf_preview_without_document 则现场换独立官方入口；identity_unconfirmed 先找姓名和机构锚点；claim_not_supported 回看网页所载的实际奖项和时间。对打不开或不含有效内容的同一页不靠换奖名、年份反复提交。可读的同一份名录允许核验多个不同荣誉或作者。首次来源失败时可用 fallback.search_routes。
   - 搜过但没有可用来源时调用 record_citing_author_search，保存搜索而未核验的状态。分开报告尚未搜索、已搜索未证实和已核验，不把一次失败表述为没有头衔。查证停止时使用工具返回的覆盖统计说明已看过的作者、实际搜索和实际核验人数，明确用户的要求或实际阻碍。
   - 荣誉核验后工具更新分数与重要学者引用清单，保留时间关系并给不同时间不同加权。用 fulltext_handoff 合并两路结果，每对代表作和引用论文只交接一次。正文中的正面评价、采用和扩展需定位原文。
4. 调用 `finish_scholar_retrieval` 结束本次调查，报告确认的学者、所选代表作、全文优先候选数、重要学者引用线索、全池及覆盖人数、证据和产物路径。已有运行可用 `get_retrieval_summary` 查询。

每一步的状态由工具保存。若工具返回无法修复的错误，报告已完成阶段和错误信息，保留已得结果。阅读结构化返回即可；只有用户要求具体原文、版本或逐项证据时，再读取相应 JSON 产物。引用候选和作者头衔用于安排正文核查，引用方式、方法采用或正面评价需要正文证据。
