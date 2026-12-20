"""问题知识类别识别（任务 6.3，需求 6.1）。

复用任务 3.1 的知识类别规则。
"""

from __future__ import annotations

from autmod.category import classify_category, load_category_rules, UNCATEGORIZED


def classify_question_category(question: str, rules_path: str = "config/category_rules.yaml") -> str:
    """识别问题的知识类别。
    
    Args:
        question: 问题文本。
        rules_path: 类别规则配置文件路径。
        
    Returns:
        知识类别名称。未匹配到任何类别时返回"未分类"。
    """
    try:
        rules = load_category_rules(rules_path)
    except Exception:
        # 如果配置文件加载失败，使用默认规则
        rules = None
    
    if rules is None:
        return UNCATEGORIZED
    
    return classify_category(question, rules)


# 测试
if __name__ == "__main__":
    test_questions = [
        "FJ40的轮毂尺寸是多少？",  # 应该匹配"车型适配"
        "这个零件适配FJ62吗？",  # 应该匹配"车型适配"
        "安装步骤是什么？",  # 应该匹配"安装指导"
        "价格是多少？",  # 应该匹配"报价规则"
        "故障排除",  # 应该匹配"故障排查"
        "普通轿车保养",  # 应该返回"未分类"
    ]
    
    for q in test_questions:
        category = classify_question_category(q)
        print(f"Question: '{q}' -> Category: {category}")
