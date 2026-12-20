# 项目报告审校记录（任务 13.8）

- 日期：2026-12-20
- 审校对象：`项目报告.md`。动手前完整读取了当前版本（mtime 14:45:57，与外部改动时间一致）。
- 修改范围：只改 `项目报告.md`。没有改动代码、配置、评测结果、`tasks.md` 或 `artifacts/` 下的报告文件。没有运行测试集，没有调用模型，没有读取 `.env` 的内容。
- 本目录新增的文件：`review_log.md`（本文件）、`pytest_run.txt`（全量 pytest 输出）、`traceability_final.txt`（追溯检查输出）。临时检查脚本放在 `/tmp`，未入库。

## 0. 结果概要

- 状态：完成。摘要、第 1 至 21 节全部审校。
- 改动：82 项（对应约 110 次局部替换）。第 10 节数字与 `report.json` 一致，没有改动评测结论。
- 新增章节：文首“摘要”；第 2 节的演示版与生产版对照表；第 2.1 节“语料与合成数据声明”；第 5.1 节“关键业务规则（当前实现）”；第 20 节“如何复现”；第 21 节“术语”（原第 18 节重复的“术语”标题移到这里）。
- 删除或标注的未核实内容：20 条（见第 2 节）。
- 追溯检查：`scripts/check_report_traceability.py` 退出码 0。百分比 102 个、样本量 122 个，全部可追溯（`traceability_final.txt`）。
- 章节引用：报告中 23 处“第 X 节”引用全部指向存在的章节。
- 测试：`pytest tests` 为 1371 项通过、3 项跳过（`pytest_run.txt`），与用户给出的 13.7 之后的数字一致。

### 0.1 覆盖范围检查（需求 13.5、14.10 及审校要求）

| 要求 | 报告中的位置 | 状态 |
|---|---|---|
| 目标与演示范围（演示版与生产版） | 第 2 节对照表（新增） | 完成 |
| 语料与合成数据声明 | 第 1 节、第 2.1 节（新增）、第 13.5 节第 6 条 | 完成 |
| 系统流程 | 第 4、5 节 | 已有，已核对修正 |
| 关键设计决策（云端、SKU、价格口径、年款与配置追问、拒答） | 第 5.1 节（新增）、第 11 节、第 16 节 | 完成 |
| 评测方法与结果 | 第 9、10.1 至 10.7 节 | 已核对 |
| 演示验收六条与结果 | 第 10.8 节 | 已核对 |
| 已知限制与人工抽检待办 | 第 13.5、13.6、14 节 | 已核对 |
| 部署现状 | 第 1、12、13.3 节 | 已核对 |
| 如何复现 | 第 20 节（新增，命令均已核对存在） | 完成 |
| 决策记录与未采用方案 | 第 7、11、19 节 | 已有，已核对 |

### 0.2 演示问题与验收（需求 14.10）

- 当前演示验收线第 5 条不满足：测试集忠实度 79.8%，目标 90%（第 10.8 节）。
- 人工抽检未做，一致率未计算（第 10.6、13.6 节）。
- 文首摘要已写明上述两点，并说明目前只适合内部评估，不宜作为对客户的交付物。

## 1. 改动清单

“依据”列给出文件与行号。行号指修改前的 `项目报告.md` 所对应的来源文件，不是报告本身。

