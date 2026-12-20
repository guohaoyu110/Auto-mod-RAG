#!/usr/bin/env python3
"""生成黄金数据集的初始样本"""

import json
import random
import yaml
import re
from pathlib import Path

from autmod.ingest.parse import parse_document


def generate_initial_questions(manifest: dict, corpus_dir: Path) -> list[dict]:
    """根据语料清单生成初始问题样本"""
    questions = []
    
    # 按主题分组文档
    theme_docs = {}
    for doc in manifest.get("documents", []):
        for theme in doc.get("themes", []):
            if theme not in theme_docs:
                theme_docs[theme] = []
            theme_docs[theme].append(doc)
    
    # 为每个主题生成初始问题
    for theme, docs in theme_docs.items():
        if not docs:
            continue
        
        # 随机选择文档
        doc = random.choice(docs)
        doc_id = doc["source_name"]
        file_path = corpus_dir / doc["file_path"]
        
        # 尝试解析文档获取内容
        content_snippet = ""
        try:
            if file_path.exists():
                segments = parse_document(file_path, doc_id)
                if segments:
                    # 取前几个段落作为内容参考
                    prose_segments = [s for s in segments if s.segment_type == "prose"]
                    if prose_segments:
                        content_snippet = prose_segments[0].text[:200]  # 取前200字符
        except Exception as e:
            print(f"解析 {file_path} 失败: {e}")
        
        # 根据主题生成不同类别的问题
        category = determine_category(theme)
        
        question = {
            "id": f"q_{theme.replace(' ', '_')}_{len(questions)+1:03d}",
            "question": f"请根据 {doc['document_name']} 说明: {content_snippet[:100]}...",
            "category": category,
            "split": "dev",
            "gold_evidence": {
                "doc_id": doc_id,
                "location": "待标注",
                "quoted_text": "待标注",
                "annotator": "待标注",
                "reviewer": "待标注"
            },
            "key_facts": ["待标注"],
            "source": "generated",
            "metadata": {
                "source_doc": doc_id,
                "source_url": doc.get("source_url", ""),
                "theme": theme
            }
        }
        questions.append(question)
    
    return questions


def determine_category(theme: str) -> str:
    """根据主题确定类别"""
    theme_lower = theme.lower()
    
    if "安装" in theme or "guide" in theme_lower:
        return "installation"
    elif "sku" in theme_lower or "零件" in theme or "部件" in theme:
        return "sku_query"
    elif "参数" in theme or "spec" in theme_lower or "规格" in theme:
        return "sku_query"
    elif "价格" in theme or "报价" in theme or "cost" in theme_lower:
        return "pricing"
    elif "故障" in theme or "问题" in theme or "troubleshoot" in theme_lower:
        return "troubleshooting"
    else:
        return "vehicle_compatibility"


def save_questions(questions: list[dict], output_path: Path):
    """保存为 JSONL"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    with open(output_path, "w", encoding="utf-8") as f:
        for q in questions:
            f.write(json.dumps(q, ensure_ascii=False) + "\n")
    
    print(f"已保存 {len(questions)} 个问题到 {output_path}")


def main():
    """主函数"""
    import argparse
    
    parser = argparse.ArgumentParser(description="生成黄金数据集初始样本")
    parser.add_argument("--output", "-o", default="eval/questions_initial.jsonl",
                       help="输出文件路径")
    parser.add_argument("--manifest", "-m", default="corpus/manifest.yaml",
                       help="语料清单路径")
    args = parser.parse_args()
    
    # 读取语料清单
    manifest_path = Path(args.manifest)
    if not manifest_path.exists():
        print(f"语料清单不存在: {manifest_path}")
        return
    
    with open(manifest_path) as f:
        manifest = yaml.safe_load(f)
    
    # 生成初始问题
    corpus_dir = manifest_path.parent / "raw"
    questions = generate_initial_questions(manifest, corpus_dir)
    
    # 保存
    output_path = Path(args.output)
    save_questions(questions, output_path)
    
    print(f"\n生成了 {len(questions)} 个初始问题")
    print("下一步：人工审核并标注黄金证据")


if __name__ == "__main__":
    main()
