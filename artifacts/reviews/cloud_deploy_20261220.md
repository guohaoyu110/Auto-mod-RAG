# 云端部署准备记录（任务 13.14）

日期：2026-12-20。依据：requirements.md 11.1、11.4、14.10。

状态：完成。未做 git add、commit、push，由编排方处理。

## 1. 改动的文件

| 文件 | 改动 |
|---|---|
| `.gitignore` | 第 39–43 行：把 `artifacts/index_builds/` 换成 `artifacts/index_builds/*` 与 `!artifacts/index_builds/latest/`。 |
| `src/autmod/ui/app.py` | 第 10–50 行：从 `__file__` 推导 `src` 并加入 `sys.path`（第 20 行）；定义 `INDEX_BUILD_DIR`、`EVAL_REPORTS_DIR`；`load_env_file()` 之后调用 `copy_secrets_to_env(st.secrets)`（第 50 行）。第 116 行起：引擎按仓库根展开配置路径；`_api_keys_ready` 在构建引擎前检查密钥；问答页与演示页的开始按钮都经过该检查（演示按钮约第 1028 行）。语料页示例块与评测页报告目录改为仓库根为基准。问答逻辑未改。 |
| `src/autmod/ui/deploy.py`（新增） | `SECRET_ENV_NAMES`、`resolve_repo_paths`、`copy_secrets_to_env`、`missing_api_key_names`、`missing_key_message`。 |
| `tests/unit/test_ui_deploy.py`（新增） | 16 项测试，见第 5 节。 |
| `tests/unit/test_ui_eval_page.py` | 6 个合成报告测试由 `monkeypatch.chdir(tmp_path)` 改为设置 `EVAL_REPORTS_DIR`。原因：应用现在从仓库根读取报告，`chdir` 不再影响它，测试会读到仓库里的真实报告。 |
| `requirements.txt` | 顶部加注释。没有增加或删除包。 |

## 2. `.gitignore` 规则与放行结果

- 规则：`artifacts/index_builds/*`，然后 `!artifacts/index_builds/latest/`。
- `git check-ignore -v` 结果：
  - `latest/` 下的 `build.json`、`batch_report.json`、`chunking_report.json`、`chunks.jsonl`、`vectors.npy` 不被忽略（退出码 1）。
  - `20261220_105000/`、`exp_target_chars_300/`、`exp_overlap_chars_120/`、`pre_4_7_20261220_004601/`、`pre_4_8_20261220_104914/` 下的文件仍被 `artifacts/index_builds/*` 忽略（退出码 0）。
- 放行 5 个文件，共 4,623,538 字节（约 4.4 MiB）：`vectors.npy` 3,649,664；`chunks.jsonl` 914,042；`batch_report.json` 43,209；`chunking_report.json` 16,293；`build.json` 330。构建编号 `20261220_194513`，891 个知识块。
- 当前 `git status` 显示 `artifacts/index_builds/` 为未跟踪，这 5 个文件需要由编排方加入提交。

## 3. 包导入与路径

- 导入：`app.py` 的 `sys.path` 代码位于所有 `autmod` 导入之前。`src` 取 `Path(__file__).resolve().parents[2]`。与 `scripts/` 中的做法一致。
- 其他入口，只记录、未改：
  - `scripts/check_demo_questions.py`、`checkpoint_retrieval.py`、`run_eval.py`、`validate_eval_questions.py` 自行插入 `src`。
  - `scripts/generate_gold_dataset.py` 没有插入 `src`，依赖 `pip install -e` 或 `PYTHONPATH`。
  - `run_streamlit.sh` 设置 `PYTHONPATH=.`，不包含 `src`，依赖 `.venv` 的可编辑安装。
- 路径：`INDEX_BUILD_DIR`、`EVAL_REPORTS_DIR` 以仓库根为基准。配置中的 `vehicle_alias_file`、`category_rules_file`、`sku_prefixes_file` 由 `resolve_repo_paths` 展开为绝对路径。这三个字段不参与配置哈希，单元测试确认哈希不变。
- `EVAL_REPORTS_DIR` 环境变量仅供测试使用，线上不设置。

## 4. 密钥与缺密钥时的行为

