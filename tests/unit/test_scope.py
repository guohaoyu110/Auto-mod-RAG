"""价格口径与安装口径抽取的单元测试（任务 3.5，需求 3.5）。

文字都在测试内构造，不读取 corpus/ 中的文件。
"""

from __future__ import annotations

import pytest

from autmod.ingest.scope import (
    ScopeFacts,
    extract_install_scope,
    extract_price_scope,
    extract_scopes,
)


@pytest.mark.parametrize(
    "text",
    ["刹车片含税价 1200 元", "报价包含增值税，单价 980 元", "含税 1500 元/套"],
)
def test_price_scope_tax_included(text: str) -> None:
    assert extract_price_scope(text) == "含税"


@pytest.mark.parametrize(
    "text",
    ["刹车片不含税价 1200 元", "报价未含税", "单价不含增值税", "除税价 900 元", "税前价 800 元"],
)
def test_price_scope_tax_excluded_takes_priority(text: str) -> None:
    assert extract_price_scope(text) == "不含税"


def test_price_scope_negative_wins_over_positive_in_same_text() -> None:
    # 文字中同时出现"含税"与"不含税"时，否定模式优先，结果为"不含税"。
    assert extract_price_scope("含税价 1200 元，另有不含税价 1000 元") == "不含税"


@pytest.mark.parametrize("text", ["一套刹车片 1200 元", "仅供参考", ""])
def test_price_scope_unspecified_when_absent(text: str) -> None:
    assert extract_price_scope(text) == "未说明"


@pytest.mark.parametrize("text", ["含安装 2800 元", "包安装，工时已含", "安装费已含在内"])
def test_install_scope_with_installation(text: str) -> None:
    assert extract_install_scope(text) == "含安装"


@pytest.mark.parametrize("text", ["不含安装 1200 元", "未包含安装", "安装费另计", "安装另收工时费"])
def test_install_scope_no_installation_is_parts_only(text: str) -> None:
    assert extract_install_scope(text) == "仅配件"


@pytest.mark.parametrize("text", ["仅配件 900 元", "只含配件"])
def test_install_scope_parts_only_keyword(text: str) -> None:
    assert extract_install_scope(text) == "仅配件"


def test_install_scope_negative_wins_over_positive_in_same_text() -> None:
    # "含安装"字样出现，但文字写明"不含安装"，结果为"仅配件"。
    assert extract_install_scope("含安装项目见下表，本价格不含安装") == "仅配件"


@pytest.mark.parametrize("text", ["刹车片 1200 元", "货号 BRK-1234A", ""])
def test_install_scope_unspecified_when_absent(text: str) -> None:
    assert extract_install_scope(text) == "未说明"


def test_both_scopes_in_one_text_are_extracted_independently() -> None:
    facts = extract_scopes("含税价 1200 元，不含安装")
    assert facts == ScopeFacts(price_scope="含税", install_scope="仅配件")


def test_both_scopes_present_with_price_negative_and_install_positive() -> None:
    facts = extract_scopes("不含税价 1500 元，含安装")
    assert facts == ScopeFacts(price_scope="不含税", install_scope="含安装")


def test_scope_text_with_both_price_and_install_negations_inside_spaces() -> None:
    # PDF 抽取常在字之间留空格，匹配前去掉空白。
    facts = extract_scopes("不 含 税 价 1200 元 ， 不 含 安 装")
    assert facts == ScopeFacts(price_scope="不含税", install_scope="仅配件")


def test_price_text_without_install_info_leaves_install_unspecified() -> None:
    facts = extract_scopes("含税价 1200 元")
    assert facts == ScopeFacts(price_scope="含税", install_scope="未说明")


# ---------------------------------------------------------------------------
# 英文规则
# ---------------------------------------------------------------------------


def test_before_tax_from_corpus_sentence_is_tax_excluded() -> None:
    # 语料 fj_069 的原句，3.7 检查点据此发现英文口径漏抽。
    text = "were listed from $30,864 to $39,653 as of November 28, 2026, before tax and transport."
    assert extract_price_scope(text) == "不含税"


@pytest.mark.parametrize(
    "text",
    [
        "Price $1,200 before tax",
        "Price $1,200 excluding tax",
        "Price $1,200 excl. tax",
        "Price $1,200 excl tax",
        "Price $1,200 ex tax",
        "Price $1,200 ex-tax",
        "Price $1,200 plus tax",
        "Price $1,200 plus GST",
        "Price $1,200 plus VAT",
        "Price $1,200 exclusive of tax",
        "Price $1,200 not including tax",
        "Price $1,200, taxes excluded",
        "Price $1,200 tax not included",
    ],
)
def test_price_scope_english_tax_excluded(text: str) -> None:
    assert extract_price_scope(text) == "不含税"


