"""结构化切块（设计文档“切块规则”）。已实现第 1 步章节边界（任务 4.1，需求 4.1）、第 2 步编号步骤与警告附着（任务 4.2，需求 4.3、8.7）和第 5 步表格分组（任务 4.3，需求 4.4）。

后续步骤在这里扩展，并复用 split_sections 的结果：
- 4.3 表格与工作表分组：group_table_rows 读取 split_atomic_units 输出中 kind 为 "table_row" 的单位。
- 4.4 正文切块：读取 kind 为 "prose" 的单位。每个知识块只能来自一个章节（section_index 相同）。

编号步骤与警告（任务 4.2）：
- 解析器目前只输出 prose、heading、table_row、sheet_row，因此步骤和警告都从 prose 片段的文字中识别。
  片段已标注为 "step" 或 "warning" 时直接采用，不再按文字判断。
- 编号行关键词：行首为 "1." "2)" "3、" 等阿拉伯序号（后面不能紧跟数字，排除 "1.5L"）、"一、" "（一）"、
  "第3步"、"步骤4"、"Step 4"。警告关键词：行首为 "注意"、"警告"、"危险"，或大写的 "WARNING"、"CAUTION"。
  英文关键词区分大小写：语料中有 "caution guiding..." 这类换行后的正文，小写形式容易误判。
- 输入顺序：本模块读取清洗（remove_repeated_lines）之后、标准化（normalize_segment）之前的片段。标准化会把
  换行合并为空格，步骤结构随之消失。输出单位的 text 已做 normalize_text；SourcePiece.start 和 end 是输入片段
  text 中的字符区间，不是标准化后的位置。
- 一个 prose 片段按行切分。遇到编号行或警告行时开启新的单位，其余行接在当前单位后面，因此一个片段可以
  包含多个步骤。
- 子项延续：以 "a." "b." 或 "(a)" 开头的片段，如果紧接在一个步骤之后，并入该步骤。语料中有 "Step 8" 单独成段、
  正文 "a. ..." 在下一段的情况。
- 警告附着：警告附着在同一章节中最近的前一个编号步骤上，并放在步骤文字之前，多个警告保持原有顺序。同一章节内
  前面没有编号步骤时，警告作为独立的 prose 单位保留，reason 记录原因。
- 步骤和警告单位不做字数切分，超过 max_chars 的情况由 4.5 标记为 oversize。

章节边界规则（按顺序判断）：
1. 标题片段（segment_type 为 "heading"）开启新章节。标题本身放在 Section.heading 中，不放入 body，
   因此 body 中只有正文、步骤、警告、表格行等内容。
2. 非标题片段的 heading_path 与当前章节不同，或还没有章节时，开启新章节。XLSX 以工作表名作为
   heading_path，因此不同工作表之间产生边界；PPTX 中没有标题的幻灯片 heading_path 为空，也会产生边界。
3. 例外：标题的 heading_path 与当前章节相同，且当前章节还没有标题时，标题并入当前章节，不另开章节。
   这种情况出现在标题形状排在正文形状之后的幻灯片中（PPTX 解析器按形状顺序输出）。

由此得到的不变式：同一章节 body 中每个片段的 heading_path 都等于 section.heading_path，
章节之间不交错，片段顺序与输入一致。没有任何标题的文档整体为一个章节，heading_path 为空元组。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from autmod.ingest.normalize import normalize_text
from autmod.ingest.segment import Segment


@dataclass(frozen=True)
class Section:
    """一个章节：标题路径、开启它的标题片段（没有标题时为 None）和正文片段。

    heading_path 从根到当前标题，例如 ("安装指南", "刹车片更换")。没有标题时为空元组。
    body 中的片段顺序与源文档一致，且每个片段的 heading_path 都等于本章节的 heading_path。
    """

    heading_path: tuple[str, ...]
    heading: Segment | None
    body: tuple[Segment, ...]


@dataclass
class _OpenSection:
    heading_path: tuple[str, ...]
    heading: Segment | None
    body: list[Segment] = field(default_factory=list)


def split_sections(segments: Iterable[Segment]) -> list[Section]:
    """把一份文档的片段按章节边界切分。

    参数：
        segments: 同一份文档的片段，按文档顺序排列（解析器的输出顺序）。

    返回：
        章节列表，顺序与文档一致。空输入返回空列表。只有标题、没有正文的章节也会返回，
        body 为空元组，由后续切块步骤跳过。

    异常：
        ValueError: 输入混有多份文档（doc_id 不同）。切块按文档进行，混入其他文档会破坏章节边界。
    """
    items = list(segments)
    if not items:
        return []

    doc_ids = {segment.doc_id for segment in items}
    if len(doc_ids) > 1:
        raise ValueError(f"split_sections 只接受同一份文档的片段，实际混有 {len(doc_ids)} 份文档")

    sections: list[_OpenSection] = []
    current: _OpenSection | None = None
    for segment in items:
        if segment.segment_type == "heading":
            if current is not None and current.heading is None and current.heading_path == segment.heading_path:
                # 例外规则：标题排在同一章节的正文之后，标题并入该章节。
                current.heading = segment
                continue
            current = _OpenSection(heading_path=segment.heading_path, heading=segment)
            sections.append(current)
            continue

        if current is None or current.heading_path != segment.heading_path:
            current = _OpenSection(heading_path=segment.heading_path, heading=None)
            sections.append(current)
        current.body.append(segment)

    return [
        Section(heading_path=s.heading_path, heading=s.heading, body=tuple(s.body)) for s in sections
    ]


# ---------------------------------------------------------------------------
# 任务 4.2：编号步骤与警告附着
# ---------------------------------------------------------------------------

AtomicKind = Literal["step", "warning_attached_step", "table_row", "prose"]

STANDALONE_WARNING_REASON = "同一章节内前面没有编号步骤，警告作为独立单位保留"

# 编号行：行首的阿拉伯序号（后面不能紧跟数字，排除 "1.5L"、"2.0T"）、中文序号、括号序号、第N步、步骤N、Step N。
_STEP_RE = re.compile(
    r"(?:"
    r"\d{1,2}[.)）、](?!\d)"
    r"|[一二三四五六七八九十]+[、)）]"
    r"|[（(](?:\d{1,2}|[一二三四五六七八九十]+)[）)]"
    r"|第\s*[0-9一二三四五六七八九十百]+\s*步"
    r"|步骤\s*[0-9一二三四五六七八九十百]+(?!\d)"
    r"|Step\s*\d+(?!\d)"
    r")",
    re.IGNORECASE,
)

# 警告行：行首为中文关键词，或大写的 WARNING、CAUTION（后面不能紧跟字母）。
_WARNING_RE = re.compile(r"(?:注意|警告|危险|WARNING(?![A-Za-z])|CAUTION(?![A-Za-z]))")

# 子项行：a. b. 或 (a)，紧接在步骤之后时并入该步骤。
_SUBITEM_RE = re.compile(r"(?:[a-z][.)）](?=\s|$)|[（(][a-z][）)])")

_TABLE_SEGMENT_TYPES = frozenset({"table_row", "sheet_row"})


@dataclass(frozen=True)
class SourcePiece:
    """原子单位引用的一段原文：片段编号、位置，以及该片段 text 中的字符区间 [start, end)。"""

    segment_id: str
    location: str
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class AtomicUnit:
    """切块的不可拆分单位。知识块只能由同一章节内的原子单位组成。

    kind：
    - "step"：编号步骤，没有附着的警告。
    - "warning_attached_step"：编号步骤，前面附着了一个或多个警告。警告在 text 中位于步骤文字之前。
    - "table_row"：表格行或工作表行，分组由 4.3 完成。
    - "prose"：普通段落。独立保留的警告也是 prose，reason 记录原因。

    text 由 pieces 的文字按顺序以换行连接。pieces 记录来源片段和字符区间，用于溯源和切块报告。

    row_headers 只对 kind 为 "table_row" 的单位有值：表头键名与该行单元格值的有序对，键和值都做过 normalize_text。
    没有表头的表格行为空元组。4.3 按它判断表格是否相同，并计算组内表头和价格字段。
    """

    kind: AtomicKind
    doc_id: str
    source_name: str
    heading_path: tuple[str, ...]
    section_index: int
    pieces: tuple[SourcePiece, ...]
    attached_warnings: tuple[str, ...] = ()
    reason: str | None = None
    row_headers: tuple[tuple[str, str], ...] = ()

    @property
    def text(self) -> str:
        return "\n".join(piece.text for piece in self.pieces)

    @property
    def locations(self) -> tuple[str, ...]:
        """按出现顺序去重后的位置，例如 ("p3",) 或 ("p3", "p4")。"""
        return tuple(dict.fromkeys(piece.location for piece in self.pieces))

    @property
    def segment_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(piece.segment_id for piece in self.pieces))


@dataclass(frozen=True)
class _Run:
    kind: Literal["step", "warning", "prose"]
    piece: SourcePiece


@dataclass
class _Block:
    kind: Literal["step", "warning", "prose", "table_row"]
    pieces: list[SourcePiece]
    warnings: list[SourcePiece] = field(default_factory=list)
    consumed: bool = False
    reason: str | None = None
    row_headers: tuple[tuple[str, str], ...] = ()


def _row_pairs(segment: Segment) -> tuple[tuple[str, str], ...]:
    """表格行的表头与值，按列顺序排列；键和值都做 normalize_text。没有表头时为空元组。"""
    if not segment.row_headers:
        return ()
    return tuple(
        (normalize_text(key), normalize_text(value)) for key, value in segment.row_headers.items()
    )


def _piece(segment: Segment, start: int, end: int) -> SourcePiece:
    """切出一段原文。输出文字经过 normalize_text，与标准化后的知识块文字一致。"""
    return SourcePiece(
        segment_id=segment.segment_id,
        location=segment.location,
        start=start,
        end=end,
        text=normalize_text(segment.text[start:end]),
    )


def _whole_piece(segment: Segment) -> SourcePiece:
    """整个片段去掉首尾空白后的区间。"""
    text = segment.text
    return _piece(segment, len(text) - len(text.lstrip()), len(text.rstrip()))


def _line_kind(line: str) -> Literal["step", "warning"] | None:
    """判断一行是否为编号行或警告行。先做 normalize_text，使全角序号（"１．"）和全角字母也能匹配。
    警告优先于编号。"""
    normalized = normalize_text(line)
    if _WARNING_RE.match(normalized):
        return "warning"
    if _STEP_RE.match(normalized):
        return "step"
    return None


def _split_runs(segment: Segment) -> list[_Run]:
    """把一个片段拆成若干单位。编号行和警告行开启新单位，其余行接在当前单位后面。

    pre-tagged 的 step 和 warning 片段整体作为一个单位。prose 片段按行判断，
    第一行之前若没有标记行，这部分作为 prose 单位。空白行不构成单位。
    """
    if segment.segment_type in ("step", "warning"):
        if not segment.text.strip():
            return []
        return [_Run(segment.segment_type, _whole_piece(segment))]

    lines: list[tuple[int, int, str]] = []
    offset = 0
    for raw in segment.text.split("\n"):
        if raw.strip():
            lead = len(raw) - len(raw.lstrip())
            lines.append((offset + lead, offset + len(raw.rstrip()), raw.strip()))
        offset += len(raw) + 1

    runs: list[_Run] = []
    current_kind: Literal["step", "warning", "prose"] | None = None
    current_start = current_end = 0
    for start, end, line in lines:
        marker = _line_kind(line)
        if marker is not None:
            if current_kind is not None:
                runs.append(_Run(current_kind, _piece(segment, current_start, current_end)))
            current_kind, current_start, current_end = marker, start, end
        elif current_kind is None:
            current_kind, current_start, current_end = "prose", start, end
        else:
            current_end = end
    if current_kind is not None:
        runs.append(_Run(current_kind, _piece(segment, current_start, current_end)))
    return runs


def atomize_section(section: Section, *, section_index: int = 0) -> list[AtomicUnit]:
    """把一个章节的正文切成原子单位，顺序与文档一致。

    参数：
        section: split_sections 输出的章节。
        section_index: 章节在文档中的序号，写入每个单位，供 4.3 与 4.4 按章节分组。

    返回：
        原子单位列表。没有正文的章节返回空列表。警告附着到步骤后，它不再单独出现在列表中。

    规则：
        - 编号步骤从编号行开始，直到下一个编号行或警告行为止。步骤不会被后续正文切开。
        - 子项片段（a.、b.）紧跟在步骤之后时并入该步骤，即使子项在下一个片段中。
        - 警告附着在同一章节中最近的前一个编号步骤上。多个警告按原有顺序放在步骤文字之前。
        - 没有前置步骤的警告作为 prose 单位保留，reason 为 STANDALONE_WARNING_REASON。
    """
    if not section.body:
        return []

    doc = section.body[0]
    blocks: list[_Block] = []
    last_kind: str | None = None
    for segment in section.body:
        if segment.segment_type in _TABLE_SEGMENT_TYPES:
            if segment.text.strip():
                blocks.append(
                    _Block("table_row", [_whole_piece(segment)], row_headers=_row_pairs(segment))
                )
                last_kind = "table_row"
            continue

        for run_index, run in enumerate(_split_runs(segment)):
            if (
                run_index == 0
                and run.kind == "prose"
                and last_kind == "step"
                and _SUBITEM_RE.match(run.piece.text)
            ):
                blocks[-1].pieces.append(run.piece)
                continue
            blocks.append(_Block(run.kind, [run.piece]))
            last_kind = run.kind

    last_step: _Block | None = None
    for block in blocks:
        if block.kind == "step":
            last_step = block
        elif block.kind == "warning":
            if last_step is None:
                block.reason = STANDALONE_WARNING_REASON
            else:
                last_step.warnings.extend(block.pieces)
                block.consumed = True

    units: list[AtomicUnit] = []
    for block in blocks:
        if block.consumed:
            continue
        if block.kind == "step":
            kind: AtomicKind = "warning_attached_step" if block.warnings else "step"
            pieces = (*block.warnings, *block.pieces)
            attached = tuple(piece.text for piece in block.warnings)
        elif block.kind == "table_row":
            kind, pieces, attached = "table_row", tuple(block.pieces), ()
        else:
            kind, pieces, attached = "prose", tuple(block.pieces), ()
        units.append(
            AtomicUnit(
                kind=kind,
                doc_id=doc.doc_id,
                source_name=doc.source_name,
                heading_path=section.heading_path,
                section_index=section_index,
                pieces=tuple(pieces),
                attached_warnings=attached,
                reason=block.reason,
                row_headers=block.row_headers,
            )
        )
    return units


def split_atomic_units(segments: Iterable[Segment]) -> list[AtomicUnit]:
    """把一份文档的片段切分为原子单位：先按章节（4.1），再在章节内识别步骤与警告（4.2）。

    参数与异常同 split_sections。返回的单位顺序与文档一致，每个单位的 section_index 标明所在章节。
    """
    units: list[AtomicUnit] = []
    for index, section in enumerate(split_sections(segments)):
        units.extend(atomize_section(section, section_index=index))
    return units


# ---------------------------------------------------------------------------
# 任务 4.3：表格与工作表分组
# ---------------------------------------------------------------------------

TABLE_HEADER_LABEL = "表头："

# 价格字段：表头键名含"价""price""金额""RMB""CNY""¥""￥"之一，且该列的值含数字（"待询"不算价格）。
_PRICE_KEY_RE = re.compile(r"价|price|金额|rmb|cny|[¥￥]", re.IGNORECASE)
# 价格金额：货币符号后接数字（"¥1,200"、"RMB 1200"），或数字后接"元"（"1200元"）。
_PRICE_AMOUNT_RE = re.compile(r"(?:[¥￥]|RMB|CNY)\s*\d|\d[\d,]*(?:\.\d+)?\s*元", re.IGNORECASE)
_DIGIT_RE = re.compile(r"\d")


def row_has_price(row_headers: Iterable[tuple[str, str]], text: str = "") -> bool:
    """判断一行是否带价格。满足下列任一条件即为 True：

    - 某个非空单元格含价格金额（"¥1,200"、"1200元"）；
    - 某个价格字段（表头键名含价格关键词）的值含数字；
    - 行文字含价格金额。这一条用于没有表头的行，它们只有 text 可用。

    参数：
        row_headers: (表头键名, 单元格值) 的序列，即 AtomicUnit.row_headers。
        text: 行的文字，即 AtomicUnit.text。
    """
    for key, value in row_headers:
        if not value:
            continue
        if _PRICE_AMOUNT_RE.search(value):
            return True
        if _PRICE_KEY_RE.search(key) and _DIGIT_RE.search(value):
            return True
    return bool(_PRICE_AMOUNT_RE.search(text))


@dataclass(frozen=True)
class TableRow:
    """表格组中的一行。

    text 为该行的“表头：值”文字（已标准化）。location 为工作表名加行号（如 "报价!r14"）、
    页码（如 "p3"）或表格行号（如 "table 1 row 2"），与 Segment.location 一致。
    """

    segment_id: str
    location: str
    text: str
    has_price: bool


@dataclass(frozen=True)
class TableGroup:
    """一组表格行（设计文档第 5 步，需求 4.4）。

    组由同一文档、同一章节、表头键名完全相同且连续的表格行组成，最多 table_rows_per_chunk 行。
    header 为标准化后的表头键名；表格没有表头时为空元组，此时 text 只含行文字。

    text 的第一行是“表头：键1；键2；…”，之后每行一行文字。表头在每组都出现，使每组单独阅读时
    都能看出列的含义。组内不拆分单行。
    """

    doc_id: str
    source_name: str
    heading_path: tuple[str, ...]
    section_index: int
    header: tuple[str, ...]
    rows: tuple[TableRow, ...]
    kind: Literal["table_group"] = "table_group"

    @property
    def text(self) -> str:
        lines = [f"{TABLE_HEADER_LABEL}{'；'.join(self.header)}"] if self.header else []
        lines.extend(row.text for row in self.rows)
        return "\n".join(lines)

    @property
    def locations(self) -> tuple[str, ...]:
        """按行顺序去重后的位置，例如 ("报价!r2", "报价!r3")。"""
        return tuple(dict.fromkeys(row.location for row in self.rows))

    @property
    def segment_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(row.segment_id for row in self.rows))

    @property
    def has_price(self) -> bool:
        return any(row.has_price for row in self.rows)

    @property
    def header_missing(self) -> bool:
        """表格没有表头时为 True。这种组没有表头可以重复，行文字即全部内容。"""
        return not self.header


ChunkUnit = AtomicUnit | TableGroup


def _header_keys(unit: AtomicUnit) -> tuple[str, ...]:
    return tuple(key for key, _ in unit.row_headers)


def _same_table(previous: AtomicUnit, unit: AtomicUnit) -> bool:
    """两行属于同一表格：同一文档、同一章节（同一工作表或同一标题路径）、表头键名完全相同。

    不同工作表的 heading_path 不同，因此不会合并。同一章节里表头不同的两个表也不会合并。
    """
    return (
        previous.doc_id == unit.doc_id
        and previous.section_index == unit.section_index
        and previous.heading_path == unit.heading_path
        and _header_keys(previous) == _header_keys(unit)
    )


def _make_group(rows: list[AtomicUnit]) -> TableGroup:
    table_rows: list[TableRow] = []
    for unit in rows:
        if len(unit.pieces) != 1:
            raise ValueError("表格行单位应只包含一个片段")
        piece = unit.pieces[0]
        table_rows.append(
            TableRow(
                segment_id=piece.segment_id,
                location=piece.location,
                text=unit.text,
                has_price=row_has_price(unit.row_headers, unit.text),
            )
        )
    first = rows[0]
    return TableGroup(
        doc_id=first.doc_id,
        source_name=first.source_name,
        heading_path=first.heading_path,
        section_index=first.section_index,
        header=_header_keys(first),
        rows=tuple(table_rows),
    )


def group_table_rows(units: Iterable[AtomicUnit], *, rows_per_chunk: int) -> list[ChunkUnit]:
    """把连续的表格行单位合并为表格组（设计文档第 5 步，需求 4.4）。其他单位原样保留，顺序不变。

    参数：
        units: split_atomic_units 或 atomize_section 的输出，顺序与文档一致。
        rows_per_chunk: 每组最多行数，即 pipeline.yaml 中的 chunking.table_rows_per_chunk（默认 8）。

    返回：
        与输入顺序一致的列表。表格行被替换为 TableGroup，其余单位仍是 AtomicUnit。

    分组规则：
        - 同一表格的连续行按顺序切成每组最多 rows_per_chunk 行，最后一组可以较少。
        - 同一表格的判断见 _same_table。遇到非表格单位（段落、步骤等）时，前后两段表格分开。
        - 每组都带表头。带价格的行与表头在同一组，因为每组都有表头。
        - 单行不拆分。没有表头的表格仍按同样的行数切分，组的 header 为空元组。

    异常：
        ValueError: rows_per_chunk 不是不小于 1 的整数。
    """
    if isinstance(rows_per_chunk, bool) or not isinstance(rows_per_chunk, int) or rows_per_chunk < 1:
        raise ValueError(f"rows_per_chunk 必须为不小于 1 的整数，实际为 {rows_per_chunk!r}")

    output: list[ChunkUnit] = []
    run: list[AtomicUnit] = []

    def flush() -> None:
        for start in range(0, len(run), rows_per_chunk):
            output.append(_make_group(run[start : start + rows_per_chunk]))
        run.clear()

    for unit in units:
        if unit.kind != "table_row":
            flush()
            output.append(unit)
            continue
        if run and not _same_table(run[-1], unit):
            flush()
        run.append(unit)
    flush()
    return output
