"""正文切块的单元测试（任务 4.4，需求 4.2、4.5）。

片段直接用 Segment 构造，经 split_atomic_units、group_table_rows、chunk_units 完整走一遍切块流程。
参数为测试固定值：target_chars=450、overlap_chars=60、max_chars=900（不读取 pipeline.yaml）。
"""

from __future__ import annotations

import pytest

from autmod.ingest.chunk import (
    KnowledgeChunk,
    _pack_prose,
    chunk_units,
    group_table_rows,
    split_atomic_units,
)
from autmod.ingest.segment import Segment

TARGET, OVERLAP, MAX = 450, 60, 900


def _seg(
    index: int,
    text: str,
    *,
    segment_type: str = "prose",
    heading_path: tuple[str, ...] = (),
    location: str | None = None,
    doc_id: str = "doc1",
    row_headers: dict[str, str] | None = None,
) -> Segment:
    return Segment(
        segment_id=f"{doc_id}:{index}",
        doc_id=doc_id,
        source_name="guide.pdf",
        location=location if location is not None else f"p{index}",
        segment_type=segment_type,  # type: ignore[arg-type]
        text=text,
        raw_text=text,
        heading_path=heading_path,
        row_headers=row_headers,
        content_hash="hash",
    )


def _heading(index: int, title: str, heading_path: tuple[str, ...]) -> Segment:
    return _seg(index, title, segment_type="heading", heading_path=heading_path)


def _chunk(*segments: Segment, target: int = TARGET, overlap: int = OVERLAP, maximum: int = MAX) -> list[KnowledgeChunk]:
    units = group_table_rows(split_atomic_units(segments), rows_per_chunk=8)
    return chunk_units(units, target_chars=target, overlap_chars=overlap, max_chars=maximum)


def _prose_texts(chunks: list[KnowledgeChunk]) -> list[str]:
    return [c.text for c in chunks if c.kind == "prose"]


def _overlap_len(previous: str, current: str) -> int:
    """两个相邻知识块之间的重叠长度：previous 的后缀与 current 的前缀相同的最长长度。"""
    for size in range(min(len(previous), len(current)), 0, -1):
        if previous[-size:] == current[:size]:
            return size
    return 0


def test_buffer_flushes_once_adding_next_paragraph_exceeds_target() -> None:
    # 三段各 200 字符：前两段合计 401，加入第三段会达到 601，超过 450，所以在第二段结束处冲洗。
    paragraphs = [f"{ch}" * 199 + "。" for ch in "甲乙丙"]
    chunks = _chunk(_seg(0, paragraphs[0]), _seg(1, paragraphs[1]), _seg(2, paragraphs[2]))

    texts = _prose_texts(chunks)
    assert len(texts) == 2
    assert texts[0] == paragraphs[0] + "\n" + paragraphs[1]
    assert len(texts[0]) <= TARGET
    assert _overlap_len(texts[0], texts[1]) >= OVERLAP


def test_adjacent_prose_chunks_overlap_at_least_overlap_chars() -> None:
    sentences = [f"第{i}条规则说明内容较长用于测试重叠。" for i in range(120)]
    chunks = _chunk(_seg(0, "".join(sentences)))

    texts = _prose_texts(chunks)
    assert len(texts) > 2
    for previous, current in zip(texts, texts[1:]):
        assert _overlap_len(previous, current) >= OVERLAP


def test_overlap_starts_at_sentence_start_and_is_not_truncated_mid_sentence() -> None:
    # 句子长 20 字符。前一块末尾向前扩展到句首：重叠必须从某个句子的第一个字开始。
    sentences = [f"第{i:02d}句规则内容用于验证重叠起点是否位于句首。" for i in range(60)]
    text = "".join(sentences)
    chunks = _chunk(_seg(0, text))
    texts = _prose_texts(chunks)

    sentence_starts = {text.index(s) for s in sentences}
    for previous, current in zip(texts, texts[1:]):
        start_in_text = text.index(current[:20])
        assert start_in_text in sentence_starts
        assert _overlap_len(previous, current) >= OVERLAP


def test_overlap_does_not_cross_section_boundary() -> None:
    first = "甲" * 300 + "。"
    second = "乙" * 300 + "。"
    chunks = _chunk(
        _heading(0, "安装", ("安装",)),
        _seg(1, first, heading_path=("安装",)),
        _heading(2, "保养", ("保养",)),
        _seg(3, second, heading_path=("保养",)),
    )

    assert [c.heading_path for c in chunks] == [("安装",), ("保养",)]
    assert chunks[0].text == first
    assert chunks[1].text == second
    assert "甲" not in chunks[1].text
    assert chunks[0].section_index != chunks[1].section_index


def test_overlap_does_not_cross_step_boundary() -> None:
    chunks = _chunk(
        _seg(0, "甲" * 300 + "。"),
        _seg(1, "1. 拆下刹车卡钳。"),
        _seg(2, "乙" * 300 + "。"),
    )

    kinds = [c.kind for c in chunks]
    assert kinds == ["prose", "step", "prose"]
    assert "甲" not in chunks[2].text
    assert "1. 拆下刹车卡钳。" not in chunks[0].text
    assert "1. 拆下刹车卡钳。" not in chunks[2].text


def test_paragraph_longer_than_max_is_cut_at_sentence_ends_first() -> None:
    sentence = "这是一条很长的规则说明内容。"  # 14 字符，句末为句号
    text = sentence * 80  # 1120 字符，超过 max_chars
    chunks = _chunk(_seg(0, text))
    texts = _prose_texts(chunks)

    assert len(texts) >= 2
    assert all(len(t) <= MAX for t in texts)
    for t in texts[:-1]:
        assert t.endswith("。"), "句末切分时每块应以句末标点结束"
    assert all(len(t) <= TARGET + len(sentence) for t in texts)


