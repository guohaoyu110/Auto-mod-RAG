"""页码稳定性的示例测试（任务 4.6，需求 4.8）。

需求 4.8：文档只有页面划分或页码变化、文字顺序不变时，切块文字与边界必须相同，页码只出现在 location 中。

三类测试：
1. 片段级：同一组段落只改变 location 中的页码（全部在第 1 页、逐页分布、整体偏移），切块结果一致。
2. PDF：页眉为纯页码（"Page N"），两份文件的页码不同，且第二份前面多一张没有文字的空白页（物理页码整体后移）。
   切块文字与边界相同，只有 location 不同。
3. 跨页段落：同一段落跨页时，解析器在页面边界把它拆成两个 prose 片段。清洗之后由
   join_cross_page_paragraphs 合并续接段落，切块结果与段落完整在同一页时相同。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from autmod.ingest.chunk import KnowledgeChunk, chunk_units, group_table_rows, split_atomic_units
from autmod.ingest.clean import remove_repeated_lines
from autmod.ingest.parse_pdf import join_cross_page_paragraphs
from autmod.ingest.parse_source import parse_source
from autmod.ingest.segment import Segment

TARGET, OVERLAP, MAX, ROWS = 450, 60, 900, 8

PARAGRAPHS = [
    f"Step {i:02d} tells the installer to torque the caliper bolts to the listed value and recheck it."
    for i in range(12)
]


def _segments(locations: list[str]) -> list[Segment]:
    return [
        Segment(
            segment_id=f"doc1:{index}",
            doc_id="doc1",
            source_name="manual.pdf",
            location=location,
            segment_type="prose",
            text=text,
            raw_text=text,
            heading_path=(),
            row_headers=None,
            content_hash="hash",
        )
        for index, (location, text) in enumerate(zip(locations, PARAGRAPHS, strict=True))
    ]


def _chunk_segments(segments: list[Segment]) -> list[KnowledgeChunk]:
    units = group_table_rows(split_atomic_units(segments), rows_per_chunk=ROWS)
    return chunk_units(units, target_chars=TARGET, overlap_chars=OVERLAP, max_chars=MAX)


def _shape(chunks: list[KnowledgeChunk]) -> list[tuple[object, ...]]:
    """切块的文字、类型、章节与来源片段，不包含 location。"""
    return [(c.text, c.kind, c.heading_path, c.segment_ids) for c in chunks]


def _chunk_pdf(path: Path) -> list[KnowledgeChunk]:
    # 固定 doc_id：默认值取文件内容哈希，两个版本的字节不同，会让 segment_ids 的前缀不同，
    # 与本测试要比较的内容无关。
    parsed = parse_source(path, doc_id="pdfdoc")
    kept, _ = remove_repeated_lines(list(parsed.segments))
    kept = join_cross_page_paragraphs(kept)
    units = group_table_rows(split_atomic_units(kept), rows_per_chunk=ROWS)
    return chunk_units(units, target_chars=TARGET, overlap_chars=OVERLAP, max_chars=MAX)


pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))


def _write_pdf(path: Path, pages: list[tuple[str | None, list[str]]], line_gap: int = 40) -> None:
    """每页一组文字。header 为 None 时该页不画页眉；lines 为空时该页没有文字。

    含中文的页眉使用 STSong-Light，Helvetica 没有中文字形，会被抽取成乱码。
    """
    pdf = canvas.Canvas(str(path))
    for header, lines in pages:
        y = 800
        if header is not None:
            pdf.setFont("Helvetica" if header.isascii() else "STSong-Light", 9)
            pdf.drawString(72, y, header)
            y -= 40
        pdf.setFont("Helvetica", 10)
        for line in lines:
            pdf.drawString(72, y, line)
            y -= line_gap
        pdf.showPage()
    pdf.save()


BODY = [
    "Remove the two bolts that hold the caliper to the bracket before lifting it.",
    "Hang the caliper from the strut so the brake hose carries no load at all.",
    "Pull the old pads out and check the rotor for scoring before fitting new pads.",
    "Torque the caliper bolts to the specification in the parts table below.",
    "Refit the wheel and lower the vehicle, then pump the pedal several times.",
    "Road test at low speed and recheck the bolt torque after the first hundred km.",
    "Record the mileage on the job card so the next service can be scheduled.",
    "Return the old pads to the supplier for core credit under the standard policy.",
]


# ---------------------------------------------------------------------------
# 1. 片段级：location 中的页码变化不影响切块
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scheme", "locations"),
    [
        ("all_on_page_one", ["p1"] * len(PARAGRAPHS)),
        ("one_paragraph_per_page", [f"p{i}" for i in range(1, len(PARAGRAPHS) + 1)]),
        ("offset_by_ten", [f"p{i}" for i in range(11, len(PARAGRAPHS) + 11)]),
    ],
)
def test_page_numbers_in_location_do_not_change_chunk_text_or_boundaries(
    scheme: str, locations: list[str]
) -> None:
    reference_locations = [f"p{i}" for i in range(1, len(PARAGRAPHS) + 1)]
    reference = _chunk_segments(_segments(reference_locations))
    chunks = _chunk_segments(_segments(locations))

    assert len(reference) > 1, f"样例应当产生多个知识块（{scheme}）"
    # 文字、类型、章节与来源片段完全相同，因此边界也相同。
    assert _shape(chunks) == _shape(reference)
    # 只有 location 随页码变化：每个知识块的 location 等于它来源片段的新页码。
    for chunk in chunks:
        expected = tuple(
            dict.fromkeys(locations[int(segment_id.split(":")[1])] for segment_id in chunk.segment_ids)
        )
        assert chunk.locations == expected


# ---------------------------------------------------------------------------
# 2. PDF：页眉中的页码与页面偏移
# ---------------------------------------------------------------------------


# 页眉或页脚的写法。每个写法的第二个参数为 (页码, 总页数)，返回该页的页码行文字。
PAGE_LABEL_STYLES = {
    "page_word": (lambda n, total: f"Page {n}", ("Page",)),
    "manual_of_total": (lambda n, total: f"Service Manual Page {n} of {total}", ("Service", "Manual", "Page")),
    "chinese_page": (lambda n, total: f"第 {n} 页", ("第",)),
    "dash_footer": (lambda n, total: f"- {n} -", ()),
    "fraction_footer": (lambda n, total: f"{n} / {total}", ()),
    "bare_number_footer": (lambda n, total: f"{n}", ()),
    # 行末页码：页码在行末，日期的年份 "2025" 不是页码，只有行末的 n 被删除。
    "publication_date_footer": (lambda n, total: f"Publication Date: 09/17/2025 {n}", ("Publication", "Date")),
}


@pytest.mark.parametrize("style", sorted(PAGE_LABEL_STYLES))
def test_printed_page_numbers_and_physical_offset_keep_chunks_identical(tmp_path: Path, style: str) -> None:
    make_label, label_words = PAGE_LABEL_STYLES[style]
    pairs = [BODY[i : i + 2] for i in range(0, len(BODY), 2)]

    # 版本 C：第 1 至 4 页，页码为 1 至 4，总页数 4。
    version_c = tmp_path / "c.pdf"
    _write_pdf(version_c, [(make_label(n, 4), pair) for n, pair in enumerate(pairs, start=1)])

    # 版本 D：第一页为空白（没有文字），页码从 11 开始，总页数 14。正文与版本 C 完全相同。
    version_d = tmp_path / "d.pdf"
    _write_pdf(
        version_d,
        [(None, [])] + [(make_label(n, 14), pair) for n, pair in enumerate(pairs, start=11)],
    )

    chunks_c = _chunk_pdf(version_c)
    chunks_d = _chunk_pdf(version_d)

    assert len(chunks_c) >= 2
    # 页码与边界相同，文字与来源片段相同。
    assert _shape(chunks_d) == _shape(chunks_c)
    # 页码和页眉文字不进入知识块文字（需求 2.1 的页眉页脚删除处理了它）。
    for chunk in chunks_c + chunks_d:
        assert not any(ch.isdigit() for ch in chunk.text), chunk.text
        assert not any(word in chunk.text for word in label_words), chunk.text
    # 只有 location 变化：版本 D 的物理页码比版本 C 大 1。
    for chunk_c, chunk_d in zip(chunks_c, chunks_d, strict=True):
        assert chunk_d.locations == tuple(f"p{int(loc[1:]) + 1}" for loc in chunk_c.locations)


# ---------------------------------------------------------------------------
# 3. 跨页段落：页面断开处的段落在切块前合并
# ---------------------------------------------------------------------------

# 长段落的每一行都是句子中间断开的文字，与版式排版一致。只有段末一行以句号结束。
# 若每行都以句号结束，续接规则会把页末视为段落结束（见 test_parse_pdf.py 的句末标点测试）。
LONG_PARAGRAPH = [
    "The harness connector must be pushed fully into its housing before the",
    "locking tab is pressed down, and the installer should feel the tab click",
    "into place so that the wiring rule for each pin stays valid during the",
    "whole service interval, which is why the check below is repeated after",
    "the first road test and again at the next routine inspection of the car,",
    "using the same connector pins and the same torque tool as the first time,",
    "so that any drift in the terminal position is found early in the job,",
    "and the final result is recorded on the job card for later reference.",
]


def _cross_page_versions(tmp_path: Path, headers: bool) -> tuple[Path, Path]:
    """版本 A：长段落整体在同一页。版本 B：同样的文字，页面在段落中间断开。

    headers 为 True 时每页都带页眉 "Service Manual Page n of N"，页码随页面变化。
    """
    def page(index: int, total: int, lines: list[str]) -> tuple[str | None, list[str]]:
        return (f"Service Manual Page {index} of {total}" if headers else None), lines

    version_a = tmp_path / "a.pdf"
    _write_pdf(
        version_a,
        [
            page(1, 4, ["Intro line."]),
            page(2, 4, LONG_PARAGRAPH),
            page(3, 4, ["Tail text."]),
            page(4, 4, ["End."]),
        ],
        line_gap=14,
    )
    version_b = tmp_path / "b.pdf"
    _write_pdf(
        version_b,
        [
            page(1, 5, ["Intro line."]),
            page(2, 5, LONG_PARAGRAPH[:4]),
            page(3, 5, LONG_PARAGRAPH[4:]),
            page(4, 5, ["Tail text."]),
            page(5, 5, ["End."]),
        ],
        line_gap=14,
    )
    return version_a, version_b


@pytest.mark.parametrize("headers", [False, True], ids=["no_header", "running_header"])
def test_paragraph_split_by_page_break_keeps_chunk_boundaries(tmp_path: Path, headers: bool) -> None:
    version_a, version_b = _cross_page_versions(tmp_path, headers)

    chunks_a = _chunk_pdf(version_a)
    chunks_b = _chunk_pdf(version_b)

    # 合并后片段数量不同，segment_ids 不可比较；文字与知识块类型必须相同。
    assert [(c.text, c.kind) for c in chunks_b] == [(c.text, c.kind) for c in chunks_a]
    # 跨页的段落在切块结果中只出现一次，且来源页记录为起止页。
    long_chunks = [c for c in chunks_b if "harness connector" in c.text]
    assert len(long_chunks) == 1
    assert "p2-3" in long_chunks[0].locations
