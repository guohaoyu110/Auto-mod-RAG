#!/usr/bin/env python3
"""统计工具：置信区间计算"""

import numpy as np
from typing import List, Tuple, Callable
import random


def bootstrap_ci(
    data: List[float],
    n_iterations: int = 1000,
    confidence_level: float = 0.95
) -> Tuple[float, float, float]:
    """计算指标的 95% 置信区间"""
    if not data:
        return 0.0, 0.0, 0.0
    
    point_estimate = np.mean(data)
    
    if len(data) < 2:
        return point_estimate, point_estimate, point_estimate
    
    # 重采样
    bootstrap_means = []
    for _ in range(n_iterations):
        sampled = np.random.choice(data, size=len(data), replace=True)
        bootstrap_means.append(np.mean(sampled))
    
    # 计算置信区间
    alpha = 1 - confidence_level
    lower = np.percentile(bootstrap_means, alpha / 2 * 100)
    upper = np.percentile(bootstrap_means, (1 - alpha / 2) * 100)
    
    return point_estimate, lower, upper


def bootstrap_ci_for_metric(
    metric_fn: Callable,
    results: List[Dict],
    golden_questions: List[Dict],
    n_iterations: int = 1000
) -> Tuple[float, float, float]:
    """对任意指标函数计算置信区间"""
    question_ids = [q["id"] for q in golden_questions]
    
    if not question_ids:
        return 0.0, 0.0, 0.0
    
    bootstrap_metrics = []
    for _ in range(n_iterations):
        sampled_ids = np.random.choice(question_ids, size=len(question_ids), replace=True)
        
        sampled_results = [r for r in results if r["question_id"] in sampled_ids]
        sampled_questions = [q for q in golden_questions if q["id"] in sampled_ids]
        
        if sampled_results and sampled_questions:
            metric = metric_fn(sampled_results, sampled_questions)
            bootstrap_metrics.append(metric)
    
    if not bootstrap_metrics:
        return 0.0, 0.0, 0.0
    
    point_estimate = metric_fn(results, golden_questions)
    lower = np.percentile(bootstrap_metrics, 2.5)
    upper = np.percentile(bootstrap_metrics, 97.5)
    
    return point_estimate, lower, upper


def pairwise_diff_ci(
    metric_fn: Callable,
    results_a: List[Dict],
    results_b: List[Dict],
    golden_questions: List[Dict],
    n_iterations: int = 1000
) -> Tuple[float, float, float]:
    """计算两组配置配对差值的置信区间"""
    question_ids = [q["id"] for q in golden_questions]
    
    if not question_ids:
        return 0.0, 0.0, 0.0
    
    paired_diffs = []
    for _ in range(n_iterations):
        sampled_ids = np.random.choice(question_ids, size=len(question_ids), replace=True)
        sampled_questions = [q for q in golden_questions if q["id"] in sampled_ids]
        
        metric_a = metric_fn(
            [r for r in results_a if r["question_id"] in sampled_ids],
            sampled_questions
        )
        metric_b = metric_fn(
            [r for r in results_b if r["question_id"] in sampled_ids],
            sampled_questions
        )
        
        paired_diffs.append(metric_a - metric_b)
    
    if not paired_diffs:
        return 0.0, 0.0, 0.0
    
    point_estimate = metric_fn(results_a, golden_questions) - metric_fn(results_b, golden_questions)
    lower = np.percentile(paired_diffs, 2.5)
    upper = np.percentile(paired_diffs, 97.5)
    
    return point_estimate, lower, upper