def test_excluding_tax_is_not_mistaken_for_tax_included() -> None:
    # "excluding tax"包含字样"tax"与"-ing"，不能因此判为含税。
    assert extract_price_scope("Price $1,200 excluding tax") == "不含税"


@pytest.mark.parametrize(
    "text",
    [
        "Price $1,200 incl. tax",
        "Price $1,200 incl tax",
        "Price $1,200 including tax",
        "Price $1,200 tax included",
        "Price $1,200 tax inclusive",
        "Price $1,200 inclusive of tax",
    ],
)
def test_price_scope_english_tax_included(text: str) -> None:
    assert extract_price_scope(text) == "含税"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("PRICE $1,200 BEFORE TAX", "不含税"),
        ("price $1,200 EXCLUDING TAX", "不含税"),
        ("Price $1,200 Incl. Tax", "含税"),
    ],
)
def test_english_price_terms_are_case_insensitive(text: str, expected: str) -> None:
    assert extract_price_scope(text) == expected


def test_english_install_terms_are_case_insensitive() -> None:
    assert extract_install_scope("PARTS-ONLY $300") == "仅配件"
    assert extract_install_scope("Price $300 INSTALLATION INCLUDED") == "含安装"


def test_english_scope_terms_match_across_extra_whitespace() -> None:
    assert extract_price_scope("Price $1,200 before\t  tax") == "不含税"


@pytest.mark.parametrize("text", ["Ex taxi transfer $20", "before taxation applies, $900"])
def test_english_tax_terms_need_word_boundary(text: str) -> None:
    assert extract_price_scope(text) == "未说明"


def test_price_negative_wins_over_positive_in_english_text() -> None:
    assert extract_price_scope("Price $1,200 incl. tax, or $1,000 before tax") == "不含税"


def test_chinese_negative_wins_over_english_positive() -> None:
    assert extract_price_scope("不含税价 1200 元，incl. tax version $1,300") == "不含税"


@pytest.mark.parametrize(
    "text",
    ["Body armor bumper, parts only, $850", "Winch plate parts-only $300", "PARTS ONLY $300"],
)
def test_install_scope_english_parts_only(text: str) -> None:
    assert extract_install_scope(text) == "仅配件"


@pytest.mark.parametrize(
    "text",
    [
        "Price $850, no installation",
        "Price $850 installation not included",
        "Price $850 excluding installation",
        "Price $850 installation extra",
        "Price $850 installation sold separately",
        "Price $850 plus installation",
        "Price $850 installation additional",
        "Price $850 not installed",
    ],
)
def test_install_scope_english_installation_not_included(text: str) -> None:
    assert extract_install_scope(text) == "仅配件"


@pytest.mark.parametrize(
    "text",
    [
        "Price $850 installation included",
        "Price $850, installation included in price",
        "Professional installation included, $850",
        "Price $850 with installation",
        "Price $850 fully installed",
        "Price $850 professionally installed",
        "Installed price $850",
        "Set $1,200 installed",
        "Price $850 supplied and fitted",
    ],
)
def test_install_scope_english_installation_included(text: str) -> None:
    assert extract_install_scope(text) == "含安装"


@pytest.mark.parametrize(
    "text",
    [
        "I installed an aftermarket stereo, $1,200",
        "Fits FJ40 installed on 1980 model, $1,200",
        "Parts with installation instructions $120",
        "Bumper $1,200 fitted with 4.0L engine mounts",
        "The superbly fitted interior, $1,200",
        "Bumper $1,200 installed on 1980 model",
        "Fully installed on 1980 model, $1,200",
    ],
)
def test_install_words_without_price_context_stay_unspecified(text: str) -> None:
    assert extract_install_scope(text) == "未说明"


def test_english_install_negative_wins_over_positive_in_same_text() -> None:
    assert extract_install_scope("Price $850, installation included. Parts only version $600") == "仅配件"


def test_english_price_and_install_scopes_are_independent() -> None:
    facts = extract_scopes("Price $850 incl. tax, parts only")
    assert facts == ScopeFacts(price_scope="含税", install_scope="仅配件")


def test_english_text_without_scope_terms_is_unspecified() -> None:
    facts = extract_scopes("Price $1,200 for the bumper kit")
    assert facts == ScopeFacts(price_scope="未说明", install_scope="未说明")


def test_chinese_rules_unchanged_alongside_english() -> None:
    assert extract_price_scope("含税价 1200 元") == "含税"
    assert extract_price_scope("除税价 900 元") == "不含税"
    assert extract_install_scope("包安装，工时已含") == "含安装"
    assert extract_install_scope("安装费另计") == "仅配件"
