"""知识类别规则（任务 3.1，需求 3.1）。

知识块的离线分类与问题的在线分类共用本模块，接口为纯函数风格。

规则来自 config/category_rules.yaml：

    categories:
      - name: 车型适配
        keywords: [适配, 能不能装]

判定方式：
- 文本与关键词都先经 normalize_text（全角 ASCII 转半角、空白合并），再忽略大小写比较。
- 以 ASCII 字母或数字开头的关键词（如英文）必须出现在单词开头，即它前面的字符不是 ASCII 字母或数字。
  关键词本身可以是单词的前缀：install 命中 installation，但 stall 不命中 install，fits 不命中 benefits。
  其他关键词（如中文）按子串匹配。
- 类别得分为该类别下命中的不同关键词个数。同一关键词在文本中出现多次只计一次。
- 得分最高的类别胜出。同分时，配置文件中靠前的类别胜出。
- 所有类别得分都为 0 时返回 UNCATEGORIZED（"未分类"）。

配置文件必须且只能包含 KNOWLEDGE_CATEGORIES 中的五个类别，每个类别至少有一个关键词。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from autmod.config import ConfigError
from autmod.ingest.normalize import normalize_text

UNCATEGORIZED = "未分类"

# 需求文档术语表中的五个知识类别。
KNOWLEDGE_CATEGORIES: tuple[str, ...] = ("车型适配", "SKU 查询", "报价规则", "安装指导", "故障排查")


@dataclass(frozen=True)
class CategoryRule:
    name: str
    # 已经过 _match_key 处理（标准化并转小写），且去除了重复项，保持配置中的先后顺序。
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class CategoryRules:
    # 顺序与配置文件一致。同分时按这里的顺序决定胜出者。
    rules: tuple[CategoryRule, ...]


def _match_key(text: str) -> str:
    """用于匹配的统一写法：全角转半角、空白合并，再忽略大小写。"""
    return normalize_text(text).casefold()


def parse_category_rules(data: Any, file_name: str = "category_rules.yaml") -> CategoryRules:
    """把已解析的 YAML 数据转为 CategoryRules。

    file_name 只用于错误信息。错误信息不回显关键词内容。
    """
    if not isinstance(data, Mapping) or "categories" not in data:
        raise ConfigError(f"配置文件 {file_name} 缺少必需字段 categories")
    items = data["categories"]
    if not isinstance(items, list) or not items:
        raise ConfigError(f"配置文件 {file_name} 字段 categories 应为非空列表")

    rules: list[CategoryRule] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        where = f"categories[{index}]"
        if not isinstance(item, Mapping):
            raise ConfigError(f"配置文件 {file_name} 字段 {where} 应为映射")

        raw_name = item.get("name")
        if not isinstance(raw_name, str) or not normalize_text(raw_name):
            raise ConfigError(f"配置文件 {file_name} 字段 {where}.name 应为非空字符串")
        name = normalize_text(raw_name)
        if name == UNCATEGORIZED:
            raise ConfigError(f"配置文件 {file_name} 字段 {where}.name 不能是“{UNCATEGORIZED}”，未分类由代码返回")
        if name not in KNOWLEDGE_CATEGORIES:
            raise ConfigError(f"配置文件 {file_name} 字段 {where}.name 不在五个知识类别之内")
        if name in seen:
            raise ConfigError(f"配置文件 {file_name} 字段 {where}.name 重复")
        seen.add(name)

        raw_keywords = item.get("keywords")
        if not isinstance(raw_keywords, list) or not raw_keywords:
            raise ConfigError(f"配置文件 {file_name} 字段 {where}.keywords 应为非空列表")
        keywords: list[str] = []
        for keyword_index, keyword in enumerate(raw_keywords):
            if not isinstance(keyword, str) or not normalize_text(keyword):
                raise ConfigError(f"配置文件 {file_name} 字段 {where}.keywords[{keyword_index}] 应为非空字符串")
            key = _match_key(keyword)
            if key not in keywords:
                keywords.append(key)
        rules.append(CategoryRule(name=name, keywords=tuple(keywords)))

    missing = [category for category in KNOWLEDGE_CATEGORIES if category not in seen]
    if missing:
        raise ConfigError(f"配置文件 {file_name} 缺少知识类别：{'、'.join(missing)}")
    return CategoryRules(rules=tuple(rules))


def load_category_rules(path: Path | str) -> CategoryRules:
    """读取 category_rules.yaml（UTF-8）。文件缺失或格式不合法时抛出 ConfigError。"""
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"配置文件不存在：{p}")
    try:
        with p.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError:
        raise ConfigError(f"配置文件 {p.name} 解析失败") from None
    return parse_category_rules(data, p.name)


@lru_cache(maxsize=None)
def _word_start_pattern(keyword: str) -> re.Pattern[str]:
    # 前面不能紧邻 ASCII 字母或数字。关键词已经是小写，文本也已转为小写。
    return re.compile(r"(?<![0-9a-z])" + re.escape(keyword))


def _keyword_hit(haystack: str, keyword: str) -> bool:
    """以 ASCII 字母或数字开头的关键词必须在单词开头处命中；其他关键词按子串匹配。"""
    if keyword[:1].isascii() and keyword[:1].isalnum():
        return _word_start_pattern(keyword).search(haystack) is not None
    return keyword in haystack


def category_scores(text: str, rules: CategoryRules) -> dict[str, int]:
    """返回每个类别的得分（命中的不同关键词个数）。字典顺序与配置顺序一致。"""
    haystack = _match_key(text)
    return {
        rule.name: sum(1 for keyword in rule.keywords if _keyword_hit(haystack, keyword)) for rule in rules.rules
    }


def classify_category(text: str, rules: CategoryRules) -> str:
    """返回文本的知识类别。得分最高者胜出，同分取配置中靠前者，全部为 0 时返回 UNCATEGORIZED。"""
    best_name = UNCATEGORIZED
    best_score = 0
    # category_scores 的字典顺序即配置顺序；只有严格大于时才替换，因此同分保留靠前者。
    for name, score in category_scores(text, rules).items():
        if score > best_score:
            best_name, best_score = name, score
    return best_name
