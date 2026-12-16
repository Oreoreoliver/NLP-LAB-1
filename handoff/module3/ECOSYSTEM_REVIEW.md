# 生态影响复核与 MetaSQL 案例

## 两种证据分开处理

6.2 的试跑目标是《Structured Dialogue Policy with Graph Neural Networks》。两份文献清单可以证明收录，ConvLab-3 和 DDPT 模型卡没有提供足够的复用依据。试跑结果逐项保存在 pilot_decisions.jsonl，全部排除在正式统计外。

独立调查的目标是 [LGESQL](https://aclanthology.org/2021.acl-long.198/)。本地检索结果在预算外候选中包含这篇论文，程序用完整题名和 DOI 定位其 OpenAlex 编号。[MetaSQL 的 Training 一节](https://github.com/Kaimary/MetaSQL/blob/main/README.md)说明多标签分类器基于 [LGESQL 源码](https://github.com/X-LANCE/text2sql-lgesql)实现，解码部分改为分类模型。[MetaSQL 论文](https://doi.org/10.1109/ICDE60146.2024.00143)和原作的署名列表没有同名作者。案例结论仅限于项目自述的代码复用，不能推断实际部署、用户规模或机构独立性。

旧候选中的 Lu Chen 编号与项目提示编号不同。[论文首页](https://aclanthology.org/2021.acl-long.198.pdf#page=1)的署名、上海交大单位与联系邮箱可对照[交大教师主页](https://www.cs.sjtu.edu.cn/en/jiaoshiml/chenlu.html)。程序同时保留两处编号，不改动上游身份记录，也不自动合并同名学者。数据库编号以本地文件为准。

## 文件

| 文件 | 功能 |
| --- | --- |
| `ecosystem_review.py` | 逐条核对缓存指纹，用 6.2 代码重放请求并比较候选记录。单独生成复用案例预览，支持联网固定 GitHub 提交以及与正式选篇核对。 |
| `metasql_case.json` | 保存 2026-12-16 核对的论文、项目链接、作者名单、README 可见短引、关联理由和适用范围。 |
| `tests/test_ecosystem_review.py` | 验证缓存完整性、错误引用、项目链接、轮次隔离、正式导出和模块四字段。测试中的提交及 DSH 轮次均为临时模拟数据。 |

## 复现

```powershell
python -B -m unittest discover -s handoff/module3/tests -p test_ecosystem_review.py -v
python -B handoff/module3/ecosystem_review.py
python -B handoff/module3/ecosystem_review.py --online
```

前两条命令离线运行。默认读取最近的完整 6.2 联网试跑，可用 `--scan` 指定包含 summary.json、requests.jsonl、errors.jsonl、candidates.jsonl 和 archive 的目录。原始请求与候选原文均从本地缓存复查。重放检查可复现性，无法证明整个目录从未被整体替换。

`--online` 另行访问 GitHub 两次，获取 MetaSQL 主分支提交并读取该版本的 README。程序核对分类器声明、源码链接和解码修改的描述。上游改写文字、README 排版改变、接口限流或网络不可用时，核验可能停止。日志保存在 case_requests.jsonl。只有成功时才会标记 commit_verified。

默认新建 `runs/ecosystem_review/<时间>/`。独立预览页为 case.html，结构化记录为 case_preview.jsonl，摘要为 summary.json。预览模式不产生正式统计。离线模式采用已核对的网页摘录，未请求当前提交。

## 正式轮次

```powershell
python -B handoff/module3/ecosystem_review.py --online --dsh-run $runDir
```

该命令仅适用于已收尾并选中 LGESQL 的正式 DSH 轮次。学者姓名和编号需与项目配置对应，作品编号、题名及已有 DOI 需与案例一致，检索结果中也应包含同一作品。未满足条件时停止导出。正式模式不会加载 6.2 的试跑决策。若正式选篇未含 LGESQL，保留该案例作补充材料，另为实际选篇调查外部项目。

导出文件 ecosystem_evidence.jsonl 可通过模块四的 `--ecosystem-input` 与同一轮次对接，含 run_id、资源类型、外部项目、原始链接、定位、短引、核查日期和允许结论。此处依据为项目自身说明，未填入后续论文的 related_evidence_id。手动指定生态输入时需与已有案例合并去重，避免漏掉其他项目。
