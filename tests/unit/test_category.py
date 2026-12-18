"""知识类别规则的单元测试（任务 3.1，需求 3.1）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from autmod.category import (
    KNOWLEDGE_CATEGORIES,
    UNCATEGORIZED,
    CategoryRules,
    category_scores,
    classify_category,
    load_category_rules,
    parse_category_rules,
)
from autmod.config import ConfigError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SHIPPED_RULES = PROJECT_ROOT / "config" / "category_rules.yaml"


def _rules_data(order: list[str] | None = None) -> dict[str, Any]:
    keywords = {
        "车型适配": ["适配", "能不能装"],
        "SKU 查询": ["SKU", "编码"],
        "报价规则": ["报价", "含税"],
        "安装指导": ["安装", "步骤", "拆卸"],
        "故障排查": ["故障", "异响"],
    }
    names = order if order is not None else list(KNOWLEDGE_CATEGORIES)
    return {"categories": [{"name": name, "keywords": keywords[name]} for name in names]}


@pytest.fixture
def rules() -> Any:
    return parse_category_rules(_rules_data())


def test_single_category_hit_returns_that_category(rules: Any) -> None:
    assert classify_category("这款卡钳能不能装在我的车上", rules) == "车型适配"
    assert classify_category("先拆卸轮胎再安装", rules) == "安装指导"


def test_higher_score_wins_even_when_it_is_later_in_config(rules: Any) -> None:
    # 车型适配只命中 1 个关键词（适配），安装指导命中 3 个（安装、步骤、拆卸）。
    text = "安装步骤：先拆卸，再安装。是否适配待定"
    assert category_scores(text, rules) == {
        "车型适配": 1,
        "SKU 查询": 0,
        "报价规则": 0,
        "安装指导": 3,
        "故障排查": 0,
    }
    assert classify_category(text, rules) == "安装指导"


def test_tie_is_broken_by_config_order_not_by_text_position(rules: Any) -> None:
    # 报价规则与安装指导各命中 1 个关键词。报价规则在配置中靠前，无论它在文本中出现在哪里。
    assert classify_category("报价与安装", rules) == "报价规则"
    assert classify_category("安装与报价", rules) == "报价规则"


def test_tie_follows_reordered_config(rules: Any) -> None:
    reordered = parse_category_rules(_rules_data(order=list(reversed(KNOWLEDGE_CATEGORIES))))
    assert classify_category("报价与安装", reordered) == "安装指导"


def test_repeated_keyword_counts_once() -> None:
    rules = parse_category_rules(_rules_data())
    assert category_scores("安装安装安装", rules)["安装指导"] == 1
    # 同一类别内，“安装”与“步骤”是两个不同关键词，应计为 2。
    assert category_scores("安装步骤安装", rules)["安装指导"] == 2


def test_no_hit_returns_uncategorized(rules: Any) -> None:
    assert classify_category("今天天气不错", rules) == UNCATEGORIZED
    assert classify_category("", rules) == UNCATEGORIZED
    assert classify_category("   ", rules) == UNCATEGORIZED


def test_keywords_ignore_case_and_fullwidth_forms() -> None:
    # 配置写成全角大写，文本写成全角小写与半角大小写混合，两者都应命中。
    data = _rules_data()
    data["categories"][1]["keywords"] = ["ＳＫＵ", "编码"]
    rules = parse_category_rules(data)
    assert classify_category("ｓｋｕ１２３", rules) == "SKU 查询"
    assert classify_category("Sku 123", rules) == "SKU 查询"


def test_fullwidth_space_in_text_does_not_break_phrase_match() -> None:
    # normalize_text 把全角空格转为普通空格并合并连续空白，短语仍可命中。
    data = _rules_data()
    data["categories"][3]["keywords"] = ["注意 事项"]
    rules = parse_category_rules(data)
    assert classify_category("注意\u3000\u3000事项：", rules) == "安装指导"


def test_shipped_config_loads_five_categories_in_order() -> None:
    rules = load_category_rules(SHIPPED_RULES)
    # 同分时 SKU 查询优先，原因见 config/category_rules.yaml 顶部注释。
    assert [rule.name for rule in rules.rules] == ["SKU 查询", "车型适配", "报价规则", "安装指导", "故障排查"]
    assert {rule.name for rule in rules.rules} == set(KNOWLEDGE_CATEGORIES)
    assert classify_category("安装步骤", rules) == "安装指导"
    assert classify_category("某款车能不能装", rules) == "车型适配"


def test_missing_config_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="配置文件不存在"):
        load_category_rules(tmp_path / "category_rules.yaml")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["categories"].pop(),  # 缺少一个类别
        lambda d: d["categories"].append({"name": "其他", "keywords": ["x"]}),  # 不在五类之内
        lambda d: d["categories"].append({"name": UNCATEGORIZED, "keywords": ["x"]}),  # 未分类由代码返回
        lambda d: d["categories"][0].update(name="SKU 查询"),  # 类别重复
        lambda d: d["categories"][0].update(keywords=[]),  # 没有关键词
        lambda d: d["categories"][0].update(keywords=["  "]),  # 空白关键词
    ],
)
def test_invalid_rules_raise_config_error(mutate: Any) -> None:
    data = _rules_data()
    mutate(data)
    with pytest.raises(ConfigError):
        parse_category_rules(data)


def test_missing_categories_key_raises() -> None:
    with pytest.raises(ConfigError, match="categories"):
        parse_category_rules({})


# ---- 英文关键词、大小写、中英混合与通用词（使用 config/category_rules.yaml） ----


@pytest.fixture(scope="module")
def shipped() -> CategoryRules:
    return load_category_rules(SHIPPED_RULES)


def test_english_keywords_hit_their_category(shipped: CategoryRules) -> None:
    assert classify_category("Installation instructions: remove the bolts", shipped) == "安装指导"
    assert classify_category("Vehicle Application: 3B Engine model", shipped) == "车型适配"
    assert classify_category("Original Part Number: 15115-56030", shipped) == "SKU 查询"
    assert classify_category("Common problems: oil leakage and abnormal noise", shipped) == "故障排查"


def test_english_keywords_ignore_case(shipped: CategoryRules) -> None:
    assert classify_category("INSTALLATION INSTRUCTIONS", shipped) == "安装指导"
    assert classify_category("PRICE: $620", shipped) == "报价规则"
    assert classify_category("price: $620", shipped) == "报价规则"


def test_mixed_chinese_and_english_text(shipped: CategoryRules) -> None:
    assert classify_category("拧紧扭矩 torque to 80 ft.lbs", shipped) == "安装指导"
    assert classify_category("某款车能不能装 Vehicle Application: FJ40", shipped) == "车型适配"


def test_english_keyword_must_start_at_a_word(shipped: CategoryRules) -> None:
    # install 不应命中 uninstalled 中间的写法；fits 不应命中 benefits；tax 不应命中 syntax。
    assert category_scores("The bracket was uninstalled", shipped)["安装指导"] == 0
    assert category_scores("Two benefits of the kit", shipped)["车型适配"] == 0
    assert category_scores("syntax error in the table", shipped)["报价规则"] == 0


def test_generic_english_words_do_not_categorize(shipped: CategoryRules) -> None:
    assert classify_category("This guide covers the history of the FJ40 and the model year.", shipped) == UNCATEGORIZED
    assert classify_category("Side Step Standard Black", shipped) == UNCATEGORIZED
    assert classify_category("Maximum Torque (Nm @ r/min) 245 @ 4000", shipped) == UNCATEGORIZED
    assert classify_category("Vehicle specifications may vary depending on the model", shipped) == UNCATEGORIZED


def test_chinese_engine_torque_spec_is_not_installation(shipped: CategoryRules) -> None:
    # 发动机输出扭矩是规格，不是安装口径；只有“拧紧扭矩”才指向安装。
    text = "Type B 3.4升直列6缸汽油引擎可产生215牛·米的扭矩，使用了与Jeep相似的分时四驱系统。"
    assert classify_category(text, shipped) == UNCATEGORIZED
    assert classify_category("拧紧扭矩为 80 英尺磅", shipped) == "安装指导"


def test_sku_table_row_is_sku_not_fitment_or_price(shipped: CategoryRules) -> None:
    # 目录行同时命中 part number（SKU）、fits（车型）和 price（报价），各 1 个；同分时 SKU 查询优先。
    row = "Part Number：034-01A；Description：F engine flat top piston Fits 1958-1972；Price：$0.00"
    assert category_scores(row, shipped) == {
        "SKU 查询": 1,
        "车型适配": 1,
        "报价规则": 1,
        "安装指导": 0,
        "故障排查": 0,
    }
    assert classify_category(row, shipped) == "SKU 查询"
