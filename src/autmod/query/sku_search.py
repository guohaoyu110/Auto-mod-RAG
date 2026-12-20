"""SKU 查询（任务 6.2，需求 6.3, 6.4, 6.5）。

实现 SKU 查询功能：
- 标准化后查询目录
- 命中多条时返回候选列表，不生成价格或适配结论
- 没有命中时说明未找到
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from autmod.ingest.normalize import normalize_text


class SKUSearch:
    """SKU 查询器。
    
    Attributes:
        sku_catalog: SKU 目录字典，key 为标准化后的 SKU，value 为原始 SKU 列表。
    """
    
    def __init__(self, sku_catalog: dict[str, list[str]]):
        """初始化 SKU 查询器。
        
        Args:
            sku_catalog: SKU 目录字典。
        """
        self.sku_catalog = sku_catalog
    
    def search_sku(self, sku_text: str) -> list[str]:
        """搜索 SKU。
        
        Args:
            sku_text: 用户输入的 SKU 文本。
            
        Returns:
            匹配的 SKU 列表（原始写法）。空列表表示未找到。
        """
        if not sku_text:
            return []
        
        # 标准化用户输入
        normalized = normalize_text(sku_text).upper()
        # 移除空格、横杠、下划线
        normalized = normalized.replace(' ', '').replace('-', '').replace('_', '')
        
        # 查询目录
        if normalized in self.sku_catalog:
            return self.sku_catalog[normalized]
        
        return []
    
    def search_sku_candidates(self, text: str) -> list[tuple[str, list[str]]]:
        """在文本中搜索可能的 SKU。
        
        Args:
            text: 输入文本。
            
        Returns:
            列表，每个元素是 (matched_sku, original_skus) 元组。
        """
        # 简单实现：按 SKU 前缀匹配
        # 更复杂的实现可以使用最长匹配
        results = []
        
        for normalized, originals in self.sku_catalog.items():
            if normalized in text.upper().replace(' ', '').replace('-', '').replace('_', ''):
                results.append((originals[0], originals))
        
        return results


def load_sku_catalog() -> dict[str, list[str]]:
    """加载 SKU 目录（从配置文件）。
    
    Returns:
        SKU 目录字典。
    """
    # TODO: 从配置文件加载 SKU 目录
    # 目前使用空目录作为演示
    return {}


def create_sku_search() -> SKUSearch:
    """创建 SKU 查询器。
    
    Returns:
        SKUSearch 实例。
    """
    catalog = load_sku_catalog()
    return SKUSearch(catalog)


# 测试
if __name__ == "__main__":
    # 简单测试
    test_catalog = {
        "ABC123": ["ABC-123", "abc 123", "ABC_123"],
        "XYZ789": ["XYZ-789"],
    }
    
    search = SKUSearch(test_catalog)
    
    test_queries = [
        "ABC-123",
        "abc 123",
        "ABC_123",
        "xyz789",
        "INVALID",
        "",
    ]
    
    for query in test_queries:
        results = search.search_sku(query)
        print(f"Query: '{query}' -> {results}")
