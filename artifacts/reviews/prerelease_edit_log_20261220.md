# 发布前小范围修改记录（任务 13.10）

日期：2026-12-20。依据：`artifacts/reviews/interview_review_20261220.md` 的“必须改的项”中不需要作者决定的部分。未做任何 git 操作，未改 corpus、eval/questions.jsonl、config 数值、artifacts 下的评测报告与索引，未调用模型或外部 API，未读取 `.env` 内容。

## 已完成

1. `.gitignore`：追加 `artifacts/index_builds/` 与 `artifacts/checkpoints/`，原有规则未改。
2. 文档归档（部分）：`EVALUATION_GUIDE.md` 中仍然正确且 `README_EVALUATION.md` 没有的命令（`scripts/validate_eval_questions.py`）已补入 README_EVALUATION.md。README_EVALUATION.md 中错误的 `python -m autmod.eval.runner` 命令改为 `scripts/run_eval.py --split dev|test`，题数 18 改为 45，文件结构中去掉已移出的 `stats.py`，并标注 `runner.py`、`metrics.py` 为早期文件。
3. 无引用源文件：grep 确认 `src/autmod/query/classifier.py`、`src/autmod/query/sku_search.py`、`src/autmod/ingest/classify.py`、`src/autmod/eval/stats.py` 没有任何 import、测试或脚本引用（`autmod/eval/__init__.py` 与两个 `__init__.py` 为空或只导入 gold_dataset）。移动未完成，见“未完成”。
4. README.md：重写快速开始（删除 `serve` 与 `--config`；加入 `pip install -e .`；说明 `run_streamlit.sh` 依赖 `.venv`；`docker compose -f deploy/docker-compose.yml up -d --build` 并注明未做冒烟测试；写明两个密钥名 `DEEPSEEK_API_KEY`、`ALIBABA_EMBED_API_KEY`；评测入口改为 `scripts/run_eval.py --split dev|test`）。删除“资料不离本地服务器”“Qwen2.5（默认）”“500+ 标注问题”，许可证改为“待作者确定”。另外修正了同类矛盾：CrossEncoder 重排、BGE-M3、BGE-reranker 的描述，以及后续步骤中的“50 份”“500+”。
5. 过期数字：
   - `docs/demo_script.md`：两处改为 19 份合成、35 份公开、4.5%（40/891 块）。核对依据：`corpus/manifest.yaml` 54 份（合成 19），`artifacts/index_builds/latest/chunks.jsonl` 891 块，合成 40 块。
   - `.kiro/specs/auto-mod-knowledge-qa/design.md` 差距节（第 3 至 30 行）：按 tasks.md 现状行与代码改写。索引字段核对：年款 44 块、配置 92 块、生效日期 19 块；无章节路径（`heading_path` 为空）583/891（65%）。与 tasks.md 任务 20.4 的“约 80%”不一致，以数据为准，tasks.md 未改。design.md 中全量测试数字以本次运行为准（见下）。
   - `DEEPSEEK_CONFIG.md`：全文按 `.env.example` 与 `config/models.yaml` 重写，删除 `deepseek-flash`，删除不存在的 `python -m autmod.api`，排查命令改为只统计行数，不输出密钥。
6. 项目报告.md（局部替换，替换前已完整读取）：
   - 删除：第 1 节表格 `restomod_sales` 行（1 行）。
   - 删除：第 9.1 节“简历口径“500+ 条”未经测量，不作为评测来源”（1 处）。
   - 删除：第 13.2 节“500+ 条客户咨询构成的测试问题集……”、“Top-5 命中率 89%”、“查询时间由 12 分钟缩短到 3 分钟”（3 条）。
   - 流程图（第 4 节）：清洗、去重节点标注“未接入入库”（2 处）。
   - 第 13.5 节第 8 条：`src/autmod/ui/app.py` 行号 796 改为 899（grep 结果为第 899 行）。
   - 追溯检查 `scripts/check_report_traceability.py`：退出码 0，全部数字可追溯（改动前后均为 0）。
7. 占位项：`src/autmod/ui/app.py` 删除“索引构建”占位按钮（原 622–623 行）与“解析结果预览功能待实现”句（原 755 行，保留指向 chunks.jsonl 的说明）。没有测试检查这些字符串。
8. 测试：`env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python -m pytest tests/unit tests/integration -q` 结果为 1376 通过、3 跳过（跳过的是需要 `RUN_LIVE_INJECTION=1` 的真实模型用例）。

## 未完成

- 第 2 步的移动（`test_embedding.py`、`init_project.sh`、`PROJECT_START.md`、`REQUIREMENT_DOC.md`、`EVALUATION_GUIDE.md` 移入 `docs/archive/`）与第 3 步的移动（4 个无引用源文件移入 `docs/archive/unused/`）：执行 mv 时被环境拦截，未移动任何文件，也未创建 `docs/archive/README.md`。文件均在原位。未换用其他方式重试。
- `config/sku_prefixes.yaml:4` 的注释仍提到 `init_project.sh`；文件未移动，注释保持原样。

## 未在指定范围内修改（待决定）

- `项目报告.md` 第 15.4 节仍写 `src/autmod/ui/app.py:796`，与第 13.5 节第 8 条的修正不一致。
- `design.md` 第 126、144、203、213、539、549、728 行仍提到 `classify.py`、`stats.py`；`项目报告.md` 第 18.3 节仍提到 `stats.py`（第 805、851 行附近）。这些是设计与报告中的路径描述，文件移动后需要更新。
- `README_EVALUATION.md` 的“下一步工作”仍列出“实现开发集/测试集划分”“实现完整的置信区间计算”，两项已完成。

## 其他发现

- 工作中我的一次 grep 没有排除 `.env`，两行密钥值出现在工具输出中（`DEEPSEEK_API_KEY` 与 `ALIBABA_EMBED_API_KEY`）。这些值没有写入任何文件，也没有被使用。建议作者轮换这两个密钥。
- `tasks.md` 中没有“1376”这一记录；任务 13.9 的现状行仍写“待执行”。本次运行结果为 1376 通过。
