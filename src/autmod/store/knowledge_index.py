"""由索引构建版本导出的两张查找表：SKU 目录和车型适配集合（任务 6.2、6.4，需求 6.4 到 6.6）。

两张表都在加载索引时从知识块算出，不单独存文件，所以始终与索引一致。

SKU 目录：标准化 SKU → 包含它的知识块下标与原始写法。需求 6.4、6.5 要求“命中多条时列候选、
没有命中时说明未找到”，这里的“目录”就是已入库的资料里出现过的 SKU。

车型适配集合：车型 → 该车型“车型适配”类资料里出现过的年款区间与配置。必须逐行归属：
一张适配表里可以同时有多个车型（块级的年款与配置是各行的并集），只有出现某车型名的那一行，
它的年款和配置才算那个车型的。否则一个车型会被别的车型的年款污染。
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from autmod.ingest.enrich import row_facts, table_rows
from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.ingest.normalize import normalize_sku

FITMENT_CATEGORY = "车型适配"


@dataclass
class SkuRecord:
    """一个标准化 SKU 在资料里出现的情况。"""

    normalized: str
    variants: list[str] = field(default_factory=list)  # 资料里出现过的原始写法，保持出现顺序
    chunk_indexes: list[int] = field(default_factory=list)


class SkuCatalog:
    def __init__(self, records: dict[str, SkuRecord]) -> None:
        self._records = records

    def __contains__(self, normalized: str) -> bool:
        return normalized in self._records

    def __len__(self) -> int:
        return len(self._records)

    def get(self, normalized: str) -> SkuRecord | None:
        return self._records.get(normalized)

    def chunk_indexes(self, normalized: str) -> list[int]:
        record = self._records.get(normalized)
        return list(record.chunk_indexes) if record else []

    def candidates(self, normalized: str) -> list[SkuRecord]:
        """标准化 SKU 在目录中的候选。

        目录以标准化写法为键。输入精确命中目录时只返回这一条：用户写的是完整编码，不应再因为
        目录里还有以它为前缀的别的商品（例如 SUS-2201 与 SUS-2201-D）而被当作歧义。
        只有精确未命中、而目录里有多个以输入为前缀的编码时，才返回这些前缀候选，让用户选择。
        """
        exact = self._records.get(normalized)
        if exact is not None:
            return [exact]
        return [r for key, r in self._records.items() if key.startswith(normalized)]


def build_sku_catalog(
    chunks: Sequence[Any],
    sku_recognizer: KnownSkuRecognizer,
) -> SkuCatalog:
    """扫描全部知识块的文字，建立 SKU 目录。表格块按行扫描，保证原始写法取自资料原文。"""
    records: dict[str, SkuRecord] = {}
    for index, chunk in enumerate(chunks):
        for raw, normalized in sku_recognizer.find(chunk.text):
            record = records.setdefault(normalized, SkuRecord(normalized))
            if raw not in record.variants:
                record.variants.append(raw)
            if index not in record.chunk_indexes:
                record.chunk_indexes.append(index)
    return SkuCatalog(records)


@dataclass(frozen=True)
class FitmentRow:
    """适配表的一行：某车型在某年款、某配置下，某个 SKU 的适配结论。"""

    vehicle: str
    year_range: tuple[int | None, int | None] | None
    configuration: str | None
    sku: str | None
    verdict: str  # 原文中的适配结论，例如“可直接安装”


def year_range_label(start: int | None, end: int | None) -> str:
    if start is not None and end is not None:
        return f"{start}-{end}款"
    if start is not None:
        return f"{start}款起"
    if end is not None:
        return f"{end}款及以前"
    return "年款不限"


_COLUMN_SPLIT = re.compile(r"[；;]")
_VERDICT_KEYS = ("适配结论", "结论")


def _row_columns(row: str) -> dict[str, str]:
    columns: dict[str, str] = {}
    for part in _COLUMN_SPLIT.split(row):
        name, sep, value = part.partition("：")
        if not sep:
            name, sep, value = part.partition(":")
        if sep and name.strip():
            columns[name.strip()] = value.strip()
    return columns


def build_fitment_rows(
    chunks: Sequence[Any],
    *,
    vehicles_in_text: Callable[[str], list[str]],
    sku_recognizer: KnownSkuRecognizer | None = None,
    vehicle_check: Callable[[str], bool] | None = None,
) -> list[FitmentRow]:
    """从带“适配结论”列的表格行里读出适配结论行。

    只有明确写了适配结论的行才会进入这张表。没有结论列的资料（例如论坛帖、参数表）不产生适配行，
    所以对这些车型不会追问年款或配置：问了也没有按年款或配置区分的结论可给。
    """
    rows: list[FitmentRow] = []
    for chunk in chunks:
        if "表头：" not in chunk.text:
            continue
        for piece in table_rows(chunk.text):
            columns = _row_columns(piece)
            verdict = next((columns[k] for k in _VERDICT_KEYS if columns.get(k)), "")
            if not verdict:
                continue
            names = vehicles_in_text(columns.get("车型", piece))
            if not names:
                continue
            facts = row_facts(
                piece,
                segment_type=getattr(chunk, "segment_type", "table_row"),
                sku_recognizer=sku_recognizer,
                vehicle_check=vehicle_check,
            )
            year = (
                (facts.model_years[0]["start"], facts.model_years[0]["end"]) if facts.model_years else None
            )
            config = facts.configurations[0] if facts.configurations else None
            sku = next(iter(facts.skus), None)
            for name in names:
                rows.append(FitmentRow(name, year, config, sku, verdict))
    return rows
