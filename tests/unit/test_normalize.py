"""文本与 SKU 编码标准化的单元测试（任务 2.8，需求 2.2、2.3）。"""
from __future__ import annotations

import dataclasses

import pytest

from autmod.ingest.clean import remove_repeated_lines
from autmod.ingest.normalize import (
    attach_sku_metadata,
    find_sku_candidates,
    normalize_segment,
    normalize_sku,
    normalize_text,
)
from autmod.ingest.segment import Segment


def make_segment(raw_text: str) -> Segment:
    return Segment(
        segment_id="doc1:0",
        doc_id="doc1",
        source_name="guide.md",
        location="para 1",
        segment_type="prose",
        text=raw_text,
        raw_text=raw_text,
        heading_path=("安装指南",),
        row_headers=None,
        content_hash="hash1",
    )


def test_fullwidth_letters_and_digits_become_halfwidth() -> None:
    assert normalize_text("ＢＲＫａｂｃ０１２３") == "BRKabc0123"


def test_fullwidth_symbols_become_halfwidth_except_chinese_punctuation() -> None:
    # U+FF01 到 U+FF5E 中，除中文标点外的字符都应按 0xFEE0 的偏移转为半角。
    kept = set("\uff01\uff08\uff09\uff0c\uff1a\uff1b\uff1f\uff5e")
    for cp in range(0xFF01, 0xFF5F):
        ch = chr(cp)
        if ch in kept:
            continue
        assert normalize_text(ch) == chr(cp - 0xFEE0), hex(cp)


def test_range_boundaries_convert() -> None:
    assert normalize_text("\uff02") == '"'  # U+FF02 是范围内第一个会转换的字符
    assert normalize_text("\uff5d") == "}"  # U+FF5D 是 } 的全角形式


def test_fullwidth_space_becomes_ordinary_space_and_collapses() -> None:
    assert normalize_text("A\u3000B") == "A B"
    assert normalize_text("\u3000\u3000") == ""


def test_consecutive_whitespace_collapses_to_one_space_and_outer_whitespace_is_removed() -> None:
    assert normalize_text("  BRK \t\n  123\r\n") == "BRK 123"
    assert normalize_text("a\n\nb") == "a b"


def test_chinese_punctuation_is_unchanged() -> None:
    text = "注意：先断开蓄电池，（必须）！？；～。、"
    assert normalize_text(text) == text


def test_text_normalization_does_not_change_case() -> None:
    assert normalize_text("brk-12a") == "brk-12a"


def test_sku_variants_normalize_to_same_code() -> None:
    variants = [
        "BRK-1234A",
        "brk-1234a",
        "BRK_1234A",
        "BRK 1234A",
        "  brk 1234a ",
        "ＢＲＫ－１２３４ａ",
        "ＢＲＫ＿１２３４Ａ",
        "BRK\u30001234A",
    ]
    assert {normalize_sku(v) for v in variants} == {"BRK1234A"}


def test_sku_keeps_other_characters() -> None:
    assert normalize_sku("BRK/123.4") == "BRK/123.4"
    assert normalize_sku("刹车BRK-1") == "刹车BRK1"


def test_normalize_segment_returns_new_object_and_keeps_raw_text() -> None:
    original = make_segment("ＢＲＫ－１２３　 安装")
    result = normalize_segment(original)

    assert result is not original
    assert result.text == "BRK-123 安装"
    assert result.raw_text == "ＢＲＫ－１２３　 安装"
    assert original.text == "ＢＲＫ－１２３　 安装"
    assert dataclasses.replace(result, text=original.text) == original


def test_find_sku_candidates_returns_raw_and_normalized_forms_in_order() -> None:
    text = "配件 BRK-1234A 与 ｓｕｓ－５６７ 以及 brk 1234 b，价格3000元"
    assert find_sku_candidates(text) == [
        ("BRK-1234A", "BRK1234A"),
        ("ｓｕｓ－５６７", "SUS567"),
        ("brk 1234 b", "BRK1234B"),
    ]


def test_find_sku_candidates_ignores_pure_numbers_and_plain_text() -> None:
    assert find_sku_candidates("价格 3000 元，含税") == []