- 写入方式：`load_env_file()` 之后执行 `copy_secrets_to_env(st.secrets)`。只写入缺失或为空的环境变量，不覆盖已有值。`st.secrets` 不可用（没有 secrets.toml）时返回空列表，不报错。
- 键名：`DEEPSEEK_API_KEY`、`ALIBABA_EMBED_API_KEY`，以及模型名 `DEEPSEEK_CHAT_MODEL`、`ALIBABA_EMBED_MODEL`（任务 13.15 起写入）。两个密钥与 `.env.example` 中以 `_API_KEY` 结尾的变量一致。单元测试比对这两处，运行时不解析 `.env.example`。模型名由 `config/models.yaml` 的占位符引用；缺失时配置会退回字面量占位符，问答失败（见第 8 节第 7 点）。
- Streamlit 1.68 本身也会把顶层字符串 secrets 写入环境变量。这里的写入是显式的补充，重复执行无副作用。
- 启动：不需要密钥。配置与索引加载不读取密钥，引擎在提问时才构建。
- 提问：问答页和演示页的“开始演示”按钮在构建引擎之前检查密钥。缺失时页面显示 “未配置 ALIBABA_EMBED_API_KEY、DEEPSEEK_API_KEY，请在 Secrets 中设置（本地运行请写入 .env）。”，不调用任何模型。只有 `openai` 后端检查密钥，`ollama` 后端不检查。
- 日志与页面只出现变量名，不出现值。

## 5. 测试

- `tests/unit` 与 `tests/integration`，未设置 `RUN_LIVE_INJECTION`：1392 通过，3 跳过（需要 `RUN_LIVE_INJECTION=1` 的用例）。改动前的记录为 1376 通过、3 跳过（见 `artifacts/reviews/rebuild_20261220.md`），本次新增 16 项。
- 任务 13.15 后：1395 通过，3 跳过。13.15 新增 3 项，均在 `tests/unit/test_ui_deploy.py`。
- `tests/unit/test_ui_deploy.py` 19 项（13.14 的 16 项，加 13.15 的 3 项），覆盖：
  - 只写入 secrets 中存在的名字；
  - 不覆盖已有非空值，空值会被补写；
  - 跳过空白字符串和非字符串值；
  - 没有 secrets 文件时静默返回（用 `StreamlitSecretNotFoundError` 模拟）；
  - 默认键名与 `.env.example` 一致；
  - OpenAI 后端缺密钥时列出两个变量，共用密钥只报告一次；
  - ollama 后端不需要密钥；
  - 提示文字只含变量名；
  - 路径展开后文件存在且配置哈希不变；
  - 在仓库外的工作目录构建问答引擎；
  - 在仓库外的工作目录启动应用，索引已加载。
- 测试中的密钥值均为占位字符串，缺密钥判断显式传入 `environ`，不读取开发机的环境变量。

## 6. 依赖安装（干净环境）

- 环境：`/tmp/cloud_check`，Python 3.11.15（`python3 -m venv`）。未使用项目的 `.venv`。
- `pip install -r requirements.txt` 成功，无包安装失败。`pip check` 无冲突。
- 关键版本：streamlit 1.68.0、plotly 7.2.0、numpy 2.4.6、pandas 3.1.2（streamlit 依赖）、langchain-core 1.9.5、langchain-openai 1.8.11、langchain-ollama 1.2.0、jieba 0.42.1、rank-bm25 0.2.2、pdfplumber 0.11.11。
- 安装过程中镜像（tuna）多次停滞，手动重启两次。pip 缓存复用了已下载的文件。
- 应用页面运行后，从干净环境加载的发行包包括：streamlit、plotly、numpy、PyYAML、jieba、rank-bm25、httpx、langchain-openai、langchain-ollama、openai、pdfplumber、python-docx、python-pptx、openpyxl 等。`fastapi`、`uvicorn`、`hypothesis`、`pytest`、`reportlab` 没有被应用加载。`requirements.txt` 顶部注释按此写成。
- Python 版本只验证了 3.11。

## 7. 启动与页面渲染（干净环境）

