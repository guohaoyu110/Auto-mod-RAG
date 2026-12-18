"""PPTX 解析器的单元测试（任务 2.13，需求 1.1、1.2、1.4）。

样例幻灯片在 tmp_path 中用 python-pptx 生成，不写入 corpus/。
"""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Inches

from autmod.ingest.parse_pptx import PptxParseError, parse_pptx
from autmod.ingest.segment import Segment

# 默认模板的版式序号：5 为"仅标题"，6 为空白。
LAYOUT_TITLE_ONLY = 5
LAYOUT_BLANK = 6


def _save(prs: Presentation, path: Path) -> Path:
    prs.save(str(path))
    return path


def _add_textbox(slide, lines: list[str]) -> None:
    box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
    for index, line in enumerate(lines):
        paragraph = box.text_frame.paragraphs[0] if index == 0 else box.text_frame.add_paragraph()
        paragraph.text = line


def _add_table(slide, rows: list[list[str]]):
    shape = slide.shapes.add_table(
        len(rows), len(rows[0]), Inches(1), Inches(3), Inches(6), Inches(2)
    )
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            shape.table.cell(r, c).text = value
    return shape.table


def test_slides_are_read_in_order_with_slide_locations(tmp_path: Path) -> None:
    prs = Presentation()
    for n in range(1, 4):
        slide = prs.slides.add_slide(prs.slide_layouts[LAYOUT_TITLE_ONLY])
        slide.shapes.title.text = f"第{n}张标题"
        _add_textbox(slide, [f"第{n}张正文"])
    path = _save(prs, tmp_path / "deck.pptx")

    segments = parse_pptx(path, doc_id="deck")

    assert [(s.location, s.segment_type, s.text) for s in segments] == [
        ("slide 1", "heading", "第1张标题"),
        ("slide 1", "prose", "第1张正文"),
        ("slide 2", "heading", "第2张标题"),
        ("slide 2", "prose", "第2张正文"),
        ("slide 3", "heading", "第3张标题"),
        ("slide 3", "prose", "第3张正文"),
    ]


def test_title_is_heading_and_becomes_heading_path_of_slide_content(tmp_path: Path) -> None:
    prs = Presentation()
    titled = prs.slides.add_slide(prs.slide_layouts[LAYOUT_TITLE_ONLY])
    titled.shapes.title.text = "刹车片更换"
    _add_textbox(titled, ["先拆下卡钳。"])
    untitled = prs.slides.add_slide(prs.slide_layouts[LAYOUT_BLANK])
    _add_textbox(untitled, ["没有标题的幻灯片。"])
    path = _save(prs, tmp_path / "guide.pptx")

    segments = parse_pptx(path, doc_id="guide")

    heading, body, orphan = segments
    assert heading.segment_type == "heading"
    assert heading.heading_path == ("刹车片更换",)
    assert body.segment_type == "prose"
    assert body.heading_path == ("刹车片更换",)
    assert orphan.location == "slide 2"
    assert orphan.heading_path == ()


def test_body_paragraphs_are_stripped_and_blank_ones_skipped(tmp_path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[LAYOUT_BLANK])
    _add_textbox(slide, ["  第一段  ", "", "   ", "第二段"])
    group = slide.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(1), Inches(4), Inches(3), Inches(1)).text_frame.text = "组内文字"
    path = _save(prs, tmp_path / "body.pptx")

    segments = parse_pptx(path, doc_id="body")

    assert [(s.segment_type, s.text) for s in segments] == [
        ("prose", "第一段"),
        ("prose", "第二段"),
        ("prose", "组内文字"),
    ]


def test_table_rows_map_header_to_cells_and_skip_blank_rows(tmp_path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[LAYOUT_TITLE_ONLY])
    slide.shapes.title.text = "报价"
    _add_table(
        slide,
        [
            ["SKU", "价格", "说明"],
            ["BRK-1234A", "1200", ""],
            ["", "", ""],
            ["BRK-5678B", "980", "含安装"],
        ],
    )
    path = _save(prs, tmp_path / "prices.pptx")

    segments = parse_pptx(path, doc_id="prices")

    rows = [s for s in segments if s.segment_type == "table_row"]
    assert [s.location for s in rows] == ["slide 1 table 1 row 2", "slide 1 table 1 row 4"]
    assert rows[0].row_headers == {"SKU": "BRK-1234A", "价格": "1200", "说明": ""}
    assert rows[0].text == "SKU：BRK-1234A；价格：1200"
    assert rows[1].row_headers == {"SKU": "BRK-5678B", "价格": "980", "说明": "含安装"}
    assert rows[1].text == "SKU：BRK-5678B；价格：980；说明：含安装"
    assert all(s.heading_path == ("报价",) for s in rows)
    assert not any(s.text == "SKU" for s in segments), "表头行不应生成片段"


