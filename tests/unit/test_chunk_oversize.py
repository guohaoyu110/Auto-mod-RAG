"""超长标记与 chunk_id 的单元测试（任务 4.5，需求 4.6）。

片段直接用 Segment 构造，经 split_atomic_units、group_table_rows、chunk_units 完整走一遍切块流程。
参数为测试固定值：target_chars=450、overlap_chars=60、max_chars=900、table_rows_per_chunk=8。
max_chars 取调整前的上限，使超限样例的长度可以直接写在测试中；不读取 pipeline.yaml。
"""

from __future__ import annotations

from autmod.ingest.chunk import KnowledgeChunk, chunk_units, group_table_rows, split_atomic_units
from autmod.ingest.segment import Segment

TARGET, OVERLAP, MAX, ROWS = 450, 60, 900, 8


def _seg(
    index: int,
    text: str,
    *,
    segment_type: str = "prose",
    heading_path: tuple[str, ...] = (),
    doc_id: str = "doc1",
    row_headers: dict[str, str] | None = None,
) -> Segment:
    return Segment(
        segment_id=f"{doc_id}:{index}",
        doc_id=doc_id,
        source_name="guide.pdf",
        location=f"p{index}",
        segment_type=segment_type,  # type: ignore[arg-type]
        text=text,
        raw_text=text,
        heading_path=heading_path,
        row_headers=row_headers,
        content_hash="hash",
    )


def _table_row(index: int, headers: dict[str, str]) -> Segment:
    row_text = "；".join(f"{key}：{value}" for key, value in headers.items())
    return _seg(index, row_text, segment_type="sheet_row", heading_path=("报价",), row_headers=headers)


def _chunks(*segments: Segment) -> list[KnowledgeChunk]:
    units = group_table_rows(split_atomic_units(segments), rows_per_chunk=ROWS)
    return chunk_units(units, target_chars=TARGET, overlap_chars=OVERLAP, max_chars=MAX)


def test_step_longer_than_max_chars_is_marked_oversize_and_not_split() -> None:
    text = "1. " + "拆" * 950  # 953 字符
    chunks = _chunks(_seg(0, text))

    assert len(chunks) == 1
    assert chunks[0].kind == "step"
    assert len(chunks[0].text) == 953
    assert chunks[0].oversize is True


def test_step_exactly_max_chars_is_not_oversize() -> None:
    text = "1. " + "拆" * 897  # 900 字符，等于上限，不算超长
    chunks = _chunks(_seg(0, text))

    assert len(chunks[0].text) == MAX
    assert chunks[0].oversize is False


def test_normal_step_is_not_oversize() -> None:
    # 两个连续的短步骤合并为一块（设计第 4 步），合并后的文字不超过上限，不标记。
    chunks = _chunks(_seg(0, "1. 拆下刹车卡钳。"), _seg(1, "2. 装上新的刹车片。"))

    assert [c.kind for c in chunks] == ["step"]
    assert chunks[0].text == "1. 拆下刹车卡钳。\n2. 装上新的刹车片。"
    assert chunks[0].oversize is False


def test_warning_attached_step_over_limit_is_oversize() -> None:
    # 警告附着在步骤上，并放在步骤文字之前：153 + 1 + 803 = 957 字符。
    text = "1. " + "拧" * 800 + "\n注意：" + "防" * 150
    chunks = _chunks(_seg(0, text))

    assert len(chunks) == 1
    assert chunks[0].kind == "step"
    assert chunks[0].text.startswith("注意：")
    assert len(chunks[0].text) == 957
    assert chunks[0].oversize is True


def test_table_group_over_limit_is_oversize() -> None:
    # 每行约 170 字符，8 行合并后远超 900 字符，且组内不拆分。
    rows = [_table_row(i, {"型号": f"BRK-{1000 + i}", "说明": "甲" * 150}) for i in range(8)]
    chunks = _chunks(*rows)

    assert len(chunks) == 1
    assert chunks[0].kind == "table_group"
    assert len(chunks[0].text) > MAX
    assert chunks[0].oversize is True


def test_small_table_group_is_not_oversize() -> None:
    rows = [_table_row(0, {"型号": "BRK-1000", "价格": "1200"}), _table_row(1, {"型号": "BRK-1001", "价格": "1300"})]
    chunks = _chunks(*rows)

    assert len(chunks) == 1
    assert chunks[0].kind == "table_group"
    assert chunks[0].oversize is False


def test_single_table_row_longer_than_max_is_oversize() -> None:
    rows = [_table_row(0, {"型号": "BRK-1000", "说明": "乙" * 950})]
    chunks = _chunks(*rows)

    assert len(chunks) == 1
    assert chunks[0].kind == "table_group"
    assert chunks[0].oversize is True


def test_prose_chunks_are_never_oversize_even_for_unbroken_text() -> None:
    # 一段没有句末标点的 2000 字符文字，只能按字符硬切；每块都不超过上限，因此都不标记。
    chunks = _chunks(_seg(0, "甲" * 2000))

    assert len(chunks) > 1
    assert all(c.kind == "prose" for c in chunks)
    assert all(len(c.text) <= MAX for c in chunks)
    assert not any(c.oversize for c in chunks)


def test_chunk_ids_are_numbered_per_document_in_output_order() -> None:
    # doc1 的第二个步骤超过 target_chars（450），不能与第一个步骤合并，因此 doc1 得到两块。
    doc1 = [_seg(0, "1. 拆下旧件。", doc_id="doc1"), _seg(1, "2. " + "装" * 500 + "。", doc_id="doc1")]
    doc2 = [_seg(0, "1. 检查密封圈。", doc_id="doc2")]
    units = group_table_rows(split_atomic_units(doc1) + split_atomic_units(doc2), rows_per_chunk=ROWS)
    chunks = chunk_units(units, target_chars=TARGET, overlap_chars=OVERLAP, max_chars=MAX)

    assert [c.chunk_id for c in chunks] == ["doc1#0000", "doc1#0001", "doc2#0000"]
