"""DOCX 解析器的单元测试（任务 2.2，需求 1.1、1.3、1.4、1.2）。

样例文档在 tmp_path 中用 python-docx 生成，不写入 corpus/。
"""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest
from docx import Document

from autmod.ingest.parse_docx import DocxParseError, parse_docx
from autmod.ingest.segment import Segment


def _save(doc: Document, path: Path) -> Path:
    doc.save(str(path))
    return path


def _table_rows_by_location(segments: list[Segment]) -> dict[str, Segment]:
    return {s.location: s for s in segments if s.segment_type == "table_row"}


def test_prose_and_heading_paths_follow_document_order(tmp_path: Path) -> None:
    doc = Document()
    doc.add_heading("安装指南", level=1)
    doc.add_paragraph("总览文字。")
    doc.add_heading("刹车片更换", level=2)
    doc.add_paragraph("步骤一：拆下卡钳。")
    doc.add_heading("注意事项", level=3)
    doc.add_paragraph("勿用力过猛。")
    doc.add_heading("悬挂调整", level=2)
    doc.add_paragraph("扭矩表见下。")
    doc.add_heading("附录", level=1)
    doc.add_paragraph("附录内容。")
    path = _save(doc, tmp_path / "guide.docx")

    segments = parse_docx(path, doc_id="guide")

    assert [(s.segment_type, s.text) for s in segments] == [
        ("heading", "安装指南"),
        ("prose", "总览文字。"),
        ("heading", "刹车片更换"),
        ("prose", "步骤一：拆下卡钳。"),
        ("heading", "注意事项"),
        ("prose", "勿用力过猛。"),
        ("heading", "悬挂调整"),
        ("prose", "扭矩表见下。"),
        ("heading", "附录"),
        ("prose", "附录内容。"),
    ]
    paths = [s.heading_path for s in segments]
    assert paths[0] == ("安装指南",)
    assert paths[1] == ("安装指南",)
    assert paths[2] == ("安装指南", "刹车片更换")
    assert paths[3] == ("安装指南", "刹车片更换")
    assert paths[4] == ("安装指南", "刹车片更换", "注意事项")
    assert paths[5] == ("安装指南", "刹车片更换", "注意事项")
    assert paths[6] == ("安装指南", "悬挂调整")
    assert paths[8] == ("附录",)
    assert paths[9] == ("附录",)


def test_paragraph_locations_count_body_paragraphs_from_one(tmp_path: Path) -> None:
    doc = Document()
    doc.add_paragraph("第一段")
    doc.add_paragraph("")  # 空段落仍占用序号，但不生成片段
    doc.add_paragraph("第三段")
    path = _save(doc, tmp_path / "paras.docx")

    segments = parse_docx(path, doc_id="paras")

    assert [(s.location, s.text) for s in segments] == [("para 1", "第一段"), ("para 3", "第三段")]


def test_segments_carry_source_metadata_and_file_hash(tmp_path: Path) -> None:
    doc = Document()
    doc.add_paragraph("正文")
    path = _save(doc, tmp_path / "meta.docx")
    expected_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    segments = parse_docx(path, doc_id="meta-doc")

    assert len(segments) == 1
    seg = segments[0]
    assert seg.segment_id == "meta-doc:0"
    assert seg.doc_id == "meta-doc"
    assert seg.source_name == "meta.docx"
    assert seg.content_hash == expected_hash
    assert seg.row_headers is None
    assert seg.raw_text == seg.text == "正文"


def test_plain_table_maps_each_row_to_its_headers(tmp_path: Path) -> None:
    doc = Document()
    doc.add_paragraph("适配表")
    table = doc.add_table(rows=3, cols=3)
    for col, header in enumerate(["SKU", "适配车型", "价格"]):
        table.cell(0, col).text = header
    table.cell(1, 0).text = "BRK-1001"
    table.cell(1, 1).text = "野马GT"
    table.cell(1, 2).text = "1280元"
    table.cell(2, 0).text = "SUS-2002"
    table.cell(2, 1).text = "高尔夫"
    table.cell(2, 2).text = "960元"
    path = _save(doc, tmp_path / "plain.docx")

    segments = parse_docx(path, doc_id="plain")

    rows = [s for s in segments if s.segment_type == "table_row"]
    assert [s.location for s in rows] == ["table 1 row 2", "table 1 row 3"]
    assert rows[0].row_headers == {"SKU": "BRK-1001", "适配车型": "野马GT", "价格": "1280元"}
    assert rows[1].row_headers == {"SKU": "SUS-2002", "适配车型": "高尔夫", "价格": "960元"}
    assert rows[0].text == "SKU：BRK-1001；适配车型：野马GT；价格：1280元"
    assert all(s.heading_path == () for s in rows)
    # 表头行本身不生成片段，表格前的段落保留在原来的位置
    assert [s.segment_type for s in segments] == ["prose", "table_row", "table_row"]


