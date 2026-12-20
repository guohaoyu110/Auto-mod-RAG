"""SKU 编码识别单元测试（任务 3.3，需求 3.3）。

覆盖三类结构：A 原厂编号、B 供应商编号、C 已知前缀编号。三类之外的字符串（GT86、AE86、FJ40）、
日期、年款区间和 100-20 PSI 都不是 SKU。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from autmod.config import PROJECT_ROOT, ConfigError
from autmod.ingest.normalize import normalize_sku
from autmod.ingest.sku_prefix import (
    KnownSkuRecognizer,
    SkuMatch,
    load_sku_prefixes,
    parse_sku_prefixes,
)

TEST_PREFIXES = ("BRK", "SUS", "EXH", "ECU")


@pytest.fixture
def recognizer() -> KnownSkuRecognizer:
    return KnownSkuRecognizer(TEST_PREFIXES)


# ---- A 类：原厂编号 \d{5}-\d{5} ----


def test_class_a_original_part_number_is_recognized(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.scan("原厂件号 15115-56030 适用") == [
        SkuMatch(raw="15115-56030", normalized="1511556030", kind="A")
    ]


def test_class_a_requires_five_digits_on_each_side(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("1511-56030 与 15115-5603") == []


# ---- B 类：供应商编号 \d{3}-\d{2}[A-Z] 或 \d{3}-\d{2}-[A-Z0-9]{2,6}-[A-Z0-9]{1,4} ----


def test_class_b_short_form_is_recognized(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.scan("垫片 080-06A") == [SkuMatch(raw="080-06A", normalized="08006A", kind="B")]


def test_class_b_long_form_is_recognized(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.scan("套件 034-03-FJ25-S") == [
        SkuMatch(raw="034-03-FJ25-S", normalized="03403FJ25S", kind="B")
    ]


def test_class_b_short_form_requires_letter_suffix(recognizer: KnownSkuRecognizer) -> None:
    # 100-20 没有字母后缀，不是 B 类。
    assert recognizer.find("100-20") == []


def test_class_b_normalization_matches_unseparated_form(recognizer: KnownSkuRecognizer) -> None:
    # 080-06A 与 08006A 的标准化结果相同。08006A 本身不是候选，只检查标准化函数的结果。
    assert normalize_sku("080-06A") == normalize_sku("08006A") == "08006A"
    assert recognizer.find("080-06A") == [("080-06A", "08006A")]


# ---- C 类：已知前缀编号 ----


def test_class_c_known_prefix_is_recognized_with_normalized_code(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.scan("BRK-1234") == [SkuMatch(raw="BRK-1234", normalized="BRK1234", kind="C")]


def test_class_c_known_prefix_with_letter_suffix(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("配件 BRK-1234A 价格 1200") == [("BRK-1234A", "BRK1234A")]


def test_class_c_prefix_without_digits_is_not_sku(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("BRK刹车片 与 EXH排气") == []


def test_class_c_unknown_prefix_is_not_sku(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("XYZ-1234") == []


def test_class_c_allows_space_between_prefix_and_digits(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("BRK 1234") == [("BRK 1234", "BRK1234")]


def test_class_c_space_after_digits_ends_the_code(recognizer: KnownSkuRecognizer) -> None:
    # 空白结束编码，2025 不并入 ECU 编码。
    assert recognizer.find("ECU 1234 2025年款") == [("ECU 1234", "ECU1234")]


@pytest.mark.parametrize(
    ("text", "raw", "normalized"),
    [
        ("BRK 1234 and", "BRK 1234", "BRK1234"),
        ("BRK 1234 AND", "BRK 1234", "BRK1234"),
        ("BRK 1234 A", "BRK 1234", "BRK1234"),
        ("BRK 1234 and SUS 567", "BRK 1234", "BRK1234"),
        ("BRK 1234 与 and", "BRK 1234", "BRK1234"),
    ],
)
def test_class_c_word_after_space_is_not_joined(
    recognizer: KnownSkuRecognizer, text: str, raw: str, normalized: str
) -> None:
    assert recognizer.find(text)[0] == (raw, normalized)
    assert recognizer.scan(text)[0].kind == "C"


def test_class_c_word_after_space_is_excluded_from_all_matches(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("BRK 1234 and") == [("BRK 1234", "BRK1234")]


# ---- 不属于三类结构的字符串 ----


@pytest.mark.parametrize(
    "text", ["GT86", "AE86", "FJ40", "ZF8HP", "适配 GT86、AE86 和 ZF8HP 车型", "GT86 and", "GT86 适用"]
)
def test_model_codes_outside_three_classes_are_not_sku(recognizer: KnownSkuRecognizer, text: str) -> None:
    assert recognizer.find(text) == []


@pytest.mark.parametrize("text", ["2026-05-18", "1958-9/75", "100-20 PSI", "价格 3000 元，含税"])
def test_dates_year_ranges_and_specs_are_not_sku(recognizer: KnownSkuRecognizer, text: str) -> None:
    assert recognizer.find(text) == []


def test_plain_text_and_empty_text_return_nothing(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("") == []
    assert recognizer.find("价格 3000 元") == []


# ---- 边界规则：前后不得紧邻 ASCII 字母或数字 ----


@pytest.mark.parametrize(
    "text",
    [
        "XBRK1234",
        "1BRK1234",
        "ＸＢＲＫ１２３４",
        "ABRK1234A",
        "A15115-56030",
        "15115-560301",
        "080-06AB",
        "PN080-06A",
    ],
)
def test_match_adjacent_to_ascii_alnum_is_rejected(recognizer: KnownSkuRecognizer, text: str) -> None:
    assert recognizer.find(text) == []


@pytest.mark.parametrize("text", ["BRK12345678901234567", "BRK1234ABCDEFGH"])
def test_overlong_alnum_run_does_not_yield_a_partial_match(
    recognizer: KnownSkuRecognizer, text: str
) -> None:
    assert recognizer.find(text) == []


def test_chinese_text_next_to_sku_does_not_block_match(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("刹车BRK1234A用") == [("BRK1234A", "BRK1234A")]
    assert recognizer.find("件号15115-56030") == [("15115-56030", "1511556030")]


# ---- 大小写、全角、原始写法 ----


@pytest.mark.parametrize(
    ("text", "normalized"),
    [
        ("brk 1234a", "BRK1234A"),
        ("Brk_1234-A", "BRK1234A"),
        ("BRK--1234A", "BRK1234A"),
        ("brk-1234-a", "BRK1234A"),
        ("BRK-1234-A", "BRK1234A"),
        ("brk 1234", "BRK1234"),
        ("BRK-1234", "BRK1234"),
        ("BRK_1234", "BRK1234"),
    ],
)
def test_case_and_separator_variants_keep_raw_form_and_normalize(
    recognizer: KnownSkuRecognizer, text: str, normalized: str
) -> None:
    assert recognizer.find(text) == [(text, normalized)]


def test_class_b_lowercase_long_form_keeps_raw_form() -> None:
    recognizer = KnownSkuRecognizer(TEST_PREFIXES)
    assert recognizer.find("034-03-fj25-s") == [("034-03-fj25-s", "03403FJ25S")]


def test_fullwidth_class_a_and_b_are_recognized_and_raw_form_is_kept(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("件号１５１１５－５６０３０") == [("１５１１５－５６０３０", "1511556030")]
    assert recognizer.find("垫片０８０－０６Ａ") == [("０８０－０６Ａ", "08006A")]


def test_fullwidth_class_c_forms_are_recognized_and_raw_form_is_kept(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("ｓｕｓ－５６７ 与 ＢＲＫ　１２３４ａ") == [
        ("ｓｕｓ－５６７", "SUS567"),
        ("ＢＲＫ　１２３４ａ", "BRK1234A"),
    ]


# ---- 同一文本多个候选 ----


def test_mixed_classes_in_one_text_are_returned_in_order(recognizer: KnownSkuRecognizer) -> None:
    text = "原厂 15115-56030，垫片 080-06A，套件 034-03-FJ25-S，BRK-1234A 与 SUS 567B；brk 1234a 同时适用"
    assert recognizer.scan(text) == [
        SkuMatch(raw="15115-56030", normalized="1511556030", kind="A"),
        SkuMatch(raw="080-06A", normalized="08006A", kind="B"),
        SkuMatch(raw="034-03-FJ25-S", normalized="03403FJ25S", kind="B"),
        SkuMatch(raw="BRK-1234A", normalized="BRK1234A", kind="C"),
        SkuMatch(raw="SUS 567B", normalized="SUS567B", kind="C"),
        SkuMatch(raw="brk 1234a", normalized="BRK1234A", kind="C"),
    ]


def test_repeated_code_is_returned_each_time(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("BRK-1234A 与 BRK-1234A") == [
        ("BRK-1234A", "BRK1234A"),
        ("BRK-1234A", "BRK1234A"),
    ]


def test_model_code_next_to_known_sku_returns_only_the_sku(recognizer: KnownSkuRecognizer) -> None:
    assert recognizer.find("GT86 可装 SUS-567") == [("SUS-567", "SUS567")]


# ---- 前缀列表的校验与读取 ----


def test_parse_uppercases_strips_and_deduplicates_prefixes() -> None:
    assert parse_sku_prefixes(["brk", "BRK", " sus "], "sku_prefixes.yaml") == ("BRK", "SUS")


@pytest.mark.parametrize(
    "items",
    [[], "BRK", ["BRK", 123], ["BRK", False], ["B-R"], ["123"], ["刹车"]],
)
def test_invalid_prefix_lists_raise_config_error(items: object) -> None:
    with pytest.raises(ConfigError):
        parse_sku_prefixes(items, "sku_prefixes.yaml")


def test_load_prefix_file_reads_yaml_list(tmp_path: Path) -> None:
    path = tmp_path / "sku_prefixes.yaml"
    path.write_text("# 注释\n- brk  # 刹车\n- SUS\n", encoding="utf-8")
    assert load_sku_prefixes(path) == ("BRK", "SUS")


def test_load_missing_prefix_file_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_sku_prefixes(tmp_path / "missing.yaml")


def test_project_prefix_file_drives_recognizer_and_excludes_model_codes() -> None:
    recognizer = KnownSkuRecognizer.from_file(PROJECT_ROOT / "config" / "sku_prefixes.yaml")
    assert "BRK" in recognizer.prefixes
    assert recognizer.find("GT86 装 BRK-1234A") == [("BRK-1234A", "BRK1234A")]
    assert recognizer.find("原厂 15115-56030") == [("15115-56030", "1511556030")]


def test_locate_returns_span_in_original_text(recognizer: KnownSkuRecognizer) -> None:
    """locate 给出的起点和终点是原文下标（全角、空白合并前的位置），text[start:end] 即原始写法。"""
    text = "垫片 brk 1234a，080-06A"
    spans = recognizer.locate(text)
    assert [(text[s:e], m.normalized) for s, e, m in spans] == [("brk 1234a", "BRK1234A"), ("080-06A", "08006A")]
    assert spans == [(3, 12, SkuMatch("brk 1234a", "BRK1234A", "C")), (13, 20, SkuMatch("080-06A", "08006A", "B"))]


# ---- 标准化编码的结构正则（供检查点做 fullmatch） ----


@pytest.mark.parametrize("code", ["1511556030", "08006A", "03403FJ25S", "BRK1234A", "ECU12342025"])
def test_normalized_codes_from_each_class_fullmatch_pattern(recognizer: KnownSkuRecognizer, code: str) -> None:
    assert recognizer.pattern.fullmatch(code) is not None


@pytest.mark.parametrize("code", ["GT86", "AE86", "FJ40", "BRK", "1234"])
def test_non_sku_codes_do_not_fullmatch_pattern(recognizer: KnownSkuRecognizer, code: str) -> None:
    assert recognizer.pattern.fullmatch(code) is None