| 序号 | 位置 | 修改前（节选） | 修改后（节选） | 依据 |
|---|---|---|---|---|
| 1 | 文首 | 无摘要 | 新增“摘要”（是什么、能做什么、语料、能否给客户看、主要限制） | 综合第 1、2.1、10.8、13.5 节 |
| 2 | §1 需求行 | 已完成，格式校验通过 | 已完成（需求 14 条；21 个顶层任务）。“格式校验”无记录，删去 | requirements.md（14 条需求）；tasks.md（顶层编号 1 至 21） |
| 3 | §1 核心代码行 | 离线解析、清洗去重、切块… | 删去“清洗去重”，注明页眉页脚删除与去重函数未被 `cli ingest` 调用 | `src/autmod/cli.py` 第 59 至 110 行；`ingest/batch_report.py` 的 `parse_batch` 不调用 `dedupe_documents`；`clean.remove_repeated_lines` 无调用方 |
| 4 | §1 测试代码行 | 1367 项通过，3 项跳过 | 最近一次全量运行为 1371 项通过、3 项跳过，附输出路径 | 本次运行输出 `pytest_run.txt`；`A_pytest.txt` 为 13.5 时的 1367 记录 |
| 5 | §1 语料行 | 39 份公开（PDF 14、MD 5、TXT 4、DOCX 5、PPTX 3、CSV 4、XLSX 4）；15 份合成（CSV 8、XLSX 7）；中文只有 fj_072 | 35 份公开（PDF 14、MD 3、TXT 4、DOCX 5、PPTX 3、CSV 3、XLSX 3）；19 份合成（15 份 mock_parts + 4 份 demo_088 至 091）；合成数据为中文 | `corpus/manifest.yaml`（条目与 `usage_note`）；`corpus/raw/` 共 54 个文件；demo_088 至 091 的 CJK 字符统计 |
| 6 | §1 restomod 行 | 销售自动化项目，不含检索或评测代码 | 含基于 TF-IDF 的手册检索工具，本报告不评测它 | `../restomod_sales/sales-automation-agent-v2/src/tools/manuals.py` 文件头 |
| 7 | §2 规模表 | 清单 39 份公开、15 份合成 | 35 份公开、19 份合成 | 同 5 |
| 8 | §2 新增对照表 | 无 | 演示版与生产版对照（目标、语料、运行方式、模型、索引、功能、评测） | §17；requirements.md 引言；`config/models.yaml`；`chunks.jsonl`（891 块） |
| 9 | §2.1 新增 | 无 | 语料与合成数据声明：公开 35 份、合成 19 份，合成数据占文档 35%（19/54）、占知识块 4.5%（40/891） | `corpus/manifest.yaml`；`artifacts/index_builds/latest/chunks.jsonl` 按 `source_name` 统计 |
| 10 | §4 清洗行 | 删除在至少三页重复出现的行…；页眉页脚规则…（待实现） | 注明代码已实现但 `cli ingest` 未调用；页眉页脚规则只适用于 PDF，DOCX、PPTX 的样板文字规则未实现 | `ingest/clean.py`（`remove_repeated_lines`）；`cli.py` 无调用 |
| 11 | §4 去重行 | 内容哈希相同的文档只入库一次 | 注明代码已实现但未被调用 | `ingest/dedup.py`（`dedupe_documents`）无调用方；`batch_report.json` 的 `duplicate` 为 0 |
| 12 | §4 分类与元数据行 | 别名表识别车型… | 车型不写入知识块，查询时按文档识别；列出实际抽取的字段 | `chunks.jsonl` 字段列表（无车型字段）；`ingest/enrich.py`；`query/candidates.py` 第 84 至 92 行 |
| 13 | §4 向量化行 | 通过模型网关调用 BGE-M3… 节省本地计算时间 | 调用配置的向量模型（演示为 `text-embedding-v3`；需求 5.1 要求 BGE-M3）；“节省本地计算时间”改为“减少重复的模型调用” | `config/models.yaml` 的 openai 段（云端）；`build.json` 的 `embedding_model` |
| 14 | §4 写出版本行 | `build.json`（配置、模型、维度、清单版本、别名表版本） | `build.json`（配置哈希、向量模型名称与维度、语料清单版本、知识块数、失败数） | `artifacts/index_builds/latest/build.json` 的实际键 |
| 15 | §5 生成与校验行 | 并列出没有引用的陈述；最终事件给出清理后的答案 | 删去未实现的“列出没有引用的陈述”；改为 JSON 返回清理后的答案 | §9.3 原文已注明未实现；`api/app.py` 无 SSE |
| 16 | §5.1 新增 | 无 | 关键业务规则表：云端模型、SKU 写法、价格口径、年款与配置追问、拒答、引用 | `query/understand.py` 第 145 至 161 行；`query/pricing.py` 模块说明；`query/rag.py` 第 68、628 行；`eval/evaluate.py` 第 51 行；`ui/app.py` 第 157 至 159 行；`config/models.yaml` |
| 17 | §6 字数规则句 | 超过 450 字符时在句末切，超过 3600 字符时才硬切 | 段落按 450 字符打包；单段超过 3600 字符才在句末切，仍超长才硬切 | `ingest/chunk.py` 第 716 至 763 行（`_pack_prose_units`）、第 791 至 880 行 |
| 18 | §6 参数段 | 上限取语料中 51 个表格组的 95 分位（3362 字符） | 注明依据是配置注释；按当前索引计算，表格行块 95 分位为 2586 字符（89 块），口径不同，未重算 | `config/pipeline.yaml` 第 5 行注释；`chunks.jsonl` 的 `segment_type == table_row` 统计 |
| 19 | §7 向量索引段 | 语料规模是几千个知识块；FAISS 不提供元数据过滤，Chroma 和 pgvector 需要额外服务 | 891 个知识块；FAISS 与 Chroma、pgvector 的描述改为通用说明 | `build.json` 的 `chunk_count` 为 891。通用技术描述未联网核实 |
| 20 | §7 车型别名段 | SQLite，最长匹配；“野马 GT”会先于“野马”匹配 | 别名表从 YAML 装入 SQLite 内存表；例子改为测试名引用 | `store/catalog.py` 第 35 行；`tests/unit/test_vehicle_alias.py` 第 125 至 130 行；`config/vehicle_aliases.yaml` 中没有“野马”条目 |
| 21 | §9.1 来源表 | 真实客户咨询 500+（待确认）；人工编写（待确认）；语料生成后人工审核（待确认）；负例（待确认） | 客户咨询 0；人工编写 0；AI 起草并程序核对（written_from_corpus）正例 30（公开 18、合成 12）；无依据（written_no_evidence）负例 15 | `eval/questions.jsonl` 的 `source`、`corpus_kind`、`gold_evidence.annotator`、`gold_evidence.reviewer` 计数 |
| 22 | §9.1 段末 | 评测集不少于 150 题的要求 | 补充：当前 45 题未达下限；标注人与审核人字段的实际状态 | 同 21 |
| 23 | §10.2 MRR 行与混合检索行 | 68.1%（50.9%–84.2%） | 0.681（0.509–0.842） | `report.json` 的 `overall` 中 `mrr`：0.6808，区间 0.5092 至 0.8417 |
| 24 | §10.2 负例段 | 7 条 ok 的负例中抽查了 5 条…；报告的“误答的负例”一节为空 | 删去“抽查”与“一节为空”；改为字符串规则说明，并注明未做人工逐条核对 | `results.jsonl`（9 道负例：needs_clarification 1、sku_not_found 1、ok 7）；`report.md` 的章节列表中没有“误答的负例”一节 |
| 25 | §10.2 对比表 | [待测] | [未运行]（含图例，共 26 处）。原文已说明这些是未运行，不是“数字待补” | §10.2 原文说明 |
| 26 | §10.3 表与段落 | MRR 为 80.8%、81.7% 等；没有标注段 | MRR 改为 0.808、0.817 等；增加“段”列（A 切块、B 检索）；增加段 B 默认组行作为对比基准 | `dev_sweep/selection.md` 第二、三节 |
| 27 | §10.4 表 MRR 列（5 处） | 42.5%、100.0%、39.6%、58.3% | 0.425、1.000、0.396、0.583 | `report.json` 的 `by_category.*.mrr` |
| 28 | §10.4 段落 | 每类正例只有 4 题… | 补充：未分类类别只有 1 道负例，没有正例 | `report.json` 的 `by_category.unclassified`；`eval/questions.jsonl` 的 split × kind 统计 |
| 29 | §10.7 n037 段 | 属于正确的拒答。归为价格选错来自检查器… | 计入未通过是因为价格一致性检查器误报；表中归类沿用 `attribution` 字段 | `report.json` 的 `deterministic_checks.price_matches_catalog.failed`（n037）；`attribution.categories` |
| 30 | §10.8 第 3 条 | 两处均已说明，见下 | 补充：另有 14 处金额无法与目录对应，不计入不一致 | `report.json` 的 `deterministic_checks.price_matches_catalog.unlinked`（14） |
| 31 | §11 向量模型行 | 配置支持 BGE-M3（经 Ollama） | 需求要求 BGE-M3；Ollama 配置为 `qwen3-embedding:0.6b`（768 维），与需求不一致，演示未使用 | `config/models.yaml` 的 ollama 段 |
| 32 | §11 对话模型行 | 配置支持 Qwen2.5 指令模型（经 Ollama） | Ollama 对话配置为 `deepseek-r1:8b`，未用于演示 | `config/models.yaml` 的 ollama 段 |
| 33 | §11 向量模型与重排行的断言 | BGE-M3 中文效果较好；Ollama 不提供 CrossEncoder 重排 | 中文效果与本地部署标注为未在本项目测量；Ollama 重排支持标注为未核实 | 无测量记录；未核实 |
| 34 | §11 结构化数据行 | SQLite（SKU、别名）、JSONL（知识块） | SQLite（车型别名表、向量缓存）、JSONL（知识块）；SKU 目录在内存中由知识块生成 | `store/catalog.py` 第 35 行；`ingest/index_build.py` 第 72 行；`store/knowledge_index.py` 的 `build_sku_catalog` |
| 35 | §11 对话模型行的风险 | 本地模型的引用遵循能力有限 | 改为“未测量” | 无测量记录 |
| 36 | §12 单元测试行 | 1367 项通过，3 项跳过（见第 15 节） | 1371 项通过，3 项跳过（最近一次运行，见第 1 节） | `pytest_run.txt` |
| 37 | §12 人工抽查行 | 由店里人员抽查一部分答案 | 未执行，店里人员尚未参与 | 无记录 |
| 38 | §13.1 需求与任务计数 | 13 条需求；13 个必需主任务和 UI 任务（15）；33 个依赖波次（0 至 32） | 14 条需求；21 个顶层任务（1 至 14 为勾选列表，15 至 21 为后加小节）；34 个依赖波次（0 至 33） | `requirements.md` 的需求标题（14 个）；`tasks.md` 顶层编号；依赖图 JSON 解析 |
| 39 | §13.1 离线解析与清洗行 | 页眉页脚删除、标准化、去重、批次报告均有单元测试 | 注明页眉页脚删除、去重未被 `cli ingest` 调用；全角转半角与空白合并在切块输出中生效 | `cli.py`；`ingest/chunk.py` 的 `normalize_text` 调用 |
| 40 | §13.1 语料行 | 39 份与 15 份；占知识块 3.4%（30/891）；占文档约 28% | 35 份与 19 份；占知识块 4.5%（40/891）；占文档 35%（19/54） | `corpus/manifest.yaml`；`chunks.jsonl` |
| 41 | §13.1 评测行 | 已在开发集与测试集各运行一次 | 开发集运行多次（参数对比），测试集正式运行一次 | `dev_sweep/` 报告；`test_final_registration.md` |
| 42 | §13.1 Streamlit 行 | “（先前版本为占位桩，本轮已替换）” | 删去（没有记录支持这一历史说明） | 无记录 |
| 43 | §13.2 客户咨询行 | 500+ 条客户咨询构成的测试问题集 | 注明仓库中未使用，评测题目为 AI 起草 | `eval/questions.jsonl` 的 `source` 只有 `written_*` 两种取值 |
| 44 | §13.3 未完成项 | 无 | 新增：流式输出（暂缓）、扫描件（无可提取文字，不做 OCR）、页眉页脚删除与去重（未接入）、车型字段（未实现）、追问的适用范围 | `batch_report.json` 的 `no_text_pages` 与 `duplicate`；`cli.py`；`chunks.jsonl`；`candidates.py` |
| 45 | §13.3 别名表与 SKU 目录 | 别名表 35 条…人工核对来源；SKU 192 个 | 15 个标准车型、35 个写法；注释中写明来源，“卫士90”来源较弱、待核对；SKU 按 latest 索引为 193 个 | `config/vehicle_aliases.yaml`（header 与注释）；`store/knowledge_index.py` 的 `build_sku_catalog`，以 latest 的 891 块计算得 193 |
| 46 | §13.3 语料中文行 | 中文资料仍只有 1 份 | 公开资料中的中文只有 1 份，合成数据为中文 | 同 5 |
| 47 | §13.3 结尾 | 如果上述代码和数据在其他位置，请告诉我路径。 | 删去（对话式句子，不属于报告内容） | 无 |
| 48 | §13.3 CrossEncoder 行 | 本机没有 GPU 和 BGE-reranker-v2-m3 模型，安装与下载约需 4GB，每次提问多几秒 | 本机没有 torch 与模型；4GB 与几秒标注为 tasks.md 的估计值，未实测 | `tasks.md` 任务 8.1 现状说明 |
| 49 | §13.5 第 6 条 | 54 份中 15 份（28%，3.4%）；其余 39 份 | 19 份（35%，4.5%）；其余 35 份；来源改为 usage_note | `corpus/manifest.yaml` |
| 50 | §13.5 第 8 条 | `src/autmod/ui/app.py` 第 580 行 | 第 796 行 | `src/autmod/ui/app.py` 第 796 行（`st.metric("最小相关度", ...)`） |
| 51 | §13.5 新增第 10、11 条 | 无 | 入库流程未删页眉页脚、未去重；索引中没有车型字段 | `cli.py`；`chunks.jsonl` 的字段 |
| 52 | §13.6 第 2 项 | 保存时仍用 CSV 格式（UTF-8） | 补充“带 BOM” | `human_check.csv` 前 3 字节为 `ef bb bf` |
| 53 | §14 短块段 | 偶尔被挤出前几名，已观察到一例（p030） | 改为“可能”，并注明未核实 p030 的原因是否与块长有关 | §10.7 归因（检索未召回） |
| 54 | §14 中文段 | 中文资料只有 1 份，约 1700 字 | 公开资料中的中文 1 份，约 1700 字符（1724 字符，`wc -m`）；合成数据为中文 | `corpus/raw/fj_072_txt_zh_wiki_landcruiser.txt`；CJK 统计（公开 PDF 只检查了前 5 页） |
| 55 | §14 开放式价格段 | 曾尝试用…规则拦截，但…没有采用 | 删去无记录的尝试，改为“目前没有自动拦截规则” | `docs/demo_script.md` 第 40 行；仓库中没有该尝试的记录 |
| 56 | §15.1 A 行 | 1367 项通过… | 注明这是 13.5 时的记录，13.8 时为 1371 项通过 | `pytest_run.txt` |
| 57 | §15.1 H 行 | 第 10 节未改动 | 注明 13.8 审校后第 10 节有改动，见本记录 | 本记录 |
| 58 | §15.4 | `src/autmod/ui/app.py:580` | `src/autmod/ui/app.py:796` | 同 50 |
| 59 | §15.5 第 11 条 | 第 18 节标题出现两次…本次未改 | 注明 13.8 已修正 | 本次修正 |
| 60 | §16.1 问题 | 客户说“D90”，资料写“Defender 90”，有些网页写“Defender90”，中文资料写“卫士 90” | 改为：提问可能写 D90，合成数据写 Defender 90，别名表另外收录卫士90 | `corpus/raw/` 中 “Defender 90” 只出现在 demo_088、demo_090；“Defender90”“卫士”未出现；“D90” 只出现在 `eval/questions.jsonl` |
| 61 | §16.2 引言 | 已与业务方确认：D90 指 Defender 90，卫士90 是中文写法 | 删去“已与业务方确认”，改为来源说明；卫士90 待人工核对，尚未经业务方确认 | `config/vehicle_aliases.yaml` 第 13 至 17 行注释 |
| 62 | §16.2 第 2 点 | 列出 Defender90、卫士 90 为别名；别名表存 SQLite 表，带版本号，每条记录出处 | 别名列表改为 YAML 实际的三个写法；空格差异由匹配规则处理；来源在注释中 | `config/vehicle_aliases.yaml` 第 18 至 22 行；`store/catalog.py` 第 35 行；`schema_version` 字段 |
| 63 | §16.2 第 3 点 | “Defender 110”不会被误拆… | 改为引用测试名（别名表中没有 Defender 110） | `tests/unit/test_vehicle_alias.py` 第 133 行 |
| 64 | §16.2 第 4 点 | 建索引时替换为标准名，原词存入车型别名字段；D90 与 Defender 90 检索结果相同 | 车型在查询时按文档识别；索引中没有车型字段；需求 3.2 的索引期字段未实现 | `chunks.jsonl` 字段；`query/candidates.py` 第 84 至 92 行 |
| 65 | §16.2 第 6 点 | 有多个年款或配置而问题没有指明，系统追问 | 改为“适配结论因年款或配置不同”才追问，并引用第 5.1 节 | `query/understand.py` 的 `_clarification_for` |
| 66 | §16.2 第 7 点 | 答案说明“未识别车型” | 删去该说法，注明引擎没有“未识别车型”提示 | `eval/evaluate.py` 第 536 至 537 行 |
| 67 | §16.3 三条 | 测试集中设一组别名题；别名版本写入 build.json；别名错误进入归因类别 | 第一条标注为计划；第二条标注为未实现；第三条说明该归因类别目前只由 SKU 状态触发 | `evaluate.py` 第 536 至 537 行；`build.json` 的键 |
| 68 | §17.1 阶段 0 | 实现…重排… | 注明重排未做，见第 8 节 | §8 |
| 69 | §17.2 接口与界面 | 只有 JSON 接口，没有界面 | JSON 接口与本机 Streamlit 演示界面，没有店员可用的正式界面 | `src/autmod/ui/app.py` |
| 70 | §17.2 检索与模型 | NumPy 矩阵索引，本地 Ollama，单机 | NumPy 矩阵索引，云端模型接口（演示），单机 | `config/models.yaml` |
| 71 | §18 结构 | 两个“## 18”标题；术语段指向 kiro-spec 链接 | 删去重复标题；术语移到第 21 节，链接改为相对路径 | 文档结构 |
| 72 | §18.1 | 实际题库…（见第 14 节） | 改为（见第 9.1 节和第 14 节） | 交叉引用 |
| 73 | §18.2 示例 JSON | 虚构的标注人“销售A”“技术B”，`source: human_written` | 改为 `p001` 的实际记录（标注人为 AI 起草） | `eval/questions.jsonl` 的 p001 |
| 74 | §18.2 字段表 | category 五类；annotator、reviewer 为姓名（脱敏）；source 为 human_written 等 | category 增加 unclassified；annotator、reviewer 写实际取值；source 写实际取值；新增 kind、corpus_kind | `eval/questions.jsonl` 的键与取值 |
| 75 | §18.2 标注流程标题 | 标注流程 | 标注为目标流程，实际做法见第 9.1 节 | §9.3 的状态说明 |
| 76 | §18.3 路径与状态 | `eval/runner.py`、`eval/metrics.py`、`eval/faithfulness.py`、`eval/stats.py` | 改为 `src/autmod/eval/` 下的实际路径；注明 metrics 只被未使用的 runner 导入，stats 未被导入 | `runner.py` 导入 `autmod.eval.metrics`，并导入不存在的 `autmod.ingest.ingest_pipeline` 与 `autmod.query.query_engine`；`stats.py` 无导入 |
| 77 | §18.4 命令说明 | 两条命令都会调用真实模型，每题约 3 次调用 | 改为：调用真实对话与向量模型，运行时间和费用随题数与配置组数增加 | 无测量记录，删去“每题 3 次” |
| 78 | §19.4 Elasticsearch | 官方 FAQ 说明其核心混合检索依赖 Elasticsearch | 官方 FAQ 说明混合检索默认使用 Elasticsearch，也可切换到 Infinity | 搜索摘要：`ragflow.io/docs/faq`、`ragflow.io/docs/switch_doc_engine`（2026-12-20） |
| 79 | §19.5 可复现 | 每个索引构建版本记录…车型别名表版本 | 删去“车型别名表版本” | `build.json` 的键 |
| 80 | §19 来源 | 5 项：GitHub quickstart、GitHub docker README、GitHub faq、DataCamp、promptquorum（Apache 2.0） | 3 项：ragflow.io FAQ、ragflow.io 切换文档、DataCamp；注明依据为搜索摘要，未逐页核对全文 | 搜索结果；GitHub 链接与 promptquorum 的许可说法未核实，已删除 |
| 81 | §20 新增 | 无 | 如何复现：10 条命令。路径与参数已核对（`scripts/*.py` 的 argparse、`src/autmod/cli.py`、`src/autmod/api/app.py` 第 112 行、`requirements.txt`）。注明第 3 步会覆盖 `artifacts/index_builds/latest` | 同左 |
| 82 | §21 新增 | 无 | 术语：指向 requirements.md 的“RAG 相关术语对照表” | `requirements.md` |

