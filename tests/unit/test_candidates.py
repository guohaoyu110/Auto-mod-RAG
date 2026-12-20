"""候选集过滤（任务 7.1、7.2、7.3、7.7）的测试。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.query.candidates import CandidateFilter
from autmod.query.understand import Understanding

ROOT = Path(__file__).resolve().parents[2]
D90, FJ40 = "Land Rover Defender 90", "丰田 FJ40"
RECOGNIZER = KnownSkuRecognizer.from_file(ROOT / "config/sku_prefixes.yaml")


@dataclass
class _Chunk:
    chunk_id: str
    doc_id: str
    source_name: str
    text: str
    knowledge_category: str = "未分类"
    kind: str = "prose"
    segment_type: str = "prose"
    model_years: tuple = ()
    configurations: tuple = ()


def _vehicles(text: str) -> list[str]:
    names = []
    if "Defender" in text or "D90" in text:
        names.append(D90)
    if "FJ40" in text:
        names.append(FJ40)
    return names


def _filter(chunks, *, use_category=False, min_filtered=1) -> CandidateFilter:
    return CandidateFilter(
        chunks,
        vehicles_in_text=_vehicles,
        sku_recognizer=RECOGNIZER,
        vehicle_check=lambda s: bool(_vehicles(s)),
        min_filtered=min_filtered,
        use_category=use_category,
    )


def _u(vehicles=(), category="未分类", years=(), configs=(), skus=()) -> Understanding:
    from autmod.query.understand import SkuMention

    return Understanding(
        original_question="q", search_question="q", vehicles=list(vehicles), unrecognized_vehicle_hint=False,
        skus=[SkuMention(s, s, (s,)) for s in skus], category=category,
        years_in_question=list(years), configs_in_question=list(configs),
    )


def test_vehicle_filter_keeps_matching_documents_and_generic_ones_only():
    chunks = [
        _Chunk("a#0", "a", "d90_guide.md", "Defender 90 安装步骤"),
        _Chunk("a#1", "a", "d90_guide.md", "D90 的卡钳说明"),  # 两个块提到 D90：主车型
        _Chunk("b#0", "b", "fj40_guide.md", "FJ40 的安装步骤"),
        _Chunk("b#1", "b", "fj40_guide.md", "FJ40 的卡钳说明"),
        _Chunk("c#0", "c", "generic.md", "通用的刹车清洁说明"),  # 识别不出车型：通用
    ]
    out = _filter(chunks).candidates(_u(vehicles=[D90]), {})
    assert out.mask.tolist() == [True, True, False, False, True]


def test_a_single_passing_mention_does_not_make_a_document_vehicle_specific():
    """块很少的文档里一次偶然提及不能决定车型（真实语料里的零件价格表就是这样）。"""
    chunks = [
        _Chunk("a#0", "a", "parts_table.csv", "前桥零件表，其中一行适用 FJ40"),
        _Chunk("a#1", "a", "parts_table.csv", "更多前桥零件"),
        _Chunk("a#2", "a", "parts_table.csv", "更多前桥零件"),
        _Chunk("a#3", "a", "parts_table.csv", "更多前桥零件"),
    ]
    out = _filter(chunks).candidates(_u(vehicles=[D90]), {})
    assert out.mask.tolist() == [True, True, True, True]  # 视为通用，不被误排除


def test_vehicle_is_judged_per_document_not_per_chunk():
    """同一份文档里没写车型名的块，跟着文档走。"""
    chunks = [
        _Chunk("a#0", "a", "d90_guide.md", "Defender 90 前言"),
        _Chunk("a#1", "a", "d90_guide.md", "D90 的卡钳"),
        _Chunk("a#2", "a", "d90_guide.md", "拆下卡钳固定螺栓"),  # 本块没写车型，跟着文档走
        _Chunk("b#0", "b", "fj40_guide.md", "FJ40 前言"),
        _Chunk("b#1", "b", "fj40_guide.md", "FJ40 的卡钳"),
        _Chunk("b#2", "b", "fj40_guide.md", "拆下卡钳固定螺栓"),
    ]
    out = _filter(chunks).candidates(_u(vehicles=[D90]), {})
    assert out.mask.tolist() == [True, True, True, False, False, False]


def test_category_filter_is_off_by_default_even_when_the_question_has_a_category():
    chunks = [
        _Chunk("a#0", "a", "x.md", "报价", knowledge_category="报价规则"),
        _Chunk("a#1", "a", "x.md", "适配", knowledge_category="车型适配"),
    ]
    out = _filter(chunks).candidates(_u(category="车型适配"), {})
    assert out.mask.tolist() == [True, True]
    assert out.trace["category_filter"] == "关"


def test_category_filter_when_enabled_falls_back_if_too_few_remain():
    chunks = [
        _Chunk("a#0", "a", "x.md", "报价", knowledge_category="报价规则"),
        _Chunk("a#1", "a", "x.md", "适配", knowledge_category="车型适配"),
        _Chunk("a#2", "a", "x.md", "其他", knowledge_category="安装指导"),
    ]
    enough = _filter(chunks, use_category=True, min_filtered=1).candidates(_u(category="车型适配"), {})
    assert enough.mask.tolist() == [False, True, False]
    fallback = _filter(chunks, use_category=True, min_filtered=2).candidates(_u(category="车型适配"), {})
    assert fallback.mask.tolist() == [True, True, True]
    assert fallback.trace["fallback"]


def test_year_filter_keeps_unspecified_and_open_ended_ranges():
    chunks = [
        _Chunk("a#0", "a", "x.md", "t", model_years=({"start": 2012, "end": 2016},)),
        _Chunk("a#1", "a", "x.md", "t", model_years=({"start": 2017, "end": None},)),
        _Chunk("a#2", "a", "x.md", "t", model_years=()),  # 年款未说明
    ]
    f = _filter(chunks)
    assert f.candidates(_u(years=[2015]), {}).mask.tolist() == [True, False, True]
    assert f.candidates(_u(years=[2020]), {}).mask.tolist() == [False, True, True]


def test_config_filter_keeps_unspecified():
    chunks = [
        _Chunk("a#0", "a", "x.md", "t", configurations=("2.2T",)),
        _Chunk("a#1", "a", "x.md", "t", configurations=("2.4T",)),
        _Chunk("a#2", "a", "x.md", "t", configurations=()),
    ]
    assert _filter(chunks).candidates(_u(configs=["2.4T"]), {}).mask.tolist() == [False, True, True]


TABLE = (
    "表头：车型；年款；结论\n"
    "车型: Defender 90；年款: 2012-2016款；结论: 可直接安装\n"
    "车型: Defender 90；年款: 2017款起；结论: 不可直接安装"
)


def test_table_blocks_are_trimmed_row_by_row_for_year_questions():
    """块级年款是各行的并集；问 2020 款时，2012-2016 款那一行必须从证据文字里去掉。"""
    chunk = _Chunk("t#0", "t", "fit.xlsx", TABLE, kind="table_group", segment_type="table_row",
                   model_years=({"start": 2012, "end": 2016}, {"start": 2017, "end": None}))
    out = _filter([chunk]).candidates(_u(vehicles=[D90], years=[2020]), {})
    assert out.mask.tolist() == [True]
    assert "2012-2016款" not in out.texts[0]
    assert "2017款起" in out.texts[0]
    assert out.texts[0].startswith("表头：")


def test_table_block_with_no_matching_row_is_excluded():
    chunk = _Chunk("t#0", "t", "fit.xlsx", TABLE.replace("2017款起", "2012-2016款"), kind="table_group", segment_type="table_row",
                   model_years=({"start": 2012, "end": 2016},))
    out = _filter([chunk]).candidates(_u(years=[2020]), {})
    assert out.mask.tolist() == [False]


def test_sku_chunks_are_forced_in_regardless_of_vehicle_filter():
    chunks = [
        _Chunk("a#0", "a", "fj40_guide.md", "FJ40 价格表 BRK-1234A"),
        _Chunk("a#1", "a", "fj40_guide.md", "FJ40 的另一页"),
        _Chunk("b#0", "b", "d90_guide.md", "Defender 90 说明"),
        _Chunk("b#1", "b", "d90_guide.md", "D90 的另一页"),
    ]
    out = _filter(chunks).candidates(_u(vehicles=[D90], skus=["BRK1234A"]), {"BRK1234A": [0]})
    assert out.mask.tolist() == [False, False, True, True]  # 掩码仍排除 FJ40 文档
    assert out.forced == [0]  # 但 SKU 纳入把它放回候选


def test_forced_sku_chunk_does_not_bypass_year_trimming():
    """年款过滤把表格块的行全裁掉了，SKU 纳入不能把它放回来。"""
    chunk = _Chunk("t#0", "t", "price.csv", TABLE.replace("2017款起", "2012-2016款"), kind="table_group",
                   segment_type="table_row", model_years=({"start": 2012, "end": 2016},))
    out = _filter([chunk]).candidates(_u(years=[2020], skus=["BRK1234A"]), {"BRK1234A": [0]})
    assert out.forced == []
