# 售前演示项目公开发布评审：auto-mod-rag

评审范围：工作区相对 HEAD 的全部改动。远程 `origin/main` 与本地 HEAD 同为 `1fd198b`（rag poc），远程已经公开。本地有 58 个已修改文件和大量未跟踪文件，待发布文件约 438 个、约 65MB。

审阅方式：只读 git 命令与读文件。未运行测试、评测、入库或演示检查，未调用任何模型或外部 API，未读取 `.env` 的内容，未修改项目中的其他文件。

## 结论

**不宜公开发布（当前形态）。**

1. 第三方语料的版权未核对。`corpus/manifest.yaml:7` 写着“版权未核对，仅供内部演示与评测，不对外分发”。远程 `1fd198b` 已经公开了其中 35 份来源文件（14 个 PDF、7 份 SOR 零件目录等）。新的提交撤不回这些内容。
2. 演示的 10 个预设问题全部引用这 35 份公开文档（`src/autmod/ui/app.py` 的 `DEMO_QUESTIONS` 中 `source` 字段均为 `fj_0xx`）。项目报告的主要评测数字也依赖这些文档。去掉语料后，演示和评测都无法复现，所以这不是删几个文件就能解决的小改动，需要作者先决定语料的去留。
3. 仓库还有若干可修复的问题。启动说明里有几条命令跑不通，`docs/demo_script.md` 与 `design.md` 有过期或错误的数字，缓存文件（56 个 `.pyc`、5 个 `.DS_Store`）已经进入远程。这些应与语料决定一起处理，处理后再评审。

若作者决定只公开代码与 19 份合成数据，并完成下面“必须改的项”，这个项目可以转为“小范围修改后发布”。

## 总体评价

这是一个做得认真的售前演示。问答链路包含向量与 BM25 混合检索、RRF 融合、引用编号校验、价格口径与冲突处理，以及年款与配置追问。评测集分开了开发集和测试集。正式测试集报告如实给出忠实度 79.8%，低于 90% 的验收线，并写明人工抽检没有做。主报告 `项目报告.md` 的披露程度高于一般的演示材料，我核对的数字与 `report.json` 一致。

问题集中在周边材料。README 的启动步骤有几处跑不通，`docs/demo_script.md` 的语料数字过期，`design.md` 的“当前实现与设计的差距”一节与现状相反，仓库还跟踪了缓存与系统文件。没有发现真实密钥。主要风险是语料版权，其次是远程历史中已经存在的公开内容。

## 评分

### 能用：2 分

按 README 操作，陌生人在安装阶段就会遇到障碍。`requirements.txt` 不包含 `-e .`，也不会安装 `autmod` 包。作者的 `.venv` 能导入，是因为 `.venv/lib/python3.11/site-packages/__editable__.autmod_rag-0.1.0.pth` 指向了本机的绝对路径。因此 `python -m src.autmod.cli ingest` 和 `streamlit run src/autmod/ui/app.py` 很可能报 `ModuleNotFoundError`（依据代码推断，未实际运行）。

几个命令已经确认跑不通或不符合文档：

- `python -m src.autmod.cli serve` 只打印“serve 命令暂未实现”（`src/autmod/cli.py:39`）。
- `docker-compose up -d` 在根目录找不到配置文件，正确文件是 `deploy/docker-compose.yml`。
- `run_streamlit.sh:2` 硬编码 `.venv`，而 `.venv` 不在仓库中。
- README 的 `--config` 参数，`cli.py` 的 `main()` 不解析。

运行问答需要 DeepSeek 与阿里云百炼两个密钥，仓库没有离线模式。`.env.example` 的占位符和注释写得清楚，这一点做得好。

### 演示效果：3 分

问答界面的流程基本完整：问题、答案（带 `[C#]` 引用）、前 3 条证据加答案中引用的其他证据、追问按钮（`needs_clarification` 状态，点选项会把选项补回原问题）、无可靠答案时的警告。

有两处会削弱演示的故事：

