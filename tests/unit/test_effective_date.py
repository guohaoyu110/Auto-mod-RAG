"""生效日期提取的单元测试（任务 3.4，需求 3.4）。

只有带生效标记的日期才作为生效日期。找不到标记时结果为空，version_status 为"版本未知"。
"""

from __future__ import annotations

from datetime import date

from autmod.ingest.effective_date import (
    MARKER_WINDOW,
    VERSION_UNKNOWN,
    extract_effective_date,
    find_date_candidates,
)


# ---- 有生效标记的日期 ----


def test_iso_date_with_sheng_xiao_marker() -> None:
    result = extract_effective_date("生效日期：2025-03-01")

    assert result.effective_date == date(2025, 3, 1)
    assert result.precision == "day"
    assert result.raw == "2025-03-01"
    assert result.selection == "生效"
    assert result.version_status is None


def test_chinese_full_date_after_marker_with_hao_suffix() -> None:
    result = extract_effective_date("本规则2025年3月1号起生效")

    assert result.effective_date == date(2025, 3, 1)
    assert result.precision == "day"
    assert result.raw == "2025年3月1号"
    assert result.selection == "生效"


def test_chinese_year_month_with_marker_uses_month_precision() -> None:
    result = extract_effective_date("生效：2025年3月份")

    assert result.effective_date == date(2025, 3, 1)
    assert result.precision == "month"
    assert result.raw == "2025年3月份"
    assert result.to_metadata() == {
        "effective_date": "2025-03",
        "effective_date_raw": "2025年3月份",
        "version_status": None,
    }


def test_zi_qi_marker_around_date() -> None:
    result = extract_effective_date("自2025年3月1日起，所有报价以此为准")

    assert result.effective_date == date(2025, 3, 1)
    assert result.selection == "自…起"


def test_zi_qi_marker_needs_both_ends() -> None:
    assert extract_effective_date("2025年3月1日起，所有报价以此为准").version_status == VERSION_UNKNOWN
    assert extract_effective_date("自2025年3月1日，所有报价以此为准").version_status == VERSION_UNKNOWN


def test_other_chinese_markers_are_recognised() -> None:
    assert extract_effective_date("2025年3月1日起效").selection == "起效"
    assert extract_effective_date("2025年3月1日起施行").selection == "施行"
    assert extract_effective_date("2025年3月1日起执行").selection == "执行"
    assert extract_effective_date("有效期：2025年3月1日").selection == "有效期"


def test_english_full_date_with_effective_marker_before_date() -> None:
    result = extract_effective_date("prices effective March 1, 2025")

    assert result.effective_date == date(2025, 3, 1)
    assert result.raw == "March 1, 2025"
    assert result.selection == "effective"


def test_english_abbreviated_month_forms_are_all_recognised() -> None:
    assert extract_effective_date("effective Dec 9, 2026").effective_date == date(2026, 12, 9)
    assert extract_effective_date("effective Dec. 9, 2026").effective_date == date(2026, 12, 9)
    assert extract_effective_date("effective Dec. 9, 2026").raw == "Dec. 9, 2026"


def test_english_day_first_form_with_valid_from_marker() -> None:
    result = extract_effective_date("valid from 9 December 2026")

    assert result.effective_date == date(2026, 12, 9)
    assert result.raw == "9 December 2026"
    assert result.selection == "valid from"


def test_english_in_effect_from_marker() -> None:
    result = extract_effective_date("This price is in effect from December 9, 2026.")

    assert result.effective_date == date(2026, 12, 9)
    assert result.selection == "in effect from"


def test_english_marker_must_not_be_part_of_another_word() -> None:
    assert extract_effective_date("ineffective March 1, 2025").version_status == VERSION_UNKNOWN


def test_spaced_slash_date_with_marker() -> None:
    result = extract_effective_date("生效：1980/ 8/29")

    assert result.effective_date == date(1980, 8, 29)
    assert result.raw == "1980/ 8/29"
    assert result.selection == "生效"


def test_spaced_slash_date_with_marker_after_date() -> None:
    result = extract_effective_date("2025 / 03 / 01 起效")

    assert result.effective_date == date(2025, 3, 1)
    assert result.raw == "2025 / 03 / 01"
    assert result.selection == "起效"


