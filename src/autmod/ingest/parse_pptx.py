"""PPTX 解析器（任务 2.13，需求 1.1、1.2、1.4）。

按幻灯片顺序（从 1 开始）遍历每张幻灯片的形状，输出 Segment 列表：
- 标题占位符的文字生成 heading 片段。标题文字是该幻灯片所有片段的 heading_path；没有标题的幻灯片，
  heading_path 为空元组。
- 其他文本框、占位符和分组中的文字，每个非空段落生成一个 prose 片段（与 parse_docx 的段落规则一致）。
- 表格的第一行作为表头；每个非空数据行生成一个 table_row 片段，row_headers 把表头映射到单元格文字。
  合并单元格的值填充到整个合并区域；text 中每个合并单元格只出现一次。表头映射与 text 格式复用 table_text。
- location：标题和正文为 "slide <n>"；表格行为 "slide <n> table <t> row <r>"，与 parse_docx 一致。
  n 是幻灯片序号，t 是该幻灯片上第几个表格（从 1 开始，按形状顺序），r 是表格中的物理行号，表头为第 1 行。
- 备注页（notes）、图片和图表不作为正文，忽略。
- content_hash 是源文件字节的 SHA-256。

文本未做标准化：只去掉首尾空白。无法打开或损坏的文件抛出 PptxParseError。
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.shapes.group import GroupShape

from autmod.ingest.segment import Segment
from autmod.ingest.table_text import header_names, row_text

_LINE_BREAK = "\v"


class PptxParseError(Exception):
    """PPTX 文件无法打开或解析。消息中包含文件名与底层原因。"""


def parse_pptx(path: str | Path, doc_id: str) -> list[Segment]:
    """解析一份 PPTX 文件，按幻灯片顺序返回片段。

    参数：
        path: PPTX 文件路径。
        doc_id: 文档编号，由调用方提供；片段编号为 f"{doc_id}:{index}"。

    返回：
        按幻灯片顺序排列的 Segment 列表。空文本、空白表格行和空幻灯片不生成片段。

    异常：
        ValueError: doc_id 为空。
        PptxParseError: 文件无法读取、不是有效的 PPTX，或内容结构不合法。
    """
    if not doc_id:
        raise ValueError("doc_id 不能为空")

    source = Path(path)
    source_name = source.name
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise PptxParseError(f"无法读取 PPTX 文件 {source_name}：{exc}") from exc

    content_hash = hashlib.sha256(data).hexdigest()
    try:
        presentation = Presentation(io.BytesIO(data))
        return _extract_segments(presentation, doc_id, source_name, content_hash)
    except Exception as exc:
        raise PptxParseError(
            f"无法解析 PPTX 文件 {source_name}（{type(exc).__name__}：{exc}）"
        ) from exc


def _extract_segments(
    presentation: Any, doc_id: str, source_name: str, content_hash: str
) -> list[Segment]:
    segments: list[Segment] = []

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

    for slide_no, slide in enumerate(presentation.slides, start=1):
        location = f"slide {slide_no}"
        title_shape = slide.shapes.title
        title = _title_text(title_shape)
        heading_path: tuple[str, ...] = (title,) if title else ()
        title_id = title_shape.shape_id if title_shape is not None else None
        table_no = 0

        for shape in _iter_shapes(slide.shapes):
            if shape.shape_id == title_id:
                if title:
                    add("heading", location, title, heading_path, None)
            elif shape.has_table:
                table_no += 1
                _add_table_rows(shape.table, f"{location} table {table_no}", heading_path, add)
            elif shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    text = _paragraph_text(paragraph)
                    if text:
                        add("prose", location, text, heading_path, None)

    return segments


def _iter_shapes(shapes: Any) -> Iterator[Any]:
    """按幻灯片中的顺序产出形状；分组形状展开为其中的子形状。"""
    for shape in shapes:
        if isinstance(shape, GroupShape):
            yield from _iter_shapes(shape.shapes)
        else:
            yield shape


def _title_text(title_shape: Any) -> str:
    """标题的文字：各段落非空文字以空格连接。没有标题形状时为空字符串。"""
    if title_shape is None or not title_shape.has_text_frame:
        return ""
    lines = [_paragraph_text(paragraph) for paragraph in title_shape.text_frame.paragraphs]
    return " ".join(line for line in lines if line)


def _paragraph_text(paragraph: Any) -> str:
    """段落文字：软换行（\\v）转为换行符，去掉首尾空白。"""
    return paragraph.text.replace(_LINE_BREAK, "\n").strip()


def _cell_text(cell: Any) -> str:
    """单元格文字：各非空段落以换行连接，与 parse_docx 的单元格规则一致。"""
    lines = []
    for paragraph in cell.text_frame.paragraphs:
        line = _paragraph_text(paragraph)
        if line:
            lines.append(line)
    return "\n".join(lines)


def _table_grid(table: Any) -> tuple[list[list[str]], list[list[int]]]:
    """把表格展开为等宽网格。

    返回 (values, origins)：
    - values[r][c] 是第 r 行第 c 列的文字；合并区域的值填充到区域内的每个单元格。
    - origins[r][c] 是这个值所属的物理单元格编号。同一行中编号相同的列属于同一个水平合并单元格。
    """
    n_rows = len(table.rows)
    n_cols = len(table.columns)
    values = [[_cell_text(table.cell(r, c)) for c in range(n_cols)] for r in range(n_rows)]
    origins = [[r * n_cols + c for c in range(n_cols)] for r in range(n_rows)]

    for r in range(n_rows):
        for c in range(n_cols):
            cell = table.cell(r, c)
            if not cell.is_merge_origin:
                continue
            origin = r * n_cols + c
            for dr in range(cell.span_height):
                for dc in range(cell.span_width):
                    if r + dr < n_rows and c + dc < n_cols:
                        values[r + dr][c + dc] = values[r][c]
                        origins[r + dr][c + dc] = origin
    return values, origins


def _add_table_rows(
    table: Any,
    table_location: str,
    heading_path: tuple[str, ...],
    add: Any,
) -> None:
    """为表格的每个非空数据行生成一个 table_row 片段。第一行是表头。
    table_location 形如 "slide <n> table <t>"，行的 location 为其后加 " row <r>"。
    """
    grid, origins = _table_grid(table)
    if not grid:
        return
    names = header_names(grid[0])
    for row_index in range(1, len(grid)):
        values = grid[row_index]
        if not any(values):
            continue
        row_headers = dict(zip(names, values))
        text = row_text(names, values, origins[row_index])
        add("table_row", f"{table_location} row {row_index + 1}", text, heading_path, row_headers)