- 拒答的展示不统一。阈值拒答默认关闭（`src/autmod/query/rag.py:688`–`:694` 中 `build_engine` 的 `min_relevance` 默认为 0）。模型自己写出“知识库中没有找到”的回答，状态仍为 `ok`（`src/autmod/query/rag.py:628`），界面按普通答案显示。
- 界面有两处未完成的占位：`src/autmod/ui/app.py:623` 的“索引构建功能待实现”，以及 `src/autmod/ui/app.py:755` 的“解析结果预览功能待实现”。

10 个预设问题全部是有出处的肯定答案。`docs/demo_script.md` 讲的“不说年款会被追问”（D90）和拒答场景没有进入 `DEMO_QUESTIONS`，也不在 `scripts/check_demo_questions.py` 的检查范围内。

可复现性：`artifacts/eval_reports/demo_check/20261220-114413-runs3.txt` 记录了 10/10 通过、每题 3 次，本次只读了记录，没有重跑。问题改写调用模型，项目报告第 14 节记录过 4 次重复提问中有 1 次漏判，所以“稳定”只是概率上的说法。

### 诚实度：3 分

主报告值得肯定。忠实度不达标、人工抽检未做、页眉页脚删除与去重未接入入库、重排未实现、简历数字未验证，这些都写在明处。我核对的 `report.json` 数字与报告一致。

扣分在周边文档：

- `docs/demo_script.md:47` 与 `:57` 写“15 份合成、39 份公开、3.4% 的知识块”。清单实际是 19 份合成、35 份公开、4.5% 的知识块（40/891）。演示稿漏掉了 `demo_088`–`demo_091`，这 4 份在清单中标为合成。
- `design.md:7` 说 `/v1/ask` 是“写死的桩”，实际 `src/autmod/api/app.py:91` 已经调用 `build_engine`。`design.md:23` 说有 44 个测试失败，最近一次全量运行为 1371 项通过。`design.md:23` 说 693 个知识块，现在是 891。`design.md:27` 说 50 份中 15 份是合成，现在是 54 份中 19 份。
- README 的“对话模型 Qwen2.5（默认）”（`README.md:28`）、“资料不离本地服务器”（`README.md:21`）、“500+ 标注问题”（`README.md:118`、`:126`）、“MIT License”（`README.md:132`）都与代码或仓库不符。
- 项目报告第 4 节的流程图（`项目报告.md:102`–`:111`）仍画出清洗与去重两步，正文却说它们没有接入。
- 项目报告第 13.2 节写“Top-5 命中率 89%”“查询时间由 12 分钟缩短到 3 分钟”。仓库中没有对应的评测或计时记录，报告也标注了未验证，但这些数字不适合放进公开版本。

### 代码与结构：3 分

解析、切块、检索、价格、评测的模块划分清楚。记录显示 1371 项测试通过，测试覆盖了切块规则、价格选择、注入防护、API。

问题如下：

- 入库流程有两份实现。`src/autmod/cli.py` 的 `ingest_command`（约第 74–140 行）与 `scripts/run_eval.py` 的 `build_index_version` 重复。`tests/integration/test_e2e_stub.py` 的文件头写明测的是后者，`cli ingest` 入口没有任何测试。
- 以下源文件没有被任何模块引用：`src/autmod/query/classifier.py`、`src/autmod/query/sku_search.py`、`src/autmod/ingest/classify.py`、`src/autmod/eval/stats.py`。`src/autmod/eval/metrics.py` 只被 `runner.py` 引用。`src/autmod/eval/runner.py` 在项目报告第 18.3 节被标为“设计，未使用”，但 `README_EVALUATION.md:38`、`:104` 与 `EVALUATION_GUIDE.md:74` 把它当作评测入口。
- 页眉页脚删除（`src/autmod/ingest/clean.py:117` `remove_repeated_lines`）与去重（`src/autmod/ingest/dedup.py:28` `dedupe_documents`）有实现和单元测试，但没有生产代码调用。`batch_report.json` 中 `duplicate` 为 0。
- 根目录有 `test_embedding.py`，它会真实调用 API，还自带一套 `.env` 解析器。`init_project.sh` 创建的是 `venv`，与项目的 `.venv` 不一致。`REQUIREMENT_DOC.md` 与 `REQUIREMENT_DOC_FINAL.md` 的 diff 有 632 行。
- 远程跟踪了 56 个 `__pycache__/*.pyc` 和 5 个 `.DS_Store`。

