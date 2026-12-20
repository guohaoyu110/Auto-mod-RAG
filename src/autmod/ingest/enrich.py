"""知识块元数据补全（任务 20.1，需求 3.3 到 3.6）。

在切块之后、向量化之前调用。把已有的抽取规则接到知识块上：

- SKU 编码：``KnownSkuRecognizer``，写入标准化写法（去分隔符、大写）；
- 年款区间与配置：``extract_model_years`` 与 ``extract_configurations``；
- 价格口径与安装口径：只对含价格的块填写，其余保持“未说明”；
- 生效日期：只取块内带生效标记的日期，不从文档其他位置继承，避免把“发布日期”当成某条价格的生效日期。
  找不到日期的块标记 ``unversioned=True``（需求 3.4）。

表格块的处理（重要）：一个表格块包含最多 ``table_rows_per_chunk`` 行，各行的口径、日期和年款可以不同
（例如同一张报价单里既有含税价也有不含税价，同一 SKU 有两个生效日期）。所以：

- 块级的价格口径、安装口径、生效日期，只有在“含价格的各行取值一致”时才写入；不一致时留空（“未说明”），
  表示本块内口径不统一，不能当作整体口径使用；
- 块级的年款、配置是各行的并集，只供粗过滤，不能用来判断某一行是否适配；
- 需要逐行判断时调用 ``row_facts``，查询阶段用它给出每一行自己的口径、日期、年款和 SKU。

本模块不修改 ``build_chunks``。向量缓存键只含 ``chunk_id`` 与文本，所以补全元数据不会让已有向量失效。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Literal

from autmod.ingest.chunk import KnowledgeChunk
from autmod.ingest.effective_date import extract_effective_date
from autmod.ingest.scope import (
    INSTALL_PARTS_ONLY,
    INSTALL_WITH,
    PRICE_TAX_EXCLUDED,
    PRICE_TAX_INCLUDED,
    extract_scopes,
)
from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.ingest.year_config import extract_configurations, extract_model_years

# 含价格的块才有价格口径与安装口径可言。
PRICE_PATTERN = re.compile(r"\$\s?\d|Price|价格|¥|￥|\d\s?元|售价|报价")

_PRICE_SCOPE_CODES = {PRICE_TAX_INCLUDED: "tax_included", PRICE_TAX_EXCLUDED: "tax_excluded"}
_INSTALL_SCOPE_CODES = {INSTALL_WITH: "with_installation", INSTALL_PARTS_ONLY: "parts_only"}
_TABLE_HEADER_PREFIX = "表头："

PriceScopeCode = Literal["tax_included", "tax_excluded", "unspecified"]
InstallScopeCode = Literal["with_installation", "parts_only", "unspecified"]


def has_price(text: str) -> bool:
    return bool(PRICE_PATTERN.search(text))


@dataclass(frozen=True)
class RowFacts:
    """一行文字（表格行或整个非表格块）的元数据。"""

    text: str
    skus: tuple[str, ...]
    model_years: tuple[dict[str, int | None], ...]
    configurations: tuple[str, ...]
    price_scope: PriceScopeCode
    install_scope: InstallScopeCode
    effective_date: str | None
    has_price: bool


def table_rows(text: str) -> list[str]:
    """表格块的数据行（去掉“表头：”行）。"""
    return [line for line in text.splitlines() if line.strip() and not line.startswith(_TABLE_HEADER_PREFIX)]


def row_facts(
    text: str,
    *,
    segment_type: str,
    sku_recognizer: KnownSkuRecognizer | None,
    vehicle_check: Callable[[str], bool] | None,
) -> RowFacts:
    """抽取一段文字的元数据。表格块请先用 ``table_rows`` 拆行再逐行调用。"""
    skus: tuple[str, ...] = ()
    if sku_recognizer is not None:
        skus = tuple(dict.fromkeys(normalized for _raw, normalized in sku_recognizer.find(text)))

    years = extract_model_years(text, vehicle_check=vehicle_check, segment_type=segment_type)
    model_years = tuple({"start": yr.start, "end": yr.end} for yr in years.model_years)
    configs = tuple(extract_configurations(text).configurations)

    priced = has_price(text)
    price_scope: PriceScopeCode = "unspecified"
    install_scope: InstallScopeCode = "unspecified"
    if priced:
        scopes = extract_scopes(text)
        price_scope = _PRICE_SCOPE_CODES.get(scopes.price_scope, "unspecified")  # type: ignore[assignment]
        install_scope = _INSTALL_SCOPE_CODES.get(scopes.install_scope, "unspecified")  # type: ignore[assignment]

    effective = extract_effective_date(text)
    return RowFacts(
        text=text,
        skus=skus,
        model_years=model_years,
        configurations=configs,
        price_scope=price_scope,
        install_scope=install_scope,
        effective_date=str(effective.effective_date) if effective.effective_date else None,
        has_price=priced,
    )


def _agreed(values: list) -> object | None:
    """所有值相同则返回该值；有分歧或为空返回 None。"""
    unique = set(map(str, values))
    return values[0] if len(unique) == 1 else None


def enrich_chunk(
    chunk: KnowledgeChunk,
    *,
    sku_recognizer: KnownSkuRecognizer | None,
    vehicle_check: Callable[[str], bool] | None,
) -> KnowledgeChunk:
    """返回补全元数据后的新知识块；原块不变。"""
    is_table = chunk.kind == "table_group"
    pieces = table_rows(chunk.text) if is_table else [chunk.text]
    if not pieces:
        pieces = [chunk.text]
    facts = [row_facts(p, segment_type=chunk.segment_type, sku_recognizer=sku_recognizer, vehicle_check=vehicle_check) for p in pieces]

    skus = tuple(dict.fromkeys(s for f in facts for s in f.skus))
    years: list[dict[str, int | None]] = []
    for f in facts:
        for yr in f.model_years:
            if yr not in years:
                years.append(yr)
    configs = tuple(dict.fromkeys(c for f in facts for c in f.configurations))

    # 口径与日期：只看含价格的行；各行取值一致才写块级值，有分歧就留空（表示本块内口径不统一）。
    priced = [f for f in facts if f.has_price]
    price_scope: PriceScopeCode = "unspecified"
    install_scope: InstallScopeCode = "unspecified"
    if priced:
        price_scope = _agreed([f.price_scope for f in priced]) or "unspecified"  # type: ignore[assignment]
        install_scope = _agreed([f.install_scope for f in priced]) or "unspecified"  # type: ignore[assignment]

    dated_rows = priced if priced else facts
    row_dates = [f.effective_date for f in dated_rows]
    effective_date = _agreed(row_dates)
    if effective_date is not None and not isinstance(effective_date, str):
        effective_date = None
    # “版本未知”只表示这些行都没有日期。各行日期不同（块级日期留空）时每行都有日期，不是版本未知。
    unversioned = all(d is None for d in row_dates)

    return replace(
        chunk,
        sku_codes=skus,
        model_years=tuple(years),
        configurations=configs,
        price_scope=price_scope,
        install_scope=install_scope,
        effective_date=effective_date,
        unversioned=unversioned,
    )


def enrich_chunks(
    chunks: Iterable[KnowledgeChunk],
    *,
    sku_recognizer: KnownSkuRecognizer | None,
    vehicle_check: Callable[[str], bool] | None,
) -> list[KnowledgeChunk]:
    return [enrich_chunk(c, sku_recognizer=sku_recognizer, vehicle_check=vehicle_check) for c in chunks]
