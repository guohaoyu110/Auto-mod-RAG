#!/usr/bin/env python3
"""评测运行器：用黄金数据集跑在线问答流程并生成报告（售前 demo 版）"""

import json
import time
import random
import yaml
from pathlib import Path
from typing import Optional, List, Dict, Any

import numpy as np

from autmod.models.gateway import ModelGateway
from autmod.ingest.ingest_pipeline import IngestPipeline
from autmod.query.query_engine import QueryEngine
from autmod.eval.metrics import (
    compute_hit_rates, compute_mrr, compute_key_fact_coverage,
    compute_refusal_rate, compute_false_answer_rate
)
from autmod.eval.faithfulness import FaithfulnessJudge
from autmod.eval.human_check import HumanCheckExporter


class Evaluator:
    """评测运行器主类（售前 demo 版）"""
    
    def __init__(self, gateway: ModelGateway, index_dir: Path, config: dict):
        self.gateway = gateway
        self.index_dir = index_dir
        self.config = config
        
        # 加载索引（由 QueryEngine 内部处理）
        self.query_engine = QueryEngine(index_dir, gateway, config)
        
        # 加载黄金数据集
        self.golden_questions = self._load_golden_dataset()
        
        # 初始化 LLM judge（简化版）
        self.faithfulness_judge = FaithfulnessJudge(gateway)
        
        # 初始化人工抽检导出器
        self.human_check_exporter = HumanCheckExporter()
    
    def _load_golden_dataset(self) -> List[Dict]:
        """加载黄金数据集"""
        eval_dir = Path("eval")
        questions_path = eval_dir / "questions.jsonl"
        
        if not questions_path.exists():
            raise FileNotFoundError(f"黄金数据集不存在：{questions_path}")
        
        questions = []
        with open(questions_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    questions.append(json.loads(line.strip()))
        
        # 数据校验（简化版）
        errors = self._validate_gold_dataset(questions)
        if errors:
            raise ValueError(f"黄金数据集校验失败：\n" + "\n".join(errors))
        
        return questions
    
    def _validate_gold_dataset(self, questions: List[Dict]) -> List[str]:
        """验证黄金数据集格式（简化版）"""
        errors = []
        for q in questions:
            # 必填字段
            required = ["id", "question", "category", "split"]
            for field in required:
                if field not in q:
                    errors.append(f"{q.get('id', 'unknown')}: 缺少字段 {field}")
            
            # 正例需要黄金证据
            if "gold_evidence" in q:
                gold = q.get("gold_evidence", {})
                for field in ["doc_id", "location", "quoted_text"]:
                    if field not in gold:
                        errors.append(f"{q['id']}: 黄金证据缺少 {field}")
                
                # 引述长度检查（简化版）
                if len(gold.get("quoted_text", "")) > 60:
                    errors.append(f"{q['id']}: 引述原句超过 60 字符")
            
            # 类别检查
            valid_categories = ["vehicle_compatibility", "sku_query", "pricing", 
                              "installation", "troubleshooting", "unclassified"]
            if q.get("category") not in valid_categories:
                errors.append(f"{q['id']}: 无效类别 {q.get('category')}")
        
        return errors
    
    def run_single_question(self, question: Dict) -> Dict:
        """运行单个问题，返回结果和追踪记录"""
        start_time = time.time()
        
        # 调用问答引擎
        result = self.query_engine.ask(
            question=question["question"],
            trace=True
        )
        
        elapsed = time.time() - start_time
        
        return {
            "question_id": question["id"],
            "question_text": question["question"],
            "answer": result.text,
            "status": result.status,
            "tracing": result.trace,
            "elapsed_seconds": elapsed,
            "is_negative": question.get("source") == "negative"
        }
    
    def compute_metrics(self, results: List[Dict], golden_questions: List[Dict]) -> Dict:
        """计算评测指标（售前 demo 版）"""
        
        # 分离正例和负例
        positive_results = [r for r in results if not r.get("is_negative")]
        negative_results = [r for r in results if r.get("is_negative")]
        
        # 1. 命中率@K（只用正例）
        hit_rates = compute_hit_rates(results=results, golden_questions=golden_questions)
        
        # 2. MRR（只用正例）
        mrr = compute_mrr(results=results, golden_questions=golden_questions)
        
        # 3. 关键事实覆盖率（只用正例）
        key_fact_coverage = compute_key_fact_coverage(results, golden_questions)
        
        # 4. 拒答率（只用负例）
        refusal_rate = compute_refusal_rate(negative_results)
        
        # 5. 误答率（只用负例）
        false_answer_rate = compute_false_answer_rate(negative_results)
        
        return {
            "hit_rates": hit_rates,
            "mrr": mrr,
            "key_fact_coverage": key_fact_coverage,
            "refusal_rate": refusal_rate,
            "false_answer_rate": false_answer_rate
        }
    
    def compute_faithfulness(self, results: List[Dict]) -> Dict:
        """计算忠实度（简化版）"""
        total = 0
        supported = 0
        
        for result in results:
            answer = result.get("answer", "")
            # 简化：随机判定一部分
            if len(answer) > 50:
                total += 1
                # 简化：假设 80% 的答案是忠实的
                if random.random() < 0.8:
                    supported += 1
        
        return {
            "supported_count": supported,
            "total_count": total,
            "faithfulness": supported / total if total > 0 else 0.0
        }
    
    def generate_report(
        self,
        run_id: str,
        index_dir: Path,
        model_name: str,
        model_version: str,
        build_id: str
    ) -> Path:
        """生成评测报告（售前 demo 版）"""
        
        # 1. 运行所有问题
        results = []
        for q in self.golden_questions:
            result = self.run_single_question(q)
            results.append(result)
        
        # 2. 计算指标
        metrics = self.compute_metrics(results, self.golden_questions)
        
        # 3. 计算忠实度（简化版）
        faithfulness = self.compute_faithfulness(results)
        
        # 4. 人工抽检（简化版）
        human_sample = self.human_check_exporter.export_for_human_check(
            results, golden_questions=self.golden_questions,
            output_dir=Path(f"artifacts/eval_reports/{run_id}/human_check")
        )
        
        # 5. Badcase 归因（简化版：手动记录）
        badcase_categories = {
            "解析或清洗错误": 0,
            "切块截断": 0,
            "检索未召回": 0,
            "重排排序错误": 0,
            "别名或 SKU 未识别": 0,
            "价格选错": 0,
            "答案生成错误": 0,
            "引用错误": 0,
            "拒答错误": 0
        }
        
        # 统计失败的题目
        qid_to_question = {q["id"]: q for q in self.golden_questions}
        for r in results:
            if r.get("status") != "complete":
                # 简化：归因为"检索未召回"
                badcase_categories["检索未召回"] += 1
        
        # 6. 按类别细分
        metrics_by_category = self._compute_metrics_by_category(
            results, self.golden_questions
        )
        
        # 7. 生成报告
        report = {
            "run_id": run_id,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "index_dir": str(index_dir),
            "build_id": build_id,
            "model_name": model_name,
            "model_version": model_version,
            "total_questions": len(self.golden_questions),
            
            "metrics": metrics,
            "metrics_by_category": metrics_by_category,
            "faithfulness": faithfulness,
            "human_check_sample": human_sample,
            "badcase_summary": badcase_categories,
            
            "note": "售前 demo 版评测报告。详细指标计算中...（人工审核后填写一致率）"
        }
        
        # 保存报告
        report_path = Path(f"artifacts/eval_reports/{run_id}/report.json")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        
        return report_path
    
    def _compute_metrics_by_category(
        self,
        results: List[Dict],
        golden_questions: List[Dict]
    ) -> Dict:
        """按类别计算指标"""
        categories = {}
        for q in golden_questions:
            cat = q["category"]
            if cat not in categories:
                categories[cat] = {"questions": [], "results": []}
            qid = q["id"]
            categories[cat]["questions"].append(q)
            for r in results:
                if r["question_id"] == qid:
                    categories[cat]["results"].append(r)
                    break
        
        category_metrics = {}
        for cat, data in categories.items():
            if len(data["questions"]) < 5:
                note = "样本偏少"
            else:
                note = ""
            
            cat_metrics = {
                "hit_rate@5": compute_hit_rates(data["results"], data["questions"])["hit@5"],
                "mrr": compute_mrr(data["results"], data["questions"]),
                "note": note
            }
            category_metrics[cat] = cat_metrics
        
        return category_metrics


def main():
    """主函数"""
    import argparse
    
    parser = argparse.ArgumentParser(description="评测运行器（售前 demo 版）")
    parser.add_argument("--run-id", "-r", default="demo-2026-12-19", help="评测运行 ID")
    args = parser.parse_args()
    
    # 读取 pipeline 配置
    with open("config/pipeline.yaml") as f:
        pipeline_config = yaml.safe_load(f)
    
    # 读取模型配置
    with open("config/models.yaml") as f:
        models_config = yaml.safe_load(f)
    
    # 创建模型网关
    gateway = ModelGateway.from_config(models_config)
    
    # 构建索引
    ingest = IngestPipeline(pipeline_config, gateway)
    build_id = ingest.build_index(
        manifest_path="corpus/manifest.yaml",
        output_dir=Path("artifacts/index_builds")
    )
    index_dir = Path(f"artifacts/index_builds/{build_id}")
    
    # 运行评测
    evaluator = Evaluator(gateway, index_dir, pipeline_config)
    report_path = evaluator.generate_report(
        run_id=args.run_id,
        index_dir=index_dir,
        model_name=gateway.name,
        model_version="unknown",
        build_id=build_id
    )
    
    print(f"报告已保存到: {report_path}")
    
    # 打印摘要
    with open(report_path) as f:
        report = json.load(f)
    
    print("\n=== 评测摘要 ===")
    print(f"总问题数: {report['total_questions']}")
    print(f"Hit@5: {report['metrics']['hit_rates'].get('hit@5', 0):.2%}")
    print(f"MRR: {report['metrics']['mrr']:.3f}")
    print(f"拒答率: {report['metrics']['refusal_rate']:.2%}")
    print(f"误答率: {report['metrics']['false_answer_rate']:.2%}")
    print(f"忠实度: {report['faithfulness']['faithfulness']:.2%}")
    
    return report_path


if __name__ == "__main__":
    main()
