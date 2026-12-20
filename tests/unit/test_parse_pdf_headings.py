"""PDF 标题识别的单元测试（任务 4.1，需求 4.1）。

样例 PDF 由 reportlab 在 pytest 的 tmp_path 中生成，不写入 corpus/。
英文标题与粗体使用 reportlab 内置的 Helvetica 与 Helvetica-Bold（字体名含 Bold，pdfplumber 据此判断粗体）。
中文使用 STSong-Light，它没有粗体，因此中文标题只靠字号识别。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from autmod.ingest.batch_report import parse_batch
from autmod.ingest.parse_pdf import join_cross_page_paragraphs, parse_pdf

pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))

# 一个排版项：(文字, 字体, 字号)。第四个元素可选，为绝对纵坐标（pt）；None 表示在流式排版中留出空隙。
Item = tuple[Any, ...] | None

_TOP = 760.0
_LINE_ADVANCE = 1.25  # 行距为字号的 1.25 倍，同一段内的行不会因空隙被拆开
_PARAGRAPH_GAP = 24.0


def _body(count: int, label: str) -> list[tuple[str, str, float]]:
    """英文正文行。同一组内的行紧接排列，属于同一段。"""
    return [(f"{label} step {index} explains the procedure in plain words.", "Helvetica", 10.0) for index in range(1, count + 1)]


def _draw_page(pdf: canvas.Canvas, items: Sequence[Item]) -> None:
    y = _TOP
    for item in items:
        if item is None:
            y -= _PARAGRAPH_GAP
            continue
        text, font, size = item[0], item[1], item[2]
        pdf.setFont(font, size)
        if len(item) == 4:
            pdf.drawString(72, item[3], text)
            continue
        pdf.drawString(72, y, text)
        y -= size * _LINE_ADVANCE


def _build_pdf(path: Path, pages: Sequence[Sequence[Item]], extra: Any = None) -> Path:
    pdf = canvas.Canvas(str(path))
    for index, items in enumerate(pages):
        _draw_page(pdf, items)
        if extra is not None:
            extra(pdf, index)
        pdf.showPage()
    pdf.save()
    return path


def _headings(result: Any) -> list[str]:
    return [s.text for s in result.segments if s.segment_type == "heading"]


def _path_of(result: Any, prefix: str) -> tuple[str, ...]:
    matches = [s.heading_path for s in result.segments if s.segment_type == "prose" and s.text.startswith(prefix)]
    assert len(matches) == 1, f"expected one prose segment starting with {prefix!r}, got {len(matches)}"
    return matches[0]


def test_font_size_and_bold_identify_headings(tmp_path: Path) -> None:
    items: list[Item] = [
        ("Brake Pads Replacement", "Helvetica-Bold", 16.0),  # 字号大且粗体
        *_body(7, "Pads"),
        ("Torque Specification", "Helvetica-Bold", 10.0),  # 与正文同字号，但粗体
        *_body(7, "Torque"),
        ("Plain Large Title", "Helvetica", 16.0),  # 字号大，不粗体
        *_body(7, "Plain"),
    ]
    path = _build_pdf(tmp_path / "styles.pdf", [items])

    result = parse_pdf(path, doc_id="DOC-S")

    assert result.heading_detection is not None
    assert result.heading_detection.status == "detected"
    assert result.heading_detection.body_size == 10.0
    assert _headings(result) == ["Brake Pads Replacement", "Torque Specification", "Plain Large Title"]
    body_texts = [s.text for s in result.segments if s.segment_type == "prose"]
    assert len(body_texts) == 3
    assert not any(heading in text for heading in _headings(result) for text in body_texts)


def test_heading_levels_by_size_and_path_replacement(tmp_path: Path) -> None:
    items: list[Item] = [
        ("Brake System", "Helvetica-Bold", 20.0),
        *_body(7, "Brake"),
        ("Front Pads", "Helvetica-Bold", 14.0),
        *_body(7, "Front"),
        ("Rear Pads", "Helvetica-Bold", 14.0),
        *_body(7, "Rear"),
        ("Suspension", "Helvetica-Bold", 20.0),
        *_body(7, "Suspension"),
    ]
    path = _build_pdf(tmp_path / "levels.pdf", [items])

    result = parse_pdf(path, doc_id="DOC-L")

    detection = result.heading_detection
    assert detection is not None
    assert [(lv.size, lv.bold, lv.level) for lv in detection.levels] == [(20.0, True, 1), (14.0, True, 2)]
    heading_paths = {s.text: s.heading_path for s in result.segments if s.segment_type == "heading"}
    assert heading_paths == {
        "Brake System": ("Brake System",),
        "Front Pads": ("Brake System", "Front Pads"),
        "Rear Pads": ("Brake System", "Rear Pads"),  # 同级标题替换 Front Pads，上级 Brake System 保留
        "Suspension": ("Suspension",),  # 同级的一级标题替换整条路径
    }
    assert _path_of(result, "Brake step") == ("Brake System",)
    assert _path_of(result, "Front step") == ("Brake System", "Front Pads")
    assert _path_of(result, "Rear step") == ("Brake System", "Rear Pads")
    assert _path_of(result, "Suspension step") == ("Suspension",)


def test_heading_blocks_cross_page_continuation(tmp_path: Path) -> None:
    # 第一页最后一段没有句末标点；第二页顶部是标题。标题在两页之间，续接必须被阻断。
    first_page: list[Item] = [*_body(9, "Front"), ("The bolt must be torqued in order and", "Helvetica", 10.0)]
    second_with_heading: list[Item] = [("Rear Pads", "Helvetica-Bold", 16.0), ("continues on this page.", "Helvetica", 10.0)]
    blocked = parse_pdf(_build_pdf(tmp_path / "blocked.pdf", [first_page, second_with_heading]), doc_id="DOC-B")

    merged_result = join_cross_page_paragraphs(list(blocked.segments))

    assert [(s.segment_type, s.location) for s in merged_result] == [
        ("prose", "p1"),
        ("heading", "p2"),
        ("prose", "p2"),
    ]

    # 对照：第二页没有标题，续接照常进行，两段合并为一个片段。
    second_plain: list[Item] = [("continues on this page.", "Helvetica", 10.0)]
    plain = parse_pdf(_build_pdf(tmp_path / "plain.pdf", [first_page, second_plain]), doc_id="DOC-P")
    assert plain.heading_detection is not None and plain.heading_detection.status == "none"
    assert [s.location for s in join_cross_page_paragraphs(list(plain.segments))] == ["p1-2"]


@pytest.mark.parametrize(
    ("headings", "body_lines", "expected_status"),
    [
        (1, 9, "detected"),  # 1 / 10 = 10%，未超过 15%
        (2, 8, "fallback"),  # 2 / 10 = 20%，超过 15%，回退
    ],
)
def test_heading_share_above_fifteen_percent_falls_back(
    tmp_path: Path, headings: int, body_lines: int, expected_status: str
) -> None:
    items: list[Item] = []
    per_section = body_lines // headings
    for index in range(headings):
        items.append((f"Section {index + 1}", "Helvetica-Bold", 16.0))
        count = per_section if index < headings - 1 else body_lines - per_section * (headings - 1)
        items.extend(_body(count, f"Part {index + 1}"))
    path = _build_pdf(tmp_path / f"share_{headings}.pdf", [items])

    result = parse_pdf(path, doc_id="DOC-F")

    detection = result.heading_detection
    assert detection is not None
    assert detection.status == expected_status
    assert detection.heading_count == headings
    assert detection.line_count == headings + body_lines
    if expected_status == "fallback":
        assert _headings(result) == []
        assert all(s.heading_path == () for s in result.segments)
        assert detection.levels == ()
        assert detection.titles == ("Section 1", "Section 2")
    else:
        assert _headings(result) == ["Section 1"]


def test_running_header_footer_and_page_number_are_not_headings(tmp_path: Path) -> None:
    def pages_with_chrome() -> list[list[Item]]:
        pages: list[list[Item]] = []
        for number in (1, 2, 3):
            items: list[Item] = [
                ("Corporate Service Manual", "Helvetica-Bold", 16.0, 770.0),  # 每页相同的页眉
                *_body(7, f"Page{number}"),
                ("Page %d of 3" % number, "Helvetica-Bold", 16.0, 30.0),  # 页脚，行内页码
                (str(number), "Helvetica-Bold", 14.0, 45.0),  # 纯数字页码
            ]
            if number == 1:
                items.append(("Issued on: 2026/12/17", "Helvetica-Bold", 14.0))  # 版本行
                items.append(("Brake Pads", "Helvetica-Bold", 16.0))  # 唯一的真标题
            pages.append(items)
        return pages

    path = _build_pdf(tmp_path / "chrome.pdf", pages_with_chrome())

    result = parse_pdf(path, doc_id="DOC-H")

    assert _headings(result) == ["Brake Pads"]
    assert result.heading_detection is not None
    assert result.heading_detection.status == "detected"
    joined = " ".join(s.text for s in result.segments)
    assert "Corporate Service Manual" in joined  # 页眉被排除出标题，但仍在正文中，由清洗步骤删除
    assert all(s.heading_path in ((), ("Brake Pads",)) for s in result.segments)


def test_bold_table_header_is_not_a_heading(tmp_path: Path) -> None:
    def draw_table(pdf: canvas.Canvas, _index: int) -> None:
        xs, ys = [72.0, 192.0, 312.0], [600.0, 578.0, 556.0, 534.0]
        pdf.grid(xs, ys)
        rows = [["Part", "Price"], ["BRK-1234A", "1200"], ["SUS-5678B", "980"]]
        for r, row in enumerate(rows):
            font = "Helvetica-Bold" if r == 0 else "Helvetica"
            pdf.setFont(font, 10.0)
            for c, value in enumerate(row):
                pdf.drawString(xs[c] + 4, ys[r] - 15, value)

    path = _build_pdf(tmp_path / "table.pdf", [_body(7, "Intro")], extra=draw_table)

    result = parse_pdf(path, doc_id="DOC-T")

    assert [s.segment_type for s in result.segments if s.segment_type == "table_row"] == ["table_row", "table_row"]
    assert _headings(result) == []
    assert result.heading_detection is not None
    assert result.heading_detection.status == "none"


def test_bold_caption_smaller_than_body_is_not_a_heading(tmp_path: Path) -> None:
    # 粗体但比正文小的图注不是标题（语料 fj_006 中的粗体小字说明即此类）。
    items: list[Item] = [*_body(4, "Before"), ("Figure 1: bracket bolt", "Helvetica-Bold", 8.0), *_body(4, "After")]
    path = _build_pdf(tmp_path / "caption.pdf", [items])

    result = parse_pdf(path, doc_id="DOC-CAP")

    assert _headings(result) == []
    assert any("Figure 1: bracket bolt" in s.text for s in result.segments if s.segment_type == "prose")


def test_bold_line_longer_than_eighty_characters_is_body(tmp_path: Path) -> None:
    long_line = "This bold sentence has many words so that the whole line is longer than eighty characters."
    assert len(long_line) > 80
    items: list[Item] = [(long_line, "Helvetica-Bold", 10.0), *_body(7, "Body")]
    path = _build_pdf(tmp_path / "long.pdf", [items])

    result = parse_pdf(path, doc_id="DOC-LONG")

    assert _headings(result) == []
    assert any(s.text.startswith("This bold sentence") and s.segment_type == "prose" for s in result.segments)


def test_chinese_title_is_identified_by_font_size(tmp_path: Path) -> None:
    body = [(f"第{index}步：拆下原车保险杠并保存螺栓。", "STSong-Light", 10.0) for index in range(1, 8)]
    items: list[Item] = [("安装指南", "STSong-Light", 18.0), *body]
    path = _build_pdf(tmp_path / "chinese.pdf", [items])

    result = parse_pdf(path, doc_id="DOC-C")

    assert _headings(result) == ["安装指南"]
    prose = [s for s in result.segments if s.segment_type == "prose"]
    assert len(prose) == 1
    assert prose[0].heading_path == ("安装指南",)
    assert prose[0].text.startswith("第1步")


def test_batch_report_records_heading_detection_for_pdf(tmp_path: Path) -> None:
    items: list[Item] = [("Brake Pads", "Helvetica-Bold", 16.0), *_body(7, "Pads")]
    path = _build_pdf(tmp_path / "report.pdf", [items])

    documents, report = parse_batch([path])

    assert len(documents) == 1
    assert documents[0].heading_detection is not None
    entry = report.to_dict()["files"][0]
    assert entry["heading_detection"]["status"] == "detected"
    assert entry["heading_detection"]["titles"] == ["Brake Pads"]
    assert entry["heading_detection"]["share"] == round(1 / 8, 4)