### 公开发布风险：1 分

主要风险是版权，具体见“必须改的项”第 1 条。

密钥与隐私的检查结果：

- 未发现真实密钥。工作区与 git 历史中的 `sk-` 等模式只命中占位符（`.env.example` 中的 `sk-your-...`、`DEEPSEEK_CONFIG.md` 中的 `sk-你的实际API密钥`）和测试值（`tests/unit/test_gateway.py:39`–`:52` 的 `sk-abc123def456`，明显是假值）。
- `.env`、`.env.ollama`、`.env.openai`、`.env.siliconflow` 被 `.gitignore` 第 3–4 行覆盖（`git check-ignore` 确认）。`HEAD` 与历史中都没有 `.env` 文件。
- 抓取的 HTML 中有第三方前端字符串。`corpus/source_html/fj_017_html_advanceadapters_transmission_fj40.html` 与 `fj_048_html_shocksurplus_dobinsons_fj40.html` 中各有一个 16 位 `public_api_key`，`fj_048` 中还有一个 32 位 `accessToken`。它们不是作者的密钥，但属于第三方页面的凭据样式字符串，应随 `source_html` 一起排除。
- 未发现个人手机号或身份信息。命中的 800/805 开头电话，以及 `info@landcruiserrestorations.com`、`nsupport@shocksurplus.com` 之类邮箱，都来自第三方网站的公开客服信息。
- 两个测试输出文件含本机绝对路径（`artifacts/eval_reports/review_20261220/pytest_run.txt`、`artifacts/eval_reports/verification_20261220/A_pytest.txt`），路径中有用户名 `haoyuguo`。
- 提交作者邮箱 `haoyuguo@usc.edu` 已经出现在远程的 `1fd198b` 提交中。

## 必须改的项

1. **语料移出公开仓库**（需作者决定后执行）。涉及 `corpus/raw/` 中 HEAD 已跟踪的 35 份公开来源文件（`git ls-files corpus/raw`）、`corpus/source_html/` 中 HEAD 已跟踪的 19 个抓取网页。建议 `git rm -r --cached` 这两个目录并写入 `.gitignore`，`corpus/manifest.yaml` 只保留合成条目与“需自行获取”的说明，并把第 7 行的 `usage_note` 改掉。注意：这样做后，10 个演示问题与 `eval/questions.jsonl` 中 18 个公开来源正例都无法复现，需要同步改演示题库。合成正例（12 个）不受影响。

2. **处理远程 `1fd198b` 中已经公开的内容**（需作者决定）。远程已包含上面的语料、56 个 `.pyc`、5 个 `.DS_Store`，以及提交邮箱。新提交只能停止跟踪，不能清除历史。两种做法二选一：先把仓库改为私有，完成清理后再推送；或用 `git filter-repo` 改写历史后强制推送。后者会改变已公开的提交哈希，必须得到作者明确同意后才能执行。

3. **移除已跟踪的缓存与系统文件，并提交 `.gitignore`**。执行 `git rm -r --cached` 移除 56 个 `__pycache__/*.pyc` 与 5 个 `.DS_Store`（`git ls-files | grep -E "__pycache__|DS_Store"`）。`.gitignore` 目前是未跟踪文件（`?? .gitignore`），需要随这次提交一起加入，否则忽略规则不生效。

4. **不发布派生产物**。`artifacts/index_builds/` 有 8 个构建版本，约 36MB，`chunks.jsonl` 保存了语料全文，`vectors.npy` 可由 API 重新生成。它们目前不在 `.gitignore` 中。建议在 `.gitignore` 加入 `artifacts/index_builds/` 与 `artifacts/checkpoints/`。`artifacts/eval_reports/` 中含知识块原文的 `results.jsonl` 与 `human_check.csv` 也应排除，只保留 `report.md` 与 `report.json`（若作者同意）。`review_log.md` 与 `verification_20261220/` 下的 `.py` 脚本属于开发过程记录，移出 artifacts，放到 `scripts/` 或删除。

