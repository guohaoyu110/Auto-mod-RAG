"""页眉页脚删除 remove_repeated_lines 的单元测试（任务 2.7，需求 2.1）。

片段在内存中构造，不读取文件。阈值属性测试属于任务 2.10，不在此文件中。
"""

from __future__ import annotations

import pytest

from autmod.ingest.clean import REPEAT_PAGE_THRESHOLD, RemovedRepeat, remove_repeated_lines
from autmod.ingest.segment import Segment


def _seg(
    text: str,
    *,
    location: str = "p1",
    segment_type: str = "prose",
    doc_id: str = "doc1",
    index: int = 0,
) -> Segment:
    return Segment(
        segment_id=f"{doc_id}:{index}",
        doc_id=doc_id,
        source_name="manual.pdf",
        location=location,
        segment_type=segment_type,  # type: ignore[arg-type]
        text=text,
        raw_text=text,
        heading_path=(),
        row_headers=None,
        content_hash="hash-1",
    )


def _pages(texts_by_page: dict[int, list[str]]) -> list[Segment]:
    """每页生成若干 prose 片段，segment_id 按输入顺序递增。"""
    segments: list[Segment] = []
    for page in sorted(texts_by_page):
        for text in texts_by_page[page]:
            segments.append(_seg(text, location=f"p{page}", index=len(segments)))
    return segments