- 运行位置：`/tmp/cloud_check_repo`，由 `git ls-files -c -o --exclude-standard` 列出的 343 个文件导出，不含 `.env`、`.venv`、`.streamlit`。
- 不在项目根目录运行的原因：项目根有 `.env`，应用启动时会读取它，无法验证“无密钥”的情况。
- 命令：`/tmp/cloud_check/bin/streamlit run src/autmod/ui/app.py --server.headless true --server.port 8599`，启动时用 `env -u` 清除 `.env.example` 中的全部变量。
- `curl http://localhost:8599/_stcore/health` 返回 `ok`。服务日志无错误。
- AppTest，无密钥（结果文件 `/tmp/cloud_check_work/result_nosecrets.json`）：
  - 加载无异常。索引已加载，构建编号与 `build.json` 一致，891 块，页面无“索引未加载”提示。
  - 问答页标题“💬 问答界面”，示例问题 5 个，取自 `DEMO_QUESTIONS`。
  - 提交一个问题后，页面显示缺密钥提示，没有答案标题，没有异常。
  - 演示页“开始演示”同样只显示提示，没有运行任何问题。
  - 语料浏览、索引状态、配置管理、评测结果四页加载无异常。评测页列出 `20261220-035249-test-final`。
- AppTest，占位密钥（结果文件 `/tmp/cloud_check_work/result_secrets.json`）：
  - 在导出副本中放置临时 `.streamlit/secrets.toml`，值为 `placeholder-not-a-real-key`。
  - 两个变量写入了进程环境，值与占位字符串一致。
  - 问答页无缺密钥提示。
  - 运行输出中占位字符串出现 0 次。
  - 验证后删除了导出副本中的 `.streamlit`。
- 验证过程没有在页面上提交任何问题，没有调用模型或外部 API。

## 8. 已知限制与未改的遗留项

1. 本地应用启动和 `.venv` 测试会通过既有的 `load_env_file()` 读取项目根的 `.env`。这是原有行为，本任务没有改。我没有读取或打印 `.env` 的内容。
2. 作者 shell 中已存在 `DEEPSEEK_API_KEY` 和 `ALIBABA_EMBED_API_KEY`（只检查了变量是否存在）。干净环境的运行已显式清除它们。
3. 索引缺失时，Streamlit 页面只显示警告，不退出。需求 11.4 要求启动失败，目前只在 HTTP 接口（`src/autmod/api/app.py`）实现。本任务未改 UI 行为。
4. Streamlit 1.68 对 `use_container_width` 给出弃用警告，提示该参数将被移除。当前版本仍可用。若云端安装了更新的 Streamlit，可能需要改为 `width` 参数。
5. 公开应用会使用作者的 DeepSeek 与阿里百炼密钥回答所有访问者的问题，没有速率限制或额度上限。作者已决定公开，这里只记录。
6. 干净环境验证的脚本与结果在 `/tmp/cloud_check_work/`，不在仓库中。
7. 模型名缺失：`missing_api_key_names` 只检查两个密钥，不检查模型名，所以页面不会提示缺少模型名。`config.py` 的 `_resolve_env_value` 在变量缺失时返回 None，`chat_model` 与 `embedding_model` 随后退回字面量（如 `${DEEPSEEK_CHAT_MODEL}`），提问时模型调用失败。任务 13.15 只补上写入环境变量，未改这一行为。

## 9. 部署时在 Streamlit Community Cloud 中填写的内容

- Repository：`guohaoyu110/Auto-mod-RAG`
- Branch：`main`
- Main file path：`src/autmod/ui/app.py`
- Python version：3.11（本次验证版本）
- Secrets 需要填写下面四行（TOML 格式，值由作者在 Streamlit 后台填写，不写入仓库）。尖括号处替换为真实值，模型名两行照抄：

```toml
DEEPSEEK_API_KEY = "<你的 DeepSeek 密钥>"
ALIBABA_EMBED_API_KEY = "<你的阿里云百炼密钥>"
DEEPSEEK_CHAT_MODEL = "deepseek-chat"
ALIBABA_EMBED_MODEL = "text-embedding-v3"
```

- TOML 要求字符串用双引号。键名区分大小写。两个模型名与项目报告第 10.2 节的运行配置一致。
- 保存 Secrets 后，在 Streamlit 后台对该应用点 Reboot app，新值才会生效。
- 提交时需要包含：`.gitignore`、`requirements.txt`、`src/autmod/ui/app.py`、`src/autmod/ui/deploy.py`、`tests/unit/test_ui_deploy.py`、`tests/unit/test_ui_eval_page.py`、`artifacts/index_builds/latest/` 下的 5 个文件、本记录。不包含 `.kiro/` 下的规格文件修改。