5. **补许可证并修正占位信息**。仓库根目录没有 `LICENSE` 文件，而 `README.md:132` 写的是 MIT License。建议新增 `LICENSE`，只覆盖代码，并在 README 中写明语料不在该许可范围内、版权归原作者。`setup.py` 第 6–7 行仍是占位的 `"Your Name"` 与 `"your.email@example.com"`，需要替换。

6. **给合成数据的文件内容加标注**。`corpus/raw/demo_088_csv_shop_price_list.csv`、`demo_089_xlsx_fitment_table.xlsx`、`demo_090_md_brk1234a_install_guide.md`、`demo_091_md_brake_troubleshooting_faq.md` 的内容中没有任何“合成”字样（`grep` 无命中），只有 manifest 的 `usage_note` 标注。其中 `demo_090`、`demo_091` 可以在首行加声明。CSV 与 XLSX 不能直接加注释行，否则会改变表头解析，建议在同目录加一份说明文件。`fj_073`–`fj_087` 的 CSV 内有 `MOCK-` 前缀，可以识别；XLSX 是压缩格式，未逐个核对。

7. **修正 README 的快速开始**（`README.md` 第 53–90 行）。
   - 删除或改写 `serve` 步骤（`cli.py:39` 未实现），并去掉 `--config` 参数（`cli.py` 不解析）。
   - `docker-compose up -d` 改为 `docker compose -f deploy/docker-compose.yml up -d --build`，并注明未做容器冒烟测试。
   - 在 `pip install -r requirements.txt` 之后加入 `pip install -e .`，并说明 `run_streamlit.sh` 依赖 `.venv`，或改为不依赖它。
   - 写明必须配置的两个密钥：`DEEPSEEK_API_KEY` 与 `ALIBABA_EMBED_API_KEY`（见 `.env.example:6`、`:12`）。
   - 评测入口改为 `scripts/run_eval.py --split dev|test`。

8. **修正或删除与现状矛盾的描述**。
   - `README.md:21`、`:28`：去掉“资料不离本地服务器”与“Qwen2.5（默认）”，改为“对话与向量默认使用云端接口（DeepSeek、阿里云百炼），本地 Ollama 可切换但未验证”。`README.md:118`、`:126` 的“500+”改为实际的 45 题。
   - `docs/demo_script.md:47`、`:57`：把“15 份 / 39 份 / 3.4%”改为“19 份 / 35 份 / 4.5%（40/891 块）”。
   - `.kiro/specs/auto-mod-knowledge-qa/design.md` 第 3–30 行的“当前实现与设计的差距”一节：按现状更新，或删除。
   - `DEEPSEEK_CONFIG.md:18`、`:22`、`:34`：`OPENAI_API_KEY`、`DEEPSEEK_EMBED_MODEL` 与 `.env.example:6`–`:13`、`config/models.yaml` 的 openai 段（`ALIBABA_EMBED_*`）不一致。第 40、124、130 行的 `deepseek-flash` 在仓库其他位置没有出现，需核实。

9. **移除未验证的简历数字与个人材料**。`项目报告.md` 第 13.2 节的“Top-5 命中率 89%”“查询时间由 12 分钟缩短到 3 分钟”“500+ 条客户咨询”，以及第 9.1 节中的“简历口径”，在公开版中应删除。第 1 节表格末行提到的另一个项目 `restomod_sales` 与它的本地路径也应删除。

10. **修正项目报告的流程图与行号**。`项目报告.md:102`–`:112` 的流程图应标注清洗与去重“未接入入库”，或去掉这两个节点。第 13.5 节第 8 条写的 `src/autmod/ui/app.py` 第 796 行，实际是第 899 行（第 902 行有“未被使用”的说明）。

## 建议改的项

