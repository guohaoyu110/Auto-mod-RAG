# RAG 评测系统 - 售前 Demo 版

## 概述

这是一个为售前演示设计的 RAG 评测系统，用于验证知识问答系统的准确性。

## 已完成的功能

### 1. 黄金数据集

**文件**: `eval/questions.jsonl`

**内容**: 45 道标注问题（正例 30、负例 15），开发集 16 题、测试集 29 题，两集都含负例。按 `category` 字段统计（含负例）：车型适配 9、SKU 查询 9、报价规则 9、安装指导 8、故障排查 8、未分类 2。

### 2. 评测运行器

**文件**: `scripts/run_eval.py`（指标计算在 `src/autmod/eval/evaluate.py`）

**功能**:
- 先校验黄金数据集，不通过则拒绝运行
- 逐题运行问答
- 计算指标、置信区间和忠实度
- 生成报告

**运行命令**（会调用云端对话与向量模型，每题约 3 次调用，会产生少量费用）:
```bash
.venv/bin/python scripts/run_eval.py --split dev
.venv/bin/python scripts/run_eval.py --split test
```

**输出**: `artifacts/eval_reports/<run_id>/`（`report.json`、`report.md`、`results.jsonl`）

### 3. 指标计算

**文件**: `src/autmod/eval/evaluate.py`（`metrics.py` 为早期文件，未使用）

**指标**:
- Hit@1, Hit@3, Hit@5 - 检索命中率
- MRR - 平均倒数排名
- 关键事实覆盖率
- 拒答率 - 负例正确拒答的比例
- 误答率 - 负例错误作答的比例

### 4. 忠实度判定

**文件**: `src/autmod/eval/faithfulness.py`

**功能**: LLM judge 判定答案陈述是否被引用证据支持

### 5. 人工抽检导出

**文件**: `src/autmod/eval/human_check.py`

**功能**: 导出 10-20 条陈述供人工抽检

### 6. Streamlit 集成

**新增页面**:
- **Demo 模式** - 自动运行预设问题，展示系统能力
- **评测结果** - 显示评测指标和性能表现

**启动命令**:
```bash
streamlit run src/autmod/ui/app.py
```

## 使用指南

### 1. 准备黄金数据集

编辑 `eval/questions.jsonl`，添加问题：

```json
{
  "id": "q001",
  "question": "D90 能不能装 BRK-1234A 前刹车片？",
  "category": "vehicle_compatibility",
  "split": "demo",
  "gold_evidence": {
    "doc_id": "fj_001",
    "location": "p12",
    "quoted_text": "D90 / Defender 90 兼容 BRK-1234A",
    "annotator": "销售A",
    "reviewer": "技术B"
  },
  "key_facts": ["D90 能安装 BRK-1234A"],
  "source": "human_written"
}
```

### 2. 校验并运行评测

先校验黄金数据集（只读取文件，不调用模型）：

```bash
.venv/bin/python scripts/validate_eval_questions.py
```

再运行评测，开发集用于选参数，测试集只用于报告最终数字：

```bash
.venv/bin/python scripts/run_eval.py --split dev
.venv/bin/python scripts/run_eval.py --split test
```

### 3. 查看报告

#### 命令行查看
```bash
cat artifacts/eval_reports/demo-2026-12-19/report.json
```

#### Web 界面查看
```bash
streamlit run src/autmod/ui/app.py
# 切换到"评测结果"页面
```

### 4. 使用演示模式

```bash
streamlit run src/autmod/ui/app.py
# 切换到"Demo 模式"页面
# 点击"开始演示"按钮
```

## 指标说明

| 指标 | 含义 | 计算方式 |
|------|------|----------|
| Hit@K | 前 K 个结果中至少有一个匹配黄金证据的比例 | 匹配问题数 / 总问题数 |
| MRR | 平均倒数排名 | Σ(1/rank_i) / |Q| |
| 关键事实覆盖率 | 答案中包含的关键事实比例 | 覆盖的fact数 / 总fact数 |
| 拒答率 | 负例中正确拒答的比例 | 拒答数 / 负例数 |
| 误答率 | 负例中错误作答的比例 | 误答数 / 负例数 |
| 忠实度 | 答案中被引用证据支持的陈述比例 | 支持数 / 总陈述数 |

## 扩充数据集

### 扩充到 50+ 题目

1. 编辑 `eval/questions.jsonl`
2. 每个类别添加至少 10 个正例
3. 每个类别添加至少 10 个负例
4. 添加边界情况（年款不明确、SKU 不存在等）
5. 为每个问题补充 `gold_evidence`

### 分类分布

| 类别 | 正例 | 负例 | 边界 |
|------|------|------|------|
| 车型适配 | ≥10 | ≥10 | ≥2 |
| SKU 查询 | ≥10 | ≥10 | ≥2 |
| 报价规则 | ≥10 | ≥10 | ≥2 |
| 安装指导 | ≥10 | ≥10 | ≥2 |
| 故障排查 | ≥10 | ≥10 | ≥2 |

## 文件结构

```
auto-mod-rag/
├── eval/
│   └── questions.jsonl          # 黄金数据集
├── scripts/
│   ├── generate_gold_dataset.py # 生成初始问题
│   ├── run_eval.py              # 评测运行器（入口）
│   └── validate_eval_questions.py # 校验黄金数据集
├── src/autmod/eval/
│   ├── __init__.py
│   ├── __main__.py
│   ├── evaluate.py              # 指标与置信区间
│   ├── faithfulness.py          # LLM judge
│   ├── human_check.py           # 人工抽检
│   ├── metrics.py               # 早期文件，未使用
│   └── runner.py                # 早期文件，无法导入，未使用
└── artifacts/
    └── eval_reports/
        └── <run_id>/
            ├── report.json      # 评测报告
            └── human_check/
                └── human_check.csv
```

## 下一步工作

### 短期（1-2周）
1. 扩充黄金数据集到 50+ 题
2. 优化检索参数（top_k, min_relevance 等）
3. 实现完整的置信区间计算

### 中期（1-2月）
1. 实现开发集/测试集划分
2. 添加更多负例（每个类别 10+）
3. 完善人工抽检流程

### 长期（3月+）
1. 生产化部署
2. 线上反馈回流
3. A/B 测试

## 常见问题

### Q1: 评测报告为空怎么办？
A: 检查索引是否已构建（`artifacts/index_builds/latest`）

### Q2: Hit@5 很低怎么办？
A: 检查黄金证据是否正确标注，调整检索参数

### Q3: 拒答率是 0 怎么理解？
A: 负例中系统都返回了答案而不是"没有可靠答案"

### Q4: 忠实度怎么计算？
A: LLM judge 判定每条陈述是否被引用证据支持

## 联系方式

如有问题，请参考：
- 项目报告：`项目报告.md`
- 需求文档：`.kiro/specs/auto-mod-knowledge-qa/requirements.md`
- 设计文档：`.kiro/specs/auto-mod-knowledge-qa/design.md`
