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

from autmod.ingest.parse_pdf import PdfParseError, join_cross_page_paragraphs, parse_pdf
from autmod.ingest.segment import Segment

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


# ---------------------------------------------------------------------------
# 任务 4.6：跨页续接段落合并（join_cross_page_paragraphs）
# ---------------------------------------------------------------------------


def _prose(text: str, location: str, index: int, segment_type: str = "prose") -> Segment:
    return Segment(
        segment_id=f"doc1:{index}",
        doc_id="doc1",
        source_name="manual.pdf",
        location=location,
        segment_type=segment_type,  # type: ignore[arg-type]
        text=text,
        raw_text=text,
        heading_path=(),
        row_headers=None,
        content_hash="hash-1",
    )


def test_continued_paragraph_is_merged_and_records_start_and_end_page() -> None:
    segments = [
        _prose("拧紧螺栓时必须按照规定的顺序进行，并且每次", "p3", 0),
        _prose("都要使用扭力扳手复核数值。", "p4", 1),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert len(merged) == 1
    assert merged[0].location == "p3-4"
    assert merged[0].segment_id == "doc1:0"
    assert merged[0].text == "拧紧螺栓时必须按照规定的顺序进行，并且每次\n都要使用扭力扳手复核数值。"
    assert merged[0].raw_text == merged[0].text
    assert merged[0].source_parts == (
        ("p3", "拧紧螺栓时必须按照规定的顺序进行，并且每次"),
        ("p4", "都要使用扭力扳手复核数值。"),
    )


def test_continuation_starting_with_lowercase_english_is_merged() -> None:
    segments = [
        _prose("Tighten the caliper bolts to the value listed in the table and", "p1", 0),
        _prose("recheck them after the first road test.", "p2", 1),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p1-2"]


@pytest.mark.parametrize(
    "ending",
    ["结束。", "结束！", "结束？", "结束；", "end.", "end!", "end?", "end;", "结束。”", "see note.)", "结束。）"],
)
def test_paragraph_ending_with_sentence_punctuation_is_not_merged(ending: str) -> None:
    segments = [
        _prose(f"前一段正文{ending}", "p1", 0),
        _prose("下一页的正文", "p2", 1),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p1", "p2"]


@pytest.mark.parametrize(
    "opening",
    ["• 拆下卡钳", "· 拆下卡钳", "- 拆下卡钳", "1. Remove the caliper", "(2) 拧下螺栓", "a) Remove the bolt",
     "一、准备工作", "第3步 拧下螺栓", "Step 4 remove the pad", "3.2 安装说明"],
)
def test_next_page_starting_with_bullet_or_numbering_is_not_merged(opening: str) -> None:
    segments = [
        _prose("上一页的段落没有句末标点", "p1", 0),
        _prose(opening, "p2", 1),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p1", "p2"]


def test_numeric_text_that_is_not_a_list_marker_is_merged() -> None:
    # "2019" 不是编号，后面的文字是上一段的延续。
    segments = [_prose("适用于车型，年款范围", "p1", 0), _prose("2019 款以后", "p2", 1)]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p1-2"]


def test_table_row_on_either_side_blocks_merge() -> None:
    before_table = [
        _prose("上一段没有句末标点", "p3", 0),
        _prose("型号：BRK-1234A", "p4", 1, segment_type="table_row"),
    ]
    after_table = [
        _prose("表格行 型号：BRK-1234A", "p3", 0, segment_type="table_row"),
        _prose("下一页的正文", "p4", 1),
    ]

    assert [s.location for s in join_cross_page_paragraphs(before_table)] == ["p3", "p4"]
    assert [s.location for s in join_cross_page_paragraphs(after_table)] == ["p3", "p4"]


def test_heading_between_pages_blocks_merge() -> None:
    segments = [
        _prose("上一段没有句末标点", "p3", 0),
        _prose("安装步骤", "p4", 1, segment_type="heading"),
        _prose("下一页的正文", "p4", 2),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert [(s.segment_type, s.location) for s in merged] == [
        ("prose", "p3"),
        ("heading", "p4"),
        ("prose", "p4"),
    ]


def test_pages_that_are_not_adjacent_are_not_merged() -> None:
    # 中间的第 4 页没有文字（扫描页），两段不算续接。
    segments = [
        _prose("上一段没有句末标点", "p3", 0),
        _prose("第五页的正文", "p5", 1),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p3", "p5"]


def test_paragraph_continued_over_three_pages_merges_into_one_segment() -> None:
    segments = [
        _prose("第一页的段落还没有", "p2", 0),
        _prose("结束，继续到第二页", "p3", 1),
        _prose("最后在第三页结束。", "p4", 2),
        _prose("新的段落", "p4", 3),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p2-4", "p4"]
    assert [loc for loc, _ in merged[0].source_parts] == ["p2", "p3", "p4"]
    assert merged[1].text == "新的段落"


def test_input_segments_are_not_modified() -> None:
    first = _prose("上一段没有句末标点", "p1", 0)
    second = _prose("下一页的正文", "p2", 1)

    join_cross_page_paragraphs([first, second])

    assert first.location == "p1" and first.source_parts == ()
    assert second.location == "p2"


def test_pdf_paragraph_broken_by_page_break_is_one_segment_after_parsing(tmp_path: Path) -> None:
    path = _build_pdf(
        tmp_path,
        "continued.pdf",
        [
            _text_page([["第一页的段落在句子中间断开，没有句末标点"]]),
            _text_page([["在第二页继续，最后才结束。"]]),
        ],
    )

    parsed = parse_pdf(path, doc_id="DOC-9")
    merged = join_cross_page_paragraphs(list(parsed.segments))

    assert [s.location for s in parsed.segments] == ["p1", "p2"]
    assert len(merged) == 1
    assert merged[0].location == "p1-2"
    assert merged[0].text == "第一页的段落在句子中间断开，没有句末标点\n在第二页继续，最后才结束。"


@pytest.mark.parametrize(
    ("previous_text", "following_text"),
    [
        ("上一页正文没有句末标点\nIssued on: 2026/12/17", "下一页的正文"),
        ("上一页正文没有句末标点\nEffective date: 2026-01-01", "Hardware Kit"),
        ("上一页正文没有句末标点", "Issued on: 2026/12/17\n下一页的正文"),
    ],
)
def test_version_line_at_page_edge_blocks_merge(previous_text: str, following_text: str) -> None:
    # 版本行是页脚或页眉，不是正文的延续，不与相邻页面合并。
    segments = [_prose(previous_text, "p1", 0), _prose(following_text, "p2", 1)]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p1", "p2"]


def test_running_header_on_two_pages_blocks_merge() -> None:
    # 两页文档中的页眉没有被清洗删除（需要至少三页），它出现在第二页页首，不应拼到第一页的段落末尾。
    segments = [
        _prose("两页文档的标题行", "p1", 0),
        _prose("第一页的段落没有句末标点", "p1", 1),
        _prose("两页文档的标题行", "p2", 2),
        _prose("第二页的正文", "p2", 3),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p1", "p1", "p2", "p2"]


def test_page_number_line_at_page_edge_blocks_merge() -> None:
    # 页末的裸页码（两页文档中只有两页有此页码）不是正文，不与下一页合并。
    segments = [
        _prose("第一页的段落没有句末标点", "p2", 0),
        _prose("2", "p2", 1),
        _prose("3", "p3", 2),
        _prose("第三页的正文", "p3", 3),
    ]

    merged = join_cross_page_paragraphs(segments)

    assert [s.location for s in merged] == ["p2", "p2", "p3", "p3"]


def test_sentence_ending_with_a_number_at_page_edge_still_merges() -> None:
    # 句中末尾的数字（"from an 89"）只出现在一页，不是页码，续接不受影响。
    segments = [
        _prose("The rotor is from an 89", "p4", 0),
        _prose("Chevy pickup. The common number is a Bendix", "p5", 1),
    ]
    merged = join_cross_page_paragraphs(segments)
    assert [s.location for s in merged] == ["p4-5"]


def test_two_page_trailing_footer_blocks_merge() -> None:
    # 两页文档的页脚 "Publication Date: 09/17/2025 1" 与 "... 2" 页码差值相同，在两页出现，是页码行，不拼到段落末尾。
    segments = [
        _prose("第一页的段落没有句末标点\nPublication Date: 09/17/2025 1", "p1", 0),
        _prose("Publication Date: 09/17/2025 2\n第二页的正文", "p2", 1),
    ]
    merged = join_cross_page_paragraphs(segments)
    assert [s.location for s in merged] == ["p1", "p2"]