- **把页眉页脚删除与去重接入 `cli ingest`，或在文档中明确说明未接入**（`src/autmod/cli.py:80` 之前，`clean.py:117`，`dedup.py:28`）。接入会改变所有评测数字，需要重建索引并重跑评测。这一步可以放到公开之后再做。
- **删除无引用的源文件**：`src/autmod/query/classifier.py`、`src/autmod/query/sku_search.py`、`src/autmod/ingest/classify.py`、`src/autmod/eval/stats.py`。若第 7 条的 README 不再引用 `runner.py`，则 `src/autmod/eval/runner.py` 与 `metrics.py` 也应删除。
- **消除入库流程的重复实现**。把 `cli.py:ingest_command` 与 `scripts/run_eval.py:build_index_version` 的共同部分抽成一个函数，并为 `cli ingest` 加一条冒烟测试。
- **删除或实现 `cli.py` 的 `serve`、`eval` 占位分支**（`cli.py:39`、`:41`）。
- **处理 UI 的未完成项**。去掉 `app.py:623`、`:755` 的占位按钮。对以“知识库中没有找到”开头的答案做视觉区分，让拒答在演示中可辨认。
- **让演示检查覆盖追问与拒答**。`DEMO_QUESTIONS` 目前全部是肯定答案。把 1 个追问（如 D90 不写年款）和 1 个拒答加入题库与 `scripts/check_demo_questions.py`，或在演示稿中明确它们是现场临时问题。
- **处理配置中未生效的字段**。`config/pipeline.yaml:28` 的 `reranking.min_relevance_score` 只被 `config.py:318` 读取，`src/autmod/ui/app.py:899` 仍把 0.5 作为指标展示。建议删除该字段，或不展示数值。
- **整理根目录与重复文档**。`test_embedding.py`、`init_project.sh`、`PROJECT_START.md` 可以删除或移入 `scripts/`。`REQUIREMENT_DOC.md` 与 `REQUIREMENT_DOC_FINAL.md` 保留一份。`README_EVALUATION.md` 与 `EVALUATION_GUIDE.md` 合并为一份。
- **Docker 配置的安全边界写清楚**。`deploy/docker-compose.yml` 在 8088 端口对外暴露，API 没有鉴权（项目报告第 2 节已说明不做鉴权）。README 中应写明这只用于内网演示。

## 需要作者决定的问题

1. **第三方语料是否公开**。若公开，需要逐份确认授权，并改写 `manifest.yaml` 的 `usage_note`。建议的判断依据见下表。
2. **远程 `1fd198b` 如何处理**：改为私有、重写历史后强制推送，或保留。已公开的内容无法撤回。
3. **提交邮箱是否保留**。`haoyuguo@usc.edu` 已出现在远程提交中。
4. **内部材料是否公开**。`项目报告.md`（含 AI 审校痕迹和简历口径）、`docs/demo_script.md`（销售话术，含“现场不要问的问题”）、`.kiro/specs/`（需求、设计、任务）、`artifacts/eval_reports/review_20261220/review_log.md`，是否进入公开版本。
5. **评测题库是否公开**。`eval/questions.jsonl` 中 18 个公开来源正例含第三方文档的引述（不超过 60 字符）。题目由 AI 起草，所有 `reviewer` 字段都是“待项目负责人审核”。
6. **合成数据是否保留真实品牌和零件号**。合成价格表与真实品牌（JT Outfitters、Dobinsons、SOR、Land Rover）和真实零件号（BRK-1234A 等）混在同一语料中，可能被误认为真实报价。
7. **对外定位**。README 中的“私有化部署”措辞是否改为“演示版，使用云端模型”。
8. **作者署名**。`setup.py` 的占位信息由作者填写。

### 语料来源与判断

下表按 `corpus/manifest.yaml` 的 `source_url` 归类。判断基于来源性质，没有逐份核对授权。