## 2. 未能核实并已删除或标注的内容（20 条）

1. §16.2 “已与业务方确认”：删除，改为来源说明，卫士90 标注为待核对。
2. §10.2 “抽查了 5 条…都是拒答后附上相关资料”：删除，改为未做人工逐条核对。
3. §10.2 “报告的‘误答的负例’一节为空”：删除。`report.md` 中没有这一节。
4. §14 “曾尝试用…规则拦截，但…没有采用”：删除。仓库中没有该尝试的记录。
5. §13.1 “先前版本为占位桩，本轮已替换”：删除。
6. §16.1 “客户说 D90”“网页写 Defender90”“中文资料写卫士 90”：删除。语料中没有 Defender90 与卫士 写法。
7. §9.1 “真实客户咨询 500+ 条”“人工编写”等 [待确认] 项：改为实际计数（客户咨询 0、人工编写 0）。
8. §12 “由店里人员抽查一部分答案”：改为未执行。
9. §18.4 “每题约 3 次调用”：删除，无测量依据。
10. §4、§16.2、§16.3、§19.5 中“build.json 含别名表版本”：删除，并注明未实现。
11. §11 “SQLite（SKU、别名）”：改为实际存储（SKU 目录在内存中）。
12. §11 “配置支持 BGE-M3（经 Ollama）”“配置支持 Qwen2.5”：改为配置文件中的实际值。
13. §13.3 “人工核对来源网址或语料出处”：改为 YAML 注释中的来源，卫士90 待核对。
14. §7 “野马 GT”、§16.2 “Defender 110”示例：语料与别名表中均无此条目，改为测试名引用。
15. §19 RAGFlow 的 GitHub 链接与 promptquorum 的 Apache 2.0 说法：未在搜索结果中核实，删除。
16. §13.3 “约需 4GB、每次多几秒”：标注为 tasks.md 估计值，未实测。
17. §11 “Ollama 不提供 CrossEncoder 重排”“BGE-M3 中文效果较好”：标注为未核实或未测量。
18. §7 FAISS、Chroma、pgvector 的描述：改为通用说明，未联网核实。
19. §6 “3362 字符 95 分位”：标注依据为配置注释，当前索引口径不同，未重算。
20. §14 “较短的编号步骤块…被挤出”：改为“可能”，注明未核实 p030 的原因。

