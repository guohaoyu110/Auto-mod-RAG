"""在线问题理解（任务 6.1 到 6.4）的测试。重点：追问只在结论真的分叉时触发，资料不对称时不造假分叉。"""

from __future__ import annotations

from pathlib import Path

import pytest

from autmod.category import load_category_rules
from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.query.processor import QuestionProcessor
from autmod.query.understand import QuestionUnderstander
from autmod.store.knowledge_index import FitmentRow, SkuCatalog, SkuRecord

ROOT = Path(__file__).resolve().parents[2]
D90 = "Land Rover Defender 90"
FJ40 = "丰田 FJ40"


def _catalog(*pairs: tuple[str, str]) -> SkuCatalog:
    records: dict[str, SkuRecord] = {}
    for normalized, raw in pairs:
        records[normalized] = SkuRecord(normalized, [raw], [0])
    return SkuCatalog(records)


def _understander(rows: list[FitmentRow], catalog: SkuCatalog | None = None) -> QuestionUnderstander:
    return QuestionUnderstander(
        processor=QuestionProcessor(str(ROOT / "config/vehicle_aliases.yaml")),
        sku_recognizer=KnownSkuRecognizer.from_file(ROOT / "config/sku_prefixes.yaml"),
        sku_catalog=catalog or _catalog(("BRK1234A", "BRK-1234A"), ("SUS2201", "SUS-2201"), ("SUS2201D", "SUS-2201-D")),
        category_rules=load_category_rules(ROOT / "config/category_rules.yaml"),
        fitment=rows,
    )


Y1, Y2 = (2012, 2016), (2017, None)
OK, NO = "可直接安装", "不可直接安装"

# 和合成适配表一致：BRK-1234A 在 2012-2016 款两种配置都可装，2017 款起只写了 2.2T（不可装）
BRK_ROWS = [
    FitmentRow(D90, Y1, "2.2T", "BRK1234A", OK),
    FitmentRow(D90, Y1, "2.4T", "BRK1234A", OK),
    FitmentRow(D90, Y2, "2.2T", "BRK1234A", NO),
]
# SUS-2201：只有配置影响结论
SUS_ROWS = [
    FitmentRow(D90, Y1, "2.2T", "SUS2201", "需加购加强弹簧"),
    FitmentRow(D90, Y1, "2.4T", "SUS2201", OK),
]


def test_alias_replacement_keeps_the_original_question():
    u = _understander(BRK_ROWS).understand("d-90 能装前刹车片吗")
    assert u.vehicles == [D90]
    assert D90 in u.search_question
    assert u.original_question == "d-90 能装前刹车片吗"


def test_unknown_vehicle_name_is_not_guessed():
    u = _understander(BRK_ROWS).understand("奥拓能不能装前刹车片")
    assert u.vehicles == []
    assert u.intent == "answer"


def test_year_fork_triggers_clarification_but_asymmetric_config_does_not():
    """BRK-1234A：2.2T 与 2.4T 在 2012-2016 款结论相同；2017 款起只有 2.2T 一行。配置不应被追问。"""
    u = _understander(BRK_ROWS).understand("D90 能不能装 BRK-1234A")
    assert u.intent == "needs_clarification"
    assert u.clarification is not None
    assert u.clarification.missing == ("年款",)
    assert "2012-2016款" in u.clarification.year_options and "2017款起" in u.clarification.year_options


def test_stating_the_year_removes_the_clarification():
    for year in ("2015款", "2020款"):
        u = _understander(BRK_ROWS).understand(f"D90 {year}能装 BRK-1234A 吗")
        assert u.intent == "answer", year


def test_config_fork_triggers_clarification_only_for_config():
    u = _understander(SUS_ROWS).understand("D90 2015款能装 SUS-2201 吗")
    assert u.intent == "needs_clarification"
    assert u.clarification.missing == ("配置",)  # type: ignore[union-attr]
    assert set(u.clarification.config_options) == {"2.2T", "2.4T"}  # type: ignore[union-attr]


def test_stating_the_config_removes_the_config_clarification():
    u = _understander(SUS_ROWS).understand("D90 2015款 2.4T 能装 SUS-2201 吗")
    assert u.intent == "answer"


def test_same_verdict_across_years_does_not_ask():
    rows = [FitmentRow(FJ40, (1961, 1980), None, "BRK1234A", OK), FitmentRow(FJ40, (1975, 1980), None, "BRK1234A", OK)]
    assert _understander(rows).understand("FJ40 能不能装 BRK-1234A").intent == "answer"


def test_vehicle_without_fitment_rows_is_never_asked():
    assert _understander([]).understand("D90 能不能装 BRK-1234A").intent == "answer"


def test_no_vehicle_means_no_clarification():
    assert _understander(BRK_ROWS).understand("BRK-1234A 多少钱").intent == "answer"


def test_non_fitment_question_about_a_vehicle_is_not_asked():
    assert _understander(BRK_ROWS).understand("D90 前刹车片怎么更换").intent == "answer"


def test_sku_not_in_catalog_is_reported_and_blocks_answering():
    u = _understander(BRK_ROWS).understand("BRK-9999 多少钱")
    assert u.intent == "sku_not_found"
    assert u.skus[0].candidates == ()


def test_exact_sku_wins_over_longer_codes_sharing_its_prefix():
    u = _understander(SUS_ROWS).understand("SUS-2201 多少钱")
    assert u.intent == "answer"
    assert u.skus[0].candidates == ("SUS2201",)


def test_partial_sku_with_several_catalog_matches_is_ambiguous():
    catalog = _catalog(("BRK1234A", "BRK-1234A"), ("BRK1234B", "BRK-1234B"))
    u = _understander([], catalog).understand("BRK-1234 多少钱")
    # BRK-1234 标准化为 BRK1234，目录里没有精确项，有两个以它为前缀的编码
    assert u.intent == "sku_ambiguous"
    assert set(u.skus[0].candidates) == {"BRK1234A", "BRK1234B"}


def test_sku_variants_resolve_to_the_same_catalog_entry():
    for text in ("BRK-1234A", "brk 1234a", "BRK1234A"):
        u = _understander(BRK_ROWS).understand(f"{text} 多少钱")
        assert u.skus[0].normalized == "BRK1234A", text
        assert u.intent == "answer", text


def test_vehicle_codes_are_not_treated_as_skus():
    u = _understander(BRK_ROWS).understand("GT86 离合器片多少钱")
    assert u.skus == []


def test_category_uses_the_same_rules_as_chunks():
    assert _understander(BRK_ROWS).understand("装完刹车片后踩刹车有异响怎么办").category == "故障排查"
    assert _understander(BRK_ROWS).understand("今天天气怎么样").category == "未分类"
