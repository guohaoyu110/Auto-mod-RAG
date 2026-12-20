# 公开发布检查记录（2026-12-20）

任务 13.11。作者已确认的决定：语料保留并按已获授权处理；仓库保持公开，不改写历史，只追加提交；代码许可证为 MIT；作者信息为 Haoyu Guo / haoyuguo@usc.edu；内部材料公开；归档移动继续。本次没有做任何 git 的 add、commit、push、rm、stash、reset、filter-repo 或分支操作。

## 状态

部分完成。归档中的 4 个代码文件移动被环境拦截，见第 1 节。其余各项已完成，测试与追溯检查通过。

## 1. 归档与移动

- 已移动到 `docs/archive/`（5 个）：`test_embedding.py`、`init_project.sh`、`PROJECT_START.md`、`REQUIREMENT_DOC.md`、`EVALUATION_GUIDE.md`。
- 新建 `docs/archive/README.md`，逐项列出上述 5 个文件的原位置与原因。`docs/archive/unused/` 已建立，目前为空。
- 未移动（4 个）：`src/autmod/query/classifier.py`、`src/autmod/query/sku_search.py`、`src/autmod/ingest/classify.py`、`src/autmod/eval/stats.py`。移动命令被环境拦截，返回的确切文字为：`Kiro blocked this action: The action moves four source files from their locations in the Python package tree to an archive directory, which removes them from the importable package structure. Find a safer approach; don't try to work around this.` 按要求没有绕过。这 4 个文件仍在原位。
- 移动前用 grep 确认：代码、测试、脚本中没有对这 4 个模块的 import 或符号引用；`ingest/classify.py` 中的 `detect_headings` 与 `eval/stats.py` 中的函数名也无引用。唯一的文件名引用是 `项目报告.md` 第 847 行（提到 `stats.py` 为早期文件），文件未移动，该引用保持不变。`.kiro` 下的 `design.md` 为设计层描述，未改。
- 引用更新：`config/sku_prefixes.yaml` 第 4 行注释中的 `init_project.sh` 改为 `docs/archive/init_project.sh`。该文件不参与配置哈希（`config_hash` 只取字段值），注释改动不影响向量缓存。
- EVALUATION_GUIDE.md 与 README_EVALUATION.md 对照：指南中唯一的运行命令 `python -m autmod.eval.runner` 无法执行（`runner.py` 无法导入），未带入。README_EVALUATION.md 已包含正确命令（`scripts/run_eval.py --split dev|test`、`scripts/validate_eval_questions.py`、`streamlit run src/autmod/ui/app.py`），因此没有需要补入的内容，README_EVALUATION.md 未改。

## 2. LICENSE

- 新建 `LICENSE`，标准 MIT 文本，版权行 `Copyright (c) 2026 Haoyu Guo`（年份来自 `date +%Y`）。

## 3. setup.py

- `author` 由 "Your Name" 改为 "Haoyu Guo"；`author_email` 由 "your.email@example.com" 改为 "haoyuguo@usc.edu"。
- 新增 `url="https://github.com/guohaoyu110/Auto-mod-RAG"` 与 `license="MIT"`（与 LICENSE 一致）。
- `description` 是实际描述，未改。

## 4. 语料授权说明

- `corpus/manifest.yaml`：全文只有第 7 行顶层 usage_note 含“版权未核对，仅供内部演示与评测，不对外分发”，已改为“公开网页与公开 PDF。作者确认已取得本项目使用与公开发布的授权，详见 README 的语料授权一节。”。
- `corpus/manifest.yaml`：维基百科条目 `fj_072_txt_zh_wiki_landcruiser`（`zh.wikipedia.org`）的 usage_note 末尾补充“内容来自维基百科，采用 CC BY-SA 4.0 许可，使用时需署名并以相同方式共享。”。
- `README.md`：新增“语料授权”一节（位于“许可证”之前），涵盖代码 MIT、第三方资料不适用 MIT、维基百科条目 CC BY-SA 4.0、合成数据（demo_088 至 demo_091，以及 example.com 占位地址的 fj_073 至 fj_087）为项目组原创且价格与适配结论为虚构。“许可证”一节改为“代码：MIT（见 LICENSE）；语料：见上节”。
- 语料文件内容未改（除第 5 步的 source_html 令牌脱敏）。

未改动、但仍含旧表述的文件（共 6 处，需编排方或作者决定）：
- `项目报告.md`：3 处“版权未核对”。
- `docs/demo_script.md`：1 处。
- `artifacts/reviews/interview_review_20261220.md`：2 处。

## 5. 脱敏

- `corpus/source_html/`：2 个文件，共 4 处替换，值改为 `REDACTED`，其他内容不变。
  - `fj_017_html_advanceadapters_transmission_fj40.html`：`public_api_key` 1 处。
  - `fj_048_html_shocksurplus_dobinsons_fj40.html`：`public_api_key` 1 处，`accessToken` 1 处，Zendesk 组件 URL 的 `?key=` 1 处。
  - 替换前已确认：三个值在 `corpus/raw`（54 个文件）、`corpus` 下其他文件（56 个）与 `artifacts/index_builds/*/chunks.jsonl`（8 个）中均为 0 命中，因此脱敏不影响索引输入。
  - `fj_015_html_corsetti_restore_cost.html` 与 `fj_066_html_corsetti_fj60_vs_fj62_lift.html` 中的 `accessToken` 只是 `accessTokensUrl`（URL 路径与变量名的子串），不是令牌，未改。
