"""PDF 解析器的单元测试（任务 2.1）。

样例 PDF 由 reportlab 在 pytest 的 tmp_path 中生成，不写入 corpus/。
中文使用 reportlab 内置的 STSong-Light 字体，不依赖系统字体文件。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pytest
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from autmod.ingest.parse_pdf import PdfParseError, parse_pdf

pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
FONT = "STSong-Light"

PageDrawer = Callable[[canvas.Canvas], None]


def _build_pdf(
    directory: Path,
    name: str,
    pages: list[PageDrawer],
    *,
    user_password: str | None = None,
) -> Path:
    path = directory / name
    encrypt = StandardEncryption(user_password, "owner-pw") if user_password else None
    pdf = canvas.Canvas(str(path), encrypt=encrypt)
    for draw in pages:
        pdf.setFont(FONT, 10)
        draw(pdf)
        pdf.showPage()
    pdf.save()
    return path


def _text_page(paragraphs: list[list[str]]) -> PageDrawer:
    """每个段落的行间距为 14pt，段落之间留出 40pt 空隙。"""

    def draw(pdf: canvas.Canvas) -> None:
        y = 760.0
        for index, lines in enumerate(paragraphs):
            if index:
                y -= 40
            for line in lines:
                pdf.drawString(72, y, line)
                y -= 14

    return draw


def _table_page(intro: str, rows: list[list[str]], top: float = 700.0) -> PageDrawer:
    """画一段正文，再画一个带网格线的表格。第一行为表头。"""

    def draw(pdf: canvas.Canvas) -> None:
        pdf.drawString(72, 760, intro)
        col_width, row_height = 120.0, 22.0
        xs = [72 + i * col_width for i in range(len(rows[0]) + 1)]
        ys = [top - i * row_height for i in range(len(rows) + 1)]
        pdf.grid(xs, ys)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                pdf.drawString(xs[c] + 4, ys[r] - 15, value)

    return draw


def _blank_page() -> PageDrawer:
    return lambda pdf: None


TABLE_ROWS = [
    ["型号", "价格（元）", "适配年款"],
    ["BRK-1234A", "1200", "2019-2022款"],
    ["SUS-5678B", "980", "2017-2018款"],
]


def test_prose_paragraphs_are_split_on_blank_gap(tmp_path: Path) -> None:
    path = _build_pdf(
        tmp_path,
        "prose.pdf",
        [_text_page([["安装前请先断开蓄电池负极。", "然后拆下原车刹车片。"], ["完成后请检查螺栓扭矩。"]])],
    )

    result = parse_pdf(path, doc_id="DOC-1", source_name="prose.pdf")

    assert [s.segment_type for s in result.segments] == ["prose", "prose"]
    assert result.segments[0].text == "安装前请先断开蓄电池负极。\n然后拆下原车刹车片。"
    assert result.segments[1].text == "完成后请检查螺栓扭矩。"
    assert all(s.location == "p1" for s in result.segments)
    assert all(s.row_headers is None for s in result.segments)
    assert all(s.doc_id == "DOC-1" and s.source_name == "prose.pdf" for s in result.segments)
    assert all(s.text == s.raw_text for s in result.segments)
    assert all(s.heading_path == () for s in result.segments)
    assert len({s.segment_id for s in result.segments}) == len(result.segments)
    assert result.pages[0].status == "ok"
    assert result.pages[0].segment_count == 2


def test_content_hash_is_sha256_of_file_bytes(tmp_path: Path) -> None:
    path = _build_pdf(tmp_path, "hash.pdf", [_text_page([["测试文字"]])])

    result = parse_pdf(path)

    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    assert result.content_hash == expected
    assert result.segments[0].content_hash == expected
    assert result.doc_id == expected[:16]
    assert result.source_name == "hash.pdf"


def test_table_rows_become_segments_with_header_mapping(tmp_path: Path) -> None:
    path = _build_pdf(
        tmp_path,
        "table.pdf",
        [_table_page("本页为适配表。", TABLE_ROWS)],
    )

    result = parse_pdf(path, doc_id="DOC-2", source_name="table.pdf")

    prose = [s for s in result.segments if s.segment_type == "prose"]
    rows = [s for s in result.segments if s.segment_type == "table_row"]
    assert [s.text for s in prose] == ["本页为适配表。"]
    assert len(rows) == 2
    assert rows[0].row_headers == {"型号": "BRK-1234A", "价格（元）": "1200", "适配年款": "2019-2022款"}
    assert rows[1].row_headers == {"型号": "SUS-5678B", "价格（元）": "980", "适配年款": "2017-2018款"}
    assert "BRK-1234A" not in prose[0].text
    assert rows[0].raw_text == "BRK-1234A | 1200 | 2019-2022款"
    assert "型号：BRK-1234A" in rows[0].text
    assert all(s.location == "p1" for s in result.segments)
    # 正文位于表格上方，片段按页面从上到下的顺序输出。
    assert [s.segment_type for s in result.segments] == ["prose", "table_row", "table_row"]


def test_blank_page_is_marked_no_text_and_creates_no_segment(tmp_path: Path) -> None:
    path = _build_pdf(
        tmp_path,
        "mixed.pdf",
        [
            _text_page([["第一页正文。"]]),
            _blank_page(),
            _text_page([["第三页正文。"]]),
        ],
    )

    result = parse_pdf(path)

    assert [p.status for p in result.pages] == ["ok", "no_text", "ok"]
    assert [p.location for p in result.pages] == ["p1", "p2", "p3"]
    assert result.no_text_pages == (2,)
    assert result.pages[1].segment_count == 0
    assert {s.location for s in result.segments} == {"p1", "p3"}
    assert len(result.segments) == 2


def test_document_with_only_blank_pages_has_no_segments(tmp_path: Path) -> None:
    path = _build_pdf(tmp_path, "blank.pdf", [_blank_page()])

    result = parse_pdf(path)

    assert result.segments == ()
    assert result.pages[0].status == "no_text"
    assert result.no_text_pages == (1,)


def test_corrupt_file_raises_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a pdf file at all")

    with pytest.raises(PdfParseError) as excinfo:
        parse_pdf(path)

    assert excinfo.value.path == path
    assert "broken.pdf" in str(excinfo.value)
    assert "损坏" in excinfo.value.reason


def test_encrypted_file_raises_parse_error(tmp_path: Path) -> None:
    path = _build_pdf(tmp_path, "locked.pdf", [_text_page([["受保护的内容"]])], user_password="secret")

    with pytest.raises(PdfParseError) as excinfo:
        parse_pdf(path)

    assert "加密" in excinfo.value.reason


def test_missing_file_raises_parse_error(tmp_path: Path) -> None:
    with pytest.raises(PdfParseError):
        parse_pdf(tmp_path / "does-not-exist.pdf")
