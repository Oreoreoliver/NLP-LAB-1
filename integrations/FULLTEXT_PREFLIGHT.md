# Stage 7.1 · DSH 联调准备与独立标注练习

## 文件

| 文件 | 用途 |
| --- | --- |
| `integrations/fulltext_preflight.py` | 启动本地联合 MCP 子进程，检查工具和评测接口，复查样例 PDF，生成练习页及 1×1 检索配置。 |
| `tests/test_fulltext_preflight.py` | 在临时目录生成全新试跑，检查协议、密钥脱敏、原文版本、初始上下文、标注隔离及目录保护。 |

## 离线复现

从仓库根目录运行。需要仓库的 Python 3.11 环境和已验收的 5.5 样例。测试自行构造临时样例，不依赖 runs 中的已有记录。

```powershell
python -B -m unittest discover -s tests -p test_fulltext_preflight.py -v
python -B integrations/fulltext_preflight.py
```

预检默认使用最近一份 `runs/fulltext_demo/` 验收记录。可通过 `--demo-dir` 指定 5.5 输出。默认输出为 `runs/preflight/<时间>/`，也可通过 `--output-dir` 指定新目录。运行过程不安装 npm 包、不启动 DSH、不请求线上服务。预检通过仅表示离线检查成功。

## 练习材料与正式评测

- `practice/practice_A.html` 和 `practice/practice_B.html` 复用同学 B 的独立标注模板，分别使用自己的浏览器草稿，配套 PDF 位于 `practice/sources/`。页面不附判读结论。导出文件为 `practice_annotations_A.jsonl` 和 `practice_annotations_B.jsonl`，带 pilot 标识和练习编号。
- `pilot_context.json` 仅供组织者检查，按两处短引用同一版 PDF 重新生成各 280 字符半径的初始上下文。该文件不作为正式模型日志或人工答案。
- 程序检查正式 freeze 接口仍排除 pilot。不生成正式评分、仲裁文件或模型回答。正式评测需在同一轮真实交接后、补查和模型判读前，按 `evaluation/PROTOCOL.md` 冻结样本及初始材料。A、B 独立标注后再仲裁。
- 练习页面依赖 `evaluation/prepare.py` 的模板函数和 `evaluation/annotate.html` 导出结构。模板变更时如隔离逻辑检查失败，应同步更新适配代码。保留原评测模块的行为。

## 真实检索准备

`preflight.json` 记录本地 MCP 注册数、标签、评测条件和运行环境。Node.js 最低版本沿用根 README 中的 24.9。只记录当前进程是否检测到 DEEPSEEK_API_KEY 和 OPENALEX_API_KEY。后者也检查项目根目录 .env，环境变量优先。存在性不代表密钥有效或余额充足，另一个终端中的临时变量不会自动共享。

`smoke.json` 根据仓库的 lu_chen_independent.json 生成，保留身份线索和候选池参数，代表作、引用优先数和最低候选数均为 1，荣誉核查预算为 0。1×1 仅限定选篇和优先队列规模，不限制模型总调用次数。

`retrieval_prompt.txt` 仅启动上游检索，收尾后返回 run_id。若输出在仓库外，提示词会保留路径占位符，因为 resolve_identity 只接受项目内 JSON 文件。后续真实检索需在同一 PowerShell 终端设置运行环境，沿用根 README 固定的 DSH 版本，补丁选 `integrations/dsh_fulltext.patch.yml`。启动真实 DSH 会联网并可能产生费用。

完整流程、同模型单轮阅读和关闭证据补查三种条件分别记录。练习页、规则补查日志及预检日志都不能用作模型独立作出补查决定的证据。