| 类别 | 数量 | 来源域名（manifest） | 判断 |
|---|---|---|---|
| 厂商、官方与第三方 PDF | 14 | Toyota GR 官网、Toyota 规格书（blob.windows）、Body Armor、JT Outfitters、FJ Cruiser 配件网站、TLCA、经销商宣传册、估价机构报告、serie4.be 维修手册、lastgreatroadtrip.com | 不适合在“不对外分发”的声明下公开。Toyota 官方材料需确认许可 |
| 网页转换的 md、txt、docx、pptx | 14 | advanceadapters.com、coolcruisers.com、corsetticruisers.com、flexmotor.com、shocksurplus.com、landcruiserrestorations.com、toyota-global.com、restoringfj40 站点、zh.wikipedia.org | 商业网页的正文，不适合公开。维基百科条目为 CC BY-SA，要求署名与相同方式共享，与仓库的 MIT 不兼容 |
| SOR 零件目录表（csv、xlsx、txt） | 7 | sor.com | 商业价格目录，不适合公开 |
| 合成演示数据 | 19 | example.com 占位地址与 `demo_088`–`demo_091`（无来源） | 可以公开，但需按必须改的第 6 条加注 |

## 核对过的具体说法与依据

| 说法 | 出处 | 核对结果 | 依据 |
|---|---|---|---|
| 全量测试 1371 通过、3 跳过 | 项目报告第 1 节 | 一致（未重跑） | `artifacts/eval_reports/review_20261220/pytest_run.txt` 末行 |
| UI 有 18 个单元测试 | 项目报告第 1 节 | 一致 | `tests/unit/test_ui.py` 中 18 个 `def test_` |
| 语料 54 份：公开 35、合成 19，公开中 PDF 14 | 项目报告第 1、2.1 节 | 一致 | `corpus/manifest.yaml` 按 `file_type` 与 `usage_note` 统计 |
| 合成数据占知识块 4.5%（40/891） | 项目报告第 2.1 节 | 一致 | `artifacts/index_builds/latest/chunks.jsonl` 中 `demo_*` 10 块、`fj_073`–`fj_087` 共 30 块 |
| 演示稿：15 份合成、39 份公开、3.4% 知识块 | `docs/demo_script.md:47`、`:57` | 不一致 | 漏掉 `demo_088`–`demo_091`，清单标为合成 |
| 评测集 45 题：正例 30（公开 18、合成 12）、负例 15 | 项目报告第 9.1 节 | 一致 | `eval/questions.jsonl` 逐行统计 `kind` 与 `corpus_kind` |
| 测试集 29 题（正例 20、负例 9）；Hit@1 55.0%、Hit@5 90.0%、MRR 0.681、关键事实 70.0% | 项目报告第 10.2 节 | 一致 | `artifacts/eval_reports/20261220-035249-test-final/report.json` 的 `overall` |
| 忠实度 79.8%（n=19），91 条陈述、72 支持、19 不支持、12 无引用 | 项目报告第 10.6 节 | 一致 | `report.json` 的 `faithfulness.metric`、`faithfulness.statements` |
| 人工抽检未做，一致率未计算 | 项目报告第 10.6 节 | 一致 | `report.json` 的 `human_check`：`judged_rows` 为 0，`status` 为“待人工判定”；`human_check.csv` 有 50 行待填 |
| 索引 891 块，嵌入模型 `text-embedding-v3`，1024 维 | 项目报告第 10.2 节 | 一致 | `artifacts/index_builds/latest/build.json` |
| 清单中的 SKU 数为 193 | 项目报告第 13.3 节 | 一致 | `chunks.jsonl` 中 `sku_codes` 去重后为 193 |
| 扫描件 `fj_033`、`fj_053` 没有可提取文字 | 项目报告第 13.3 节 | 一致 | `artifacts/index_builds/latest/batch_report.json` 的 `no_text_pages`，分别为 39 页和 40 页 |
| 页眉页脚删除与去重未接入入库 | 项目报告第 1、4、13.3 节 | 一致（已披露）。流程图未标注 | `cli.py:74`–`:95` 无调用；`clean.py:117` 仅测试调用；`dedup.py:28` 无调用；`batch_report.json` 中 `duplicate` 为 0。`项目报告.md:102`–`:111` 仍画出这两步 |
| 索引是否有车型字段 | 项目报告第 13.5 节第 11 条；第 4 节流程图第 107 行 | 没有 chunk 级车型字段。流程图写“分类与元数据：类别、车型”，与表格“车型不写入知识块”矛盾 | `chunks.jsonl` 字段为 `model_years`、`configurations`、`sku_codes`、`price_scope`、`install_scope`、`effective_date` 等，没有 `vehicle`。车型在查询时由 `query/candidates.py` 的 `_document_vehicles` 按文档识别。`knowledge_index.py:87` 有 `vehicle` 字段，但 build 产物中没有对应文件 |
| `reranking.min_relevance_score` 不生效 | `config/pipeline.yaml:28` 注释 | 不生效，但 UI 仍展示该值 | `config.py:70`、`:318` 只读取；`ui/app.py:899` 展示 0.5；`ui/app.py:902` 注明未使用；问答引擎不读取该字段 |
| 演示 10 题可复现，10/10 × 3 次通过 | `docs/demo_script.md`、`demo_check` 记录 | 记录一致，未重跑 | `artifacts/eval_reports/demo_check/20261220-114413-runs3.txt`；`DEMO_QUESTIONS` 的 `source` 全部为公开文档 |
| 演示稿的部件号与价格：080-06A、168-09A/B、080-60A 的 $9.26、Dobinsons 1975–1980 与 $419.98 | `docs/demo_script.md` 演示表 | 一致 | `fj_063` 含 `080-06A`；`fj_065` 含 `168-09A/B`；`fj_066` 含 9.26；`fj_056` 含 `1975-1980` 与 `419.98`。`fj_071` 含 `200 and $600` 与 `death wobble`，但 knuckles 费用句未核对。`080-60A-U`、`080-60AL` 未核对 |
| BRK-1234A 价格冲突（1180 旧价、1280 现价，2025-03-01 生效） | `docs/demo_script.md` 价格演示 | 一致 | `corpus/raw/demo_088_csv_shop_price_list.csv` |
| README 快速开始的 `serve`、`docker-compose up -d` 可用 | `README.md:86`、`:89` | 不一致 | `cli.py:39` 输出“暂未实现”；根目录无 compose 文件，实际在 `deploy/` |
| README 默认对话模型为 Qwen2.5，资料不离本地 | `README.md:21`、`:28` | 不一致 | `config/models.yaml:2` 为 `backend: "openai"`，对话 DeepSeek，向量百炼 |
| README 的 MIT 许可证 | `README.md:132` | 不一致 | 仓库根目录无 `LICENSE` |
| 语料“版权未核对，不对外分发” | `corpus/manifest.yaml:7` | 与公开发布冲突 | — |
| `design.md` 差距节：`/v1/ask` 是桩、44 个测试失败、693 块、15/50 份合成 | `design.md:7`、`:23`、`:27` | 过期，与现状相反 | `api/app.py:91` 调用 `build_engine`；全量测试 0 失败；chunks 为 891；清单为 54 份 |
| 测试假密钥 `sk-abc123def456` | `tests/unit/test_gateway.py:39`–`:52` | 测试值 | 明显为假值 |
| `.env` 被忽略、不在历史中 | `.gitignore` 第 3–4 行 | 一致 | `git check-ignore` 命中；`HEAD` 与历史中无 `.env` 文件；未读取 `.env` 内容 |

## 未做的核对

- 没有运行 `pytest`、入库、评测、Streamlit 或演示检查脚本。前两者会用到 API 或需要密钥，`pytest` 不在允许的命令列表内。测试结果依据的是已保存的记录。
- 没有逐页核对 PDF 的内容。`eval/questions.jsonl` 的黄金引述是否逐字存在，依据项目报告第 9.4 节与 `scripts/validate_eval_questions.py` 的说明，未重新验证。
- “能用”一节中关于 `ModuleNotFoundError` 的判断依据代码与 `.venv` 的 `.pth` 文件，未在干净环境中实际安装验证。
