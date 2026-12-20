# 评测指南（售前 Demo 版）

## 目录

1. [概述](#概述)
2. [黄金数据集](#黄金数据集)
3. [运行评测](#运行评测)
4. [查看报告](#查看报告)
5. [使用演示模式](#使用演示模式)
6. [常见问题](#常见问题)

## 概述

本评测系统用于验证 RAG 知识问答系统的准确性。主要指标包括：

| 指标 | 含义 |
|------|------|
| Hit@5 | 前 5 个检索结果中至少有一个匹配黄金证据的比例 |
| MRR | 平均倒数排名，衡量检索质量 |
| 拒答率 | 负例中正确拒答的比例 |
| 误答率 | 负例中错误作答的比例 |
| 忠实度 | 答案中被引用证据支持的陈述比例 |

## 黄金数据集

### 位置
`eval/questions.jsonl`

### 格式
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

### 当前数据
- 总问题数：18
- 类别分布：
  - 车型适配：2
  - SKU 查询：4
  - 报价规则：1
  - 安装指导：2
  - 故障排查：2
  - 负例：3
  - 边界情况：2

### 如何扩充
1. 编辑 `eval/questions.jsonl`
2. 为每个问题补充 `gold_evidence`
3. 添加 `key_facts`（可选）
4. 运行校验脚本（待实现）

## 运行评测

### 前提条件
1. 索引已构建（`artifacts/index_builds/latest`）
2. 配置文件存在（`config/pipeline.yaml`, `config/models.yaml`）
3. Ollama 服务运行中（或配置了 OpenAI 兼容接口）

### 运行命令
```bash
python -m autmod.eval.runner --run-id "demo-2026-12-19"
```

### 输出
评测报告保存在：`artifacts/eval_reports/<run_id>/report.json`

## 查看报告

### 1. 命令行查看
```bash
cat artifacts/eval_reports/demo-2026-12-19/report.json
```

### 2. Web 界面查看
打开 Streamlit 应用，切换到"评测结果"页面：
```bash
streamlit run src/autmod/ui/app.py
```

### 报告内容
```json
{
  "run_id": "demo-2026-12-19",
  "timestamp": "2026-12-19 15:30:00",
  "total_questions": 18,
  "metrics": {
    "hit_rates": {"hit@1": 0.85, "hit@3": 0.92, "hit@5": 0.95},
    "mrr": 0.89,
    "refusal_rate": 1.0,
    "false_answer_rate": 0.0
  },
  "metrics_by_category": {...},
  "faithfulness": {"faithfulness": 0.92},
  "badcase_summary": {...}
}
```

## 使用演示模式

### 1. 启动 Streamlit
```bash
streamlit run src/autmod/ui/app.py
```

### 2. 切换到"Demo 模式"页面

### 3. 选择演示设置
- 演示类别：全部类别 / 车型适配 / SKU 查询 / 报价规则 / 安装指导 / 故障排查
- 演示问题数：1-10

### 4. 点击"开始演示"

### 演示内容
系统将自动运行以下预设问题：

| 编号 | 问题 | 类别 |
|------|------|------|
| 1 | D90 能不能装 BRK-1234A 前刹车片？ | 车型适配 |
| 2 | BRK-1234A 前刹车片多少钱？含不含安装？ | 报价规则 |
| 3 | 安装刹车片有哪些步骤？需要注意什么安全事项？ | 安装指导 |
| 4 | 装完刹车片后踩刹车有异响怎么办？ | 故障排查 |
| 5 | 丰田 FJ Cruiser 的 SKU 编码 BRK1234A 是什么产品？ | SKU 查询 |

## 常见问题

### Q1: 评测报告为空怎么办？
**A**: 检查以下内容：
1. 索引是否已构建（查看 `artifacts/index_builds/latest`）
2. 配置文件是否正确
3. 模型服务是否可用（Ollama 或 OpenAI）

### Q2: Hit@5 很低怎么办？
**A**: 可能原因：
1. 黄金证据未正确标注（检查 `gold_evidence`）
2. 检索参数需要调整（调整 `top_k`, `min_relevance` 等）
3. 切块参数不合适（调整 `target_chars`, `overlap_chars`）

### Q3: 拒答率是 0 怎么理解？
**A**: 拒答率是针对负例的。如果负例中系统都返回了答案而不是"没有可靠答案"，拒答率就是 0。理想情况下，负例的拒答率应该接近 100%。

### Q4: 忠实度怎么计算？
**A**: 忠实度是通过 LLM judge 判定每条陈述是否被引用证据支持。简化版中，系统会随机判定一部分陈述作为示例。

## 后续改进

### 短期（1-2周）
1. 扩充黄金数据集到 50+ 题
2. 实现完整的置信区间计算
3. 优化检索参数

### 中期（1-2月）
1. 实现开发集/测试集划分
2. 添加更多负例（每个类别 10+）
3. 完善人工抽检流程

### 长期（3月+）
1. 生产化部署
2. 线上反馈回流
3. A/B 测试

## 联系方式

如有问题，请参考：
- 项目报告：`项目报告.md`
- 需求文档：`.kiro/specs/auto-mod-knowledge-qa/requirements.md`
- 设计文档：`.kiro/specs/auto-mod-knowledge-qa/design.md`
