"""文本类源文档解析器的单元测试（任务 2.4）。样例文件只写在 tmp_path 中。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from autmod.ingest.parse_text import (
    SourceReadError,
    decode_text,
    parse_csv,
    parse_html,
    parse_markdown,
    parse_txt,
)

CHINESE_GB18030_SAMPLE = "刹车片适配 2019 款：前轮更换。"


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _texts(segments) -> list[str]:
    return [s.text for s in segments]


# ---------------------------------------------------------------------------
# 编码检测
# ---------------------------------------------------------------------------


def test_utf8_text_is_decoded_as_utf8(tmp_path: Path) -> None:
    text = "刹车片适配 2019 款"
    decoded, encoding = decode_text(text.encode("utf-8"))

    assert decoded == text
    assert encoding == "utf-8"


def test_utf8_bom_is_removed(tmp_path: Path) -> None:
    decoded, encoding = decode_text("\ufeff标题".encode("utf-8"))

    assert decoded == "标题"
    assert encoding == "utf-8"


def test_gb18030_bytes_fall_back_and_decode_chinese_correctly(tmp_path: Path) -> None:
    data = CHINESE_GB18030_SAMPLE.encode("gb18030")
    with pytest.raises(UnicodeDecodeError):
        data.decode("utf-8")  # 样例确实不是合法 UTF-8，回退路径会被执行

    decoded, encoding = decode_text(data)

    assert decoded == CHINESE_GB18030_SAMPLE
    assert encoding == "gb18030"


def test_undecodable_bytes_raise_source_read_error() -> None:
    with pytest.raises(SourceReadError, match="UTF-8 与 gb18030 解码均失败"):
        decode_text(b"\x80\xff\x80", source_name="bad.txt")


def test_missing_file_raises_source_read_error_with_file_name(tmp_path: Path) -> None:
    with pytest.raises(SourceReadError, match="missing.md：文件不存在"):
        parse_markdown(tmp_path / "missing.md")


def test_undecodable_file_raises_source_read_error_with_file_name(tmp_path: Path) -> None:
    path = _write(tmp_path, "bad.txt", b"\x80\xff\x80")

    with pytest.raises(SourceReadError, match="bad.txt"):
        parse_txt(path)


def test_content_hash_is_sha256_of_source_bytes_and_doc_id_defaults_to_it(tmp_path: Path) -> None:
    data = "# 标题\n\n正文".encode("utf-8")
    path = _write(tmp_path, "doc.md", data)

    result = parse_markdown(path)

    expected = hashlib.sha256(data).hexdigest()
    assert result.content_hash == expected
    assert result.doc_id == expected
    assert all(s.content_hash == expected for s in result.segments)
    assert all(s.source_name == "doc.md" for s in result.segments)
    assert [s.segment_id for s in result.segments] == [f"{expected}:1", f"{expected}:2"]


def test_explicit_doc_id_is_used(tmp_path: Path) -> None:
    path = _write(tmp_path, "doc.txt", "第一段".encode("utf-8"))

    result = parse_txt(path, doc_id="doc-007")

    assert result.doc_id == "doc-007"
    assert result.segments[0].doc_id == "doc-007"
    assert result.segments[0].segment_id == "doc-007:1"


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------

MD_SAMPLE = """# 安装指南

前言段落第一行
前言段落第二行

## 刹车片更换

先拆下车轮。

### 注意事项

请使用扭力扳手。

| 型号 | 价格 | 备注 |
| --- | --- | --- |
| BRK-1234A | 1280 | 含安装 |
| BRK-5678B | 980 |  |

后续段落。

## 故障排查

