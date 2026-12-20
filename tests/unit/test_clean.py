"""页眉页脚删除 remove_repeated_lines 的单元测试（任务 2.7，需求 2.1）。

片段在内存中构造，不读取文件。阈值属性测试属于任务 2.10，不在此文件中。
"""

from __future__ import annotations

import pytest

from autmod.ingest.clean import (
    REPEAT_PAGE_THRESHOLD,
    RemovedRepeat,
    remove_repeated_lines,
    trailing_candidate,
)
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
    # 正文用中文数字写页序，避免正文本身含有 "第N页" 写法而被当作页码归一化（见下方测试）。
    chinese_numbers = {1: "一", 2: "二", 3: "三"}
    segments = _pages(
        {
            page: [page_text.format(n=page), f"第{chinese_numbers[page]}页的正文"]
            for page in (1, 2, 3)
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["第一页的正文", "第二页的正文", "第三页的正文"]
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


# ---------------------------------------------------------------------------
# 任务 4.6：页码归一化后删除页眉页脚（需求 2.1、4.8）
# ---------------------------------------------------------------------------

BODY_LINES = ["alpha note", "beta note", "gamma note", "delta note"]


def _paged_with_header(header_for_page: str, pages: int) -> list[Segment]:
    """每页一个页眉行加一个正文行。正文不含数字，不会被误判为页码。"""
    return _pages({n: [header_for_page.format(n=n), BODY_LINES[n - 1]] for n in range(1, pages + 1)})


@pytest.mark.parametrize(
    "header",
    [
        "Service Manual Page {n} of 4",
        "Front Disc Brakes Page {n} JT Outfitters Inc.",
        "第 {n} 页 共 4 页",
        "{n} / 4",
    ],
)
def test_page_number_header_on_four_pages_is_removed_after_normalization(header: str) -> None:
    segments = _paged_with_header(header, pages=4)

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == BODY_LINES
    assert {r.kind for r in report} == {"page_number"}
    assert [r.removed_line_count for r in report] == [4]
    assert report[0].pages == (1, 2, 3, 4)


def test_page_one_of_four_through_page_four_of_four_are_all_removed() -> None:
    segments = _paged_with_header("Service Manual Page {n} of 4", pages=4)

    kept, _ = remove_repeated_lines(segments)

    assert all("Service Manual" not in s.text for s in kept)
    assert len(kept) == 4


def test_two_page_document_with_page_number_header_is_not_removed_and_is_reported() -> None:
    segments = _paged_with_header("Service Manual Page {n} of 2", pages=2)

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == [
        RemovedRepeat(
            kind="page_number_two_pages",
            key="service manual page # of #",
            pages=(1, 2),
            removed_line_count=0,
        )
    ]


def test_page_number_text_in_body_that_repeats_only_twice_is_kept() -> None:
    segments = [
        _seg("详见第 3 页的说明", location="p1", index=0),
        _seg("详见第 3 页的说明", location="p2", index=1),
        _seg("第二页正文", location="p3", index=2),
    ]

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert [r.kind for r in report] == ["page_number_two_pages"]
    assert report[0].removed_line_count == 0


def test_single_page_number_text_in_body_is_kept() -> None:
    segments = [
        _seg("如第 2 页所示，螺栓位于左侧。", location="p1", index=0),
        _seg("第二页正文", location="p2", index=1),
        _seg("第三页正文", location="p3", index=2),
    ]

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


def test_standalone_fraction_is_not_a_page_number_when_it_changes_with_the_body() -> None:
    # 整行的 "1 / 2" 在不同页上没有随页码变化，不是页码行，保留。
    segments = _pages(
        {
            5: ["1 / 2", "正文五"],
            6: ["1 / 2", "正文六"],
            7: ["1 / 2", "正文七"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept].count("1 / 2") == 3
    assert report == []


def test_bare_numbers_that_do_not_track_page_numbers_are_kept() -> None:
    # 正文中的数量列表："12" 在三页都出现，但与页码没有固定差值，保留。
    segments = _pages(
        {
            1: ["12", "甲正文"],
            2: ["12", "乙正文"],
            3: ["12", "丙正文"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept].count("12") == 3
    assert report == []


def test_bare_page_number_footer_with_constant_offset_is_removed() -> None:
    # 物理第 2 至 4 页的页脚为 11 至 13：页码与物理页码的差值恒为 9，视为页码。
    segments = _pages(
        {
            2: ["11", "甲正文"],
            3: ["12", "乙正文"],
            4: ["13", "丙正文"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == ["甲正文", "乙正文", "丙正文"]
    assert [r.kind for r in report] == ["page_number"]
    assert report[0].key == "#"
    assert report[0].pages == (2, 3, 4)



# ---------------------------------------------------------------------------
# 任务 4.6：行末页码（需求 2.1、4.8）。规则见 clean.trailing_candidate。
# ---------------------------------------------------------------------------


def _trailing_footer_pages(footer: str, pages: int, numbers: list[int] | None = None) -> list[Segment]:
    """第 1 至 pages 页，每页一行正文和一行页脚。页脚中的 {n} 为 numbers 中的值，默认等于物理页码。"""
    numbers = numbers or list(range(1, pages + 1))
    return _pages({page: [BODY_LINES[page - 1], footer.format(n=numbers[page - 1])] for page in range(1, pages + 1)})


@pytest.mark.parametrize("pages", [3, 4])
def test_publication_date_footer_with_trailing_page_number_is_removed(pages: int) -> None:
    segments = _trailing_footer_pages("Publication Date: 09/17/2025 {n}", pages)

    kept, report = remove_repeated_lines(segments)

    assert [s.text for s in kept] == BODY_LINES[:pages]
    assert report == [
        RemovedRepeat(
            kind="page_number",
            key="publication date: 09/17/2025 #",
            pages=tuple(range(1, pages + 1)),
            removed_line_count=pages,
        )
    ]


def test_trailing_page_number_footer_on_two_pages_is_kept_and_reported() -> None:
    segments = _trailing_footer_pages("Publication Date: 09/17/2025 {n}", pages=2)

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == [
        RemovedRepeat(
            kind="page_number_two_pages",
            key="publication date: 09/17/2025 #",
            pages=(1, 2),
            removed_line_count=0,
        )
    ]


def test_trailing_numbers_that_do_not_track_the_physical_page_are_kept() -> None:
    # 页脚为 1、2、4：第 3 页的差值为 1，与前两页不同，前两页不构成三页重复。
    segments = _trailing_footer_pages("Publication Date: 09/17/2025 {n}", pages=3, numbers=[1, 2, 4])

    kept, _ = remove_repeated_lines(segments)

    assert kept == segments


@pytest.mark.parametrize(
    ("footer", "number_for_page"),
    [
        # 年份：四位数字不是页码，即使差值恒定（2023 + 页码）。
        ("Price list {n}", lambda page: 2023 + page),
        ("Price 2025 {n}", lambda page: page),  # 前一个词为纯数字：数值对
        # 日期中的日与月：月份名、年份后的分隔符。
        ("Updated Sep {n}", lambda page: page + 16),
        ("Released 2025- {n}", lambda page: page),
        ("Revision 2025年 {n}", lambda page: page),
        # 型号、标签、货币：差值恒为 0，本身就是页码的写法。
        ("Model FJ40 {n}", lambda page: page),
        ("Step {n}", lambda page: page),
        ("Qty {n}", lambda page: page),
        ("Price $ {n}", lambda page: page),
    ],
)
def test_trailing_numbers_in_date_model_label_or_value_context_are_not_page_numbers(
    footer: str, number_for_page
) -> None:
    segments = _pages(
        {
            page: [BODY_LINES[page - 1], footer.format(n=number_for_page(page))]
            for page in (1, 2, 3)
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert [r for r in report if r.kind == "page_number"] == []


def test_model_number_at_end_of_line_is_not_removed_when_it_matches_the_page() -> None:
    # "FJ40 2" 在第 2 页出现，"FJ40 3" 在第 3 页，差值都是 0。型号末尾数字不是页码，不能删除。
    segments = _pages(
        {
            1: ["FJ40 1", BODY_LINES[0]],
            2: ["FJ40 2", BODY_LINES[1]],
            3: ["FJ40 3", BODY_LINES[2]],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


def test_sentence_numbers_that_appear_once_are_not_page_numbers() -> None:
    # 句中末尾的数字只出现在一页，差值不构成重复。
    segments = _pages(
        {
            1: ["The rotor is from an 89"],
            2: ["Chevy pickup 12"],
            3: ["Item 5", "Item 9"],
        }
    )

    kept, report = remove_repeated_lines(segments)

    assert kept == segments
    assert report == []


@pytest.mark.parametrize(
    ("key", "template", "number", "guard"),
    [
        ("publication date: 09/17/2025 1", "publication date: 09/17/2025 #", 1, None),
        ("the rotor is from an 89", "the rotor is from an #", 89, None),
        ("fj40 2", "fj40 #", 2, "model_code"),
        ("step 2", "step #", 2, "label"),
        ("qty 6", "qty #", 6, "label"),
        ("256 256", "256 #", 256, "number_pair"),
        ("value 25 2", "value 25 #", 2, "number_pair"),
        ("sep 17", "sep #", 17, "month_day"),
        ("released 2025- 17", "released 2025- #", 17, "date_separator"),
        ("revision 2025年 17", "revision 2025年 #", 17, "date_separator"),
        ("price $ 2", "price $ #", 2, "value_symbol"),
        ("第 2", "第 #", 2, "label"),
    ],
)
def test_trailing_candidate_guards(key: str, template: str, number: int, guard: str | None) -> None:
    candidate = trailing_candidate(key)

    assert candidate is not None
    assert (candidate.template, candidate.number, candidate.guard) == (template, number, guard)


@pytest.mark.parametrize("key", ["data as of 2024", "price 1748", "no digits here", "2025"])
def test_trailing_candidate_rejects_four_digit_years_and_lines_without_trailing_number(key: str) -> None:
    assert trailing_candidate(key) is None
