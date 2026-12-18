"""生效日期提取（任务 3.4，需求 3.4）。

本模块只包含纯函数，不做 I/O。调用方把文本传进来，拿到结果后写入知识块元数据。

只有带生效标记的日期才会被当作生效日期。找不到生效标记时，生效日期为空（None），
version_status 为 "版本未知"。没有标记的日期不会被选中，但仍保留在 candidates 中供核对。

识别的日期写法：
- ISO 日期：2025-03-01，月和日允许只写一位：2025-3-1。
- 斜杠日期：2025/3/1、2025/03/01，斜杠两侧允许空格：1980/ 8/29、2025 / 03 / 01。
- 中文完整日期：2025年3月1日，"号"可代替"日"。
- 中文年月：2025年3月、2025年3月份。精度为 "month"，日固定记为 1，元数据中写为 "2025-03"。
- 英文完整日期：December 9, 2026、Dec 9, 2026、Dec. 9, 2026、9 December 2026（月份名不区分大小写）。

不识别的写法：ISO 年月（2025-03）、只有年份（2025年）、年款区间（2019-2022款）。这些不会被当作日期。
非法日期（如 2025-02-30）会被跳过。

生效标记：
- 中文：生效、起效、施行、执行、有效期。
- 中文"自…起"：日期前面有"自"，日期后面有"起"，例如"自2025年3月1日起"。
- 英文：effective、valid from、in effect from、Issued on、as of（不区分大小写，前后不能紧贴字母）。
  "Issued on: 2026/12/17" 与 "as of November 28, 2026" 都以英文标记给出版本或报价日期。

标记与日期之间必须满足：
- 字符数不超过 MARKER_WINDOW（12 个字符）。
- 中间没有句末符号（。！？；;换行）。
- 中间没有另一个日期。

不属于生效标记的写法（即使紧邻日期也不会选中该日期）：DATE:、Updated on、Released date、
Last modified、Printed、版权年份、历史事件日期（如"1951年1月"）。

选择规则：find_date_candidates 返回文本中全部可解析的日期（包括没有标记的），按出现顺序排列并保留原文。
extract_effective_date 选择第一个带生效标记的候选。同一文本有多个带标记的日期时，选文本中靠前的那个。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

VERSION_UNKNOWN = "版本未知"

# 标记与日期之间允许的最大字符数（不含日期和标记本身）。
MARKER_WINDOW = 12

Precision = Literal["day", "month"]

_SENTENCE_BREAKS = "。!?;\n"

# 全角 ASCII（U+FF01–U+FF5E）和全角空格转为半角。每个字符都转为单个字符，因此位置与原文一致。
_TO_HALFWIDTH: dict[int, str] = {cp: chr(cp - 0xFEE0) for cp in range(0xFF01, 0xFF5F)}
_TO_HALFWIDTH[0x3000] = " "

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
# 长的月份名排在前面，避免 "Mar" 抢先匹配 "March" 的前三个字母后因后续字符不符而失败。
_MONTH_PATTERN = "|".join(sorted(_MONTHS, key=len, reverse=True))

_DATE_RE = re.compile(
    r"(?<![\dA-Za-z])(?:"
    r"(?P<y_iso>\d{4})-(?P<m_iso>\d{1,2})-(?P<d_iso>\d{1,2})"
    r"|(?P<y_sl>\d{4})[ \t]*/[ \t]*(?P<m_sl>\d{1,2})[ \t]*/[ \t]*(?P<d_sl>\d{1,2})"
    r"|(?P<y_day>\d{4})\s*年\s*(?P<m_day>\d{1,2})\s*月\s*(?P<d_day>\d{1,2})\s*[日号]"
    r"|(?P<y_month>\d{4})\s*年\s*(?P<m_month>\d{1,2})\s*月份?"
    r"|(?P<mon_a>" + _MONTH_PATTERN + r")\.?[ \t]+(?P<d_a>\d{1,2}),?[ \t]+(?P<y_a>\d{4})"
    r"|(?P<d_b>\d{1,2})[ \t]+(?P<mon_b>" + _MONTH_PATTERN + r")\.?,?[ \t]+(?P<y_b>\d{4})"
    r")(?![\dA-Za-z])",
    re.IGNORECASE,
)

_PHRASE_RE = re.compile(
    r"生效|起效|施行|执行|有效期"
    r"|(?<![a-z])effective(?![a-z])"
    r"|(?<![a-z])valid\s+from(?![a-z])"
    r"|(?<![a-z])in\s+effect\s+from(?![a-z])"
    r"|(?<![a-z])issued\s+on(?![a-z])"
    r"|(?<![a-z])as\s+of(?![a-z])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DateCandidate:
    """文本中找到的一个日期。

    value 为日期值；precision 为 "month" 时 value 的日固定为 1。raw 是原文中的写法（保留全角字符），
    start 与 end 是它在原文中的位置。
    context 是最近的生效标记的标准写法，例如 "生效"、"自…起"、"effective"、"valid from"；
    没有生效标记时为 None。
    """

    value: date
    precision: Precision
    raw: str
    start: int
    end: int
    context: str | None


@dataclass(frozen=True)
class EffectiveDateResult:
    """生效日期抽取结果。

    effective_date、precision、raw 都来自选中的候选（第一个带生效标记的日期）。没有带标记的日期时全部为 None。
    selection 是选中日期的生效标记（与 DateCandidate.context 相同），没有选中时为 None。
    version_status 在没有生效日期时为 "版本未知"，有生效日期时为 None。
    candidates 是文本中全部可解析的日期（按出现顺序），包括没有标记的日期，用于核对。
    """

    effective_date: date | None
    precision: Precision | None
    raw: str | None
    selection: str | None
    version_status: str | None
    candidates: tuple[DateCandidate, ...]

    def to_metadata(self) -> dict[str, str | None]:
        """返回可直接写入知识块元数据的字段：effective_date、effective_date_raw、version_status。

        effective_date 为 "YYYY-MM-DD"；月精度时为 "YYYY-MM"。没有生效日期时三个字段分别为 None、None、"版本未知"。
        """
        return {
            "effective_date": _format_date(self.effective_date, self.precision),
            "effective_date_raw": self.raw,
            "version_status": self.version_status,
        }


@dataclass(frozen=True)
class _TextIndex:
    """一段半角化后文本的预先索引，供所有候选共用，避免每个候选都重新扫描整段文本。"""

    text: str
    phrases: tuple[tuple[int, int, str], ...]  # (起点, 终点, 标准写法)
    zi_positions: tuple[int, ...]  # "自" 的位置
    qi_positions: tuple[int, ...]  # "起" 的位置
    date_spans: tuple[tuple[int, int], ...]  # 所有日期匹配（含非法日期）的位置


def find_date_candidates(text: str) -> list[DateCandidate]:
    """返回文本中全部可解析的日期候选（不论是否带生效标记），按出现顺序排列。"""
    halfwidth = text.translate(_TO_HALFWIDTH)
    matches = list(_DATE_RE.finditer(halfwidth))
    index = _TextIndex(
        text=halfwidth,
        phrases=tuple(
            (m.start(), m.end(), _normalize_label(m.group(0)))
            for m in _PHRASE_RE.finditer(halfwidth)
        ),
        zi_positions=tuple(m.start() for m in re.finditer("自", halfwidth)),
        qi_positions=tuple(m.start() for m in re.finditer("起", halfwidth)),
        date_spans=tuple(m.span() for m in matches),
    )
    candidates: list[DateCandidate] = []
    for match in matches:
        candidate = _build_candidate(match, text, index)
        if candidate is not None:
            candidates.append(candidate)
    return candidates


def extract_effective_date(text: str) -> EffectiveDateResult:
    """从文本中选出生效日期：第一个带生效标记的日期。没有带标记的日期时返回版本未知。"""
    candidates = find_date_candidates(text)
    marked = [c for c in candidates if c.context is not None]
    if not marked:
        return EffectiveDateResult(
            effective_date=None,
            precision=None,
            raw=None,
            selection=None,
            version_status=VERSION_UNKNOWN,
            candidates=tuple(candidates),
        )

    chosen = marked[0]
    return EffectiveDateResult(
        effective_date=chosen.value,
        precision=chosen.precision,
        raw=chosen.raw,
        selection=chosen.context,
        version_status=None,
        candidates=tuple(candidates),
    )


def _build_candidate(
    match: re.Match[str], original: str, index: _TextIndex
) -> DateCandidate | None:
    groups = {name: value for name, value in match.groupdict().items() if value is not None}
    precision: Precision = "day"

    if "y_iso" in groups:
        year, month, day = int(groups["y_iso"]), int(groups["m_iso"]), int(groups["d_iso"])
    elif "y_sl" in groups:
        year, month, day = int(groups["y_sl"]), int(groups["m_sl"]), int(groups["d_sl"])
    elif "y_day" in groups:
        year, month, day = int(groups["y_day"]), int(groups["m_day"]), int(groups["d_day"])
    elif "y_month" in groups:
        year, month, day = int(groups["y_month"]), int(groups["m_month"]), 1
        precision = "month"
    elif "y_a" in groups:
        year, month, day = int(groups["y_a"]), _MONTHS[groups["mon_a"].lower()], int(groups["d_a"])
    else:
        year, month, day = int(groups["y_b"]), _MONTHS[groups["mon_b"].lower()], int(groups["d_b"])

    try:
        value = date(year, month, day)
    except ValueError:
        return None

    start, end = match.span()
    return DateCandidate(
        value=value,
        precision=precision,
        raw=original[start:end],
        start=start,
        end=end,
        context=_marker_for(index, start, end),
    )


def _marker_for(index: _TextIndex, start: int, end: int) -> str | None:
    """返回 [start, end) 处日期的生效标记。多个标记都满足时取间隔最短的，间隔相同时取文本中靠前的。"""
    options: list[tuple[int, int, str]] = []  # (间隔, 位置, 标记)

    for m_start, m_end, label in index.phrases:
        gap = _gap_before(index, start, m_end)
        if gap is None:
            gap = _gap_after(index, end, m_start)
        if gap is not None:
            options.append((gap, m_start, label))

    # "自…起"：日期前有"自"，日期后有"起"。两端各取间隔最短的一个，整体间隔取较大者。
    zi = min(
        ((g, p) for p in index.zi_positions if (g := _gap_before(index, start, p + 1)) is not None),
        default=None,
    )
    qi = min(
        ((g, p) for p in index.qi_positions if (g := _gap_after(index, end, p)) is not None),
        default=None,
    )
    if zi is not None and qi is not None:
        options.append((max(zi[0], qi[0]), zi[1], "自…起"))

    if not options:
        return None
    return min(options)[2]


def _gap_before(index: _TextIndex, date_start: int, marker_end: int) -> int | None:
    """标记在日期前面时，返回二者之间的字符数；标记不在日期前面或不满足间隔规则时返回 None。"""
    if marker_end > date_start:
        return None
    return _between_gap(index, marker_end, date_start)


def _gap_after(index: _TextIndex, date_end: int, marker_start: int) -> int | None:
    """标记在日期后面时，返回二者之间的字符数；标记不在日期后面或不满足间隔规则时返回 None。"""
    if marker_start < date_end:
        return None
    return _between_gap(index, date_end, marker_start)


def _between_gap(index: _TextIndex, lo: int, hi: int) -> int | None:
    if hi - lo > MARKER_WINDOW:
        return None
    if any(ch in _SENTENCE_BREAKS for ch in index.text[lo:hi]):
        return None
    if any(s >= lo and e <= hi for s, e in index.date_spans):
        return None
    return hi - lo


def _normalize_label(matched: str) -> str:
    return " ".join(matched.lower().split())


def _format_date(value: date | None, precision: Precision | None) -> str | None:
    if value is None:
        return None
    if precision == "month":
        return f"{value.year:04d}-{value.month:02d}"
    return value.isoformat()