def test_sentence_longer_than_max_is_hard_cut_and_overlap_still_applied() -> None:
    text = "字" * 2000  # 没有任何句末标点，只能按字符硬切
    chunks = _chunk(_seg(0, text))
    texts = _prose_texts(chunks)

    assert len(texts) >= 3
    assert all(len(t) <= MAX for t in texts)
    for previous, current in zip(texts, texts[1:]):
        assert _overlap_len(previous, current) >= OVERLAP


def test_hard_cut_first_chunk_is_full_max_length() -> None:
    texts = _prose_texts(_chunk(_seg(0, "字" * 2000)))

    assert texts[0] == "字" * MAX
    assert texts[-1].endswith("字")


def test_numbered_step_is_not_cut_even_when_longer_than_max() -> None:
    long_step = "4. " + "连同螺栓一起拆下，" * 120
    chunks = _chunk(_seg(0, "甲" * 200 + "。"), _seg(1, long_step), _seg(2, "乙" * 200 + "。"))

    step_chunks = [c for c in chunks if c.kind == "step"]
    assert len(step_chunks) == 1
    assert step_chunks[0].text == long_step
    for c in chunks:
        if c.kind == "prose":
            assert "连同螺栓" not in c.text


def test_table_group_is_emitted_whole_and_not_cut_by_prose() -> None:
    rows = [
        _seg(i + 10, f"型号：BRK-{i}；价格：{100 + i}", location=f"报价!r{i + 2}", row_headers={"型号": f"BRK-{i}", "价格": str(100 + i)}, segment_type="table_row")
        for i in range(3)
    ]
    chunks = _chunk(_seg(0, "甲" * 500 + "。"), *rows)

    groups = [c for c in chunks if c.kind == "table_group"]
    assert len(groups) == 1
    assert groups[0].text.count("表头：") == 1
    assert groups[0].text.splitlines()[1:] == [
        "型号：BRK-0；价格：100",
        "型号：BRK-1；价格：101",
        "型号：BRK-2；价格：102",
    ]
    for c in chunks:
        if c.kind == "prose":
            assert "BRK-" not in c.text


def test_chunk_records_document_section_and_locations() -> None:
    chunks = _chunk(
        _heading(0, "刹车", ("刹车",)),
        _seg(1, "甲" * 200 + "。", heading_path=("刹车",), location="p3"),
        _seg(2, "乙" * 200 + "。", heading_path=("刹车",), location="p4"),
        _seg(3, "丙" * 200 + "。", heading_path=("刹车",), location="p5"),
    )

    first = chunks[0]
    assert first.doc_id == "doc1"
    assert first.source_name == "guide.pdf"
    assert first.heading_path == ("刹车",)
    assert first.section_index == 0
    assert first.kind == "prose"
    assert first.locations == ("p3", "p4")
    assert first.segment_ids == ("doc1:1", "doc1:2")
    assert chunks[-1].locations[-1] == "p5"


def test_chunking_is_deterministic_for_identical_input() -> None:
    segments = [
        _seg(i, f"第{i}段正文内容，" * 30 + "结束。", location=f"p{i}") for i in range(12)
    ]

    first = _chunk(*segments)
    second = _chunk(*segments)

    assert first == second
    assert [c.text for c in first] == [c.text for c in second]


def test_text_uses_normalized_content_when_raw_offsets_do_not_match() -> None:
    # 原始文字含全角字母、连续空白，标准化后长度变短。切分点必须基于标准化后的文字计算。
    raw = "ＡＢＣ    " + "甲" * 300 + "。\n\n" + "ＤＥＦ　" + "乙" * 300 + "。"
    segment = _seg(0, raw)
    chunks = _chunk(segment)
    texts = _prose_texts(chunks)

    assert all(t == t.strip() and "  " not in t for t in texts)
    assert texts[0].startswith("ABC " + "甲")
    assert "ABC" in texts[0] and "DEF" in "".join(texts)
    assert all(c.text == c.text.strip() for c in chunks)


def test_invalid_chunking_parameters_are_rejected() -> None:
    with pytest.raises(ValueError, match="overlap_chars < target_chars"):
        _chunk(_seg(0, "甲。"), target=60, overlap=60, maximum=900)
    with pytest.raises(ValueError, match="target_chars <= max_chars"):
        _chunk(_seg(0, "甲。"), target=901, overlap=60, maximum=900)
    with pytest.raises(ValueError, match="group_table_rows"):
        units = split_atomic_units([_seg(0, "型号：A", segment_type="table_row", row_headers={"型号": "A"})])
        chunk_units(units, target_chars=TARGET, overlap_chars=OVERLAP, max_chars=MAX)


def test_pack_prose_returns_empty_for_empty_text() -> None:
    assert _pack_prose("", [], target=TARGET, overlap=OVERLAP, maximum=MAX) == []


def test_overlap_stays_bounded_when_max_chars_is_raised() -> None:
    """上限调大后，没有句末标点的长段落不应把重叠拉长到整段。回溯窗口受 max(overlap, target) 限制，
    否则第二段开头会回溯到第一段开头，新块几乎复制前一块（语料 fj_042 中曾出现约 2100 字符的重叠）。
    """
    chunks = _chunk(_seg(0, "甲" * 1000), _seg(1, "乙" * 1000), maximum=3600)
    texts = _prose_texts(chunks)

    assert len(texts) >= 2
    assert OVERLAP <= _overlap_len(texts[0], texts[1]) <= max(OVERLAP, TARGET)