def test_attach_sku_metadata_keeps_original_written_forms() -> None:
    segment = make_segment("BRK-1234A | ＢＲＫ 1234a | 1200")
    assert attach_sku_metadata(segment) == {
        "sku_codes": ["BRK1234A", "BRK1234A"],
        "sku_raw": ["BRK-1234A", "ＢＲＫ 1234a"],
    }


def test_attach_sku_metadata_dedups_identical_pairs() -> None:
    segment = make_segment("BRK-1234A 与 BRK-1234A")
    assert attach_sku_metadata(segment) == {
        "sku_codes": ["BRK1234A"],
        "sku_raw": ["BRK-1234A"],
    }


def test_attach_sku_metadata_without_sku_returns_empty_lists() -> None:
    assert attach_sku_metadata(make_segment("先断开蓄电池。")) == {"sku_codes": [], "sku_raw": []}


@pytest.mark.parametrize(
    "sample",
    ["ＢＲＫ　－１２３４ａ", "  brk-12 34 a ", "注意：Ａ１ ～ 二", "SUS_567\t\n"],
)
def test_normalize_text_is_idempotent_on_examples(sample: str) -> None:
    once = normalize_text(sample)
    assert normalize_text(once) == once


@pytest.mark.parametrize(
    "sample",
    ["ＢＲＫ－１２３４ａ", " brk 12 34 a ", "gt/86.5", "刹车_ＳＵＳ-567"],
)
def test_normalize_sku_is_idempotent_on_examples(sample: str) -> None:
    once = normalize_sku(sample)
    assert normalize_sku(once) == once


def _page_segment(text: str, page: int, index: int) -> Segment:
    return Segment(
        segment_id=f"doc1:{index}",
        doc_id="doc1",
        source_name="fj_001.pdf",
        location=f"p{page}",
        segment_type="prose",
        text=text,
        raw_text=text,
        heading_path=(),
        row_headers=None,
        content_hash="hash1",
    )


def test_normalize_segment_reads_current_text_not_raw_text() -> None:
    cleaned = dataclasses.replace(make_segment("x"), text="ＡＢＣ", raw_text="ＡＢＣ 页脚内容")

    result = normalize_segment(cleaned)

    assert result.text == "ABC"
    assert result.raw_text == "ＡＢＣ 页脚内容"


def test_footer_removed_by_cleaning_does_not_return_after_normalize() -> None:
    footer = "Check out our website for the latest"
    segments = [
        _page_segment(f"(lower corners of bumper)\n{footer}", page=5, index=0),
        _page_segment(f"第二页正文\n{footer}", page=6, index=1),
        _page_segment(f"第三页正文\n{footer}", page=7, index=2),
    ]

    kept, _ = remove_repeated_lines(segments)
    normalized = [normalize_segment(segment) for segment in kept]

    assert [s.text for s in normalized] == ["(lower corners of bumper)", "第二页正文", "第三页正文"]
    assert all(footer not in s.text for s in normalized)
    assert kept[0].raw_text == f"(lower corners of bumper)\n{footer}"


def test_table_row_text_keeps_header_names_and_raw_text_is_unchanged() -> None:
    row = dataclasses.replace(
        make_segment("x"),
        segment_type="table_row",
        text="型号：ＢＲＫ－１２３４Ａ；价格：１２８０",
        raw_text="ＢＲＫ－１２３４Ａ | １２８０",
        row_headers={"型号": "ＢＲＫ－１２３４Ａ", "价格": "１２８０"},
    )

    result = normalize_segment(row)

    assert result.text == "型号：BRK-1234A；价格：1280"
    assert result.raw_text == "ＢＲＫ－１２３４Ａ | １２８０"
    assert result.row_headers == {"型号": "ＢＲＫ－１２３４Ａ", "价格": "１２８０"}


def test_attach_sku_metadata_ignores_sku_in_removed_footer() -> None:
    segment = dataclasses.replace(
        make_segment("x"),
        text="配件 BRK-1234A 安装",
        raw_text="配件 BRK-1234A 安装\nPart no. BRK-9999Z",
    )

    assert attach_sku_metadata(segment) == {"sku_codes": ["BRK1234A"], "sku_raw": ["BRK-1234A"]}
