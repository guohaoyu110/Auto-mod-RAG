"""章节边界识别的单元测试（任务 4.1，需求 4.1）。

片段直接用 Segment 构造，测试的是切分规则本身。嵌套标题与 DOCX 标题样式的测试使用真实解析器，
样例文件写在 tmp_path 中。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from autmod.ingest.chunk import Section, split_sections
from autmod.ingest.parse_docx import parse_docx
from autmod.ingest.parse_text import parse_markdown, parse_txt
from autmod.ingest.segment import Segment


def _seg(
    index: int,
    segment_type: str,
    text: str,
    heading_path: tuple[str, ...],
    doc_id: str = "doc1",
) -> Segment:
    return Segment(
        segment_id=f"{doc_id}:{index}",
        doc_id=doc_id,
        source_name="sample.md",
        location=f"para {index}",
        segment_type=segment_type,  # type: ignore[arg-type]
        text=text,
        raw_text=text,
        heading_path=heading_path,
        row_headers=None,
        content_hash="hash",
    )


def _body_texts(section: Section) -> list[str]:
    return [segment.text for segment in section.body]


def test_heading_opens_new_section() -> None:
    segments = [
        _seg(0, "heading", "刹车", ("刹车",)),
        _seg(1, "prose", "更换刹车片。", ("刹车",)),
        _seg(2, "heading", "悬挂", ("悬挂",)),
        _seg(3, "prose", "检查减震器。", ("悬挂",)),
    ]

    sections = split_sections(segments)

    assert [s.heading_path for s in sections] == [("刹车",), ("悬挂",)]
    assert sections[0].heading is segments[0]
    assert _body_texts(sections[0]) == ["更换刹车片。"]
    assert sections[1].heading is segments[2]
    assert _body_texts(sections[1]) == ["检查减震器。"]


def test_chunk_boundary_never_crosses_sections() -> None:
    """正文片段只属于一个章节，所有章节的正文拼起来等于原文去掉标题后的结果。"""
    segments = [
        _seg(0, "heading", "A", ("A",)),
        _seg(1, "prose", "a1", ("A",)),
        _seg(2, "prose", "a2", ("A",)),
        _seg(3, "heading", "B", ("B",)),
        _seg(4, "prose", "b1", ("B",)),
        _seg(5, "heading", "C", ("C",)),
        _seg(6, "prose", "c1", ("C",)),
    ]

    sections = split_sections(segments)

    for section in sections:
        assert all(s.heading_path == section.heading_path for s in section.body)
    flattened = [s for section in sections for s in section.body]
    expected = [s for s in segments if s.segment_type != "heading"]
    assert flattened == expected


def test_prose_with_changed_heading_path_starts_section_without_heading() -> None:
    """XLSX 的工作表名作为 heading_path：工作表切换即为章节边界，即使没有标题片段。"""
    segments = [
        _seg(0, "sheet_row", "SKU: A", ("报价",)),
        _seg(1, "sheet_row", "SKU: B", ("报价",)),
        _seg(2, "sheet_row", "SKU: C", ("库存",)),
    ]

    sections = split_sections(segments)

    assert [s.heading_path for s in sections] == [("报价",), ("库存",)]
    assert all(s.heading is None for s in sections)
    assert _body_texts(sections[0]) == ["SKU: A", "SKU: B"]
    assert _body_texts(sections[1]) == ["SKU: C"]


def test_document_without_headings_is_one_section() -> None:
    segments = [
        _seg(0, "prose", "第一段。", ()),
        _seg(1, "prose", "第二段。", ()),
        _seg(2, "prose", "第三段。", ()),
    ]

    sections = split_sections(segments)

    assert len(sections) == 1
    assert sections[0].heading_path == ()
    assert sections[0].heading is None
    assert _body_texts(sections[0]) == ["第一段。", "第二段。", "第三段。"]


def test_same_section_keeps_original_order() -> None:
    texts = [f"第{i}段" for i in range(6)]
    segments = [_seg(0, "heading", "规则", ("规则",))] + [
        _seg(i + 1, "prose", text, ("规则",)) for i, text in enumerate(texts)
    ]

    (section,) = split_sections(segments)

    assert _body_texts(section) == texts


def test_repeated_heading_text_starts_a_new_section() -> None:
    """同名标题出现在不同位置时仍是两个章节，不因标题文字相同而合并。"""
    segments = [
        _seg(0, "heading", "注意", ("注意",)),
        _seg(1, "prose", "第一处。", ("注意",)),
        _seg(2, "heading", "注意", ("注意",)),
        _seg(3, "prose", "第二处。", ("注意",)),
    ]

    sections = split_sections(segments)

    assert len(sections) == 2
    assert _body_texts(sections[0]) == ["第一处。"]
    assert _body_texts(sections[1]) == ["第二处。"]


def test_heading_only_section_has_empty_body() -> None:
    segments = [
        _seg(0, "heading", "空章节", ("空章节",)),
        _seg(1, "heading", "正文章节", ("正文章节",)),
        _seg(2, "prose", "内容。", ("正文章节",)),
    ]

    sections = split_sections(segments)

    assert len(sections) == 2
    assert sections[0].body == ()
    assert _body_texts(sections[1]) == ["内容。"]


def test_title_after_body_in_same_path_joins_that_section() -> None:
    """PPTX 中标题形状排在正文之后：正文先以标题路径出现，标题随后并入同一章节。"""
    segments = [
        _seg(0, "prose", "正文在标题前。", ("翻修指南",)),
        _seg(1, "heading", "翻修指南", ("翻修指南",)),
        _seg(2, "prose", "正文在标题后。", ("翻修指南",)),
        _seg(3, "prose", "无标题幻灯片。", ()),
    ]

    sections = split_sections(segments)

    assert [s.heading_path for s in sections] == [("翻修指南",), ()]
    assert sections[0].heading is segments[1]
    assert _body_texts(sections[0]) == ["正文在标题前。", "正文在标题后。"]
    assert sections[1].heading is None


def test_empty_input_returns_no_sections() -> None:
    assert split_sections([]) == []


def test_mixed_documents_are_rejected() -> None:
    segments = [
        _seg(0, "prose", "甲文档。", (), doc_id="doc1"),
        _seg(1, "prose", "乙文档。", (), doc_id="doc2"),
    ]

    with pytest.raises(ValueError, match="同一份文档"):
        split_sections(segments)


def test_nested_markdown_headings_build_heading_path(tmp_path: Path) -> None:
    text = (
        "# 安装指南\n\n"
        "前言内容。\n\n"
        "## 刹车片更换\n\n"
        "### 准备工具\n\n"
        "需要扳手。\n\n"
        "## 悬挂\n\n"
        "检查减震器。\n"
    )
    path = tmp_path / "guide.md"
    path.write_text(text, encoding="utf-8")

    parsed = parse_markdown(path, doc_id="guide")
    sections = split_sections(parsed.segments)

    assert [s.heading_path for s in sections] == [
        ("安装指南",),
        ("安装指南", "刹车片更换"),
        ("安装指南", "刹车片更换", "准备工具"),
        ("安装指南", "悬挂"),
    ]
    assert _body_texts(sections[0]) == ["前言内容。"]
    assert _body_texts(sections[2]) == ["需要扳手。"]
    assert _body_texts(sections[3]) == ["检查减震器。"]


def test_docx_heading_styles_build_heading_path(tmp_path: Path) -> None:
    document = Document()
    document.add_heading("安装指南", level=1)
    document.add_heading("刹车片更换", level=2)
    document.add_paragraph("拆下卡钳。")
    document.add_heading("悬挂", level=2)
    document.add_paragraph("检查减震器。")
    path = tmp_path / "guide.docx"
    document.save(str(path))

    segments = parse_docx(path, "guide")
    sections = split_sections(segments)

    assert [s.heading_path for s in sections] == [
        ("安装指南",),
        ("安装指南", "刹车片更换"),
        ("安装指南", "悬挂"),
    ]
    assert _body_texts(sections[1]) == ["拆下卡钳。"]
    assert _body_texts(sections[2]) == ["检查减震器。"]


def test_plain_text_document_is_one_section(tmp_path: Path) -> None:
    path = tmp_path / "faq.txt"
    path.write_text("第一段。\n\n第二段。\n", encoding="utf-8")

    parsed = parse_txt(path, doc_id="faq")
    sections = split_sections(parsed.segments)

    assert len(sections) == 1
    assert sections[0].heading_path == ()
    assert _body_texts(sections[0]) == ["第一段。", "第二段。"]
