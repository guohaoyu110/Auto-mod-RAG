"""清洗步骤中的页眉页脚删除（任务 2.7，需求 2.1；页码归一化见任务 4.6）。

规则：
- 只处理 segment_type 为 "prose" 的片段，且只处理 location 为 "p<页码>" 的片段。
  heading、table_row、sheet_row 等片段原样保留。工作表名、段落序号等位置没有页的概念，不做删除。
- 片段按换行拆成行。每行先计算"重复身份"（见 _line_identity），同一文档中在至少三个不同页面
  出现相同身份的行被删除。同一页内多次出现只算一页。
- 页码归一化只用于判断重复，被删除的仍是原始行：
  1. 行内页码：数字替换为 "#"。"Page 1 of 4" → "page # of #"，"Page 3" → "page #"，
     "第 3 页" → "第 # 页"，"共 12 页" → "共 # 页"。行内只要含有这类写法即可，例如
     "Service Manual Page 1 of 4" 与 "Front Disc Brakes Page 1 JT Outfitters Inc." 都能归一化。
  2. 整行页码：整行只有页码时，"3" → "#"，"- 3 -" → "- # -"，"3 / 12" → "# / #"，"3 of 12" → "# of #"。
     这类行还必须满足"页码 = 物理页码 + 常数"：同一身份只在页码差值相同的页面之间计数，
     避免把正文中的数量、分数（如 "1/2"）当作页码。
  3. 行末页码：行末只有一个数字，且它前面有空白时视为候选，"Publication Date: 09/17/2025 1" 归一化为
     "publication date: 09/17/2025 #"。候选是否真的是页码，由 _trailing_page_number 的保护规则决定：
     四位数字（年份）、日期分隔符或月份名之后的数字（日期的一部分）、型号或代码（"FJ40 2"）、
     "Step 2"、"Qty 2" 这类标签之后的数字、数值对（"256 256"）和货币符号之后的数字都不是页码。
     保护规则与差值规则相互独立：任一保护命中，该行不是页码，按普通行处理。
     整行页码与行内页码先于行末页码判断，它们的结果不受影响。
- 带生效标记的日期行（如 "Issued on: 2026/12/17"）是版本信息，不删除（任务 3.7 决定 3）。
  判断方法见 is_version_line。"Prices are subject to change" 这类不带日期的免责声明仍按重复行删除。
- 只有两页的文档不会因为页码被删除。这类页码身份出现在两页时，记为 "page_number_two_pages" 并列入报告，
  removed_line_count 为 0。
- 行删除后片段没有任何非空白内容时，整个片段移除。被删除的行只影响所在片段，其余行的顺序不变。
- 本模块不修改 raw_text，只修改 text。之后的标准化（normalize_segment）只读 text，所以这里删掉的行不会
  因标准化而回来（任务 2.8 的修复）。
- 跨页段落的合并不在本模块中，见 parse_pdf.join_cross_page_paragraphs。它必须在本模块之后运行，
  否则页眉会被误当成段首。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from autmod.ingest.effective_date import find_date_candidates
from autmod.ingest.segment import Segment

# 比较键或页码身份在至少这么多个不同页面上出现，才会被删除。
REPEAT_PAGE_THRESHOLD = 3

RemovalKind = Literal["line", "page_number", "page_number_two_pages"]

# 重复身份：(kind, key, group)。key 用于报告；group 用于计数，普通行与 key 相同，
# 整行页码行与行末页码行的 group 还包含页码差值（见 _line_identity）。
# kind 为 "trailing_page_number" 的行末页码在报告中记为 "page_number"（见 _report_kind）。
_Identity = tuple[str, str, str]

_PAGE_LOCATION = re.compile(r"p(\d+)")
_DIGITS = re.compile(r"\d+")
_FIRST_NUMBER = re.compile(r"\d+")
# 行内页码写法。输入为比较键（小写、空白合并）。匹配到的数字全部替换为 "#"。
_INLINE_PAGE_PATTERNS = (
    re.compile(r"(?<![a-z])page\s*\d+(?:\s*(?:of|/)\s*\d+)?"),
    re.compile(r"第\s*\d+\s*页"),
    re.compile(r"共\s*\d+\s*页"),
)
# 整行只有页码时才算页码行。只在整行匹配时归一化，避免把正文中的分数 "1/2" 之类当作页码。
_WHOLE_LINE_PAGE_PATTERNS = (
    re.compile(r"\d+"),
    re.compile(r"[-–—]\s*\d+\s*[-–—]"),
    re.compile(r"\d+\s*/\s*\d+"),
    re.compile(r"\d+\s+of\s+\d+"),
)
# 行末页码候选（输入为比较键）：末尾数字前有空白。数字位数与前后文的保护规则见 _trailing_page_number。
_TRAILING_NUMBER = re.compile(r"(?P<body>.*\S)\s+(?P<number>\d+)")
_MAX_TRAILING_PAGE_DIGITS = 3
# 日期分隔符：数字之前紧贴这些字符时，数字是日期的一部分（如 "09/17/2025" 中的 "2025"）。
_DATE_SEPARATORS = ("/", "／", "年", "月", "日")
_MONTH_NAMES = frozenset(
    {
        "jan", "january", "feb", "february", "mar", "march", "apr", "april", "may", "jun", "june",
        "jul", "july", "aug", "august", "sep", "sept", "september", "oct", "october",
        "nov", "november", "dec", "december",
    }
)
# 前一个词是这些英文标签时，数字是编号或数量，不是页码（比较键已转为小写）。
_LABEL_WORDS = frozenset(
    {
        "step", "steps", "section", "sec", "figure", "fig", "table", "item", "part", "pn",
        "qty", "quantity", "pcs", "pc", "pieces", "unit", "units", "x", "set", "sets",
        "chapter", "ch", "note", "ref", "rev", "version", "ver", "model", "code", "sku", "lot",
    }
)
# 前一个词以这些中文字结尾时，数字是编号或数量（如 "第 2"、"步骤 3"、"型号 2"）。
_LABEL_ENDINGS = ("第", "步骤", "图", "表", "节", "章", "项", "条", "注", "款", "型", "版", "号")
# 数字之前的字符是货币、百分号、等号等符号时，数字是数值（如 "$ 2"、"QTY ×2"）。
_VALUE_SYMBOLS = ("$", "€", "£", "¥", "%", "=", "+", "*", "×", "#")


@dataclass(frozen=True)
class RemovedRepeat:
    """一条删除记录：一个重复的比较键，或一个页码模板。

    kind 为 "line" 时 key 是比较键；为 "page_number" 时 key 是页码模板（数字替换为 "#"）。
    kind 为 "page_number_two_pages" 时表示页码模板只出现在两页上，没有删除，removed_line_count 为 0。
    pages 是该键或模板出现过的页码（升序，从 1 开始）。removed_line_count 是实际删除的行数。
    """

    kind: RemovalKind
    key: str
    pages: tuple[int, ...]
    removed_line_count: int

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "key": self.key,
            "pages": list(self.pages),
            "removed_line_count": self.removed_line_count,
        }


def remove_repeated_lines(
    segments: Sequence[Segment],
) -> tuple[list[Segment], list[RemovedRepeat]]:
    """删除同一文档中在至少三个不同页面重复出现的行，返回 (保留的片段, 删除记录)。

    输入必须属于同一文档；混入多个 doc_id 时抛出 ValueError，避免跨文档统计页数。
    返回的片段保持输入中的先后顺序。没有任何删除时，返回的片段与输入相同。
    """
    doc_ids = {segment.doc_id for segment in segments}
    if len(doc_ids) > 1:
        raise ValueError(f"remove_repeated_lines 只接受同一文档的片段，收到 {len(doc_ids)} 个文档")

    identity_pages: dict[_Identity, set[int]] = {}
    for segment in segments:
        page = _eligible_page(segment)
        if page is None:
            continue
        for line in segment.text.split("\n"):
            if is_version_line(line):
                continue
            identity = _line_identity(line, page)
            if identity is None:
                continue
            identity_pages.setdefault(identity, set()).add(page)

    repeated = {identity for identity, pages in identity_pages.items() if len(pages) >= REPEAT_PAGE_THRESHOLD}

    removed_counts: dict[_Identity, int] = {}
    kept: list[Segment] = []
    for segment in segments:
        page = _eligible_page(segment)
        if page is None:
            kept.append(segment)
            continue
        survivors: list[str] = []
        removed_any = False
        for line in segment.text.split("\n"):
            identity = None if is_version_line(line) else _line_identity(line, page)
            if identity is None or identity not in repeated:
                survivors.append(line)
                continue
            removed_any = True
            removed_counts[identity] = removed_counts.get(identity, 0) + 1
        if not removed_any:
            kept.append(segment)
            continue
        survivors = _trim_blank_edges(survivors)
        if not survivors:
            continue
        kept.append(replace(segment, text="\n".join(survivors)))

    report: list[RemovedRepeat] = []
    for identity, pages in identity_pages.items():
        kind, key, _ = identity
        if identity in repeated:
            report.append(
                RemovedRepeat(
                    kind=_report_kind(kind),  # type: ignore[arg-type]
                    key=key,
                    pages=tuple(sorted(pages)),
                    removed_line_count=removed_counts[identity],
                )
            )
        elif _report_kind(kind) == "page_number" and len(pages) == 2:
            report.append(
                RemovedRepeat(
                    kind="page_number_two_pages",
                    key=key,
                    pages=tuple(sorted(pages)),
                    removed_line_count=0,
                )
            )
    return kept, report


def is_page_number_line(line: str, page: int, repeated_trailing: frozenset[str] = frozenset()) -> bool:
    """行是页码行时返回 True。供跨页续接判断使用。

    整行页码与行内页码（"3"、"Page 3 of 4"）总是页码行。行末页码（"Publication Date: ... 1"）只有在
    repeated_trailing 中才是，即它的分组在同一文档至少两页出现过（见 repeated_trailing_page_groups）。
    句中末尾的数字（如 "from an 89"）只出现一次，不是页码行，续接照常进行。
    """
    identity = _line_identity(line, page)
    if identity is None:
        return False
    kind, _, group = identity
    if kind == "page_number":
        return True
    return kind == "trailing_page_number" and group in repeated_trailing


def repeated_trailing_page_groups(segments: Sequence[Segment]) -> frozenset[str]:
    """同一文档中，行末页码的分组在至少两个不同页面出现时，返回这些分组。

    两页文档的页脚（如 "Publication Date: 09/17/2025 1" 与 "... 2"，页码差值相同）不会被删除，
    续接判断用这个集合识别它们，避免把页脚拼到上一段的末尾。
    """
    pages_by_group: dict[str, set[int]] = {}
    for segment in segments:
        page = _eligible_page(segment)
        if page is None:
            continue
        for line in segment.text.split("\n"):
            if is_version_line(line):
                continue
            identity = _line_identity(line, page)
            if identity is None or identity[0] != "trailing_page_number":
                continue
            pages_by_group.setdefault(identity[2], set()).add(page)
    return frozenset(group for group, pages in pages_by_group.items() if len(pages) >= 2)


def page_furniture_matcher(pages: Mapping[int, Sequence[str]]) -> Callable[[str, int], bool]:
    """返回判断函数，供标题识别排除页眉、页脚、页码和版本行（任务 4.1，需求 4.1）。

    pages 是 页码 -> 该页的行文字（只含正文行，不含表格）。返回的函数接收 (行文字, 页码)，
    行属于下列情况之一时返回 True：
    - 版本行（is_version_line）。版本信息不是标题；清洗虽然保留它，标题识别仍要排除。
    - 页码行：身份为 page_number 的行（整行页码、行内页码），或行末页码的分组在至少两页出现。
    - 在至少 REPEAT_PAGE_THRESHOLD 个页面重复出现的行，与 remove_repeated_lines 的删除条件相同。

    判定基于同一文档的全部页面，因此输入必须是同一份文档的页面。
    """
    identity_pages: dict[_Identity, set[int]] = {}
    for page, lines in pages.items():
        for line in lines:
            if is_version_line(line):
                continue
            identity = _line_identity(line, page)
            if identity is None:
                continue
            identity_pages.setdefault(identity, set()).add(page)

    repeated = frozenset(
        identity for identity, seen in identity_pages.items() if len(seen) >= REPEAT_PAGE_THRESHOLD
    )
    trailing_groups = frozenset(
        identity[2]
        for identity, seen in identity_pages.items()
        if identity[0] == "trailing_page_number" and len(seen) >= 2
    )

    def is_furniture(line: str, page: int) -> bool:
        if is_version_line(line):
            return True
        identity = _line_identity(line, page)
        if identity is None:
            return False
        kind, _, group = identity
        if kind == "page_number":
            return True
        if kind == "trailing_page_number" and group in trailing_groups:
            return True
        return identity in repeated

    return is_furniture


def _report_kind(kind: str) -> str:
    """身份的种类在删除记录中的名称。行末页码与其他页码写法统一记为 "page_number"。"""
    return "page_number" if kind == "trailing_page_number" else kind


def _eligible_page(segment: Segment) -> int | None:
    """只有 prose 且位置为 "p<页码>" 的片段返回页码，其余返回 None。"""
    if segment.segment_type != "prose":
        return None
    match = _PAGE_LOCATION.fullmatch(segment.location)
    return int(match.group(1)) if match else None


def is_version_line(line: str) -> bool:
    """行中含有带生效标记的日期时返回 True。这类行是版本信息，不当作页眉页脚删除。"""
    return any(candidate.context is not None for candidate in find_date_candidates(line))


def _compare_key(text: str) -> str:
    """比较键：去掉首尾空白，连续空白合并为一个空格，统一大小写。
    这是本模块的局部函数，不依赖 normalize.py。
    """
    return " ".join(text.split()).casefold()


def _line_identity(line: str, page: int) -> _Identity | None:
    """返回行的重复身份；空行返回 None。

    - 整行页码（如 "- 3 -"）：key 为归一化模板，group 为模板加上"页码 - 物理页码"的差值。
      同一模板只有差值相同时才计入同一组。
    - 行内页码（如 "Page 1 of 4"）：key 为归一化后的文字（数字替换为 "#"）。
    - 行末页码（如 "Publication Date: 09/17/2025 1"）：通过 _trailing_page_number 的保护规则后，
      key 为去掉末尾数字的模板，group 为模板加上差值，与整行页码相同。
    - 其他行：key 为比较键本身。
    """
    key = _compare_key(line)
    if not key:
        return None
    if any(pattern.fullmatch(key) for pattern in _WHOLE_LINE_PAGE_PATTERNS):
        template = _DIGITS.sub("#", key)
        offset = int(_FIRST_NUMBER.search(key).group(0)) - page  # type: ignore[union-attr]
        return ("page_number", template, f"{template}@{offset}")
    template = _inline_page_template(key)
    if template != key:
        return ("page_number", template, template)
    trailing = _trailing_page_number(key)
    if trailing is not None:
        template, number = trailing
        return ("trailing_page_number", template, f"{template}@{number - page}")
    return ("line", key, key)


def _inline_page_template(key: str) -> str:
    """把比较键中的行内页码写法替换为模板。没有页码写法时返回原键。"""
    for pattern in _INLINE_PAGE_PATTERNS:
        key = pattern.sub(lambda match: _DIGITS.sub("#", match.group(0)), key)
    return key


def _trailing_page_number(key: str) -> tuple[str, int] | None:
    """比较键的行末数字可能是页码时返回 (模板, 数字)，否则返回 None。"""
    candidate = trailing_candidate(key)
    if candidate is None or candidate.guard is not None:
        return None
    return candidate.template, candidate.number


@dataclass(frozen=True)
class TrailingCandidate:
    """行末数字候选。guard 为 None 表示可能是页码；否则为保护原因，该数字不是页码。

    template 保留数字之前的文字，末尾数字换成 "#"，例如 "publication date: 09/17/2025 #"。
    """

    template: str
    number: int
    guard: str | None


def trailing_candidate(key: str) -> TrailingCandidate | None:
    """比较键的行末数字候选。没有符合形式的行末数字时返回 None。

    形式：行末只有一个数字，前面有空白，且为 1 至 3 位。四位及以上的数字（年份、里程、价格）
    直接不是候选。形式符合后，按下列顺序检查保护，任一命中则 guard 为对应原因：
    1. "number_pair"：前一个词是纯数字，如 "256 256"、"value 25 2"，是数值对。
    2. "date_separator"：数字之前紧贴日期分隔符（"/"、"年"、"月"、"日"），或为 "2025-" 写法，
       数字是日期的一部分。
    3. "month_day"：前一个词是月份名，如 "sep 17"，数字是日期中的日。
    4. "model_code"：前一个词同时含字母和数字，如 "fj40"、"4x4"，是型号或代码。
    5. "label"：前一个词是编号或数量标签（"step"、"qty"、"第"、"型号" 等）。
    6. "value_symbol"：数字之前的字符是货币或符号（"$"、"%"、"=" 等），是数值。
    "09/17/2025 1" 中的末尾 "1" 前是空白，前一个词 "09/17/2025" 不是纯数字、不含字母，所以没有保护。
    """
    match = _TRAILING_NUMBER.fullmatch(key)
    if match is None:
        return None
    body, digits = match.group("body"), match.group("number")
    if len(digits) > _MAX_TRAILING_PAGE_DIGITS:
        return None
    before = body.split()[-1]
    template = f"{body} #"
    number = int(digits)
    if before.isdigit():
        guard = "number_pair"
    elif body.endswith(_DATE_SEPARATORS) or re.search(r"\d-$", body):
        guard = "date_separator"
    elif before.rstrip(".,") in _MONTH_NAMES:
        guard = "month_day"
    elif re.search(r"[a-z]", before) and re.search(r"\d", before):
        guard = "model_code"
    elif before.rstrip(":.") in _LABEL_WORDS or body.endswith(_LABEL_ENDINGS):
        guard = "label"
    elif body.endswith(_VALUE_SYMBOLS):
        guard = "value_symbol"
    else:
        guard = None
    return TrailingCandidate(template=template, number=number, guard=guard)


def _trim_blank_edges(lines: list[str]) -> list[str]:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]
