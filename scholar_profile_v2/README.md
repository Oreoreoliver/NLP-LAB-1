# 学者身份和书目检索模块

本目录基于项目作者的 Scholars-Profiles 代码整理，来源版本为 `f3af754d328a645f5e14a736a5250717d651918c`，原路径为 `xlab/skills/scholar_profile_v2/scripts/scholar_profile_v2/`。本项目直接导入这里的 Python 包，安装、运行和测试均无需访问原仓库。

- [identity.py](identity.py) 处理候选融合、身份消歧和证据判断。
- [providers](providers/) 读取 DBLP 与 OpenAlex 的人员和论文信息。
- [works.py](works.py) 处理书目归并、归属过滤和主题词。课程版代表作分数由 [representative_selection.py](../representative_selection.py) 计算。
- [config.py](config.py)、[http_client.py](http_client.py)、[store.py](store.py) 负责检索配置、请求重试、主机限速和 SQLite 缓存。
- [models.py](models.py)、[serde.py](serde.py)、[utils.py](utils.py) 定义身份与书目数据结构、序列化和标识符规范化。

只保留课程检索依赖的部分。已移除画像生成、旧代表作打分、额外数据源、报告渲染及其配置和运行记录。缓存由当前项目指定，参见[交接说明](../README.md)。