def test_horizontal_merge_copies_value_into_every_spanned_column(tmp_path: Path) -> None:
    doc = Document()
    table = doc.add_table(rows=2, cols=4)
    for col, header in enumerate(["SKU", "名称", "价格", "备注"]):
        table.cell(0, col).text = header
    table.cell(1, 0).text = "BRK-1001"
    table.cell(1, 1).text = "刹车片"
    merged = table.cell(1, 2).merge(table.cell(1, 3))
    merged.text = "1280元"
    path = _save(doc, tmp_path / "hmerge.docx")

    segments = parse_docx(path, doc_id="hmerge")

    assert len(segments) == 1
    seg = segments[0]
    assert seg.location == "table 1 row 2"
    assert seg.row_headers == {"SKU": "BRK-1001", "名称": "刹车片", "价格": "1280元", "备注": "1280元"}
    # 同一个合并单元格在文字中只出现一次
    assert seg.text == "SKU：BRK-1001；名称：刹车片；价格：1280元"


def test_vertical_merge_fills_continuation_rows_from_above(tmp_path: Path) -> None:
    doc = Document()
    table = doc.add_table(rows=4, cols=3)
    for col, header in enumerate(["车型", "部件", "价格"]):
        table.cell(0, col).text = header
    top = table.cell(1, 0).merge(table.cell(3, 0))
    top.text = "野马GT"
    table.cell(1, 1).text = "前刹车片"
    table.cell(1, 2).text = "1000元"
    table.cell(2, 1).text = "后刹车片"
    table.cell(2, 2).text = "800元"
    table.cell(3, 1).text = "排气管"
    table.cell(3, 2).text = "2000元"
    path = _save(doc, tmp_path / "vmerge.docx")

    segments = parse_docx(path, doc_id="vmerge")

    rows = _table_rows_by_location(segments)
    assert sorted(rows) == ["table 1 row 2", "table 1 row 3", "table 1 row 4"]
    assert rows["table 1 row 2"].row_headers == {"车型": "野马GT", "部件": "前刹车片", "价格": "1000元"}
    assert rows["table 1 row 3"].row_headers == {"车型": "野马GT", "部件": "后刹车片", "价格": "800元"}
    assert rows["table 1 row 4"].row_headers == {"车型": "野马GT", "部件": "排气管", "价格": "2000元"}
    assert rows["table 1 row 3"].text == "车型：野马GT；部件：后刹车片；价格：800元"


def test_table_position_in_body_keeps_order_between_paragraphs(tmp_path: Path) -> None:
    doc = Document()
    doc.add_paragraph("表前")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "项"
    table.cell(0, 1).text = "值"
    table.cell(1, 0).text = "扭矩"
    table.cell(1, 1).text = "110 N·m"
    doc.add_paragraph("表后")
    path = _save(doc, tmp_path / "order.docx")

    segments = parse_docx(path, doc_id="order")

    assert [(s.segment_type, s.location) for s in segments] == [
        ("prose", "para 1"),
        ("table_row", "table 1 row 2"),
        ("prose", "para 2"),  # 段落序号只统计顶层段落，表格不计入
    ]


def test_corrupt_file_raises_parse_error_with_file_name(tmp_path: Path) -> None:
    path = tmp_path / "broken.docx"
    path.write_bytes(b"this is not a docx file at all")

    with pytest.raises(DocxParseError, match="broken.docx"):
        parse_docx(path, doc_id="broken")


def test_zip_without_document_part_raises_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "empty_package.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("readme.txt", "no document.xml here")

    with pytest.raises(DocxParseError, match="empty_package.docx"):
        parse_docx(path, doc_id="empty")


def test_missing_file_raises_parse_error(tmp_path: Path) -> None:
    with pytest.raises(DocxParseError, match="missing.docx"):
        parse_docx(tmp_path / "missing.docx", doc_id="missing")
