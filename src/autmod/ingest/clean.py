"""清洗步骤中的页眉页脚删除（任务 2.7，需求 2.1）。

规则：
- 只处理 segment_type 为 "prose" 的片段。heading、table_row、sheet_row 等片段原样保留。
- 只有 location 为 "p<页码>" 的片段参与判断。工作表名、段落序号等位置没有页的概念，不做删除。
- 片段按换行拆成行。比较键 = 去掉首尾空白、连续空白合并为一个空格、casefold。
- 比较键出现在至少三个不同页面上时，片段中该键对应的行全部删除。同一页内多次出现只算一页。
  这条规则也会删除正文中在三页重复出现的段落，这是既定行为。
- 页码行：去掉数字后只剩"第""页""共""Page""of"以及"-"、"/"等记号的行，视为页码模板
  （数字统一替换为 "#"，例如 "第 3 页" 与 "第 12 页" 同属模板 "第#页"）。同一模板出现在至少三个不同页面上时，
  这些页码行被删除。
- 带生效标记的日期行（如 "Issued on: 2026/12/17"、"as of November 28, 2026"）是版本信息，即使在多页重复出现
  也不删除（任务 3.7 决定 3）。判断方法见 _keeps_version_info。"prices are subject to change" 这类免责声明不带日期，
  仍按重复行删除。
- 行删除后片段没有任何非空白内容时，整个片段移除。被删除的行只影响所在片段，其余行的顺序不变。
- 本模块不修改 raw_text，只修改 text。之后的标准化（normalize_segment）只读 text，所以这里删掉的行不会
  因标准化而回来（任务 2.8 的修复）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

from autmod.ingest.effective_date import find_date_candidates
from autmod.ingest.segment import Segment

# 比较键或页码模板在至少这么多个不同页面上出现，才会被删除。
REPEAT_PAGE_THRESHOLD = 3

RemovalKind = Literal["line", "page_number"]

_PAGE_LOCATION = re.compile(r"p(\d+)")
_DIGITS = re.compile(r"\d+")
# 页码行中允许出现的固定字样。输入已 casefold，因此只需写小写。
_PAGE_WORDS = re.compile(r"pages|page|of|第|页|共")
# 去掉固定字样后，只允许剩下空白和这些记号。
_PAGE_MARKS = re.compile(r"[\s\-–—/]")


@dataclass(frozen=True)
class RemovedRepeat:
    """一条删除记录：一个重复的比较键，或一个页码模板。

    kind 为 "line" 时 key 是比较键；为 "page_number" 时 key 是页码模板（数字替换为 "#"）。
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

    line_pages: dict[str, set[int]] = {}
    template_pages: dict[str, set[int]] = {}
    for segment in segments:
        page = _eligible_page(segment)
        if page is None:
            continue
        for line in segment.text.split("\n"):
            if _keeps_version_info(line):
                continue
            key = _compare_key(line)
            if not key:
                continue
            line_pages.setdefault(key, set()).add(page)
            if _is_page_number_key(key):
                template_pages.setdefault(_template(key), set()).add(page)

    repeated_lines = {key for key, pages in line_pages.items() if len(pages) >= REPEAT_PAGE_THRESHOLD}
    repeated_templates = {
        template for template, pages in template_pages.items() if len(pages) >= REPEAT_PAGE_THRESHOLD
    }

    removed_counts: dict[tuple[RemovalKind, str], int] = {}
    kept: list[Segment] = []
    for segment in segments:
        if _eligible_page(segment) is None:
            kept.append(segment)
            continue
        survivors: list[str] = []
        removed_any = False
        for line in segment.text.split("\n"):
            if _keeps_version_info(line):
                survivors.append(line)
                continue
            removal = _removal_for(_compare_key(line), repeated_lines, repeated_templates)
            if removal is None:
                survivors.append(line)
                continue
            removed_any = True
            removed_counts[removal] = removed_counts.get(removal, 0) + 1
        if not removed_any:
            kept.append(segment)
            continue
        survivors = _trim_blank_edges(survivors)
        if not survivors:
            continue
        kept.append(replace(segment, text="\n".join(survivors)))

    report = [
        _build_entry(kind, key, count, line_pages, template_pages)
        for (kind, key), count in removed_counts.items()
    ]
    return kept, report


def _eligible_page(segment: Segment) -> int | None:
    """只有 prose 且位置为 "p<页码>" 的片段返回页码，其余返回 None。"""
    if segment.segment_type != "prose":
        return None
    match = _PAGE_LOCATION.fullmatch(segment.location)
    return int(match.group(1)) if match else None


def _keeps_version_info(line: str) -> bool:
    """行中含有带生效标记的日期时返回 True。这类行是版本信息，不当作页眉页脚删除。"""
    return any(candidate.context is not None for candidate in find_date_candidates(line))


def _compare_key(text: str) -> str:
    """比较键：去掉首尾空白，连续空白合并为一个空格，统一大小写。
    这是本模块的局部函数，不依赖 normalize.py。
    """
    return " ".join(text.split()).casefold()


def _is_page_number_key(key: str) -> bool:
    """比较键含数字，且去掉数字后只剩页码固定字样和记号。"""
    if not _DIGITS.search(key):
        return False
    rest = _PAGE_WORDS.sub("", _DIGITS.sub("", key))
    return _PAGE_MARKS.sub("", rest) == ""


def _template(key: str) -> str:
    """页码模板：把每段数字替换为 "#"。"""
    return _DIGITS.sub("#", key)


def _removal_for(
    key: str,
    repeated_lines: set[str],
    repeated_templates: set[str],
) -> tuple[RemovalKind, str] | None:
    if not key:
        return None
    if key in repeated_lines:
        return ("line", key)
    if _is_page_number_key(key):
        template = _template(key)
        if template in repeated_templates:
            return ("page_number", template)
    return None


def _trim_blank_edges(lines: list[str]) -> list[str]:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _build_entry(
    kind: RemovalKind,
    key: str,
    count: int,
    line_pages: dict[str, set[int]],
    template_pages: dict[str, set[int]],
) -> RemovedRepeat:
    pages = line_pages[key] if kind == "line" else template_pages[key]
    return RemovedRepeat(
        kind=kind,
        key=key,
        pages=tuple(sorted(pages)),
        removed_line_count=count,
    )