def test_header_repeated_on_three_pages_is_removed() -> None:
    segments = _pages(
        {
            1: ["公司内部资料", "第一页正文"],
            2: ["公司内部资料", "第二页正文"],
            3: ["公司内部资料", "第三页正文"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["第一页正文", "第二页正文", "第三页正文"]
    assert report == [
        RemovedRepeat(kind="line", key="公司内部资料", pages=(1, 2, 3), removed_line_count=3)
    ]


def test_header_repeated_on_only_two_pages_is_kept() -> None:
    segments = _pages(
        {
            1: ["公司内部资料", "第一页正文"],
            2: ["公司内部资料", "第二页正文"],
            3: ["第三页正文"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


def test_repeated_body_paragraph_on_three_pages_is_removed() -> None:
    # 规则的既定行为：正文中在三页重复出现的段落同样被删除，不只限于页眉页脚。
    segments = _pages(
        {
            1: ["本段为固定的安全提示。", "第一页独有内容"],
            2: ["本段为固定的安全提示。", "第二页独有内容"],
            3: ["本段为固定的安全提示。"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["第一页独有内容", "第二页独有内容"]
    assert report == [
        RemovedRepeat(
            kind="line", key="本段为固定的安全提示。", pages=(1, 2, 3), removed_line_count=3
        )
    ]


@pytest.mark.parametrize(
    ("page_text", "template"),
    [
        ("{n}", "#"),
        ("第 {n} 页", "第 # 页"),
        ("Page {n}", "page #"),
        ("- {n} -", "- # -"),
    ],
)
def test_page_number_lines_are_removed_by_template(page_text: str, template: str) -> None:
    segments = _pages(
        {
            page: [page_text.format(n=page), f"第{page}页的正文"]
            for page in (1, 2, 3)
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["第1页的正文", "第2页的正文", "第3页的正文"]
    assert report == [
        RemovedRepeat(kind="page_number", key=template, pages=(1, 2, 3), removed_line_count=3)
    ]


def test_numbers_that_are_not_page_numbers_are_not_treated_as_templates() -> None:
    # "1.2" 含句点、"2025年款" 含其他文字，去掉数字后仍有非页码字符，不属于页码模板。
    segments = _pages(
        {
            1: ["1.2", "2025年款", "正文一"],
            2: ["1.3", "2026年款", "正文二"],
            3: ["1.4", "2027年款", "正文三"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


def test_only_repeated_lines_are_removed_from_a_multi_line_segment() -> None:
    segments = [
        _seg("公司资料\n步骤一：拆下车轮", location="p1", index=0),
        _seg("公司资料\n步骤二：拧松螺栓", location="p2", index=1),
        _seg("公司资料\n步骤三：装回车轮", location="p3", index=2),
    ]

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["步骤一：拆下车轮", "步骤二：拧松螺栓", "步骤三：装回车轮"]
    assert [s.segment_id for s in kept] == ["doc1:0", "doc1:1", "doc1:2"]
    assert report[0].removed_line_count == 3


def test_segment_that_becomes_empty_is_dropped() -> None:
    segments = [
        _seg("公司资料", location="p1", index=0),
        _seg("公司资料", location="p2", index=1),
        _seg("公司资料\n正文", location="p3", index=2),
        _seg("保留的正文", location="p3", index=3),
    ]

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["正文", "保留的正文"]
    assert report[0].removed_line_count == 3


def test_raw_text_is_not_changed_when_lines_are_removed() -> None:
    segments = [
        Segment(
            segment_id="doc1:0",
            doc_id="doc1",
            source_name="manual.pdf",
            location="p1",
            segment_type="prose",
            text="公司资料\n正文",
            raw_text="公司资料\n正文",
            heading_path=(),
            row_headers=None,
            content_hash="hash-1",
        ),
        _seg("公司资料", location="p2", index=1),
        _seg("公司资料", location="p3", index=2),
    ]

    kept, _ = remove_repeated_lines(segments)

    assert kept[0].text == "正文"
    assert kept[0].raw_text == "公司资料\n正文"


def test_heading_and_table_rows_do_not_take_part() -> None:
    segments = [
        _seg("安装步骤", location="p1", segment_type="heading", index=0),
        _seg("安装步骤", location="p2", segment_type="heading", index=1),
        _seg("安装步骤", location="p3", segment_type="heading", index=2),
        _seg("安装步骤", location="p1", segment_type="table_row", index=3),
        _seg("安装步骤", location="p2", segment_type="table_row", index=4),
        _seg("安装步骤", location="p3", segment_type="table_row", index=5),
    ]

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


def test_repeated_line_inside_heading_is_kept_but_prose_copy_is_removed() -> None:
    segments = [
        _seg("公司资料", location="p1", segment_type="heading", index=0),
        _seg("公司资料\n正文一", location="p1", index=1),
        _seg("公司资料\n正文二", location="p2", index=2),
        _seg("公司资料\n正文三", location="p3", index=3),
    ]

    kept, _ = remove_repeated_lines(segments)

    assert kept[0] == segments[0]
    assert [s.text for s in kept[1:]] == ["正文一", "正文二", "正文三"]


def test_locations_without_a_page_number_never_trigger_removal() -> None:
    # 段落序号等位置没有页的概念，即使同一文字出现多次也不删除。
    segments = [
        _seg("公司资料", location="第27段", index=0),
        _seg("公司资料", location="第28段", index=1),
        _seg("公司资料", location="第29段", index=2),
    ]

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


def test_comparison_ignores_case_and_extra_whitespace() -> None:
    segments = _pages(
        {
            1: ["Confidential  Doc", "正文一"],
            2: [" confidential doc ", "正文二"],
            3: ["CONFIDENTIAL\tDOC", "正文三"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["正文一", "正文二", "正文三"]
    assert report[0].key == "confidential doc"


def test_same_line_twice_on_one_page_counts_as_one_page() -> None:
    segments = _pages(
        {
            1: ["公司资料", "公司资料", "正文一"],
            2: ["公司资料", "正文二"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


def test_order_of_kept_segments_is_preserved() -> None:
    segments = [
        _seg("开头", location="p1", index=0),
        _seg("页眉\n甲", location="p1", index=1),
        _seg("页眉\n乙", location="p2", index=2),
        _seg("丙\n页眉", location="p3", index=3),
        _seg("末尾", location="p3", index=4),
    ]

    kept, _ = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["开头", "甲", "乙", "丙", "末尾"]


def test_no_repeats_returns_the_same_segments() -> None:
    segments = _pages({1: ["甲"], 2: ["乙"], 3: ["丙"]})

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


def test_empty_input_returns_empty_results() -> None:
    kept, report = remove_repeated_lines([])

    assert kept == []
    assert report == []


def test_mixed_documents_are_rejected() -> None:
    segments = [_seg("公司资料", location="p1", doc_id="a"), _seg("公司资料", location="p2", doc_id="b")]

    with pytest.raises(ValueError):
        remove_repeated_lines(segments)


def test_removed_repeat_to_dict_is_serializable() -> None:
    entry = RemovedRepeat(kind="page_number", key="第#页", pages=(1, 2, 3), removed_line_count=3)

    assert entry.to_dict() == {
        "kind": "page_number",
        "key": "第#页",
        "pages": [1, 2, 3],
        "removed_line_count": 3,
    }


def test_threshold_constant_is_three_pages() -> None:
    assert REPEAT_PAGE_THRESHOLD == 3


def test_issued_on_line_repeated_on_every_page_is_kept() -> None:
    # 任务 3.7 决定 3：带生效日期的版本行是版本信息，不作为页眉删除。
    segments = _pages(
        {
            1: ["Issued on: 2026/12/17", "第一页正文"],
            2: ["Issued on: 2026/12/17", "第二页正文"],
            3: ["Issued on: 2026/12/17", "第三页正文"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept].count("Issued on: 2026/12/17") == 3
    assert len(kept) == 6
    assert report == []


def test_as_of_line_repeated_on_every_page_is_kept() -> None:
    segments = _pages(
        {
            1: ["as of November 28, 2026 price list", "正文一"],
            2: ["as of November 28, 2026 price list", "正文二"],
            3: ["as of November 28, 2026 price list", "正文三"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert len(kept) == 6
    assert report == []


def test_repeated_disclaimer_without_date_is_still_removed() -> None:
    # 价格免责声明不带日期，按既有规则作为重复行删除。
    segments = _pages(
        {
            1: ["Prices are subject to change without notice.", "正文一"],
            2: ["Prices are subject to change without notice.", "正文二"],
            3: ["Prices are subject to change without notice.", "正文三"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["正文一", "正文二", "正文三"]
    assert [r.kind for r in report] == ["line"]
