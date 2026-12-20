"""警告关键词的识别与附着测试（任务 4.2，需求 4.3、8.7）。

规则见 chunk.py 的 _WARNING_RE：行首判断；英文 Important、Note、Warning、Caution 必须紧跟冒号；
全大写的 NOTE、WARNING 等可以没有冒号；提示、重要必须紧跟冒号。片段直接用 Segment 构造。
"""

from __future__ import annotations

import pytest

from autmod.ingest.chunk import STANDALONE_WARNING_REASON, AtomicUnit, split_atomic_units
from autmod.ingest.segment import Segment


def _seg(index: int, text: str) -> Segment:
    return Segment(
        segment_id=f"doc1:{index}",
        doc_id="doc1",
        source_name="guide.pdf",
        location=f"p{index}",
        segment_type="prose",
        text=text,
        raw_text=text,
        heading_path=(),
        row_headers=None,
        content_hash="hash",
    )


def _units(*lines: str) -> list[AtomicUnit]:
    return split_atomic_units([_seg(i, text) for i, text in enumerate(lines)])


@pytest.mark.parametrize(
    "warning",
    [
        "Important: Before beginning installation, check the bolts.",
        "Note: Recheck all hardware after the first couple hundred miles.",
        "NOTE: Put the button heads of the bolts up.",
        "NOTE Put the button heads of the bolts up.",
        "**NOTE:** Land Cruisers that were originally equipped with a 2F engine.",
        "Caution: Support the bumper before removing the bolts.",
        "Warning: Disconnect the battery first.",
        "提示：先清洁接触面。",
        "重要：螺栓必须按扭矩拧紧。",
        "注意：先断开蓄电池负极。",
        "ＮＯＴＥ：全角字母与冒号也要识别。",
    ],
)
def test_warning_keyword_at_line_start_attaches_to_preceding_step(warning: str) -> None:
    units = _units("1. 拆下卡钳。", warning)

    assert [u.kind for u in units] == ["warning_attached_step"]
    assert len(units[0].attached_warnings) == 1
    assert units[0].text.startswith(units[0].attached_warnings[0])
    assert units[0].text.endswith("1. 拆下卡钳。")


@pytest.mark.parametrize(
    "line",
    [
        "Note that the bolt torque changes with temperature.",
        "note: lowercase keywords are not warnings.",
        "Notes: the chart below is approximate.",
        "NOTES: the chart below is approximate.",
        "Important steps follow below.",
        "Caution should be used when lifting the truck.",
        "重要的是先断开蓄电池。",
        "提示信息见下表。",
        "Use the Important tool to remove the cover.",
        "The NOTE: text appears inside the sentence.",
    ],
)
def test_keyword_inside_body_text_is_not_a_warning(line: str) -> None:
    units = _units("1. 拆下卡钳。", line)

    assert [u.kind for u in units] == ["step", "prose"]
    assert units[1].reason is None
    assert units[1].attached_warnings == ()


def test_keyword_in_middle_of_step_line_is_not_a_warning() -> None:
    """语料 fj_003 的写法：括号中的 Note 位于步骤行中间，不在行首，不附着。"""
    units = _units("1. Box wrench (Note: This needs to be a thin wrench)\n2. Next step.")

    assert [u.kind for u in units] == ["step", "step"]
    assert all(u.attached_warnings == () for u in units)


def test_warning_attaches_to_nearest_preceding_step_in_same_section() -> None:
    units = _units("1. 拆卡钳\n2. 取出刹车片\nNote: 取出前先泄压。\n3. 装新片")

    assert [u.kind for u in units] == ["step", "warning_attached_step", "step"]
    assert [u.text for u in units] == [
        "1. 拆卡钳",
        "Note: 取出前先泄压。\n2. 取出刹车片",
        "3. 装新片",
    ]
    assert units[1].attached_warnings == ("Note: 取出前先泄压。",)


def test_warning_after_last_step_attaches_to_that_step() -> None:
    units = _units("1. 拆卡钳\n2. 取出刹车片\nImportant: 扭矩 80 ft.lbs，勿超过。")

    assert [u.kind for u in units] == ["step", "warning_attached_step"]
    assert units[1].text == "Important: 扭矩 80 ft.lbs，勿超过。\n2. 取出刹车片"


def test_english_warning_before_any_step_stays_standalone() -> None:
    units = _units("Important: Before beginning installation, read all steps.", "1. 拆卡钳")

    assert [u.kind for u in units] == ["prose", "step"]
    assert units[0].reason == STANDALONE_WARNING_REASON
    assert units[0].text == "Important: Before beginning installation, read all steps."
    assert units[1].attached_warnings == ()