def test_fullwidth_marker_and_digits_keep_original_raw_text() -> None:
    result = extract_effective_date("生效：２０２５－０３－０１")

    assert result.effective_date == date(2025, 3, 1)
    assert result.raw == "２０２５－０３－０１"


# ---- 没有生效标记：结果为空 ----


def test_date_prefixed_with_date_label_is_not_effective() -> None:
    result = extract_effective_date("DATE: 2026/12/17")

    assert result.effective_date is None
    assert result.raw is None
    assert result.version_status == VERSION_UNKNOWN
    assert [c.raw for c in result.candidates] == ["2026/12/17"]
    assert result.candidates[0].context is None


def test_updated_on_english_date_is_not_effective() -> None:
    result = extract_effective_date("Updated on December 9, 2026")

    assert result.effective_date is None
    assert result.version_status == VERSION_UNKNOWN


def test_released_date_slash_date_with_spaces_is_not_effective() -> None:
    result = extract_effective_date("Released date : 1980/ 8/29")

    assert result.effective_date is None
    assert result.version_status == VERSION_UNKNOWN


def test_plain_english_date_without_marker_is_not_effective() -> None:
    result = extract_effective_date("December 9, 2026 catalogue")

    assert result.effective_date is None
    assert result.version_status == VERSION_UNKNOWN


def test_plain_spaced_slash_date_without_marker_is_kept_as_candidate() -> None:
    candidates = find_date_candidates("2025 / 03 / 01")

    assert [c.value for c in candidates] == [date(2025, 3, 1)]
    assert candidates[0].context is None


def test_historical_event_date_without_marker_is_not_effective() -> None:
    result = extract_effective_date("1951年1月，丰田开始生产第一代车型。")

    assert result.effective_date is None
    assert result.version_status == VERSION_UNKNOWN
    assert len(result.candidates) == 1


def test_no_date_returns_empty_value_and_version_unknown_mark() -> None:
    result = extract_effective_date("刹车片报价 1200 元，含税")

    assert result.effective_date is None
    assert result.precision is None
    assert result.raw is None
    assert result.selection is None
    assert result.candidates == ()
    assert result.version_status == VERSION_UNKNOWN
    assert result.to_metadata() == {
        "effective_date": None,
        "effective_date_raw": None,
        "version_status": "版本未知",
    }


def test_empty_text_is_version_unknown() -> None:
    assert extract_effective_date("").version_status == VERSION_UNKNOWN


# ---- 窗口与句子边界 ----


def test_marker_within_window_is_used() -> None:
    text = "生效" + "一" * MARKER_WINDOW + "2025-03-01"

    assert extract_effective_date(text).effective_date == date(2025, 3, 1)


def test_marker_beyond_window_is_not_used() -> None:
    text = "生效" + "一" * (MARKER_WINDOW + 1) + "2025-03-01"

    result = extract_effective_date(text)

    assert result.effective_date is None
    assert result.version_status == VERSION_UNKNOWN


def test_marker_in_another_sentence_is_not_used() -> None:
    assert extract_effective_date("生效。2025-03-01").effective_date is None
    assert extract_effective_date("2025-03-01。生效").effective_date is None


def test_marker_separated_by_another_date_is_not_used() -> None:
    result = extract_effective_date("生效 2024-01-01 2025-01-01")

    assert [c.context for c in result.candidates] == ["生效", None]
    assert result.effective_date == date(2024, 1, 1)


# ---- 多个带标记的日期 ----


def test_first_marked_date_is_selected_and_all_candidates_are_kept() -> None:
    result = extract_effective_date("2024-01-01 生效；2025-06-01 生效")

    assert result.effective_date == date(2024, 1, 1)
    assert result.raw == "2024-01-01"
    assert [c.raw for c in result.candidates] == ["2024-01-01", "2025-06-01"]
    assert [c.context for c in result.candidates] == ["生效", "生效"]


