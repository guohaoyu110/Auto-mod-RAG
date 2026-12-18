"""XLSX 解析器的单元测试（任务 2.3）。

工作簿全部在 tmp_path 中由 openpyxl 生成，不使用 corpus/ 中的文件。
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from pathlib import Path

import pytest
from openpyxl import Workbook

from autmod.ingest.parse_xlsx import XlsxParseError, parse_xlsx

DOC_ID = "doc-xlsx-001"


def _save(wb: Workbook, path: Path) -> Path:
    wb.save(path)
    return path


def _new_workbook() -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)
    return wb


def test_each_worksheet_is_read_in_workbook_order(tmp_path: Path) -> None:
    wb = _new_workbook()
    first = wb.create_sheet("报价")
    first.append(["SKU", "价格"])
    first.append(["BRK-1234A", 1200])
    first.append(["SUS-5678B", 3400])
    second = wb.create_sheet("适配")
    second.append(["车型", "备注"])
    second.append(["Golf 8", "需要改装支架"])
    path = _save(wb, tmp_path / "price.xlsx")

    result = parse_xlsx(path, doc_id=DOC_ID)

    assert [s.sheet_name for s in result.sheets] == ["报价", "适配"]
    assert [s.segment_count for s in result.sheets] == [2, 1]
    assert [seg.location for seg in result.segments] == ["报价!r2", "报价!r3", "适配!r2"]
    assert [seg.heading_path for seg in result.segments] == [("报价",), ("报价",), ("适配",)]
    assert all(seg.segment_type == "sheet_row" for seg in result.segments)


def test_header_row_maps_every_cell_to_its_header(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["SKU", "价格", "口径"])
    ws.append(["BRK-1234A", 1200, "含税"])
    path = _save(wb, tmp_path / "price.xlsx")

    (segment,) = parse_xlsx(path, doc_id=DOC_ID).segments

    assert segment.row_headers == {"SKU": "BRK-1234A", "价格": "1200", "口径": "含税"}
    assert segment.text == "SKU: BRK-1234A；价格: 1200；口径: 含税"
    assert segment.raw_text == segment.text


def test_header_is_the_first_non_empty_row_and_summary_reports_it(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append([None, None])
    ws.append([None, None])
    ws.append(["SKU", "价格"])
    ws.append(["BRK-1234A", 1200])
    path = _save(wb, tmp_path / "blank_top.xlsx")

    result = parse_xlsx(path, doc_id=DOC_ID)

    assert result.sheets[0].header_row == 3
    (segment,) = result.segments
    assert segment.location == "报价!r4"
    assert segment.row_headers == {"SKU": "BRK-1234A", "价格": "1200"}


def test_horizontal_merge_fills_every_column_to_the_right(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("适配")
    ws.append(["车型", "排量", "驱动", "价格"])
    ws.append(["Golf 8", "2.0T 四驱", None, 1200])
    ws.merge_cells("B2:C2")
    path = _save(wb, tmp_path / "merge_h.xlsx")

    (segment,) = parse_xlsx(path, doc_id=DOC_ID).segments

    assert segment.row_headers == {
        "车型": "Golf 8",
        "排量": "2.0T 四驱",
        "驱动": "2.0T 四驱",
        "价格": "1200",
    }


def test_vertical_merge_fills_every_row_below_the_top_left_cell(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["品牌", "SKU", "价格"])
    ws.append(["大众", "BRK-1234A", 1200])
    ws.append([None, "BRK-1235A", 1300])
    ws.append([None, "BRK-1236A", 1400])
    ws.merge_cells("A2:A4")
    path = _save(wb, tmp_path / "merge_v.xlsx")

    segments = parse_xlsx(path, doc_id=DOC_ID).segments

    assert [seg.row_headers["品牌"] for seg in segments] == ["大众", "大众", "大众"]
    assert [seg.row_headers["SKU"] for seg in segments] == ["BRK-1234A", "BRK-1235A", "BRK-1236A"]
    assert [seg.location for seg in segments] == ["报价!r2", "报价!r3", "报价!r4"]


def test_merged_block_fills_both_directions_and_keeps_unmerged_columns(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("适配")
    ws.append(["品牌", "车系", "排量", "价格"])
    # 合并块 A2:B3 只保留左上角的值，其余单元格由解析器填充。
    ws.append(["大众", None, "2.0T", 1200])
    ws.append([None, None, "1.4T", 900])
    ws.merge_cells("A2:B3")
    path = _save(wb, tmp_path / "merge_block.xlsx")

    segments = parse_xlsx(path, doc_id=DOC_ID).segments

    assert [(seg.row_headers["品牌"], seg.row_headers["车系"]) for seg in segments] == [
        ("大众", "大众"),
        ("大众", "大众"),
    ]
    assert [seg.row_headers["排量"] for seg in segments] == ["2.0T", "1.4T"]


def test_blank_rows_between_and_after_data_produce_no_segments(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["SKU", "价格"])
    ws.append(["BRK-1234A", 1200])
    ws.append([None, None])
    ws.append(["", None])
    ws.append(["SUS-5678B", 3400])
    ws.append([None, None])
    path = _save(wb, tmp_path / "blank_rows.xlsx")

    result = parse_xlsx(path, doc_id=DOC_ID)

    assert [seg.location for seg in result.segments] == ["报价!r2", "报价!r5"]
    assert result.sheets[0].segment_count == 2


def test_empty_worksheet_yields_no_segments_and_no_header(tmp_path: Path) -> None:
    wb = _new_workbook()
    wb.create_sheet("空表")
    ws = wb.create_sheet("有数据")
    ws.append(["SKU"])
    ws.append(["BRK-1234A"])
    path = _save(wb, tmp_path / "empty_sheet.xlsx")

    result = parse_xlsx(path, doc_id=DOC_ID)

    assert result.sheets[0].sheet_name == "空表"
    assert result.sheets[0].header_row is None
    assert result.sheets[0].segment_count == 0
    assert [seg.location for seg in result.segments] == ["有数据!r2"]


def test_numbers_dates_and_empty_cells_are_rendered_as_text(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["SKU", "价格", "折扣", "生效日期", "备注"])
    ws.append(["BRK-1234A", 1200.0, 0.85, datetime(2025, 8, 1), None])
    ws.append(["SUS-5678B", 3400, None, date(2025, 9, 15), "含安装"])
    path = _save(wb, tmp_path / "types.xlsx")

    first, second = parse_xlsx(path, doc_id=DOC_ID).segments

    assert first.row_headers == {
        "SKU": "BRK-1234A",
        "价格": "1200",
        "折扣": "0.85",
        "生效日期": "2025-08-01",
        "备注": "",
    }
    assert "备注" not in first.text
    assert second.row_headers["折扣"] == ""
    assert second.row_headers["生效日期"] == "2025-09-15"


def test_duplicate_headers_are_disambiguated(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["价格", "价格", "价格#2"])
    ws.append([1000, 1100, 1200])
    path = _save(wb, tmp_path / "dup_headers.xlsx")

    (segment,) = parse_xlsx(path, doc_id=DOC_ID).segments

    assert list(segment.row_headers) == ["价格", "价格#2", "价格#2#2"]
    assert list(segment.row_headers.values()) == ["1000", "1100", "1200"]


def test_column_without_header_but_with_data_uses_its_column_letter(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["SKU", None, "价格"])
    ws.append(["BRK-1234A", "备用", 1200])
    path = _save(wb, tmp_path / "no_header_cell.xlsx")

    (segment,) = parse_xlsx(path, doc_id=DOC_ID).segments

    assert segment.row_headers == {"SKU": "BRK-1234A", "B": "备用", "价格": "1200"}


def test_each_segment_records_source_document_metadata(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["SKU"])
    ws.append(["BRK-1234A"])
    ws.append(["SUS-5678B"])
    path = _save(wb, tmp_path / "meta.xlsx")
    expected_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    segments = parse_xlsx(path, doc_id=DOC_ID).segments

    assert len(segments) == 2
    assert {seg.source_name for seg in segments} == {"meta.xlsx"}
    assert {seg.doc_id for seg in segments} == {DOC_ID}
    assert {seg.content_hash for seg in segments} == {expected_hash}
    assert len({seg.segment_id for seg in segments}) == 2


def test_source_name_argument_overrides_file_name(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["SKU"])
    ws.append(["BRK-1234A"])
    path = _save(wb, tmp_path / "tmp_123.xlsx")

    (segment,) = parse_xlsx(path, doc_id=DOC_ID, source_name="2025报价单.xlsx").segments

    assert segment.source_name == "2025报价单.xlsx"


def test_corrupt_file_raises_parse_error_naming_the_file(tmp_path: Path) -> None:
    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"this is not a spreadsheet at all")

    with pytest.raises(XlsxParseError, match="broken.xlsx"):
        parse_xlsx(path, doc_id=DOC_ID)


def test_truncated_workbook_raises_parse_error(tmp_path: Path) -> None:
    wb = _new_workbook()
    ws = wb.create_sheet("报价")
    ws.append(["SKU", "价格"])
    for i in range(200):
        ws.append([f"BRK-{1000 + i}A", i])
    full = tmp_path / "full.xlsx"
    wb.save(full)
    truncated = tmp_path / "truncated.xlsx"
    truncated.write_bytes(full.read_bytes()[: full.stat().st_size // 2])

    with pytest.raises(XlsxParseError, match="truncated.xlsx"):
        parse_xlsx(truncated, doc_id=DOC_ID)


def test_missing_file_raises_parse_error(tmp_path: Path) -> None:
    with pytest.raises(XlsxParseError, match="无法打开"):
        parse_xlsx(tmp_path / "does_not_exist.xlsx", doc_id=DOC_ID)
