"""DOCX 解析器（任务 2.2，需求 1.1、1.3、1.4）。

按正文中的先后顺序遍历段落和表格，输出 Segment 列表：
- 普通段落生成 prose 片段。Heading 样式（及 Title 样式）的段落生成 heading 片段，并维护 heading_path。
  heading 片段的 heading_path 包含它自己，正文片段的 heading_path 是它所在的标题链。
- 表格的第一行作为表头；每个数据行生成一个 table_row 片段，row_headers 把表头映射到该行的单元格值。
- 合并单元格从 XML 读取：gridSpan（水平合并）的值复制到它覆盖的每一列；vMerge（垂直合并）的续行
  取上方单元格的值，使每一行都包含完整的值。同一个合并单元格在一行的 text 中只出现一次，
  row_headers 中则每一列都有值。
- location：段落为 "para <n>"（正文中顶层段落的 1 开始序号）；表格行为 "table <t> row <r>"
  （t 是正文中第几个表格，从 1 开始；r 是表格中的物理行号，表头为第 1 行）。
- content_hash 是源文件字节的 SHA-256。

文本未做标准化：text 与 raw_text 只去掉首尾空白，标准化由清洗步骤（任务 2.8）完成。
无法打开或损坏的文件抛出 DocxParseError，由批次逻辑记入批次报告。
"""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement
from docx.text.paragraph import Paragraph

from autmod.ingest.segment import Segment
from autmod.ingest.table_text import header_names, row_text

_HEADING_NAME_RE = re.compile(r"^(?:heading|标题)\s*([1-9])$")
_TITLE_NAMES = frozenset({"title", "标题"})


class DocxParseError(Exception):
    """DOCX 文件无法打开或解析。消息中包含文件名与底层原因。"""


def parse_docx(path: str | Path, doc_id: str) -> list[Segment]:
    """解析一份 DOCX 文件，按文档顺序返回片段。

    参数：
        path: DOCX 文件路径。
        doc_id: 文档编号，由调用方（语料清单）提供；片段编号为 f"{doc_id}:{index}"。

    返回：
        按正文顺序排列的 Segment 列表。空段落、空白表格行不生成片段。

    异常：
        ValueError: doc_id 为空。
        DocxParseError: 文件无法读取、不是有效的 DOCX，或内容结构不合法。
    """
    if not doc_id:
        raise ValueError("doc_id 不能为空")

    source = Path(path)
    source_name = source.name
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise DocxParseError(f"无法读取 DOCX 文件 {source_name}：{exc}") from exc

    content_hash = hashlib.sha256(data).hexdigest()
    try:
        document = Document(io.BytesIO(data))
        return _extract_segments(document, doc_id, source_name, content_hash)
    except Exception as exc:
        raise DocxParseError(
            f"无法解析 DOCX 文件 {source_name}（{type(exc).__name__}：{exc}）"
        ) from exc


def _extract_segments(
    document: DocxDocument, doc_id: str, source_name: str, content_hash: str
) -> list[Segment]:
    segments: list[Segment] = []
    heading_stack: list[tuple[int, str]] = []
    paragraph_no = 0
    table_no = 0

    def add(
        segment_type: str,
        location: str,
        text: str,
        heading_path: tuple[str, ...],
        row_headers: dict[str, str] | None,
    ) -> None:
        segments.append(
            Segment(
                segment_id=f"{doc_id}:{len(segments)}",
                doc_id=doc_id,
                source_name=source_name,
                location=location,
                segment_type=segment_type,  # type: ignore[arg-type]
                text=text,
                raw_text=text,
                heading_path=heading_path,
                row_headers=row_headers,
                content_hash=content_hash,
            )
        )

    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph_no += 1
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            if not text:
                continue
            level = _heading_level(paragraph)
            if level is not None:
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, text))
                path = tuple(title for _, title in heading_stack)
                add("heading", f"para {paragraph_no}", text, path, None)
            else:
                path = tuple(title for _, title in heading_stack)
                add("prose", f"para {paragraph_no}", text, path, None)
        elif child.tag == qn("w:tbl"):
            table_no += 1
            path = tuple(title for _, title in heading_stack)
            grid, origins = _table_grid(child, document)
            if not grid:
                continue
            names = header_names(grid[0])
            for row_index in range(1, len(grid)):
                values = grid[row_index]
                if not any(values):
                    continue
                row_headers = dict(zip(names, values))
                text = row_text(names, values, origins[row_index])
                add("table_row", f"table {table_no} row {row_index + 1}", text, path, row_headers)

    return segments


