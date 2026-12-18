"""统一解析入口 parse_source 的单元测试（任务 2.5）。样例文件由 conftest.py 在 tmp_path 中生成。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Inches
from reportlab.pdfgen import canvas

from autmod.ingest.parse_source import (
    IncompleteSegmentError,
    UnsupportedSourceError,
    complete_segment_metadata,
    parse_source,
)
from autmod.ingest.parse_text import SourceReadError
from autmod.ingest.segment import Segment

SEGMENT_TYPES = {"prose", "heading", "step", "warning", "table_row", "sheet_row"}

# 每种样例文件应当产出的片段类型。样例内容固定，所以结果应完全相等。
EXPECTED_TYPES: dict[str, set[str]] = {
    "manual.pdf": {"prose", "table_row"},
    "install.docx": {"heading", "prose", "table_row"},
    "quote.xlsx": {"sheet_row"},
    "guide.md": {"heading", "prose", "table_row"},
    "faq.html": {"heading", "prose", "table_row"},
    "notes.txt": {"prose"},
    "prices.csv": {"table_row"},
}


@pytest.mark.parametrize("name", sorted(EXPECTED_TYPES))
def test_each_extension_is_dispatched_to_a_parser_that_produces_its_segment_types(
    source_samples: dict[str, Path], name: str
) -> None:
    document = parse_source(source_samples[name])

    types = {segment.segment_type for segment in document.segments}
    assert document.segments, f"{name} 没有产出任何片段"
    assert types == EXPECTED_TYPES[name]


@pytest.mark.parametrize("name", sorted(EXPECTED_TYPES))
def test_every_segment_carries_complete_source_metadata(
    source_samples: dict[str, Path], name: str
) -> None:
    path = source_samples[name]
    data = path.read_bytes()
    expected_hash = hashlib.sha256(data).hexdigest()

    document = parse_source(path)

    assert document.source_name == name
    assert document.content_hash == expected_hash
    assert document.doc_id == expected_hash[:16]
    assert document.no_text_pages == ()
    for segment in document.segments:
        assert isinstance(segment, Segment)
        assert segment.doc_id == document.doc_id
        assert segment.source_name == name
        assert segment.content_hash == expected_hash
        assert segment.location
        assert segment.segment_type in SEGMENT_TYPES
        assert isinstance(segment.heading_path, tuple)
        assert segment.segment_id.startswith(f"{document.doc_id}:")


def test_explicit_doc_id_is_written_to_every_segment(source_samples: dict[str, Path]) -> None:
    for path in source_samples.values():
        document = parse_source(path, doc_id="DOC-7")

        assert document.doc_id == "DOC-7"
        assert all(segment.doc_id == "DOC-7" for segment in document.segments)


def test_htm_and_uppercase_extensions_are_supported(tmp_path: Path) -> None:
    htm = tmp_path / "page.htm"
    htm.write_text("<h2>安装步骤</h2><p>拧紧螺栓。</p>", encoding="utf-8")
    upper = tmp_path / "NOTES.TXT"
    upper.write_text("大写扩展名的文本。", encoding="utf-8")

    htm_types = {s.segment_type for s in parse_source(htm).segments}
    upper_types = {s.segment_type for s in parse_source(upper).segments}

    assert htm_types == {"heading", "prose"}
    assert upper_types == {"prose"}


@pytest.mark.parametrize("name", ["drawing.doc", "photo.png", "README"])
def test_unsupported_extension_raises_without_reading_the_file(tmp_path: Path, name: str) -> None:
    # 文件不存在也应先报扩展名错误，说明入口在读取文件之前完成分派。
    with pytest.raises(UnsupportedSourceError) as excinfo:
        parse_source(tmp_path / name)

    assert name in str(excinfo.value)
    assert "支持的类型" in str(excinfo.value)


def test_missing_supported_file_raises_source_read_error_with_file_name(tmp_path: Path) -> None:
    with pytest.raises(SourceReadError) as excinfo:
        parse_source(tmp_path / "missing.docx")

    assert "missing.docx" in str(excinfo.value)


def test_pdf_blank_page_is_exposed_as_no_text_page(tmp_path: Path) -> None:
    path = tmp_path / "scan_like.pdf"
    pdf = canvas.Canvas(str(path))
    pdf.drawString(72, 760, "Page one has text.")
    pdf.showPage()
    pdf.showPage()  # 第二页没有任何文字
    pdf.save()

    document = parse_source(path)

    assert document.no_text_pages == (2,)
    assert {segment.location for segment in document.segments} == {"p1"}


def test_complete_segment_metadata_fills_empty_document_fields() -> None:
    raw = Segment(
        segment_id="",
        doc_id="",
        source_name="",
        location="para 1",
        segment_type="prose",
        text="正文",
        raw_text="正文",
        heading_path=["安装指南"],  # type: ignore[arg-type]
        row_headers=None,
        content_hash="",
    )

    completed = complete_segment_metadata(
        raw, doc_id="DOC-1", source_name="guide.md", content_hash="abc123"
    )

    assert completed.doc_id == "DOC-1"
    assert completed.source_name == "guide.md"
    assert completed.content_hash == "abc123"
    assert completed.heading_path == ("安装指南",)
    assert completed.location == "para 1"


def test_complete_segment_metadata_keeps_values_the_parser_already_set() -> None:
    raw = Segment(
        segment_id="DOC-1:0",
        doc_id="DOC-1",
        source_name="guide.md",
        location="para 1",
        segment_type="prose",
        text="正文",
        raw_text="正文",
        heading_path=(),
        row_headers=None,
        content_hash="hash-from-parser",
    )

    completed = complete_segment_metadata(
        raw, doc_id="OTHER", source_name="other.md", content_hash="other-hash"
    )

    assert completed is raw


@pytest.mark.parametrize(
    ("location", "segment_type"),
    [("", "prose"), ("para 1", "unknown_type")],
)
def test_complete_segment_metadata_rejects_missing_location_or_invalid_type(
    location: str, segment_type: str
) -> None:
    raw = Segment(
        segment_id="DOC-1:0",
        doc_id="DOC-1",
        source_name="guide.md",
        location=location,
        segment_type=segment_type,  # type: ignore[arg-type]
        text="正文",
        raw_text="正文",
        heading_path=(),
        row_headers=None,
        content_hash="hash",
    )

    with pytest.raises(IncompleteSegmentError):
        complete_segment_metadata(raw, doc_id="DOC-1", source_name="guide.md", content_hash="hash")


def test_pptx_is_dispatched_to_the_pptx_parser(tmp_path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "安装步骤"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(6), Inches(2)).table
    table.cell(0, 0).text = "SKU"
    table.cell(0, 1).text = "价格"
    table.cell(1, 0).text = "BRK-1234A"
    table.cell(1, 1).text = "1200"
    path = tmp_path / "deck.pptx"
    prs.save(str(path))

    document = parse_source(path)

    assert {segment.segment_type for segment in document.segments} == {"heading", "table_row"}
    assert {segment.location for segment in document.segments} == {"slide 1", "slide 1 table 1 row 2"}
    assert all(segment.source_name == "deck.pptx" for segment in document.segments)
