# 归档文件

以下文件已从项目根目录移入本目录，保留用于追溯。代码、测试、脚本和 README 都不引用它们，移动不影响当前流程。

| 文件 | 原位置 | 原因 |
|------|--------|------|
| `test_embedding.py` | 项目根目录 | 早期的嵌入模型连通性检查脚本。运行时会读取 `.env` 并调用一次向量模型。入库流程与评测运行器已取代它。 |
| `init_project.sh` | 项目根目录 | 早期的一键初始化脚本。它会用 `cat >` 覆盖 `config/vehicle_aliases.yaml`、`config/category_rules.yaml`、`config/sku_prefixes.yaml` 和 `corpus/manifest.yaml`，还会用 `cp .env.example .env` 覆盖 `.env`。请勿运行。安装与配置说明已由 `README.md` 取代。 |
| `PROJECT_START.md` | 项目根目录 | 早期的项目启动指南，写于设计阶段。其中的需求条数、属性条数和任务组数与当前 spec 不符。由 `README.md` 取代。 |
| `REQUIREMENT_DOC.md` | 项目根目录 | 早期版本的需求与术语文档。由 `REQUIREMENT_DOC_FINAL.md` 取代，后者保留在根目录。 |
| `EVALUATION_GUIDE.md` | 项目根目录 | 早期的评测指南。其中的运行命令 `python -m autmod.eval.runner` 无法执行，因为 `runner.py` 无法导入；数据集和指标描述也已过期。由 `README_EVALUATION.md` 取代，后者保留在根目录。 |