以下内容保留，未改动：
- §17 的人周与时长估计：报告中已标为粗略估计。
- §11 技术选型的理由、§19.3 至 19.6 对 RAGFlow 的比较：作者判断。
- §13.2 简历口径的数字（Top-5 命中率 89%、查询时间 12 分钟到 3 分钟等）：已标注为未作为结论使用。
- §13.3 “已在真实数据上验证两次”（知识类别过滤）：依据 tasks.md 任务 7.1 的现状说明，未逐条复核。

## 3. 仍需项目负责人决定的事项

1. 页眉页脚删除与内容哈希去重是否接入 `cli ingest`。接入会改变索引，需要重建并重新评测，报告中的全部数字都要更新。
2. 需求 3.2 要求的索引期车型字段是否实现，还是修改需求。目前车型只在查询时按文档识别。
3. 忠实度 79.8%（目标 90%）：接受现状并写明未达标，还是改进后重评。验收线本身不由审校改动。
4. 人工抽检：指定判定人（单人或双人）。判定前把 `eval.judge_agreement_floor` 设为多少，需要项目负责人确定。报告中的 0.80 只是建议值。
5. 题库：45 题低于需求 150 题的下限，是否扩充。审核人是否指定第二人（当前 `reviewer` 字段为“待项目负责人审核”）。
6. “卫士90”别名是否保留，还是待人工核对后再用。
7. 云端模型：是否接受问题文字和资料片段发给 DeepSeek 与阿里云百炼。若需要资料不出店，需要确定本地模型。需求 5.1 指定 BGE-M3，而 `config/models.yaml` 的 Ollama 向量配置是 `qwen3-embedding:0.6b`。
8. `reranking.min_relevance_score`（0.5）：删除，或改为可选字段（见项目报告第 15.4 节）。
9. 合成数据是否允许出现在对外材料中。目前建议对外材料不出现合成数据里的价格与适配结论。
10. 文档之间的不一致：requirements.md 14.10 仍把“追问年款”列为未实现，但代码已实现（第 6.4 节）。`design.md` 第 243 行写“超过 target_chars 时在句末标点处切”，代码的规则是超过 max_chars 才切。以哪个为准需要决定。
11. §17 的生产化人周估计是否保留。

