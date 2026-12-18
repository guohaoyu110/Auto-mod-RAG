"""文本与 SKU 编码的标准化（任务 2.8，需求 2.2、2.3）。

规则：
- normalize_text：全角 ASCII（U+FF01 到 U+FF5E）转半角，全角空格 U+3000 转普通空格，连续空白合并为
  一个空格，去掉首尾空白。不做大小写变换。
- 中文场景常用的全角标点（见 _KEPT_FULLWIDTH_PUNCTUATION）位于上述范围内，但保持原样，不转半角。
- normalize_sku：先做 normalize_text，再去掉空格、横杠、下划线，字母转大写。其他字符原样保留。
- normalize_segment：返回新的 Segment，text 为 normalize_text(text)，raw_text 不变。只读取片段当前的
  text，不回到 raw_text 或原始页面取值，因此清洗（任务 2.7）删除的行不会重新出现。
- find_sku_candidates：通用匹配字母数字段加可选的 - _ 空格分隔，返回 (原始写法, 标准化结果)。
  不使用前缀规则，前缀规则属于任务 3.3。
- attach_sku_metadata：从片段当前的 text 提取 SKU，返回 {"sku_codes": [...], "sku_raw": [...]}，
  两个列表按位置一一对应。同样不读取 raw_text。

两个文字字段的用途：
- text：下游使用的文字。抽取、切块、检索都只读 text。清洗会删除其中的行，标准化把它替换为规范写法。
  表格行的 text 为“表头：值”形式（如 "型号：BRK-1234A；价格：1280"），表头键名保留在其中。
- raw_text：原始记录，用于溯源和调试。任何步骤都不修改它，也不从它重建 text。表格行的 raw_text 是
  解析器输出的单元格原文（如 "BRK-1234A | 1280"），不含表头键名，不能作为标准化后文字的来源。
- row_headers：表头到单元格值的映射，与 text 中的键值对应。标准化不改写 row_headers。

调用顺序：解析 → 清洗（remove_repeated_lines）→ attach_sku_metadata → normalize_segment。
SKU 的原始写法取自清洗后、标准化前的 text，因此保留全角等原始写法。
"""
from __future__ import annotations

import dataclasses
import re

from autmod.ingest.segment import Segment

# 全角 ASCII 范围内、但在中文文本中作为标点使用的字符，保持原样：
# ！ （ ） ， ： ； ？ ～ 分别是 U+FF01、U+FF08、U+FF09、U+FF0C、U+FF1A、U+FF1B、U+FF1F、U+FF5E。
_KEPT_FULLWIDTH_PUNCTUATION = frozenset("\uff01\uff08\uff09\uff0c\uff1a\uff1b\uff1f\uff5e")

_FULLWIDTH_TABLE: dict[int, int] = {
    cp: cp - 0xFEE0 for cp in range(0xFF01, 0xFF5F) if chr(cp) not in _KEPT_FULLWIDTH_PUNCTUATION
}
_FULLWIDTH_TABLE[0x3000] = 0x20  # 全角空格转普通空格

_WHITESPACE_RUN = re.compile(r"\s+")
_SKU_SEPARATORS_TO_DROP = str.maketrans("", "", " -_")

# 字母数字（含全角字母数字）段，段与段之间可以有一个 - _ 空格或全角等价字符作为分隔。
_ALNUM = r"[A-Za-z0-9\uff10-\uff19\uff21-\uff3a\uff41-\uff5a]"
_SEP = r"[-_ \u3000\uff0d\uff3f]"
_SKU_CANDIDATE = re.compile(rf"{_ALNUM}+(?:{_SEP}?{_ALNUM}+)*")


def normalize_text(s: str) -> str:
    """全角 ASCII 转半角，全角空格转空格，连续空白合并为一个空格，去掉首尾空白。"""
    converted = s.translate(_FULLWIDTH_TABLE)
    return _WHITESPACE_RUN.sub(" ", converted).strip()


def normalize_sku(s: str) -> str:
    """SKU 编码标准化：全角转半角，去掉空格、横杠、下划线，字母大写。"""
    return normalize_text(s).translate(_SKU_SEPARATORS_TO_DROP).upper()


def normalize_segment(segment: Segment) -> Segment:
    """返回新的 Segment，text 为 normalize_text(text)；原对象、raw_text 和 row_headers 不变。

    只作用于片段当前的 text。不回到 raw_text，因此清洗删掉的内容不会因标准化而重新出现。
    """
    return dataclasses.replace(segment, text=normalize_text(segment.text))


def _has_letter_and_digit(code: str) -> bool:
    return any("A" <= ch <= "Z" for ch in code) and any("0" <= ch <= "9" for ch in code)


def find_sku_candidates(text: str) -> list[tuple[str, str]]:
    """按出现顺序返回 (原始写法, 标准化结果)。

    只保留同时含字母和数字的候选，以排除普通数字（如价格 "3000"）。候选不做前缀判断，
    例如英文单词与型号相邻时可能被合并（"buy ZF8HP"），前缀规则留给任务 3.3 收紧。
    """
    candidates: list[tuple[str, str]] = []
    for match in _SKU_CANDIDATE.finditer(text):
        raw = match.group(0)
        code = normalize_sku(raw)
        if _has_letter_and_digit(code):
            candidates.append((raw, code))
    return candidates


def attach_sku_metadata(segment: Segment) -> dict[str, list[str]]:
    """从片段当前的 text 提取 SKU，返回元数据字典（不做持久化）。

    读取 text 而不是 raw_text，使被清洗删除的页眉页脚中的 SKU 不会出现在元数据里。
    同一 (原始写法, 编码) 组合只出现一次。两个列表按位置一一对应：sku_raw[i] 标准化后为 sku_codes[i]。
    """
    pairs: list[tuple[str, str]] = []
    for pair in find_sku_candidates(segment.text):
        if pair not in pairs:
            pairs.append(pair)
    return {
        "sku_codes": [code for _, code in pairs],
        "sku_raw": [raw for raw, _ in pairs],
    }
