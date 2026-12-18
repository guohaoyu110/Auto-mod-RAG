"""年款与配置抽取的单元测试（任务 3.6，需求 3.6、3.7、3.8）。"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from autmod.ingest.year_config import (
    CENTURY_ASSUMED_NOTE,
    MONTH_IGNORED_NOTE,
    SLASH_PAIR_NOTE,
    YEAR_UNSPECIFIED_MARK,
    YearRange,
    extract_configurations,
    extract_model_years,
)
from autmod.store.catalog import VehicleAliasTable

REPO_ALIAS_FILE = Path(__file__).resolve().parents[2] / "config" / "vehicle_aliases.yaml"


@pytest.fixture(scope="module")
def vehicle_check() -> Iterator[Callable[[str], bool]]:
    """用车型别名表判断一句话是否含车型名，与检查点使用同一份别名文件。"""
    with VehicleAliasTable(":memory:") as table:
        table.load_file(REPO_ALIAS_FILE, source="config/vehicle_aliases.yaml")
        yield lambda sentence: bool(table.find_vehicle_aliases(sentence))


@pytest.mark.parametrize(
    ("text", "expected_ranges", "expected_raw"),
    [
        ("适配 2019-2022款 后轮", [YearRange(2019, 2022)], ["2019-2022款"]),
        ("2019–2022款", [YearRange(2019, 2022)], ["2019–2022款"]),
        ("2019～2022款", [YearRange(2019, 2022)], ["2019～2022款"]),
        ("２０１９－２０２２款", [YearRange(2019, 2022)], ["２０１９－２０２２款"]),
        ("2019 - 2022 年款", [YearRange(2019, 2022)], ["2019 - 2022 年款"]),
        ("2019年起", [YearRange(2019, None)], ["2019年起"]),
        ("2020年以后", [YearRange(2020, None)], ["2020年以后"]),
        ("2020年及以后", [YearRange(2020, None)], ["2020年及以后"]),
        ("2019年以上", [YearRange(2019, None)], ["2019年以上"]),
        ("2023款起", [YearRange(2023, None)], ["2023款起"]),
        ("2018年前", [YearRange(None, 2018)], ["2018年前"]),
        ("2018年之前", [YearRange(None, 2018)], ["2018年之前"]),
        ("2018年以前", [YearRange(None, 2018)], ["2018年以前"]),
        ("2019款", [YearRange(2019, 2019)], ["2019款"]),
        ("2019年款", [YearRange(2019, 2019)], ["2019年款"]),
        (
            "2019-2022款 与 2023款起",
            [YearRange(2019, 2022), YearRange(2023, None)],
            ["2019-2022款", "2023款起"],
        ),
    ],
)
def test_four_digit_year_forms_parse_to_range_and_keep_raw_text(
    text: str, expected_ranges: list[YearRange], expected_raw: list[str]
) -> None:
    result = extract_model_years(text)

    assert result.model_years == expected_ranges
    assert result.raw_model_years == expected_raw
    assert result.marks == []


@pytest.mark.parametrize(
    ("text", "expected_range", "expected_raw"),
    [
        ("79款", YearRange(1979, 1979), "79款"),  # 大于 26 → 19xx
        ("19款", YearRange(2019, 2019), "19款"),  # 不大于 26 → 20xx
        ("19-22款", YearRange(2019, 2022), "19-22款"),
        ("19–22年款", YearRange(2019, 2022), "19–22年款"),
        ("79款起", YearRange(1979, None), "79款起"),
        ("75款以前", YearRange(None, 1975), "75款以前"),
        ("26款", YearRange(2026, 2026), "26款"),  # 枢轴年 26 本身按 20xx
        ("27款", YearRange(1927, 1927), "27款"),  # 27 大于 26 → 19xx
    ],
)
def test_two_digit_year_uses_pivot_26_and_is_marked(
    text: str, expected_range: YearRange, expected_raw: str
) -> None:
    result = extract_model_years(text)

    assert result.model_years == [expected_range]
    assert result.raw_model_years == [expected_raw]
    assert result.century_assumed is True
    assert result.year_note == CENTURY_ASSUMED_NOTE
    assert result.mentions[0].century_assumed is True


@pytest.mark.parametrize(
    ("text", "expected_range", "expected_raw"),
    [
        ("2019-22款", YearRange(2019, 2022), "2019-22款"),  # 结束年两位，按 2022 解析，不丢弃
        ("2019–22年款", YearRange(2019, 2022), "2019–22年款"),
    ],
)
def test_four_digit_start_with_two_digit_end_uses_pivot_and_keeps_range(
    text: str, expected_range: YearRange, expected_raw: str
) -> None:
    result = extract_model_years(text)

    assert result.model_years == [expected_range]
    assert result.raw_model_years == [expected_raw]
    assert result.century_assumed is True


def test_four_digit_range_with_kuan_is_not_marked() -> None:
    result = extract_model_years("2018-2022款")

    assert result.model_years == [YearRange(2018, 2022)]
    assert result.century_assumed is False


@pytest.mark.parametrize(
    ("text", "expected_range"),
    [
        ("FJ40 1958-1974", YearRange(1958, 1974)),
        ("FJ40 2015–2018", YearRange(2015, 2018)),
        ("该车型 FJ40 于1958-1974年间生产", YearRange(1958, 1974)),
        ("FJ 40 1979 - 1984", YearRange(1979, 1984)),
    ],
)
def test_four_digit_range_without_kuan_is_a_model_year_when_sentence_has_vehicle(
    text: str, expected_range: YearRange, vehicle_check: Callable[[str], bool]
) -> None:
    result = extract_model_years(text, vehicle_check=vehicle_check)

    assert result.model_years == [expected_range]
    assert result.century_assumed is False
    assert result.year_note is None
    assert result.marks == []
    assert result.suppressed == ()


@pytest.mark.parametrize(
    ("text", "raw"),
    [
        ("1958-1974", "1958-1974"),
        ("2015–2018", "2015–2018"),
        ("该车型于1958-1974年间生产", "1958-1974"),
        ("9/71-9/77", "9/71-9/77"),
        ("8/80-8/87", "8/80-8/87"),
        ("1958-9/75", "1958-9/75"),
    ],
)
def test_unmarked_range_in_sentence_without_vehicle_is_suppressed(
    text: str, raw: str, vehicle_check: Callable[[str], bool]
) -> None:
    result = extract_model_years(text, vehicle_check=vehicle_check)

    assert result.model_years == []
    assert result.marks == [YEAR_UNSPECIFIED_MARK]
    assert [s.raw for s in result.suppressed] == [raw]
    assert result.suppressed[0].sentence == text


@pytest.mark.parametrize(
    ("text", "expected_range"),
    [
        ("Fits FJ40 9/71-9/77", YearRange(1971, 1977)),
        ("Fits FJ60 8/80-8/87", YearRange(1980, 1987)),
        ("Fits FJ80 1/90-1/98", YearRange(1990, 1998)),
        ("Fits FJ40 2/73-12/78", YearRange(1973, 1978)),
        ("Fits FJ40 9/71-9/1977", YearRange(1971, 1977)),
        ("Land Cruiser 100 1/98-2007", YearRange(1998, 2007)),  # 月/年到四位年
        ("FJ40 9/72-1974 40 Series", YearRange(1972, 1974)),
    ],
)
def test_month_to_month_range_keeps_only_years(
    text: str, expected_range: YearRange, vehicle_check: Callable[[str], bool]
) -> None:
    result = extract_model_years(text, vehicle_check=vehicle_check)

    assert result.model_years == [expected_range]
    assert result.mentions[0].century_assumed is True
    assert result.year_note is not None and MONTH_IGNORED_NOTE in result.year_note
    assert "月" not in result.raw_model_years[0]


def test_month_to_month_range_raw_text_is_kept(vehicle_check: Callable[[str], bool]) -> None:
    result = extract_model_years("FJ80 1/90-1/98 80 Series", vehicle_check=vehicle_check)

    assert result.raw_model_years == ["1/90-1/98"]


def test_slash_pair_takes_the_later_year_as_end(vehicle_check: Callable[[str], bool]) -> None:
    # fj_038："August 1980-83/84"，83/84 为相邻两年，结束年取 1984。
    result = extract_model_years("E. FJ40 (August 1980-83/84) (H42)", vehicle_check=vehicle_check)

    assert result.model_years == [YearRange(1980, 1984)]
    assert result.raw_model_years == ["1980-83/84"]
    assert result.century_assumed is True
    assert result.year_note is not None and SLASH_PAIR_NOTE in result.year_note


def test_slash_pair_with_non_adjacent_years_is_invalid() -> None:
    result = extract_model_years("1980-83/85")

    assert result.model_years == []
    assert result.marks == [YEAR_UNSPECIFIED_MARK]


def test_reversed_month_range_is_invalid() -> None:
    # 源表写法 "8/98-1/92" 起始晚于结束，视为无效，不产生年款。
    result = extract_model_years("Fits 8/98-1/92")

    assert result.model_years == []
    assert result.marks == [YEAR_UNSPECIFIED_MARK]


@pytest.mark.parametrize("text", ["Fits 1/06--", "1/06--", "1/06-"])
def test_open_ended_month_year_is_not_parsed_as_1906(text: str) -> None:
    # fj_066 的 "Fits 1/06--" 没有结束端，不做枢轴解析，也不解析为 1906。
    result = extract_model_years(text)

    assert result.model_years == []
    assert result.marks == [YEAR_UNSPECIFIED_MARK]


@pytest.mark.parametrize(
    "text",
    [
        "© Copyright 1996 - 2026 Specter Off-Road",
        "Copyright © 1998 - 2026, CCOT, All rights reserved",
        "版权所有 1998-2026",
    ],
)
def test_copyright_year_span_is_not_a_model_year(text: str) -> None:
    result = extract_model_years(text)

    assert result.model_years == []
    assert result.marks == [YEAR_UNSPECIFIED_MARK]


@pytest.mark.parametrize(
    "text",
    [
        "2019款",
        "2019年起",
        "2020年以后",
        "2019-2022款",
        "2018年前",
        "2023款起",
    ],
)
def test_four_digit_year_is_not_marked(text: str) -> None:
    result = extract_model_years(text)

    assert result.model_years != []
    assert result.century_assumed is False
    assert result.year_note is None
    assert all(m.century_assumed is False and m.year_note is None for m in result.mentions)


def test_month_to_year_adaptation_takes_four_digit_start_and_19xx_end(
    vehicle_check: Callable[[str], bool],
) -> None:
    result = extract_model_years("Fits FJ40 1958-9/75", vehicle_check=vehicle_check)

    assert result.model_years == [YearRange(1958, 1975)]
    assert result.raw_model_years == ["1958-9/75"]
    assert result.mentions[0].year_range.start == 1958
    assert result.century_assumed is True
    assert result.year_note == f"{MONTH_IGNORED_NOTE}；{CENTURY_ASSUMED_NOTE}"


def test_month_to_year_adaptation_with_second_example(vehicle_check: Callable[[str], bool]) -> None:
    result = extract_model_years("Fits FJ40 1958-7/80", vehicle_check=vehicle_check)

    assert result.model_years == [YearRange(1958, 1980)]
    assert result.raw_model_years == ["1958-7/80"]
    assert result.century_assumed is True


def test_month_to_year_adaptation_with_four_digit_end_is_not_marked(
    vehicle_check: Callable[[str], bool],
) -> None:
    result = extract_model_years("Fits FJ40 1958-9/1975", vehicle_check=vehicle_check)

    assert result.model_years == [YearRange(1958, 1975)]
    assert result.century_assumed is False
    assert result.year_note == MONTH_IGNORED_NOTE


@pytest.mark.parametrize(
    "text",
    [
        "1958-74",  # 不带"款"的区间只接受四位结束年
        "该车型于1958-74年间生产",
    ],
)
def test_unmarked_year_ranges_with_two_digit_end_are_not_model_years(text: str) -> None:
    result = extract_model_years(text)

    assert result.model_years == []
    assert result.marks == [YEAR_UNSPECIFIED_MARK]
    assert result.century_assumed is False


@pytest.mark.parametrize(
    "text",
    [
        "",
        "BRK-1234A 价格 1200 元",
        "19年起",  # 两位年份必须带"款"
        "19-22年",  # 两位年份必须带"款"
        "10年以后",  # 年限而不是年款
        "2022-2019款",  # 起始年晚于结束年，视为无效
        "2000-2500元",  # 价格区间，不是年款
        "2018年前桥",  # "前"后面是名词，不表示"以前"
        "2019年",  # 日期式写法，没有"款"
        "2.0T 四驱",
    ],
)
def test_text_without_model_year_is_marked_unspecified(text: str) -> None:
    result = extract_model_years(text)

    assert result.model_years == []
    assert result.raw_model_years == []
    assert result.marks == [YEAR_UNSPECIFIED_MARK]
    assert result.century_assumed is False
    assert result.year_note is None


def test_repeated_same_range_is_deduplicated_but_every_raw_occurrence_is_kept() -> None:
    result = extract_model_years("2019款 与 2019款")

    assert result.model_years == [YearRange(2019, 2019)]
    assert result.raw_model_years == ["2019款"]
    assert len(result.mentions) == 2


def test_century_note_is_reported_once_when_several_mentions_are_two_digit() -> None:
    result = extract_model_years("79款 与 19款")

    assert result.model_years == [YearRange(1979, 1979), YearRange(2019, 2019)]
    assert result.century_assumed is True
    assert result.year_note == CENTURY_ASSUMED_NOTE


def test_mixed_four_and_two_digit_years_mark_only_the_two_digit_mention() -> None:
    result = extract_model_years("2019款 与 79款")

    assert result.century_assumed is True
    assert [m.century_assumed for m in result.mentions] == [False, True]


def test_year_extraction_finds_model_year_when_mixed_with_config() -> None:
    text = "2019-2022款 2.0T 四驱 适配"

    assert extract_model_years(text).model_years == [YearRange(2019, 2022)]
    assert extract_configurations(text).configurations == ["2.0T", "四驱"]


@pytest.mark.parametrize(
    ("year_range", "year", "expected"),
    [
        (YearRange(2019, None), 2030, True),
        (YearRange(2019, None), 2018, False),
        (YearRange(None, 2018), 1990, True),
        (YearRange(None, 2018), 2019, False),
        (YearRange(2019, 2022), 2019, True),
        (YearRange(2019, 2022), 2022, True),
        (YearRange(2019, 2022), 2023, False),
    ],
)
def test_year_range_contains_treats_open_end_as_unbounded(
    year_range: YearRange, year: int, expected: bool
) -> None:
    assert year_range.contains(year) is expected


def test_reversed_year_range_is_rejected() -> None:
    with pytest.raises(ValueError):
        YearRange(2022, 2019)


@pytest.mark.parametrize(
    ("text", "raw", "standard"),
    [
        ("2.0T", "2.0T", "2.0T"),
        ("1.5L", "1.5L", "1.5L"),
        ("2.0 T", "2.0 T", "2.0T"),
        ("2.0t", "2.0t", "2.0T"),
        ("2.0TSI", "2.0TSI", "2.0T"),
        ("1.5升", "1.5升", "1.5L"),
        ("２.０Ｔ", "２.０Ｔ", "2.0T"),
    ],
)
def test_displacement_is_standardized_and_raw_text_is_kept(text: str, raw: str, standard: str) -> None:
    result = extract_configurations(text)

    assert result.configurations == [standard]
    assert result.raw_configurations == [raw]
    assert result.mentions[0].kind == "displacement"


@pytest.mark.parametrize(
    ("text", "standard"),
    [
        ("四驱", "四驱"),
        ("全时四驱", "四驱"),
        ("AWD", "四驱"),
        ("awd", "四驱"),
        ("ＡＷＤ", "四驱"),
        ("4WD", "四驱"),
        ("4x4", "四驱"),
        ("4×4", "四驱"),
        ("两驱", "两驱"),
        ("二驱", "两驱"),
        ("2WD", "两驱"),
        ("2x4", "两驱"),
    ],
)
def test_drivetrain_is_standardized_and_raw_text_is_kept(text: str, standard: str) -> None:
    result = extract_configurations(text)

    assert result.configurations == [standard]
    assert result.raw_configurations == [text]
    assert result.mentions[0].kind == "drivetrain"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "2T 载重 3吨",  # 没有小数的写法可能是吨位
        "排量 2.0",  # 没有单位
        "TDI 柴油",  # 柴油写法不在排量规则内
        "DAWDLE",  # 字母相邻，不是驱动形式
        "XAWD",
        "价格 2000 元",
    ],
)
def test_text_without_config_returns_empty_lists(text: str) -> None:
    result = extract_configurations(text)

    assert result.configurations == []
    assert result.raw_configurations == []


def test_config_is_unaffected_by_year_text_in_same_string() -> None:
    text = "79款 2.0T 两驱，1958-9/75 四驱"

    assert extract_configurations(text).configurations == ["2.0T", "两驱", "四驱"]
    assert extract_configurations(text).raw_configurations == ["2.0T", "两驱", "四驱"]


def test_multiple_configs_keep_order_and_standard_values() -> None:
    result = extract_configurations("适配 2.0T 四驱 与 1.5L 两驱")

    assert result.configurations == ["2.0T", "四驱", "1.5L", "两驱"]
    assert result.raw_configurations == ["2.0T", "四驱", "1.5L", "两驱"]


def test_same_config_written_differently_is_deduplicated_per_standard_value() -> None:
    result = extract_configurations("2.0T 四驱，2.0 T 四驱")

    assert result.configurations == ["2.0T", "四驱"]
    assert result.raw_configurations == ["2.0T", "四驱", "2.0 T"]
    assert len(result.mentions) == 4


# ---------------------------------------------------------------------------
# 不带"款"的区间：所在句须含车型名（改动 1）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("separator", ["。", "；", ";", "\n", ". "])
def test_vehicle_in_another_sentence_does_not_keep_unmarked_range(
    separator: str, vehicle_check: Callable[[str], bool]
) -> None:
    text = f"FJ40 是改装件{separator}1958-1974 年间生产"

    result = extract_model_years(text, vehicle_check=vehicle_check)

    assert result.model_years == []
    assert [s.raw for s in result.suppressed] == ["1958-1974"]
    assert result.suppressed[0].sentence == "1958-1974 年间生产"


def test_comma_and_decimal_point_do_not_split_sentence(vehicle_check: Callable[[str], bool]) -> None:
    assert extract_model_years("FJ40，1958-1974 年间生产", vehicle_check=vehicle_check).model_years == [
        YearRange(1958, 1974)
    ]
    assert extract_model_years("FJ40 2.0L 1958-1974", vehicle_check=vehicle_check).model_years == [
        YearRange(1958, 1974)
    ]


def test_table_row_is_one_sentence_so_vehicle_in_row_keeps_range(vehicle_check: Callable[[str], bool]) -> None:
    text = "车型：FJ40；生产年份：1958-1974"

    result = extract_model_years(text, vehicle_check=vehicle_check, segment_type="table_row")

    assert result.model_years == [YearRange(1958, 1974)]
    assert result.suppressed == ()


def test_same_text_as_prose_is_split_at_semicolon(vehicle_check: Callable[[str], bool]) -> None:
    text = "车型：FJ40；生产年份：1958-1974"

    result = extract_model_years(text, vehicle_check=vehicle_check, segment_type="prose")

    assert result.model_years == []
    assert result.suppressed[0].sentence == "生产年份：1958-1974"


@pytest.mark.parametrize("segment_type", ["table_row", "sheet_row"])
def test_table_row_without_vehicle_suppresses_range(
    segment_type: str, vehicle_check: Callable[[str], bool]
) -> None:
    text = "生产年份：1958-1974；价格：100元"

    result = extract_model_years(text, vehicle_check=vehicle_check, segment_type=segment_type)

    assert result.model_years == []
    assert [s.raw for s in result.suppressed] == ["1958-1974"]
    assert result.suppressed[0].sentence == text


@pytest.mark.parametrize("text", ["2019-2022款", "19-22款", "2019年起", "2018年前"])
def test_year_forms_with_kuan_or_open_end_are_not_gated_by_vehicle(
    text: str, vehicle_check: Callable[[str], bool]
) -> None:
    result = extract_model_years(text, vehicle_check=vehicle_check)

    assert result.model_years != []
    assert result.suppressed == ()


@pytest.mark.parametrize("text", ["© Copyright 1996-2026 FJ40", "版权所有 FJ40 1998-2026"])
def test_copyright_exclusion_still_applies_when_sentence_has_vehicle(
    text: str, vehicle_check: Callable[[str], bool]
) -> None:
    result = extract_model_years(text, vehicle_check=vehicle_check)

    assert result.model_years == []
    assert result.suppressed == ()


def test_without_vehicle_check_no_unmarked_range_is_a_model_year() -> None:
    result = extract_model_years("FJ40 1958-1974")

    assert result.model_years == []
    assert [s.raw for s in result.suppressed] == ["1958-1974"]


def test_kept_unmarked_range_records_its_sentence(vehicle_check: Callable[[str], bool]) -> None:
    result = extract_model_years("车型：FJ40，生产于1958-1974年间。适配说明", vehicle_check=vehicle_check)

    (mention,) = result.mentions
    assert mention.requires_vehicle is True
    assert mention.sentence == "车型：FJ40，生产于1958-1974年间"


def test_kuan_range_is_not_marked_as_vehicle_gated(vehicle_check: Callable[[str], bool]) -> None:
    result = extract_model_years("FJ40 2019-2022款", vehicle_check=vehicle_check)

    (mention,) = result.mentions
    assert mention.requires_vehicle is False
    assert mention.sentence is None