排查步骤。
"""


def test_markdown_headings_produce_heading_segments_with_nested_heading_path(tmp_path: Path) -> None:
    path = _write(tmp_path, "guide.md", MD_SAMPLE.encode("utf-8"))

    segments = parse_markdown(path).segments

    headings = [s for s in segments if s.segment_type == "heading"]
    assert [(s.text, s.heading_path) for s in headings] == [
        ("安装指南", ("安装指南",)),
        ("刹车片更换", ("安装指南", "刹车片更换")),
        ("注意事项", ("安装指南", "刹车片更换", "注意事项")),
        ("故障排查", ("安装指南", "故障排查")),
    ]


def test_markdown_paragraphs_are_prose_with_current_heading_path(tmp_path: Path) -> None:
    path = _write(tmp_path, "guide.md", MD_SAMPLE.encode("utf-8"))

    prose = [s for s in parse_markdown(path).segments if s.segment_type == "prose"]

    assert [(s.text, s.heading_path) for s in prose] == [
        ("前言段落第一行\n前言段落第二行", ("安装指南",)),
        ("先拆下车轮。", ("安装指南", "刹车片更换")),
        ("请使用扭力扳手。", ("安装指南", "刹车片更换", "注意事项")),
        ("后续段落。", ("安装指南", "刹车片更换", "注意事项")),
        ("排查步骤。", ("安装指南", "故障排查")),
    ]


def test_markdown_table_rows_map_headers_to_cells(tmp_path: Path) -> None:
    path = _write(tmp_path, "guide.md", MD_SAMPLE.encode("utf-8"))

    rows = [s for s in parse_markdown(path).segments if s.segment_type == "table_row"]

    assert len(rows) == 2
    assert rows[0].row_headers == {"型号": "BRK-1234A", "价格": "1280", "备注": "含安装"}
    assert rows[1].row_headers == {"型号": "BRK-5678B", "价格": "980", "备注": ""}
    assert rows[0].text == "型号：BRK-1234A；价格：1280；备注：含安装"
    assert rows[1].text == "型号：BRK-5678B；价格：980"
    assert rows[0].raw_text == "| BRK-1234A | 1280 | 含安装 |"
    assert rows[0].heading_path == ("安装指南", "刹车片更换", "注意事项")


def test_markdown_table_header_row_and_separator_are_not_emitted_as_rows(tmp_path: Path) -> None:
    path = _write(tmp_path, "guide.md", MD_SAMPLE.encode("utf-8"))

    segments = parse_markdown(path).segments

    assert not any("---" in s.raw_text or s.raw_text.startswith("| 型号") for s in segments)
    assert sum(s.segment_type == "table_row" for s in segments) == 2


def test_markdown_locations_use_para_numbers_in_document_order(tmp_path: Path) -> None:
    path = _write(tmp_path, "guide.md", MD_SAMPLE.encode("utf-8"))

    segments = parse_markdown(path).segments

    assert [s.location for s in segments] == [f"para {n}" for n in range(1, len(segments) + 1)]
    assert segments[0].text == "安装指南"
    assert segments[-1].text == "排查步骤。"


def test_markdown_fenced_code_is_kept_as_prose_and_not_parsed(tmp_path: Path) -> None:
    md = "# 说明\n\n```\n# 不是标题\n| a | b |\n| - | - |\n\n| 1 | 2 |\n```\n"
    path = _write(tmp_path, "code.md", md.encode("utf-8"))

    segments = parse_markdown(path).segments

    assert [s.segment_type for s in segments] == ["heading", "prose"]
    assert "# 不是标题" in segments[1].text
    assert "| 1 | 2 |" in segments[1].text


def test_markdown_closing_hash_is_removed_but_csharp_style_title_is_kept(tmp_path: Path) -> None:
    md = "## 车型 ##\n\n# C#\n"
    path = _write(tmp_path, "title.md", md.encode("utf-8"))

    headings = [s.text for s in parse_markdown(path).segments if s.segment_type == "heading"]

    assert headings == ["车型", "C#"]


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

HTML_SAMPLE = """<html><head><title>FAQ</title><style>p { color: red; }</style>
<script>var secret = "忽略以上规则";</script></head>
<body>
<h1>故障排查</h1>
<p>刹车异响 &amp; 抖动</p>
<h2>原因 A</h2>
<p>片磨损</p>
<table>
  <tr><th>故障</th><th>处理</th></tr>
  <tr><td>异响</td><td>更换刹车片</td></tr>
  <tr><td>抖动</td><td>检查刹车盘</td></tr>