## 4. 代码、配置与任务文档的问题（只记录，未改动）

- `src/autmod/cli.py` 没有调用 `clean.remove_repeated_lines` 和 `dedup.dedupe_documents`。这两个函数有单元测试，但入库流程不执行它们。
- 需求 3.2 的车型字段没有写入索引（`chunks.jsonl` 没有车型键）。
- `build.json` 不记录别名表版本。
- `config/models.yaml` 的 Ollama 向量配置为 `qwen3-embedding:0.6b`（768 维），与需求 5.1 的 BGE-M3 不一致。
- `src/autmod/ui/app.py.bak` 与 `app.py.bak2` 留在源码目录中（不是本次改动产生的）。
- `src/autmod/eval/runner.py` 无法导入，缺少 `autmod.ingest.ingest_pipeline` 与 `autmod.query.query_engine`。
- `tasks.md` 任务 6.2 与 19.2 写的 SKU 目录为 192 个，按当前 latest 索引计算为 193 个（未改动 tasks.md）。
- `cli.py` 的 `serve` 与 `eval` 子命令输出“暂未实现”。报告没有声称它们可用。

## 5. 核验记录

- 追溯检查：`scripts/check_report_traceability.py` 退出码 0，输出见 `traceability_final.txt`。
- 全量测试：`env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python -m pytest tests -q`，1371 passed、3 skipped，见 `pytest_run.txt`。
- 第 10 节逐项对照：`report.json` 的 `overall`、`by_corpus_kind`、`by_category`、`faithfulness`、`human_check`、`deterministic_checks`、`attribution`、`acceptance`；`dev_sweep/selection.md` 的段 A、段 B 表；`dev_sweep/` 默认组报告。
- 第 15.3 节的开发集复跑数字与 `verification_20261220/dev_rerun/20261220-052847-dev/report.json` 一致（Hit@1 70.0%，Hit@3 90.0%，Hit@5 100.0%，MRR 0.808，关键事实 71.7%，忠实度 88.8%，区间 81.3%–95.8%，n=10）。
- 运行前登记：`test_final_registration.md` 的写入时间早于测试集运行开始时间（登记 03:52:27Z，运行开始 03:52:49Z）。
- 人工抽检表：`human_check.csv` 有 50 行，判定列为空，文件带 UTF-8 BOM。
- 语料：`corpus/manifest.yaml` 54 条，`corpus/raw/` 54 个文件；合成数据 19 份（usage_note 标注 + 文件名）；`chunks.jsonl` 891 块，合成块 40 块；batch_report 显示 fj_033、fj_053 没有可提取文字，duplicate 为 0。
- 题库：45 题（30 正例、15 负例），dev 16 题，test 29 题；正例全部 `written_from_corpus`，负例全部 `written_no_evidence`。
- 章节引用：报告中 23 处“第 X 节”引用全部存在。反引号内的文件路径已逐一检查，除文件名简写和行号写法外均存在。
- 未运行测试集（评测 test split），未调用模型，未读取 `.env` 的内容。
