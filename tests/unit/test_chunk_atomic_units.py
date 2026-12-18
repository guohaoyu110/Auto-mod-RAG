"""编号步骤与警告附着的单元测试（任务 4.2，需求 4.3、8.7）。

片段直接用 Segment 构造，测试的是切分规则本身。最后一个测试使用真实的 Markdown 解析器。
"""

from __future__ import annotations

from pathlib import Path

from autmod.ingest.chunk import (
    STANDALONE_WARNING_REASON,
    AtomicUnit,
    Section,
    atomize_section,
    split_atomic_units,
)
from autmod.ingest.normalize import normalize_text
from autmod.ingest.parse_text import parse_markdown
from autmod.ingest.segment import Segment


def _seg(
    index: int,
    text: str,
    *,
    segment_type: str = "prose",
    heading_path: tuple[str, ...] = (),
    location: str | None = None,
    doc_id: str = "doc1",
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
        row_headers=None,
        content_hash="hash",
    )


def _heading(index: int, title: str, heading_path: tuple[str, ...]) -> Segment:
    return _seg(index, title, segment_type="heading", heading_path=heading_path)


def _units(*segments: Segment) -> list[AtomicUnit]:
    return split_atomic_units(segments)


def test_numbered_step_keeps_continuation_lines_in_one_unit() -> None:
    units = _units(_seg(0, "1. 拆下刹车卡钳。\n连同螺栓一起拆下，不要拉扯软管。"))

    assert len(units) == 1
    assert units[0].kind == "step"
    assert units[0].text == "1. 拆下刹车卡钳。 连同螺栓一起拆下，不要拉扯软管。"


def test_steps_in_one_segment_split_at_each_marker() -> None:
    units = _units(_seg(0, "1. 拆卡钳\n2. 取出刹车片\n3. 装新片"))

    assert [u.text for u in units] == ["1. 拆卡钳", "2. 取出刹车片", "3. 装新片"]
    assert all(u.kind == "step" for u in units)


def test_step_is_not_split_even_when_longer_than_limit() -> None:
    long_body = "连同螺栓一起拆下，" * 120
    units = _units(_seg(0, f"4. {long_body}"))

    assert len(units) == 1
    assert units[0].kind == "step"
    assert units[0].text == f"4. {long_body}"
    assert len(units[0].text) > 900


def test_warning_in_following_segment_precedes_step_text() -> None:
    units = _units(
        _seg(0, "1. 拆下刹车卡钳。"),
        _seg(1, "注意：先断开蓄电池负极。"),
    )

    assert len(units) == 1
    assert units[0].kind == "warning_attached_step"
    assert units[0].text == "注意：先断开蓄电池负极。\n1. 拆下刹车卡钳。"
    assert units[0].attached_warnings == ("注意：先断开蓄电池负极。",)


def test_warning_inside_step_segment_precedes_step_text() -> None:
    units = _units(_seg(0, "1. 拆卡钳\n警告：扭矩 80 ft.lbs，勿超过。\n2. 装新片"))

    assert [u.kind for u in units] == ["warning_attached_step", "step"]
    assert units[0].text == "警告：扭矩 80 ft.lbs，勿超过。\n1. 拆卡钳"
    assert units[1].text == "2. 装新片"


def test_multiple_warnings_keep_document_order() -> None:
    units = _units(
        _seg(0, "1. 拆卡钳"),
        _seg(1, "注意：先断电。"),
        _seg(2, "WARNING: Support the caliper before removal."),
    )

    assert len(units) == 1
    assert units[0].attached_warnings == (
        "注意：先断电。",
        "WARNING: Support the caliper before removal.",
    )
    assert units[0].text == (
        "注意：先断电。\nWARNING: Support the caliper before removal.\n1. 拆卡钳"
    )


def test_warning_without_preceding_step_is_kept_standalone() -> None:
    units = _units(
        _seg(0, "危险：高压部件，先断电。"),
        _seg(1, "1. 拆卡钳"),
    )

    assert [u.kind for u in units] == ["prose", "step"]
    assert units[0].text == "危险：高压部件，先断电。"
    assert units[0].reason == STANDALONE_WARNING_REASON
    assert units[1].reason is None
    assert units[1].attached_warnings == ()


def test_warning_does_not_attach_across_sections() -> None:
    """同名步骤在另一章节：警告不能跨章节附着到前一章节的步骤上。"""
    segments = [
        _heading(0, "刹车", ("刹车",)),
        _seg(1, "1. 拆卡钳", heading_path=("刹车",)),
        _heading(2, "悬挂", ("悬挂",)),
        _seg(3, "警告：扭矩 80 ft.lbs。", heading_path=("悬挂",)),
    ]

    units = _units(*segments)

    assert [u.kind for u in units] == ["step", "prose"]
    assert units[0].attached_warnings == ()
    assert units[1].reason == STANDALONE_WARNING_REASON
    assert units[1].heading_path == ("悬挂",)
    assert units[1].section_index == 1


def test_steps_in_different_sections_are_not_merged() -> None:
    segments = [
        _heading(0, "刹车", ("刹车",)),
        _seg(1, "1. 拆卡钳", heading_path=("刹车",)),
        _heading(2, "悬挂", ("悬挂",)),
        _seg(3, "a. 拆减震器", heading_path=("悬挂",)),
        _seg(4, "1. 拆下横拉杆", heading_path=("悬挂",)),
    ]

    units = _units(*segments)

    assert [u.text for u in units] == ["1. 拆卡钳", "a. 拆减震器", "1. 拆下横拉杆"]
    assert [u.kind for u in units] == ["step", "prose", "step"]
    assert [u.section_index for u in units] == [0, 1, 1]
    assert units[0].heading_path == ("刹车",)
    assert units[2].heading_path == ("悬挂",)


