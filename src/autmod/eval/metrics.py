#!/usr/bin/env python3
"""评测指标计算：命中率、MRR、关键事实覆盖等"""

import re
from typing import List, Dict, Optional


def normalize_text(text: str) -> str:
    """标准化文本：全角转半角、去除多余空白"""
    if not text:
        return ""
    
    # 全角转半角（简化版）
    result = []
    for char in text:
        code = ord(char)
        if code == 0x3000:  # 全角空格
            result.append(' ')
        elif 0xFF01 <= code <= 0xFF5E:
            result.append(chr(code - 0xfee0))
        else:
            result.append(char)
    
    # 去除多余空白
    return re.sub(r'\s+', ' ', ''.join(result)).strip()


def match_gold_evidence(knowledge_block_text: str, gold_evidence: Dict) -> bool:
    """判断知识块是否匹配黄金证据"""
    if knowledge_block_text is None:
        return False
    
    # 标准化引述原句
    quoted = normalize_text(gold_evidence.get("quoted_text", ""))
    block_text = normalize_text(knowledge_block_text)
    
    # 检查引述是否在知识块中
    return quoted in block_text


def compute_hit_rates(results: List[Dict], golden_questions: List[Dict], ks: List[int] = [1, 3, 5]) -> Dict:
    """计算 Hit@K 指标"""
    # 构建问题ID映射
    qid_to_gold = {q["id"]: q for q in golden_questions}
    
    # 过滤正例
    positive_results = [
        r for r in results 
        if r["question_id"] in qid_to_gold and qid_to_gold[r["question_id"]].get("source") != "negative"
    ]
    
    if not positive_results:
        return {f"hit@{k}": 0.0 for k in ks}
    
    hit_counts = {k: 0 for k in ks}
    
    for result in positive_results:
        qid = result["question_id"]
        gold = qid_to_gold[qid]
        gold_evidence = gold.get("gold_evidence")
        
        if not gold_evidence:
            continue
        
        # 检查前 K 个检索结果
        retrieval_results = result.get("tracing", {}).get("retrieval_results", [])
        
        for k in ks:
            for i in range(min(k, len(retrieval_results))):
                doc = retrieval_results[i]
                if match_gold_evidence(doc.get("text", ""), gold_evidence):
                    hit_counts[k] += 1
                    break
    
    # 计算比率
    total = len(positive_results)
    return {f"hit@{k}": hit_counts[k] / total if total > 0 else 0.0 for k in ks}


def compute_mrr(results: List[Dict], golden_questions: List[Dict]) -> float:
    """计算 MRR（Mean Reciprocal Rank）指标"""
    # 构建问题ID映射
    qid_to_gold = {q["id"]: q for q in golden_questions}
    
    # 过滤正例
    positive_results = [
        r for r in results 
        if r["question_id"] in qid_to_gold and qid_to_gold[r["question_id"]].get("source") != "negative"
    ]
    
    if not positive_results:
        return 0.0
    
    reciprocal_ranks = []
    
    for result in positive_results:
        qid = result["question_id"]
        gold = qid_to_gold[qid]
        gold_evidence = gold.get("gold_evidence")
        
        if not gold_evidence:
            continue
        
        # 获取检索结果
        retrieval_results = result.get("tracing", {}).get("retrieval_results", [])
        
        # 找到第一个命中的排名
        first_rank = None
        for i, doc in enumerate(retrieval_results):
            if match_gold_evidence(doc.get("text", ""), gold_evidence):
                first_rank = i + 1
                break
        
        if first_rank is not None:
            reciprocal_ranks.append(1.0 / first_rank)
    
    return sum(reciprocal_ranks) / len(reciprocal_ranks) if reciprocal_ranks else 0.0


