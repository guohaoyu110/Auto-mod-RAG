"""XLSX 解析器（任务 2.3）。

逐个工作表（按工作簿中的顺序）读取 .xlsx 文件：
- 第一个非空行作为表头；表头之前的空行跳过。
- 每个数据行生成一个 sheet_row 片段，row_headers 把每个表头映射到该行的单元格值（需求 1.3）。
- 合并区域的左上角值向下、向右填充到区域内所有单元格，使每一行都有完整的值。
- 片段的 location 为 "<工作表名>!r<行号>"，行号是工作表中的实际行号（从 1 开始）。
- 全部为空的行不生成片段。
- 无法打开或内容损坏的文件抛出 XlsxParseError（需求 1.2）。

本模块不做清洗、去重或切块，文字保持单元格的原始内容（去掉首尾空白）。
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from autmod.ingest.segment import Segment

_PAIR_SEPARATOR = "；"


class XlsxParseError(ValueError):
    """XLSX 文件无法打开或内容损坏。消息中包含文件名和底层原因。"""


@dataclass(frozen=True)
class SheetSummary:
    """单个工作表的解析概况，用于批次报告。

    header_row 为表头所在的工作表行号（从 1 开始）；工作表没有任何非空单元格时为 None。
    """

    sheet_name: str
    header_row: int | None
    segment_count: int


@dataclass(frozen=True)
class XlsxParseResult:
    segments: list[Segment]
    sheets: list[SheetSummary]


def parse_xlsx(path: Path | str, *, doc_id: str, source_name: str | None = None) -> XlsxParseResult:
    """解析一个 .xlsx 文件，返回所有工作表的 sheet_row 片段。

    参数：
        path: 文件路径。
        doc_id: 文档编号，写入每个片段。
        source_name: 源文件名。默认使用 path 的文件名部分。

    异常：
        XlsxParseError: 文件不存在、无法打开、不是有效的 XLSX，或内容损坏。
    """
    file_path = Path(path)
    display_name = source_name if source_name is not None else file_path.name

    try:
        data = file_path.read_bytes()
    except OSError as exc:
        raise XlsxParseError(f"无法打开 XLSX 文件 {display_name}：{exc.strerror or exc}") from exc

    content_hash = hashlib.sha256(data).hexdigest()

    try:
        # data_only=True 读取公式的缓存结果。没有缓存结果的公式单元格为 None。
        workbook = load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:
        raise XlsxParseError(
            f"无法解析 XLSX 文件 {display_name}（{type(exc).__name__}：{exc}）"
        ) from exc

    try:
        segments: list[Segment] = []
        sheets: list[SheetSummary] = []
        for worksheet in workbook.worksheets:
            sheet_segments, header_row = _parse_sheet(
                worksheet,
                doc_id=doc_id,
                source_name=display_name,
                content_hash=content_hash,
                first_index=len(segments),
            )
            segments.extend(sheet_segments)
            sheets.append(
                SheetSummary(
                    sheet_name=worksheet.title,
                    header_row=header_row,
                    segment_count=len(sheet_segments),
                )
            )
    except Exception as exc:
        raise XlsxParseError(
            f"XLSX 文件 {display_name} 内容损坏，无法读取工作表（{type(exc).__name__}：{exc}）"
        ) from exc
    finally:
        workbook.close()

    return XlsxParseResult(segments=segments, sheets=sheets)


def _parse_sheet(
    worksheet: Worksheet,
    *,
    doc_id: str,
    source_name: str,
    content_hash: str,
    first_index: int,
) -> tuple[list[Segment], int | None]:
    """解析一个工作表。返回 (片段列表, 表头行号)。空工作表返回 ([], None)。"""
    grid = _filled_grid(worksheet)
    header_idx = next((i for i, row in enumerate(grid) if any(row)), None)
    if header_idx is None:
        return [], None

    columns = _header_columns(grid, header_idx)
    sheet_name = worksheet.title

    segments: list[Segment] = []
    for row_idx in range(header_idx + 1, len(grid)):
        row = grid[row_idx]
        if not any(row):
            continue
        row_headers = {key: row[col] for col, key in columns}
        text = _PAIR_SEPARATOR.join(
            f"{key}: {value}" for key, value in row_headers.items() if value
        )
        segments.append(
            Segment(
                segment_id=f"{doc_id}:{first_index + len(segments)}",
                doc_id=doc_id,
                source_name=source_name,
                location=f"{sheet_name}!r{row_idx + 1}",
                segment_type="sheet_row",
                text=text,
                raw_text=text,
                heading_path=(sheet_name,),
                row_headers=row_headers,
                content_hash=content_hash,
            )
        )
    return segments, header_idx + 1


def _filled_grid(worksheet: Worksheet) -> list[list[str]]:
    """读取工作表为二维文本表格，并把合并区域的左上角值填充到整个区域。

    返回的 grid[r][c] 对应工作表第 r+1 行、第 c+1 列，所有值都已转为去除首尾空白的文本。
    """
    merged = list(worksheet.merged_cells.ranges)
    n_rows = max([worksheet.max_row or 0] + [rng.max_row for rng in merged])
    n_cols = max([worksheet.max_column or 0] + [rng.max_col for rng in merged])

    raw: list[list[Any]] = [[None] * n_cols for _ in range(n_rows)]
    for r, values in enumerate(worksheet.iter_rows(values_only=True)):
        for c, value in enumerate(values):
            raw[r][c] = value

    for rng in merged:
        top_left = raw[rng.min_row - 1][rng.min_col - 1]
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                raw[r - 1][c - 1] = top_left

    return [[_cell_text(value) for value in row] for row in raw]


def _header_columns(grid: list[list[str]], header_idx: int) -> list[tuple[int, str]]:
    """返回需要输出的列：(列下标, 表头键)。

    - 表头单元格非空的列都输出。
    - 表头为空但数据行中有值的列，用列字母（如 "C"）作为表头键。
    - 表头与数据都为空的列不输出。
    - 重复的表头键追加 "#2"、"#3"，保证每个键唯一。
    """
    data_rows = grid[header_idx + 1 :]
    n_cols = len(grid[header_idx])

    used: set[str] = set()
    columns: list[tuple[int, str]] = []
    for col in range(n_cols):
        header_text = grid[header_idx][col]
        has_data = any(row[col] for row in data_rows)
        if not header_text and not has_data:
            continue
        base = header_text if header_text else get_column_letter(col + 1)
        key = base
        suffix = 2
        while key in used:
            key = f"{base}#{suffix}"
            suffix += 1
        used.add(key)
        columns.append((col, key))
    return columns


def _cell_text(value: Any) -> str:
    """把单元格的值转为文本。整数值的浮点数去掉小数点，日期只保留日期部分（午夜时）。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        if value.time() == time(0, 0):
            return value.date().isoformat()
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()