def test_two_tables_on_one_slide_get_distinct_table_locations(tmp_path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[LAYOUT_BLANK])
    _add_table(slide, [["SKU", "价格"], ["BRK-1234A", "1200"]])
    _add_table(slide, [["型号", "重量"], ["WCH-77", "5kg"]])
    path = _save(prs, tmp_path / "two_tables.pptx")
    rows = [s for s in parse_pptx(path, doc_id="two") if s.segment_type == "table_row"]
    assert [s.location for s in rows] == ["slide 1 table 1 row 2", "slide 1 table 2 row 2"]
    assert len({s.location for s in rows}) == len(rows)


def test_merged_table_cells_fill_their_region_and_appear_once_in_text(tmp_path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[LAYOUT_BLANK])
    shape = slide.shapes.add_table(4, 3, Inches(1), Inches(1), Inches(6), Inches(3))
    table = shape.table
    table.cell(1, 0).merge(table.cell(2, 0))  # 纵向合并
    table.cell(3, 1).merge(table.cell(3, 2))  # 横向合并
    for r, row in enumerate(
        [
            ["型号", "口径", "价格"],
            ["BRK-1234A", "含安装", "1200"],
            ["", "仅配件", "800"],
            ["BRK-9999", "整套含安装", ""],
        ]
    ):
        for c, value in enumerate(row):
            if not table.cell(r, c).is_spanned:
                table.cell(r, c).text = value
    path = _save(prs, tmp_path / "merged.pptx")

    rows = [s for s in parse_pptx(path, doc_id="merged") if s.segment_type == "table_row"]

    assert rows[1].row_headers == {"型号": "BRK-1234A", "口径": "仅配件", "价格": "800"}
    assert rows[1].text == "型号：BRK-1234A；口径：仅配件；价格：800"
    assert rows[2].row_headers == {
        "型号": "BRK-9999",
        "口径": "整套含安装",
        "价格": "整套含安装",
    }
    assert rows[2].text == "型号：BRK-9999；口径：整套含安装"


def test_empty_slides_and_speaker_notes_produce_no_segments(tmp_path: Path) -> None:
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[LAYOUT_BLANK])
    empty_title = prs.slides.add_slide(prs.slide_layouts[LAYOUT_TITLE_ONLY])
    empty_title.shapes.title.text = "   "
    empty_title.notes_slide.notes_text_frame.text = "只在备注页中的内容"
    path = _save(prs, tmp_path / "empty.pptx")

    assert parse_pptx(path, doc_id="empty") == []


def test_every_segment_carries_source_name_doc_id_and_content_hash(tmp_path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[LAYOUT_TITLE_ONLY])
    slide.shapes.title.text = "总览"
    _add_textbox(slide, ["正文一", "正文二"])
    _add_table(slide, [["SKU", "价格"], ["BRK-1234A", "1200"]])
    path = _save(prs, tmp_path / "meta.pptx")
    expected_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    segments = parse_pptx(path, doc_id="DOC-42")

    assert [s.segment_type for s in segments] == ["heading", "prose", "prose", "table_row"]
    assert [s.segment_id for s in segments] == [f"DOC-42:{i}" for i in range(len(segments))]
    for segment in segments:
        assert isinstance(segment, Segment)
        assert segment.doc_id == "DOC-42"
        assert segment.source_name == "meta.pptx"
        assert segment.content_hash == expected_hash
        assert segment.raw_text == segment.text
        assert segment.location.startswith("slide 1")


def _truncated_copy(source: Path, destination: Path) -> Path:
    data = source.read_bytes()
    destination.write_bytes(data[: len(data) // 2])
    return destination


def _zip_without_presentation(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
    return path


@pytest.mark.parametrize("kind", ["garbage", "truncated", "wrong_package"])
def test_corrupt_or_non_pptx_file_raises_with_file_name(tmp_path: Path, kind: str) -> None:
    if kind == "garbage":
        path = tmp_path / "broken.pptx"
        path.write_bytes(b"this is not a presentation")
    elif kind == "truncated":
        valid = Presentation()
        valid.slides.add_slide(valid.slide_layouts[LAYOUT_TITLE_ONLY]).shapes.title.text = "标题"
        path = _truncated_copy(_save(valid, tmp_path / "valid.pptx"), tmp_path / "broken.pptx")
    else:
        path = _zip_without_presentation(tmp_path / "broken.pptx")

    with pytest.raises(PptxParseError) as excinfo:
        parse_pptx(path, doc_id="broken")

    assert "broken.pptx" in str(excinfo.value)
    assert "无法解析 PPTX 文件" in str(excinfo.value)


def test_missing_file_raises_pptx_parse_error_with_file_name(tmp_path: Path) -> None:
    with pytest.raises(PptxParseError) as excinfo:
        parse_pptx(tmp_path / "missing.pptx", doc_id="missing")

    assert "missing.pptx" in str(excinfo.value)


def test_empty_doc_id_is_rejected(tmp_path: Path) -> None:
    path = _save(Presentation(), tmp_path / "blank.pptx")

    with pytest.raises(ValueError):
        parse_pptx(path, doc_id="")