def compute_key_fact_coverage(results: List[Dict], golden_questions: List[Dict]) -> float:
    """计算关键事实覆盖率"""
    # 构建问题ID映射
    qid_to_gold = {q["id"]: q for q in golden_questions}
    
    # 过滤正例
    positive_results = [
        r for r in results 
        if r["question_id"] in qid_to_gold and qid_to_gold[r["question_id"]].get("source") != "negative"
    ]
    
    if not positive_results:
        return 0.0
    
    coverages = []
    
    for result in positive_results:
        qid = result["question_id"]
        gold = qid_to_gold[qid]
        key_facts = gold.get("key_facts", [])
        
        if not key_facts:
            continue
        
        # 标准化答案
        answer = normalize_text(result.get("answer", ""))
        
        # 计算覆盖
        covered_count = 0
        for fact in key_facts:
            fact_norm = normalize_text(fact)
            if fact_norm in answer:
                covered_count += 1
        
        coverages.append(covered_count / len(key_facts))
    
    return sum(coverages) / len(coverages) if coverages else 0.0


def compute_refusal_rate(negative_results: List[Dict]) -> float:
    """计算拒答率"""
    if not negative_results:
        return 0.0
    
    refusal_statuses = ["no_reliable_answer", "needs_clarification", "sku_ambiguous"]
    
    refusal_count = sum(
        1 for r in negative_results 
        if r.get("status") in refusal_statuses
    )
    
    return refusal_count / len(negative_results)


def compute_false_answer_rate(negative_results: List[Dict]) -> float:
    """计算误答率"""
    if not negative_results:
        return 0.0
    
    refusal_statuses = ["no_reliable_answer", "needs_clarification", "sku_ambiguous"]
    
    false_count = sum(
        1 for r in negative_results 
        if r.get("status") not in refusal_statuses
    )
    
    return false_count / len(negative_results)


def compute_faithfulness(
    results: List[Dict],
    golden_questions: List[Dict],
    judge
) -> Dict:
    """计算忠实度"""
    # 构建问题ID映射
    qid_to_gold = {q["id"]: q for q in golden_questions}
    
    total_statements = 0
    supported_statements = 0
    
    for result in results:
        qid = result["question_id"]
        q = qid_to_gold.get(qid)
        
        if not q or q.get("source") == "negative":
            continue
        
        answer = result.get("answer", "")
        citations = result.get("tracing", {}).get("citations", [])
        
        # 提取陈述（按句分割）
        sentences = re.split(r'[。！？]', answer)
        
        for sent in sentences:
            sent = sent.strip()
            if not sent:
                continue
            
            # 检查是否有引用
            citation_pattern = r'\[C(\d+)\]'
            cited_cids = re.findall(citation_pattern, sent)
            
            if not cited_cids:
                continue
            
            # 检查引用是否在证据集中
            for cid in cited_cids:
                try:
                    cid_int = int(cid)
                    if 1 <= cid_int <= len(citations):
                        evidence_text = citations[cid_int - 1].get("text", "")
                        
                        # 判断是否支持
                        if judge.is_statement_supported(sent, evidence_text):
                            supported_statements += 1
                        
                        total_statements += 1
                except (ValueError, IndexError):
                    continue
    
    faithfulness = supported_statements / total_statements if total_statements > 0 else 0.0
    
    return {
        "supported_count": supported_statements,
        "total_count": total_statements,
        "faithfulness": faithfulness
    }


def bootstrap_confidence_interval(
    data: List[float],
    n_iterations: int = 1000,
    confidence_level: float = 0.95
) -> tuple:
    """计算置信区间"""
    point_estimate = sum(data) / len(data) if data else 0.0
    
    if len(data) < 2:
        return point_estimate, point_estimate, point_estimate
    
    # 重采样
    bootstrap_means = []
    for _ in range(n_iterations):
        sampled = [data[i] for i in range(len(data)) 
                   if random.random() < 1.0]  # 简化版
        if sampled:
            bootstrap_means.append(sum(sampled) / len(sampled))
    
    if not bootstrap_means:
        return point_estimate, point_estimate, point_estimate
    
    # 计算置信区间
    alpha = 1 - confidence_level
    sorted_means = sorted(bootstrap_means)
    lower_idx = int(len(sorted_means) * alpha / 2)
    upper_idx = int(len(sorted_means) * (1 - alpha / 2)) - 1
    
    lower = sorted_means[lower_idx] if lower_idx < len(sorted_means) else sorted_means[0]
    upper = sorted_means[upper_idx] if upper_idx < len(sorted_means) else sorted_means[-1]
    
    return point_estimate, lower, upper