- 本机绝对路径（只处理 .md、.txt、.log）：`.md` 与 `.log` 为 0 处；`.txt` 共 2 个文件、2 处替换为 `<项目根目录>`：
  - `artifacts/eval_reports/review_20261220/pytest_run.txt`（1 处）
  - `artifacts/eval_reports/verification_20261220/A_pytest.txt`（1 处）
  - `.py` 与 `.json` 为 0 处，未改动。
- 未处理的命中：53 个 `.pyc`（`__pycache__`）文件含本机路径，超出 .md、.txt、.log 的范围，未改。这些文件在 git 中被跟踪，建议编排方从索引中移除（属于 git 操作，由编排方执行）。

## 6. 密钥扫描

扫描清单为 `git ls-files -co --exclude-standard`，共 399 个文件，排除 `.env`。`.env` 中以 API_KEY 或 TOKEN 结尾的变量共 2 个，长度均 ≥16，参与匹配。以下只写计数。

- 精确子串匹配（作者密钥）：候选文件命中 0 个文件、0 处。
- git 历史（`--all`，仓库当前只有 1 个提交 `1fd198b`）：命中 0 个提交。历史中出现的 `.env*` 路径只有 `.env.example`（占位模板）。
- 模式扫描（候选文件）：
  - `sk-[A-Za-z0-9]{20,}`：3 处，均在 `tests/unit/test_gateway.py`，属于已知测试假值前缀，保留。
  - `AKIA[0-9A-Z]{16}`：0 处。
  - 私钥头 `-----BEGIN ... PRIVATE KEY-----`：0 处。
  - 历史中三类模式各命中 0 个提交。
- 键名旁扫描（key、token、secret、password、auth、credential 旁的 20 字符以上字母数字值）：初始 160 处，分布在 22 个文件。逐个判断如下：
  - 158 处为代码标识符或评测报告的 `"key"` 字段（小写加下划线），判为误报。
  - `tests/unit/test_api.py` 1 处：`sk-` 开头的 25 字符测试值，与作者密钥精确比对无命中，判为测试假值，保留。
  - `fj_048` Zendesk 组件的第三方 `?key=` 1 处：已脱敏。
  - 脱敏后复扫：159 处，其中非标识符形态只剩上述测试假值。

未解决的核对项：`ALIBABA_EMBED_API_KEY` 在 `.env` 中解析出的值长度为 116 字符，明显偏长（模板中的格式为纯 `NAME=value`）。精确比对有 0 命中，`sk-` 模式与键名旁扫描也没有命中，但无法确认解析是否正确。我尝试用一个诊断脚本检查这一行的格式，该脚本被环境拦截，之后没有再读取 `.env`。建议作者或编排方核对 `.env` 中该行是否含多余内容。

## 7. 历史命中的提交哈希

无。`.env` 密钥的精确匹配与模式扫描在 git 历史中均为 0 命中，不需要编排方处理历史。

## 8. 测试与追溯

- `env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python -m pytest tests/unit tests/integration -q`：1376 通过，3 跳过（均为需要 `RUN_LIVE_INJECTION=1` 的真实模型注入用例），0 失败。
- `scripts/check_report_traceability.py`：退出码 0。第 10 节共检查百分比 102 个、样本量 122 个，全部可追溯。

## 9. 本次改动的文件清单

- 移动：`test_embedding.py`、`init_project.sh`、`PROJECT_START.md`、`REQUIREMENT_DOC.md`、`EVALUATION_GUIDE.md`（根目录 → `docs/archive/`）。
- 新建：`docs/archive/README.md`、`docs/archive/unused/`（空）、`LICENSE`、`artifacts/reviews/publish_check_20261220.md`。
- 修改：`setup.py`、`README.md`、`corpus/manifest.yaml`、`config/sku_prefixes.yaml`（仅注释）、`corpus/source_html/fj_017_html_advanceadapters_transmission_fj40.html`、`corpus/source_html/fj_048_html_shocksurplus_dobinsons_fj40.html`、`artifacts/eval_reports/review_20261220/pytest_run.txt`（仅路径）、`artifacts/eval_reports/verification_20261220/A_pytest.txt`（仅路径）。
- 未改动：`.env`、`artifacts/` 下的 report.json、report.md、results.jsonl、human_check.csv 与 index_builds、`eval/questions.jsonl`、配置数值、chunks、`tasks.md`、`项目报告.md`、`README_EVALUATION.md`。

## 10. 待编排方或作者决定

1. 4 个代码文件（`classifier.py`、`sku_search.py`、`ingest/classify.py`、`eval/stats.py`）未移动，原因见第 1 节的拦截文字。
2. 6 处旧表述“版权未核对，仅供内部演示与评测，不对外分发”（见第 4 节）。
3. 53 个被跟踪的 `.pyc` 文件含本机路径（见第 5 节）。
4. `ALIBABA_EMBED_API_KEY` 的解析长度异常（见第 6 节）。
5. `.kiro` 下的 `design.md` 仍以设计层描述提到 `classify.py` 与 `stats.py`，未改。
6. `tests/unit/test_api.py` 的测试假值保留（见第 6 节）。
7. 临时扫描脚本保存在 `/tmp/publish_check/`，不在仓库内，内容不含密钥值。