def test_subitem_segment_continues_preceding_step_across_segments() -> None:
    """语料中的 "Step 8" 单独成段，正文 "a." 在下一段。两者必须在同一个步骤单位中。"""
    units = _units(
        _seg(0, "Step 8"),
        _seg(1, "a. Fit the wheel well inner-liner end-caps to the bottom of the bumper."),
        _seg(2, "We recommend you check the torque of all bolts after two weeks."),
    )

    assert [u.kind for u in units] == ["step", "prose"]
    assert units[0].text == (
        "Step 8\na. Fit the wheel well inner-liner end-caps to the bottom of the bumper."
    )
    assert units[0].locations == ("p0", "p1")
    assert units[1].text == "We recommend you check the torque of all bolts after two weeks."


def test_subitem_does_not_continue_non_step_unit() -> None:
    units = _units(
        _seg(0, "Check the fuel line."),
        _seg(1, "a. Remove the cover."),
    )

    assert [u.kind for u in units] == ["prose", "prose"]


def test_numbers_that_are_not_step_markers() -> None:
    units = _units(_seg(0, "1.5L 发动机\n2.0T 涡轮\n10mm 套筒\n12.5 mm 扭矩"))

    assert len(units) == 1
    assert units[0].kind == "prose"
    assert units[0].reason is None


def test_chinese_and_english_step_markers_are_recognised() -> None:
    units = _units(
        _seg(0, "第3步：拆卡钳"),
        _seg(1, "步骤4 装新片"),
        _seg(2, "Step 5 Very Important"),
        _seg(3, "一、准备工具"),
        _seg(4, "（二）检查间隙"),
    )

    assert [u.kind for u in units] == ["step"] * 5


def test_uppercase_warning_keywords_are_recognised_but_wrapped_lowercase_is_not() -> None:
    """换行后的正文 "caution guiding..." 不是警告；大写 CAUTION 才是。"""
    units = _units(
        _seg(0, "1. 拆下保险杠。\nUse\ncaution guiding the bumper on slowly."),
        _seg(1, "CAUTION: 保护漆面。"),
    )

    assert [u.kind for u in units] == ["warning_attached_step"]
    assert units[0].text == "CAUTION: 保护漆面。\n1. 拆下保险杠。 Use caution guiding the bumper on slowly."
    assert units[0].attached_warnings == ("CAUTION: 保护漆面。",)


def test_table_rows_are_kept_as_table_units() -> None:
    segments = [
        _heading(0, "报价", ("报价",)),
        _seg(1, "型号：BRK-1234A；价格：1280", segment_type="table_row", heading_path=("报价",)),
        _seg(2, "型号：BRK-1234B；价格：1380", segment_type="table_row", heading_path=("报价",)),
    ]

    units = _units(*segments)

    assert [u.kind for u in units] == ["table_row", "table_row"]
    assert units[0].text == "型号：BRK-1234A；价格：1280"
    assert units[1].heading_path == ("报价",)


def test_pieces_record_offsets_and_locations() -> None:
    segment = _seg(0, "1. 拆卡钳\n注意：先断电。", location="p3", doc_id="doc9")
    (section,) = [Section(heading_path=(), heading=None, body=(segment,))]

    (unit,) = atomize_section(section, section_index=7)

    assert unit.kind == "warning_attached_step"
    assert unit.doc_id == "doc9"
    assert unit.section_index == 7
    assert unit.locations == ("p3",)
    assert unit.segment_ids == ("doc9:0",)
    for piece in unit.pieces:
        assert normalize_text(segment.text[piece.start : piece.end]) == piece.text


def test_fullwidth_markers_are_recognised_after_normalization() -> None:
    units = _units(
        _seg(0, "１．拆卡钳\n ＷＡＲＮＩＮＧ：扭矩 80 ft.lbs。"),
    )

    assert [u.kind for u in units] == ["warning_attached_step"]
    assert units[0].text == "WARNING：扭矩 80 ft.lbs。\n1.拆卡钳"


def test_pretagged_step_and_warning_segments_are_used_as_is() -> None:
    units = _units(
        _seg(0, "1. 拆卡钳", segment_type="step"),
        _seg(1, "注意：先断电。", segment_type="warning"),
    )

    assert [u.kind for u in units] == ["warning_attached_step"]
    assert units[0].text == "注意：先断电。\n1. 拆卡钳"


def test_prose_segments_without_markers_stay_separate_units() -> None:
    units = _units(_seg(0, "第一段说明。"), _seg(1, "第二段说明。"))

    assert [u.kind for u in units] == ["prose", "prose"]
    assert [u.text for u in units] == ["第一段说明。", "第二段说明。"]


def test_empty_input_returns_no_units() -> None:
    assert split_atomic_units([]) == []


def test_markdown_steps_and_warnings_with_real_parser(tmp_path: Path) -> None:
    text = (
        "## 刹车片更换\n\n"
        "1. 拆下卡钳\n"
        "注意：先断开蓄电池负极。\n"
        "2. 取出旧片\n\n"
        "## 悬挂\n\n"
        "警告：扭矩 80 ft.lbs。\n"
    )
    path = tmp_path / "guide.md"
    path.write_text(text, encoding="utf-8")

    segments = parse_markdown(path, doc_id="guide").segments
    units = split_atomic_units(segments)

    assert [u.kind for u in units] == ["warning_attached_step", "step", "prose"]
    assert units[0].text == "注意：先断开蓄电池负极。\n1. 拆下卡钳"
    assert units[1].text == "2. 取出旧片"
    assert units[2].reason == STANDALONE_WARNING_REASON
    assert units[2].heading_path == ("悬挂",)
