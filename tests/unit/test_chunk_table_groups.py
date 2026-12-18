"""表格与工作表分组的单元测试（任务 4.3，需求 4.4）。
片段直接用 Segment 构造，测试分组规则本身。最后两个测试使用真实的 Markdown 与 XLSX 解析器，
检查表头、位置和价格判断能从解析结果一路传到分组结果。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook

from autmod.ingest.chunk import (
    AtomicUnit,
    TableGroup,
    group_table_rows,
    row_has_price,
    split_atomic_units,
)
from autmod.ingest.parse_text import parse_markdown
from autmod.ingest.parse_xlsx import parse_xlsx
from autmod.ingest.segment import Segment


def _row(
    index: int,
    headers: dict[str, str] | None,
    *,
    heading_path: tuple[str, ...] = ("报价",),
    location: str | None = None,
    doc_id: str = "doc1",
    segment_type: str = "sheet_row",
    text: str | None = None,
) -> Segment:
    """表格行片段。headers 为 None 时模拟没有表头的表格行，此时用 text 作为行文字。"""
    if headers is None:
        row_text = text or ""
    else:
        row_text = "；".join(f"{key}：{value}" for key, value in headers.items() if value)
    return Segment(
        segment_id=f"{doc_id}:{index}",
        doc_id=doc_id,
        source_name="price.xlsx",
        location=location if location is not None else f"报价!r{index + 2}",
        segment_type=segment_type,  # type: ignore[arg-type]
        text=row_text,
        raw_text=row_text,
        heading_path=heading_path,
        row_headers=headers,
        content_hash="hash",
    )


def _prose(index: int, text: str, heading_path: tuple[str, ...] = ("报价",)) -> Segment:
    return Segment(
        segment_id=f"doc1:{index}",
        doc_id="doc1",
        source_name="price.xlsx",
        location=f"p{index}",
        segment_type="prose",
        text=text,
        raw_text=text,
        heading_path=heading_path,
        row_headers=None,
        content_hash="hash",
    )


def _priced(index: int) -> dict[str, str]:
    return {"型号": f"BRK-{index:04d}", "价格": str(1000 + index)}


def _units(*segments: Segment) -> list[AtomicUnit]:
    return split_atomic_units(segments)


def test_rows_are_split_into_groups_of_at_most_n_rows() -> None:
    segments = [_row(i, _priced(i)) for i in range(10)]
    groups = group_table_rows(_units(*segments), rows_per_chunk=4)

    assert all(isinstance(group, TableGroup) for group in groups)
    assert [len(group.rows) for group in groups] == [4, 4, 2]
    assert [row.segment_id for group in groups for row in group.rows] == [s.segment_id for s in segments]


def test_every_group_repeats_header_as_first_line() -> None:
    segments = [_row(i, _priced(i)) for i in range(5)]
    groups = group_table_rows(_units(*segments), rows_per_chunk=2)

    assert len(groups) == 3
    for group in groups:
        lines = group.text.split("\n")
        assert lines[0] == "表头：型号；价格"
        assert len(lines) == len(group.rows) + 1
        assert group.header == ("型号", "价格")


def test_priced_row_stays_in_group_with_header() -> None:
    segments = [
        _row(0, {"型号": "BRK-0000", "价格": ""}),
        _row(1, {"型号": "BRK-0001", "价格": ""}),
        _row(2, {"型号": "BRK-0002", "价格": "1280"}),
        _row(3, {"型号": "BRK-0003", "价格": "1380"}),
    ]
    groups = group_table_rows(_units(*segments), rows_per_chunk=2)

    assert [group.has_price for group in groups] == [False, True]
    assert [row.has_price for row in groups[1].rows] == [True, True]
    for group in groups:
        assert not group.header_missing
        assert group.text.startswith("表头：型号；价格\n")


def test_different_sheets_with_same_headers_are_not_merged() -> None:
    segments = [
        _row(0, _priced(0), heading_path=("报价",), location="报价!r2"),
        _row(1, _priced(1), heading_path=("报价",), location="报价!r3"),
        _row(2, _priced(2), heading_path=("库存",), location="库存!r2"),
    ]
    groups = group_table_rows(_units(*segments), rows_per_chunk=8)

    assert [group.heading_path for group in groups] == [("报价",), ("库存",)]
    assert [len(group.rows) for group in groups] == [2, 1]
    assert groups[1].locations == ("库存!r2",)
    assert groups[0].section_index != groups[1].section_index


def test_table_split_by_prose_becomes_two_groups_and_prose_is_kept() -> None:
    segments = [
        _row(0, _priced(0)),
        _row(1, _priced(1)),
        _prose(2, "注：以上价格含税。"),
        _row(3, _priced(3)),
        _row(4, _priced(4)),
    ]
    output = group_table_rows(_units(*segments), rows_per_chunk=8)

    assert [type(unit).__name__ for unit in output] == ["TableGroup", "AtomicUnit", "TableGroup"]
    assert output[1].kind == "prose"
    assert output[1].text == "注：以上价格含税。"


def test_tables_with_different_headers_in_same_section_are_not_merged() -> None:
    segments = [
        _row(0, {"型号": "BRK-0000", "价格": "1280"}),
        _row(1, {"型号": "BRK-0001", "价格": "1380"}),
        _row(2, {"SKU": "BRK-0002", "售价": "1480"}),
        _row(3, {"SKU": "BRK-0003", "售价": "1580"}),
    ]
    groups = group_table_rows(_units(*segments), rows_per_chunk=8)

    assert [group.header for group in groups] == [("型号", "价格"), ("SKU", "售价")]
    assert [len(group.rows) for group in groups] == [2, 2]


def test_headerless_rows_are_grouped_by_row_count_without_header_line() -> None:
    segments = [
        _row(i, None, heading_path=("附表",), segment_type="table_row", text=f"BRK-{i:04d} 说明")
        for i in range(5)
    ]
    groups = group_table_rows(_units(*segments), rows_per_chunk=3)

    assert [len(group.rows) for group in groups] == [3, 2]
    for group in groups:
        assert group.header == ()
        assert group.header_missing
        assert not group.text.startswith("表头：")
    assert groups[0].text == "BRK-0000 说明\nBRK-0001 说明\nBRK-0002 说明"


def test_group_keeps_document_metadata_and_per_row_locations() -> None:
    segments = [
        _row(0, _priced(0), heading_path=("报价",), location="报价!r2"),
        _row(1, _priced(1), heading_path=("报价",), location="报价!r3"),
    ]
    (group,) = group_table_rows(_units(*segments), rows_per_chunk=8)

    assert group.doc_id == "doc1"
    assert group.source_name == "price.xlsx"
    assert group.heading_path == ("报价",)
    assert group.section_index == 0
    assert group.locations == ("报价!r2", "报价!r3")
    assert group.segment_ids == ("doc1:0", "doc1:1")


@pytest.mark.parametrize(
    ("rows_per_chunk", "expected_sizes"),
    [(4, [4, 4, 4, 4, 4]), (8, [8, 8, 4]), (16, [16, 4])],
)
def test_group_count_for_each_configured_rows_per_chunk(
    rows_per_chunk: int, expected_sizes: list[int]
) -> None:
    segments = [_row(i, _priced(i)) for i in range(20)]
    groups = group_table_rows(_units(*segments), rows_per_chunk=rows_per_chunk)

    assert [len(group.rows) for group in groups] == expected_sizes
    assert sum(len(group.rows) for group in groups) == 20


@pytest.mark.parametrize("rows_per_chunk", [0, -1, 2.5, True])
def test_invalid_rows_per_chunk_is_rejected(rows_per_chunk: object) -> None:
    units = _units(_row(0, _priced(0)))
    with pytest.raises(ValueError):
        group_table_rows(units, rows_per_chunk=rows_per_chunk)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("row_headers", "text", "expected"),
    [
        ([("价格", "1280")], "", True),
        ([("价格", "待询")], "", False),
        ([("价格", "")], "", False),
        ([("型号", "BRK-1234A")], "", False),
        ([("型号", "BRK-1234A"), ("售价", "1,280.50")], "", True),
        ([("型号", "BRK-1234A"), ("备注", "1200元")], "", True),
        ([("型号", "¥1,200")], "", True),
        ([], "BRK-0001 1280元", True),
        ([], "BRK-0001 1280", False),
    ],
)
def test_row_has_price_recognises_amount_and_price_fields(
    row_headers: list[tuple[str, str]], text: str, expected: bool
) -> None:
    assert row_has_price(row_headers, text) is expected


def test_atomic_table_units_carry_normalized_row_headers() -> None:
    units = _units(_row(0, {"型号": "BRK－1234A", "价格": "1280"}), _prose(1, "说明"))

    assert units[0].kind == "table_row"
    assert units[0].row_headers == (("型号", "BRK-1234A"), ("价格", "1280"))
    assert units[1].row_headers == ()


def test_xlsx_sheet_rows_group_with_real_parser(tmp_path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "报价"
    sheet.append(["SKU", "售价(元)"])
    sheet.append(["BRK-1234A", 1280])
    sheet.append(["BRK-1234B", None])
    path = tmp_path / "price.xlsx"
    workbook.save(path)

    segments = parse_xlsx(path, doc_id="price").segments
    groups = group_table_rows(split_atomic_units(segments), rows_per_chunk=8)

    assert len(groups) == 1
    group = groups[0]
    assert group.header == ("SKU", "售价(元)")
    assert group.heading_path == ("报价",)
    assert group.locations == ("报价!r2", "报价!r3")
    assert [row.has_price for row in group.rows] == [True, False]
    assert group.text.startswith("表头：SKU；售价(元)\n")


def test_markdown_table_groups_each_row_with_header_and_pending_price(tmp_path: Path) -> None:
    text = "## 报价\n\n| 型号 | 价格 |\n|---|---|\n| BRK-1234A | 1200 |\n| BRK-1234B | 待询 |\n"
    path = tmp_path / "price.md"
    path.write_text(text, encoding="utf-8")

    segments = parse_markdown(path, doc_id="price").segments
    groups = group_table_rows(split_atomic_units(segments), rows_per_chunk=1)

    assert len(groups) == 2
    assert all(isinstance(group, TableGroup) for group in groups)
    assert all(group.header == ("型号", "价格") for group in groups)
    assert all(group.heading_path == ("报价",) for group in groups)
    assert [group.has_price for group in groups] == [True, False]
    assert all(group.text.startswith("表头：型号；价格\n") for group in groups)
