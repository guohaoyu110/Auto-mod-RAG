"""连续编号步骤的合并单元测试（任务 4.8，需求 4.3、8.6；设计“切分粒度选择”第 4 步）。

连续的步骤在不超过 target_chars 的前提下加入同一缓冲区；加入后会超长的步骤开启新缓冲区；
步骤绝不拆分，顺序保持不变；章节边界和段落仍然优先，不跨章节或跨段落合并。
片段直接用 Segment 构造，经 split_atomic_units、group_table_rows、chunk_units 完整走一遍切块流程。
参数为测试固定值：target_chars=450、overlap_chars=60、max_chars=900（不读取 pipeline.yaml）。
"""

from __future__ import annotations

from autmod.ingest.chunk import KnowledgeChunk, chunk_units, group_table_rows, split_atomic_units
from autmod.ingest.segment import Segment

TARGET, OVERLAP, MAX = 450, 60, 900


def _seg(
    index: int,
    text: str,
    *,
    heading_path: tuple[str, ...] = (),
    segment_type: str = "prose",
) -> Segment:
    return Segment(
        segment_id=f"doc1:{index}",
        doc_id="doc1",
        source_name="guide.pdf",
        location=f"p{index}",
        segment_type=segment_type,  # type: ignore[arg-type]
        text=text,
        raw_text=text,
        heading_path=heading_path,
        row_headers=None,
        content_hash="hash",
    )


def _chunks(*segments: Segment) -> list[KnowledgeChunk]:
    units = group_table_rows(split_atomic_units(segments), rows_per_chunk=8)
    return chunk_units(units, target_chars=TARGET, overlap_chars=OVERLAP, max_chars=MAX)


def test_consecutive_short_steps_merge_into_one_chunk_with_warning_before_its_step() -> None:
    # 三个短步骤合并为一块，顺序不变；警告附着在步骤 2 上，位于步骤 2 文字之前。
    chunks = _chunks(
        _seg(0, "1. 拆下旧件。"),
        _seg(1, "2. 清洁卡钳支架。\n注意：不要碰刹车盘。"),
        _seg(2, "3. 装上新件。"),
    )

    assert len(chunks) == 1
    assert chunks[0].kind == "step"
    assert chunks[0].text == "1. 拆下旧件。\n注意：不要碰刹车盘。\n2. 清洁卡钳支架。\n3. 装上新件。"
    assert chunks[0].segment_ids == ("doc1:0", "doc1:1", "doc1:2")
    assert chunks[0].locations == ("p0", "p1", "p2")
    assert chunks[0].oversize is False


def test_step_that_would_overflow_the_buffer_opens_a_new_buffer() -> None:
    # 每个步骤 201 字符：前两个合计 403，不超过 450；加入第三个会达到 605，因此第三个步骤开启新缓冲区。
    steps = [f"{number}. " + char * 197 + "。" for number, char in zip((1, 2, 3), "甲乙丙")]
    chunks = _chunks(*(_seg(i, text) for i, text in enumerate(steps)))

    assert [c.text for c in chunks] == [f"{steps[0]}\n{steps[1]}", steps[2]]
    assert all(c.kind == "step" for c in chunks)
    assert all(len(c.text) <= TARGET for c in chunks)


def test_long_steps_stand_alone_and_are_never_split() -> None:
    short_a, short_b, short_c = "1. 拆下旧件。", "2. 清洁卡钳支架。", "3. 装上新件。"
    over_target = "4. " + "拧" * 600 + "。"  # 604 字符：超过 target_chars，但未超过 max_chars
    over_max = "5. " + "拧" * 950 + "。"  # 953 字符：超过 max_chars
    chunks = _chunks(
        _seg(0, short_a),
        _seg(1, over_target),
        _seg(2, short_b),
        _seg(3, over_max),
        _seg(4, short_c),
    )

    assert [c.text for c in chunks] == [short_a, over_target, short_b, over_max, short_c]
    assert [c.oversize for c in chunks] == [False, False, False, True, False]


def test_section_boundary_and_paragraph_break_the_step_run() -> None:
    # 章节边界处的步骤不合并：“安装”的步骤 1 与“保养”的步骤 1、2 分开。
    # 同一章节内，段落把步骤分成两段：段落之前的步骤 2 与段落之后的步骤 3 不合并。
    chunks = _chunks(
        _seg(0, "1. 拆下旧件。", heading_path=("安装",)),
        _seg(1, "1. 检查油位。\n2. 补充机油。", heading_path=("保养",)),
        _seg(2, "这里是一段说明。", heading_path=("保养",)),
        _seg(3, "3. 擦干净油标。", heading_path=("保养",)),
    )

    assert [(c.heading_path, c.kind, c.text) for c in chunks] == [
        (("安装",), "step", "1. 拆下旧件。"),
        (("保养",), "step", "1. 检查油位。\n2. 补充机油。"),
        (("保养",), "prose", "这里是一段说明。"),
        (("保养",), "step", "3. 擦干净油标。"),
    ]
