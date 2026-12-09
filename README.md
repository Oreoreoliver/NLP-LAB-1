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

## 归属核验

复用上游 DBLP、OpenAlex 消歧和书目采集。代表作排序前检查每篇论文的独立归属依据，接受已核实作者的 DBLP 书目条目，或该作者公开 ORCID 作品记录中的自身 DOI。对只在 ORCID 里找到的 DOI 再查 OpenAlex 作品 ID。只有通过归属核验且有 OpenAlex ID 的论文进入本轮排序与引用检索，待核验记录保留在审计文件里。此规则的覆盖面受 DBLP 和公开 ORCID 书目影响。

`lu_chen.json` 中的身份线索来自[交大教师主页](https://www.cs.sjtu.edu.cn/en/jiaoshiml/chenlu.html)、[DBLP](https://dblp.org/pid/69/157-2.html)、[ORCID](https://orcid.org/0000-0001-8687-4806) 和 [OpenAlex](https://openalex.org/authors/A5100605093)。本地案例中 DBLP 接口返回验证页，公开 ORCID 提供了 6 条独立作品证据。港口调度论文（DOI `10.1016/j.ejor.2006.06.033`）保留为待核验。*AgentGraph* 进入代表作并完成后续引用查询。

代表作打分采用主题相关性 50%、被引情况 30%、元数据完整性 15%、通讯作者标记 5%，并结合发表年份分段和主题覆盖选取。

## 运行记录

| 文件 | 内容 |
| --- | --- |
| `input.json` | 学者线索和取样上限 |
| `01_identity.json` | 身份、消歧理由和候选 |
| `02_work_catalog.json` | 合并后的书目与数据源诊断 |
| `03_attribution.json` | 逐篇归属状态、证据及缺少 OpenAlex ID 的 ORCID DOI |
| `04_selected_works.json` | 代表作及筛选理由 |
| `05_citing_candidates.json` | 每篇代表作的后续引用候选、查询统计及失败记录 |

引用候选来自 OpenAlex 的反向引文关系，按候选自身被引次数降序取前若干篇。引用者头衔核验、跨作品 ID 的版本归并和正文核查留待后续实现。测试命令为 `python -m unittest discover -s tests`。