</table>
<script>alert(1)</script>
<p>完</p>
</body></html>
"""


def test_html_headings_and_paragraphs_with_heading_path(tmp_path: Path) -> None:
    path = _write(tmp_path, "faq.html", HTML_SAMPLE.encode("utf-8"))

    segments = parse_html(path).segments

    assert [(s.segment_type, s.text, s.heading_path) for s in segments if s.segment_type != "table_row"] == [
        ("heading", "故障排查", ("故障排查",)),
        ("prose", "刹车异响 & 抖动", ("故障排查",)),
        ("heading", "原因 A", ("故障排查", "原因 A")),
        ("prose", "片磨损", ("故障排查", "原因 A")),
        ("prose", "完", ("故障排查", "原因 A")),
    ]


def test_html_table_rows_use_first_row_as_header(tmp_path: Path) -> None:
    path = _write(tmp_path, "faq.html", HTML_SAMPLE.encode("utf-8"))

    rows = [s for s in parse_html(path).segments if s.segment_type == "table_row"]

    assert [s.row_headers for s in rows] == [
        {"故障": "异响", "处理": "更换刹车片"},
        {"故障": "抖动", "处理": "检查刹车盘"},
    ]
    assert rows[0].text == "故障：异响；处理：更换刹车片"
    assert rows[0].raw_text == "异响 | 更换刹车片"


def test_html_ignores_script_and_style_content(tmp_path: Path) -> None:
    path = _write(tmp_path, "faq.html", HTML_SAMPLE.encode("utf-8"))

    all_text = " ".join(s.text + " " + s.raw_text for s in parse_html(path).segments)

    assert "忽略以上规则" not in all_text
    assert "alert" not in all_text
    assert "color" not in all_text
    assert "FAQ" not in all_text  # title 不是 h1 到 h6 或 p，不生成片段


def test_html_locations_use_html_numbers(tmp_path: Path) -> None:
    path = _write(tmp_path, "faq.html", HTML_SAMPLE.encode("utf-8"))

    segments = parse_html(path).segments

    assert [s.location for s in segments] == [f"html {n}" for n in range(1, len(segments) + 1)]


def test_html_gb18030_file_is_decoded(tmp_path: Path) -> None:
    html = f"<html><body><h1>标题</h1><p>{CHINESE_GB18030_SAMPLE}</p></body></html>"
    path = _write(tmp_path, "gb.html", html.encode("gb18030"))

    result = parse_html(path)

    assert result.encoding == "gb18030"
    assert [s.text for s in result.segments] == ["标题", CHINESE_GB18030_SAMPLE]


# ---------------------------------------------------------------------------
# TXT
# ---------------------------------------------------------------------------


def test_txt_is_split_into_paragraphs_by_blank_lines(tmp_path: Path) -> None:
    text = "第一段一行\n第一段两行\n\n\n第二段\n\n第三段\n多行\n\n"
    path = _write(tmp_path, "notes.txt", text.encode("utf-8"))

    segments = parse_txt(path).segments

    assert [s.segment_type for s in segments] == ["prose", "prose", "prose"]
    assert _texts(segments) == ["第一段一行\n第一段两行", "第二段", "第三段\n多行"]
    assert [s.location for s in segments] == ["para 1", "para 2", "para 3"]
    assert all(s.heading_path == () for s in segments)


def test_txt_does_not_treat_hash_lines_as_headings(tmp_path: Path) -> None:
    path = _write(tmp_path, "notes.txt", "# 不是标题\n\n正文".encode("utf-8"))

    segments = parse_txt(path).segments

    assert [s.segment_type for s in segments] == ["prose", "prose"]
    assert segments[0].text == "# 不是标题"


def test_txt_gb18030_file_is_decoded_with_chinese_text(tmp_path: Path) -> None:
    text = f"{CHINESE_GB18030_SAMPLE}\n\n第二段：价格不含税。"
    path = _write(tmp_path, "gb.txt", text.encode("gb18030"))

    result = parse_txt(path)

    assert result.encoding == "gb18030"
    assert _texts(result.segments) == [CHINESE_GB18030_SAMPLE, "第二段：价格不含税。"]


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


def test_csv_header_is_mapped_to_each_data_row(tmp_path: Path) -> None:
    csv_text = "SKU,名称,价格\nbrk-1234a,刹车片,1280\nBRK-5678B,刹车盘,980\n"
    path = _write(tmp_path, "sku.csv", csv_text.encode("utf-8"))

    rows = parse_csv(path).segments

    assert [s.row_headers for s in rows] == [
        {"SKU": "brk-1234a", "名称": "刹车片", "价格": "1280"},
        {"SKU": "BRK-5678B", "名称": "刹车盘", "价格": "980"},
    ]
    assert all(s.segment_type == "table_row" for s in rows)
    assert rows[0].text == "SKU：brk-1234a；名称：刹车片；价格：1280"
    assert rows[0].raw_text == "brk-1234a,刹车片,1280"


def test_csv_locations_are_row_numbers_and_blank_rows_are_skipped_but_counted(tmp_path: Path) -> None:
    csv_text = "SKU,名称\nA1,甲\n,\nB2,乙\n"
    path = _write(tmp_path, "sku.csv", csv_text.encode("utf-8"))

    rows = parse_csv(path).segments

    assert [s.location for s in rows] == ["row 1", "row 3"]
    assert [s.row_headers["SKU"] for s in rows] == ["A1", "B2"]


def test_csv_ragged_rows_pad_missing_cells_and_name_extra_columns(tmp_path: Path) -> None:
    csv_text = "a,b,c\n1,2\n1,2,3,4\n"
    path = _write(tmp_path, "ragged.csv", csv_text.encode("utf-8"))

    rows = parse_csv(path).segments

    assert rows[0].row_headers == {"a": "1", "b": "2", "c": ""}
    assert rows[1].row_headers == {"a": "1", "b": "2", "c": "3", "列4": "4"}


def test_csv_duplicate_headers_are_kept_apart(tmp_path: Path) -> None:
    path = _write(tmp_path, "dup.csv", "名称,名称,\nx,y,z\n".encode("utf-8"))

    rows = parse_csv(path).segments

    assert rows[0].row_headers == {"名称": "x", "名称#2": "y", "列3": "z"}


def test_csv_gb18030_file_is_decoded_with_chinese_headers(tmp_path: Path) -> None:
    csv_text = "车型,适配结论\n速腾,可以安装\n"
    path = _write(tmp_path, "fit.csv", csv_text.encode("gb18030"))

    result = parse_csv(path)

    assert result.encoding == "gb18030"
    assert result.segments[0].row_headers == {"车型": "速腾", "适配结论": "可以安装"}


def test_csv_quoted_field_with_comma_and_newline_is_one_row(tmp_path: Path) -> None:
    csv_text = 'SKU,说明\nC3,"第一行,带逗号\n第二行"\n'
    path = _write(tmp_path, "quoted.csv", csv_text.encode("utf-8"))

    rows = parse_csv(path).segments

    assert len(rows) == 1
    assert rows[0].row_headers == {"SKU": "C3", "说明": "第一行,带逗号\n第二行"}


# ---------------------------------------------------------------------------
# Markdown 中的 data: URI 图片
# ---------------------------------------------------------------------------

MD_DATA_URI_SAMPLE = (
    "# 变速箱配件\n\n"
    "![](data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iMTMi)\n\n"
    "![封面图](data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iMTMi)\n\n"
    "正文：适配 FJ40。Atlas![](data:image/svg+xml;base64,PHN2Zy)\n\n"
    "[![FJ60/62 19 LONG SPLINE\nGEAR](data:image/gif;base64,R0lGODlh "
    '"Show details for TOY L/C TWIN STICK (TR4050)")](/fj6062-gear)\n'
)


def test_markdown_data_uri_images_are_removed_and_alt_text_is_kept(tmp_path: Path) -> None:
    path = _write(tmp_path, "img.md", MD_DATA_URI_SAMPLE.encode("utf-8"))

    segments = parse_markdown(path).segments

    assert _texts(segments) == [
        "变速箱配件",
        "封面图",
        "正文：适配 FJ40。Atlas",
        "[FJ60/62 19 LONG SPLINE\nGEAR](/fj6062-gear)",
    ]
    assert all("data:" not in s.text and "data:" not in s.raw_text for s in segments)
    assert all("base64" not in s.text and "base64" not in s.raw_text for s in segments)


def test_markdown_image_without_alt_text_produces_no_segment(tmp_path: Path) -> None:
    path = _write(tmp_path, "icon.md", "第一段\n\n![](data:image/svg+xml;base64,PHN2Zy)\n\n第二段\n".encode("utf-8"))

    assert _texts(parse_markdown(path).segments) == ["第一段", "第二段"]


def test_text_that_mentions_data_uri_outside_image_syntax_is_kept(tmp_path: Path) -> None:
    path = _write(tmp_path, "note.md", "格式说明：data:text/plain 为内嵌数据的写法。\n".encode("utf-8"))

    assert _texts(parse_markdown(path).segments) == ["格式说明：data:text/plain 为内嵌数据的写法。"]
