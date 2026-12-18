"""价格口径与安装口径抽取（任务 3.5，需求 3.5）。

价格口径取值：含税、不含税、未说明。
安装口径取值：含安装、仅配件、未说明。

判断规则：
- 否定模式先于肯定模式判断。只要文字中出现否定模式，就直接取否定结果。
  例如"不含税"、"excluding tax"、"not including tax"都不会被识别为"含税"，
  "不含安装"不会被识别为"含安装"。
- "仅配件"与"安装另计"都表示不含安装，因此归入安装口径的否定组，结果为"仅配件"。
- 找不到口径时结果为"未说明"。
- 价格口径与安装口径互相独立。同一段文字可以同时得到两类口径。
- 中文规则：匹配前去掉所有空白，使"不 含税"与"不含税"得到相同结果。
- 英文规则：大小写不敏感，按词边界匹配（"ex taxi"不算"ex tax"）。英文规则在保留空格的原文上匹配，
  以便识别"before tax"这类词组。
- 英文"installed"与"fitted"单独出现时多为动词或车型描述（如"I installed"、"fitted with 4.0L"），
  因此只在价格语境中计为含安装（如"fully installed"、"$1,200 installed"、"installed price"）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

PriceScope = Literal["含税", "不含税", "未说明"]
InstallScope = Literal["含安装", "仅配件", "未说明"]

PRICE_TAX_INCLUDED: PriceScope = "含税"
PRICE_TAX_EXCLUDED: PriceScope = "不含税"
INSTALL_WITH: InstallScope = "含安装"
INSTALL_PARTS_ONLY: InstallScope = "仅配件"
SCOPE_UNSPECIFIED = "未说明"

_WHITESPACE = re.compile(r"\s+")

# ---- 中文规则（匹配前去掉所有空白） ----

# 价格口径：否定模式（不含税、未含税、不含增值税、除税、税前）。
_PRICE_NEGATIVE = re.compile(r"(?:不|未|非|无)(?:包括|包含|包|含)(?:增值)?税|除税|税前")
# 价格口径：肯定模式（含税、包含增值税）。
_PRICE_POSITIVE = re.compile(r"(?:包含|包|含)(?:增值)?税")

# 安装口径：否定模式（不含安装、安装费另计、另加安装、仅配件）。
_INSTALL_NEGATIVE = re.compile(
    r"(?:不|未|非|无)(?:包括|包含|包|含)安装"
    r"|安装(?:费)?(?:不含|不包含|未含|另计|另收|另付|另加|需另)"
    r"|另(?:加|收|计|付)安装"
    r"|仅(?:限|含|供|售)?配件"
    r"|只(?:含|售|供)?配件"
)
# 安装口径：肯定模式（含安装、包安装、安装费已含）。
_INSTALL_POSITIVE = re.compile(r"(?:包含|包括|包|含)安装|安装(?:费)?(?:已含|已包含|已包括)")

# ---- 英文规则（大小写不敏感，前后不能紧邻字母，在原文上匹配） ----

_EN_LEFT = r"(?<![A-Za-z])"
_EN_RIGHT = r"(?![A-Za-z])"


def _english(alternatives: str) -> re.Pattern[str]:
    return re.compile(f"{_EN_LEFT}(?:{alternatives}){_EN_RIGHT}", re.IGNORECASE)


# 价格口径：否定模式。
_EN_PRICE_NEGATIVE = _english(
    r"before\s+tax(?:es)?"
    r"|excluding\s+tax(?:es)?"
    r"|excl\.?\s+tax(?:es)?"
    r"|ex[\s-]tax(?:es)?"
    r"|plus\s+(?:tax(?:es)?|GST|VAT)"
    r"|exclusive\s+of\s+tax(?:es)?"
    # 以下三条不在需求列表内。"not including tax"若只靠肯定模式，会被误判为含税。
    r"|not\s+including\s+tax(?:es)?"
    r"|tax(?:es)?\s+(?:not\s+included|excluded)"
)
# 价格口径：肯定模式。
_EN_PRICE_POSITIVE = _english(
    r"including\s+tax(?:es)?"
    r"|incl\.?\s+tax(?:es)?"
    r"|tax(?:es)?\s+(?:included|inclusive)"
    r"|inclusive\s+of\s+tax(?:es)?"
)

# 安装口径：否定模式（仅配件，或安装另计）。
_EN_INSTALL_NEGATIVE = _english(
    r"parts[\s-]+only"
    r"|no\s+installation"
    r"|not\s+installed"
    r"|installation\s+not\s+included"
    r"|excluding\s+installation"
    r"|installation\s+(?:extra|additional|sold\s+separately)"
    r"|plus\s+installation"
)
# 安装口径：肯定模式（含安装）。
# "with installation"后接"instructions"等说明文字时，只是指安装说明书，不计为含安装。
# "installed"、"fitted"只在价格语境中计入。它们后面紧跟介词（如"installed on 1980 model"、
# "fitted with 4.0L"）时是在描述车辆或部件，不计入。
_NOT_FOLLOWED_BY_PREPOSITION = r"(?!\s+(?:on|to|in|at|for|with|by|into|onto|from)(?![A-Za-z]))"
_EN_INSTALL_POSITIVE = _english(
    r"installation\s+included(?:\s+in\s+(?:the\s+)?price)?"
    r"|professional(?:ly)?\s+installation\s+included"
    r"|with\s+installation(?!\s+(?:instructions?|guides?|manuals?|procedures?|steps?|videos?|tips?|details?))"
    rf"|(?:fully|professionally)\s+installed{_NOT_FOLLOWED_BY_PREPOSITION}"
    r"|installed\s+(?:price|pricing|cost|rate)"
    rf"|\$\s?\d[\d,]*(?:\.\d+)?\s+installed{_NOT_FOLLOWED_BY_PREPOSITION}"
    rf"|(?:fully|professionally)\s+fitted{_NOT_FOLLOWED_BY_PREPOSITION}"
    r"|supplied\s+and\s+fitted"
    r"|fitted\s+(?:price|pricing|cost|rate)"
    rf"|\$\s?\d[\d,]*(?:\.\d+)?\s+fitted{_NOT_FOLLOWED_BY_PREPOSITION}"
)


@dataclass(frozen=True)
class ScopeFacts:
    """同一段文字中抽取出的两类口径。"""

    price_scope: PriceScope
    install_scope: InstallScope


def _normalize(text: str) -> str:
    return _WHITESPACE.sub("", text)


def extract_price_scope(text: str) -> PriceScope:
    """返回价格口径：否定模式命中则为"不含税"，否则肯定模式命中为"含税"，都没有则为"未说明"。"""
    normalized = _normalize(text)
    if _PRICE_NEGATIVE.search(normalized) or _EN_PRICE_NEGATIVE.search(text):
        return PRICE_TAX_EXCLUDED
    if _PRICE_POSITIVE.search(normalized) or _EN_PRICE_POSITIVE.search(text):
        return PRICE_TAX_INCLUDED
    return SCOPE_UNSPECIFIED


def extract_install_scope(text: str) -> InstallScope:
    """返回安装口径：否定模式命中则为"仅配件"，否则肯定模式命中为"含安装"，都没有则为"未说明"。"""
    normalized = _normalize(text)
    if _INSTALL_NEGATIVE.search(normalized) or _EN_INSTALL_NEGATIVE.search(text):
        return INSTALL_PARTS_ONLY
    if _INSTALL_POSITIVE.search(normalized) or _EN_INSTALL_POSITIVE.search(text):
        return INSTALL_WITH
    return SCOPE_UNSPECIFIED


def extract_scopes(text: str) -> ScopeFacts:
    """同时返回价格口径与安装口径。"""
    return ScopeFacts(
        price_scope=extract_price_scope(text),
        install_scope=extract_install_scope(text),
    )