def test_unmarked_date_before_marked_date_is_skipped_but_kept() -> None:
    result = extract_effective_date("2025年1月1日版本，2025年3月1日起生效")

    assert result.effective_date == date(2025, 3, 1)
    assert result.raw == "2025年3月1日"
    assert result.selection == "生效"
    assert [c.raw for c in result.candidates] == ["2025年1月1日", "2025年3月1日"]
    assert result.candidates[0].context is None


def test_first_marked_date_wins_even_when_zi_qi_is_in_later_sentence() -> None:
    result = extract_effective_date("自2025年5月1日起执行。2025年3月1日生效")

    assert result.effective_date == date(2025, 5, 1)
    assert result.selection == "自…起"
    assert result.candidates[1].context == "生效"


def test_marked_date_is_selected_even_if_earlier_date_is_a_historical_event() -> None:
    result = extract_effective_date("1951年1月生产，2024年6月1日起施行")

    assert result.effective_date == date(2024, 6, 1)
    assert result.raw == "2024年6月1日"


# ---- 日期解析本身 ----


def test_iso_date_with_single_digit_month_and_day_is_accepted() -> None:
    assert find_date_candidates("生效 2025-3-1")[0].value == date(2025, 3, 1)


def test_slash_date_with_and_without_zero_padding() -> None:
    assert find_date_candidates("2025/3/1")[0].value == date(2025, 3, 1)
    assert find_date_candidates("2025/03/01")[0].value == date(2025, 3, 1)


def test_mixed_separators_in_one_iso_date_are_not_matched() -> None:
    assert find_date_candidates("2025-03/01") == []


def test_chinese_day_is_not_split_into_year_month_candidate() -> None:
    candidates = find_date_candidates("2025年3月10日")

    assert len(candidates) == 1
    assert candidates[0].value == date(2025, 3, 10)
    assert candidates[0].precision == "day"


def test_all_candidates_are_returned_in_text_order() -> None:
    candidates = find_date_candidates("旧版 2024-01-01，新版 2024年6月")

    assert [c.raw for c in candidates] == ["2024-01-01", "2024年6月"]
    assert [c.value for c in candidates] == [date(2024, 1, 1), date(2024, 6, 1)]


def test_iso_year_month_and_bare_year_are_not_dates() -> None:
    assert find_date_candidates("生效 2025-03") == []
    assert extract_effective_date("生效 2025年").version_status == VERSION_UNKNOWN


def test_model_year_ranges_are_not_dates() -> None:
    assert find_date_candidates("适用 2019-2022款") == []
    assert find_date_candidates("2019年起适用，2025年新款") == []


def test_invalid_calendar_date_is_skipped_even_with_marker() -> None:
    assert find_date_candidates("2025-02-30") == []
    assert extract_effective_date("生效 2025-02-30").version_status == VERSION_UNKNOWN
    assert extract_effective_date("2025年13月1日").version_status == VERSION_UNKNOWN


# ---- Issued on 与 as of（任务 3.7 决定 3）----


def test_issued_on_with_colon_and_slash_date_is_effective() -> None:
    result = extract_effective_date("Issued on: 2026/12/17")

    assert result.effective_date == date(2026, 12, 17)
    assert result.raw == "2026/12/17"
    assert result.selection == "issued on"
    assert result.version_status is None


def test_issued_on_is_case_insensitive() -> None:
    assert extract_effective_date("ISSUED ON 2026/05/18").effective_date == date(2026, 5, 18)


def test_as_of_english_date_is_effective() -> None:
    result = extract_effective_date("As of November 28, 2026, we list five Land Cruiser 60s.")

    assert result.effective_date == date(2026, 11, 28)
    assert result.raw == "November 28, 2026"
    assert result.selection == "as of"


def test_as_of_inside_another_word_is_not_a_marker() -> None:
    assert extract_effective_date("automatic as offset 2026/12/17").version_status == VERSION_UNKNOWN


def test_as_of_without_date_gives_version_unknown() -> None:
    result = extract_effective_date("automatic as of yet.")

    assert result.effective_date is None
    assert result.version_status == VERSION_UNKNOWN


def test_issued_on_without_date_gives_version_unknown() -> None:
    assert extract_effective_date("Issued on: TBD").version_status == VERSION_UNKNOWN