def _heading_level(paragraph: Paragraph) -> int | None:
    """返回段落的标题级别；不是标题样式时返回 None。Title 样式视为 1 级。"""
    style = paragraph.style
    if style is None or not style.name:
        return None
    name = style.name.strip().lower()
    match = _HEADING_NAME_RE.match(name)
    if match:
        return int(match.group(1))
    if name in _TITLE_NAMES:
        return 1
    return None


def _cell_text(tc: BaseOxmlElement, document: DocxDocument) -> str:
    """单元格文字：取单元格内所有段落（含嵌套表格中的段落），非空段落以换行连接。"""
    lines = []
    for p in tc.iter(qn("w:p")):
        line = Paragraph(p, document).text.strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _grid_span(tc: BaseOxmlElement) -> int:
    """返回 gridSpan 水平跨列数；没有 gridSpan 时为 1。"""
    tc_pr = tc.find(qn("w:tcPr"))
    if tc_pr is None:
        return 1
    grid_span = tc_pr.find(qn("w:gridSpan"))
    if grid_span is None:
        return 1
    span = int(grid_span.get(qn("w:val"), "1"))
    if span < 1:
        raise ValueError(f"gridSpan 取值不合法：{span}")
    return span


def _is_vmerge_continuation(tc: BaseOxmlElement) -> bool:
    """vMerge 续行的判断：有 vMerge 元素且 val 不是 "restart"。OOXML 中缺省的 val 为 "continue"。"""
    tc_pr = tc.find(qn("w:tcPr"))
    if tc_pr is None:
        return False
    v_merge = tc_pr.find(qn("w:vMerge"))
    if v_merge is None:
        return False
    return v_merge.get(qn("w:val"), "continue") != "restart"


def _table_grid(
    tbl: BaseOxmlElement, document: DocxDocument
) -> tuple[list[list[str]], list[list[int | None]]]:
    """把表格展开为等宽网格。

    返回 (values, origins)：
    - values[r][c] 是第 r 行第 c 列的文字（水平和垂直合并的值已填充）。
    - origins[r][c] 是这个值所属的物理单元格编号；同一行中相同编号的列属于同一个水平合并单元格。
      网格外的补位列为 None。
    """
    rows = tbl.findall(qn("w:tr"))
    tbl_grid = tbl.find(qn("w:tblGrid"))
    declared_width = 0 if tbl_grid is None else len(tbl_grid.findall(qn("w:gridCol")))

    values: list[list[str]] = []
    origins: list[list[int | None]] = []
    next_origin = 0
    for row_index, tr in enumerate(rows):
        row_values: list[str] = []
        row_origins: list[int | None] = []
        for tc in tr.findall(qn("w:tc")):
            span = _grid_span(tc)
            start = len(row_values)
            if _is_vmerge_continuation(tc) and row_index > 0:
                above_values = values[row_index - 1]
                above_origins = origins[row_index - 1]
                for col in range(start, start + span):
                    row_values.append(above_values[col] if col < len(above_values) else "")
                    row_origins.append(above_origins[col] if col < len(above_origins) else None)
            else:
                text = _cell_text(tc, document)
                row_values.extend([text] * span)
                row_origins.extend([next_origin] * span)
                next_origin += 1
        values.append(row_values)
        origins.append(row_origins)

    width = max([declared_width] + [len(row) for row in values])
    for row_values, row_origins in zip(values, origins):
        padding = width - len(row_values)
        row_values.extend([""] * padding)
        row_origins.extend([None] * padding)
    return values, origins
