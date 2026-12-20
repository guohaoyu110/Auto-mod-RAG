"""价格选择与冲突项（任务 9.1，需求 8.4、8.5）。

价格由代码确定，不让大模型自己挑：

- 从证据的表格行里读出价格行：SKU、金额、报价口径、安装口径、生效日期；
- 按 (SKU, 报价口径) 分组。同一组里有多个金额时，选生效日期最新的作为采用价；
  金额不同的其他价格列为冲突项，带上各自的引用编号；
- 日期缺失的价格排在有日期的价格之后；同一组全部没有日期时无法判断新旧，不选采用价，全部列为待核对；
- 字段为空一律写“未说明”，不推测。

SKU 取自行里的 SKU 列（SKU、Part Number、料号、编码），并用该列的完整编码分组，不用整行扫描的结果：
SKU 识别器只认到字母后缀（080-06A），而零件表里 080-06A、080-06A-U（二手）、080-06A-KIT（套件）是不同商品，
价格不同并不是冲突。备注列里提到别的 SKU（“与 BRK-1234A 一起购买时……”）也不能当成这一行的 SKU。

只处理“同一 SKU、同一报价口径、金额不同”的情形。不同口径（含税与不含税）的价格互不冲突，各自一组。
没有表格结构的证据（正文里提到的价格）不在这里处理，仍由答案生成器按证据措辞。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from autmod.ingest.enrich import row_facts, table_rows
from autmod.ingest.normalize import normalize_sku
from autmod.ingest.sku_prefix import KnownSkuRecognizer

UNSPECIFIED = "未说明"
_SCOPE_LABELS = {"tax_included": "含税", "tax_excluded": "不含税", "unspecified": UNSPECIFIED}
_INSTALL_LABELS = {"with_installation": "含安装", "parts_only": "仅配件", "unspecified": UNSPECIFIED}

# 价格列名：中文“价格(元)”“售价”，英文 Price。金额允许千分位、小数和货币符号。
_PRICE_COLUMN = re.compile(r"(?:价格|售价|报价|price)[^：:；;]*[：:]\s*([¥￥$]?\s?[\d,]+(?:\.\d+)?)", re.IGNORECASE)
_AMOUNT = re.compile(r"[\d,]+(?:\.\d+)?")
_SKU_COLUMNS = ("SKU", "Part Number", "料号", "编码", "商品编码")
_COLUMN_SPLIT = re.compile(r"[；;]")


def sku_column(row: str) -> tuple[str, str] | None:
    """读行里 SKU 列的完整编码，返回 (原始写法, 标准化编码)。没有 SKU 列、或该列为空时返回 None。

    原始写法是 SKU 列里的原文（如 080-60A），只用于显示；分组与目录比对用标准化编码。
    """
    for part in _COLUMN_SPLIT.split(row):
        name, sep, value = part.partition("：")
        if not sep:
            name, sep, value = part.partition(":")
        if sep and name.strip() in _SKU_COLUMNS and value.strip():
            raw = value.strip()
            return raw, normalize_sku(raw)
    return None


def sku_from_columns(row: str) -> str | None:
    """读行里 SKU 列的完整编码并标准化。没有 SKU 列、或该列为空时返回 None。"""
    found = sku_column(row)
    return None if found is None else found[1]


@dataclass(frozen=True)
class PriceRow:
    sku: str  # 标准化 SKU，用于分组与比对
    sku_raw: str  # SKU 列的原始写法（如 080-60A），用于显示
    amount: float
    currency: str  # “元”“$”或未说明
    price_scope: str
    install_scope: str
    effective_date: str | None
    cid: int  # 证据编号，对应答案里的 [C#]
    row_text: str


@dataclass
class PriceDecision:
    sku: str
    price_scope: str
    adopted: PriceRow | None  # None 表示无法判断新旧
    conflicts: list[PriceRow] = field(default_factory=list)

    @property
    def undecidable(self) -> bool:
        return self.adopted is None and len(self.conflicts) > 1

    @property
    def display_sku(self) -> str:
        """显示用的 SKU 原始写法（如 080-60A）。取采用价那一行的写法；无法判断新旧时取第一条行的写法。"""
        if self.adopted is not None:
            return self.adopted.sku_raw
        return self.conflicts[0].sku_raw if self.conflicts else self.sku


def parse_amount(text: str) -> tuple[float, str] | None:
    """读出行里的价格列金额和币种。找不到价格列时返回 None。"""
    m = _PRICE_COLUMN.search(text)
    if not m:
        return None
    raw = m.group(1)
    amount_match = _AMOUNT.search(raw)
    if not amount_match:
        return None
    currency = "$" if "$" in raw else ("元" if ("元" in text[: m.end() + 4] or "(元)" in text or "（元）" in text) else UNSPECIFIED)
    return float(amount_match.group(0).replace(",", "")), currency


def extract_price_rows(
    evidence: list[tuple[int, str]],
    *,
    sku_recognizer: KnownSkuRecognizer,
) -> list[PriceRow]:
    """evidence 是 (证据编号, 证据文字) 的列表。只读表格行；一行里有多个 SKU 时跳过，不替用户猜是哪个。"""
    rows: list[PriceRow] = []
    for cid, text in evidence:
        if "表头：" not in text:
            continue
        for row in table_rows(text):
            parsed = parse_amount(row)
            if parsed is None:
                continue
            found = sku_column(row)
            if found is None:
                continue
            sku_raw, sku = found
            # 口径与日期只读价格相关的列，不读备注：备注里的“与 XXX 一起购买按 1580 元含安装报价”不是这一行的口径
            facts = row_facts(_without_notes(row), segment_type="table_row", sku_recognizer=sku_recognizer, vehicle_check=None)
            amount, currency = parsed
            rows.append(
                PriceRow(
                    sku=sku,
                    sku_raw=sku_raw,
                    amount=amount,
                    currency=currency,
                    price_scope=_SCOPE_LABELS[facts.price_scope],
                    install_scope=_INSTALL_LABELS[facts.install_scope],
                    effective_date=facts.effective_date,
                    cid=cid,
                    row_text=row,
                )
            )
    return rows


_NOTE_COLUMNS = ("备注", "说明", "Note", "Notes", "Description")


def _without_notes(row: str) -> str:
    """去掉备注类列，只留结构化的列。Description 在零件表里是商品描述，同样不参与口径判断。"""
    kept = []
    for part in _COLUMN_SPLIT.split(row):
        name = part.partition("：")[0].partition(":")[0].strip()
        if name not in _NOTE_COLUMNS:
            kept.append(part)
    return "；".join(kept)


def _date_key(value: str | None) -> date:
    try:
        return date.fromisoformat(value) if value else date.min
    except ValueError:
        return date.min


def decide_prices(rows: list[PriceRow]) -> list[PriceDecision]:
    """按 (SKU, 报价口径) 分组选价。金额相同的重复行合并，不算冲突。"""
    groups: dict[tuple[str, str], list[PriceRow]] = {}
    for row in rows:
        groups.setdefault((row.sku, row.price_scope), []).append(row)

    decisions: list[PriceDecision] = []
    for (sku, scope), members in groups.items():
        distinct: dict[float, PriceRow] = {}
        for row in members:
            kept = distinct.get(row.amount)
            if kept is None or _date_key(row.effective_date) > _date_key(kept.effective_date):
                distinct[row.amount] = row
        candidates = list(distinct.values())
        if len(candidates) == 1:
            decisions.append(PriceDecision(sku, scope, candidates[0]))
            continue
        dated = [r for r in candidates if r.effective_date]
        if not dated:
            decisions.append(PriceDecision(sku, scope, None, sorted(candidates, key=lambda r: r.amount)))
            continue
        newest = max(dated, key=lambda r: _date_key(r.effective_date))
        ties = [r for r in dated if r.effective_date == newest.effective_date]
        if len(ties) > 1:
            # 同一天有两个不同金额：新旧无法判断，不替用户选
            decisions.append(PriceDecision(sku, scope, None, sorted(candidates, key=lambda r: r.amount)))
            continue
        others = [r for r in candidates if r is not newest]
        decisions.append(PriceDecision(sku, scope, newest, sorted(others, key=lambda r: _date_key(r.effective_date), reverse=True)))
    return decisions


def _fmt_amount(row: PriceRow) -> str:
    number = f"{row.amount:,.2f}".rstrip("0").rstrip(".")
    return f"${number}" if row.currency == "$" else f"{number} 元" if row.currency == "元" else number


def format_price_block(decisions: list[PriceDecision]) -> str:
    """生成放进提示词的固定“价格信息”块。没有价格行时返回空字符串。"""
    if not decisions:
        return ""
    lines = ["以下价格信息由程序按生效日期选出，必须照此引用，不要自己重新挑选："]
    for d in decisions:
        if d.adopted is not None:
            a = d.adopted
            lines.append(
                f"- {d.display_sku}：采用价 {_fmt_amount(a)}；税务口径（含税或不含税）：{d.price_scope}；"
                f"安装口径（含安装或仅配件）：{a.install_scope}；生效日期：{a.effective_date or UNSPECIFIED}；出处 [C{a.cid}]"
            )
            for c in d.conflicts:
                lines.append(
                    f"  - 冲突项：{_fmt_amount(c)}；安装口径（含安装或仅配件）：{c.install_scope}；"
                    f"生效日期：{c.effective_date or UNSPECIFIED}；出处 [C{c.cid}]。已被生效日期更新的价格取代，只作为冲突项说明"
                )
        else:
            lines.append(f"- {d.display_sku}（税务口径：{d.price_scope}）：有多个不同价格，无法按生效日期判断哪个有效，请列出全部并提示用户核对：")
            for c in d.conflicts:
                lines.append(f"  - {_fmt_amount(c)}，生效日期 {c.effective_date or UNSPECIFIED}，出处 [C{c.cid}]")
    return "\n".join(lines)
