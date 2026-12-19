# 模块三 · 生态线索搜索与核验

## 输入与职责

| 文件 | 职责 |
| --- | --- |
| `ecosystem_search.py` | 读取 6.1 试跑记录或选篇清单，合并重复项目，定位题名并标出邻近的用词，生成复核页和 JSONL。 |
| `ecosystem_sources.py` | 访问 GitHub 仓库搜索及 README 接口、Hugging Face 模型与数据集搜索及卡片，记录请求与原始内容指纹。 |
| `tests/test_ecosystem_search.py` | 14 项离线测试，覆盖平台返回格式、异常、归因边界、内容归档与输出保护。 |

沿用仓库的 Python 环境和 requests。依赖 6.1 的 `ecosystem.py`、`ecosystem_leads_pilot.jsonl` 与模块四的试跑清单。所有模式均不调用大模型。

## 复现命令

在仓库根目录运行。默认仅读取已保存的三份短引，沿用各自的核查日期。两份文献清单命中目标题名，后续项目仅有间接关联。离线模式不虚构完整 README 的行号。

```powershell
python -B -m unittest discover -s handoff/module3/tests -p test_ecosystem_search.py -v
python -B handoff/module3/ecosystem_search.py
```

`--online` 启用匿名联网检索。默认检索词为样例论文题名。每个平台最多读取 1 至 5 条搜索结果，默认 3 条。试跑额外检查 6.1 已知的三个 GitHub 来源和一张关联模型卡。相同平台的重复仓库合并，以已有来源为先。下列两次运行分别使用论文全称和项目简称，题名匹配始终使用目标论文全称。

```powershell
python -B handoff/module3/ecosystem_search.py --online --limit 2
python -B handoff/module3/ecosystem_search.py --online --keyword DDPT --limit 2
```

对已完成的 DSH 选篇执行检索时，使用 6.1 生成的 `selection.json` 与该清单内的目标编号。以下变量对应选篇清单的路径和论文的 OpenAlex 编号。此模式每次处理一篇论文，保留 run_id，完全排除试跑项目。

```powershell
python -B handoff/module3/ecosystem_search.py --online --selection $selectionPath --target $workId --limit 2
```

## 产物与统计

每次新建 `runs/ecosystem_search/<时间>/`，或使用 `--output-dir` 指定尚不存在的目录。

- `review.html` 展示项目、原文、来源和待查原因。程序转义外部文本，浏览器打开复核页无需联网。
- `candidates.jsonl` 每个项目一条。material 为 saved_excerpt 或 document。hits 最多保存五处匹配，在线文档行号从 1 起。线索标签用于安排复核顺序。
- `archive/<sha256>.bin` 保存本轮读取的字节，文件名为 SHA-256。离线时保存的是短引，在线时保存成功读取的响应及解码后的文档。使用 UTF-8 读取文档即可核对命中行。分支链接可能变化，复核以本轮缓存为准。
- `requests.jsonl` 逐项记录请求时间、地址、状态和成功响应的指纹。`errors.jsonl` 区分查询失败与单个文档失败。
- `summary.json` 中 complete 表示检索流程无错误，允许零命中。partial 表示仍有可读记录但部分操作失败。failed 表示操作出错且未得到可读材料，此时程序返回退出码 1。搜索结果数不代表已确认的复用次数。

## 归因与交接

检索阶段只接收公开仓库和文档，不下载权重、数据集或运行项目代码。GitHub 在仓库 README 中搜索，Hugging Face 使用项目搜索后读取 README.md。全称检索可能漏掉以缩写命名的仓库。程序不跟随重定向，不读取本机认证信息或环境代理。单次响应上限 2 MiB。HTTP 403 或 429 触发同一主机本轮停止访问。若 GitHub 文档接口受限，搜索结果中已提供默认分支的公开仓库可通过 raw.githubusercontent.com 读取 README.md。固定提交的核查始终使用指定版本。请求状态见 requests.jsonl，未解决的错误见 errors.jsonl。

listing 对应 6.1 的文献清单，mention 代表题名匹配。implementation、reuse、application 仅代表题名附近出现相关措辞，仍需人工核实使用者身份、指代关系与实际行为。indirect 表示后续项目的既有短引可定位，但未匹配目标题名。unlinked 表示缺少关联依据，failed 表示未取得文档。全文没有命中题名也不能据此否认使用关系。

所有候选均为 needs_review，formal_records 固定为 0。程序不会写入模块四自动读取的 `ecosystem_evidence.jsonl`。后续正式复核应核实项目独立性、原文、版本和结论范围，另行导出已确认记录。试跑来源始终保留 pilot 标识。
