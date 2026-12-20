"""切块报告的单元测试（任务 4.5，需求 4.6）。

知识块直接用 KnowledgeChunk 构造，数值用小样例手算。类别测试使用项目中的 config/category_rules.yaml。
"""

from __future__ import annotations

import json
from pathlib import Path

from autmod.category import KNOWLEDGE_CATEGORIES, UNCATEGORIZED, load_category_rules
from autmod.ingest.chunk import KnowledgeChunk, annotate_categories
from autmod.ingest.chunk_report import CATEGORY_ORDER, build_chunking_report

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SHIPPED_RULES = load_category_rules(PROJECT_ROOT / "config" / "category_rules.yaml")

PARAMS = {"target_chars": 450, "overlap_chars": 60, "max_chars": 900, "table_rows_per_chunk": 8}


def _chunk(
    text: str,
    *,
    doc_id: str = "d1",
    source_name: str = "a.pdf",
    kind: str = "prose",
    locations: tuple[str, ...] = ("p1",),
    heading_path: tuple[str, ...] = (),
    oversize: bool = False,
    chunk_id: str = "",
    category: str = UNCATEGORIZED,
) -> KnowledgeChunk:
    return KnowledgeChunk(
        doc_id=doc_id,
        source_name=source_name,
        heading_path=heading_path,
        section_index=0,
        kind=kind,  # type: ignore[arg-type]
        text=text,
        locations=locations,
        segment_ids=(f"{doc_id}:0",),
        chunk_id=chunk_id,
        oversize=oversize,
        knowledge_category=category,
    )


def _report(chunks: list[KnowledgeChunk], max_chars: int = 900) -> dict:
    return build_chunking_report(
        chunks,
        target_chars=450,
        overlap_chars=60,
        max_chars=max_chars,
        table_rows_per_chunk=8,
    )


def _sample() -> list[KnowledgeChunk]:
    """文档 d1 的四个知识块长度为 10、20、30、40；文档 d2 的一个知识块长度为 7。"""
    return [
        _chunk("甲" * 10, kind="prose", chunk_id="d1#0000"),
        _chunk("甲" * 20, kind="step", chunk_id="d1#0001", locations=("p2",)),
        _chunk("甲" * 30, kind="table_group", chunk_id="d1#0002", locations=("p3",)),
        _chunk("甲" * 40, kind="prose", chunk_id="d1#0003", locations=("p4",)),
        _chunk("乙" * 7, doc_id="d2", source_name="b.xlsx", kind="table_group", chunk_id="d2#0000"),
    ]


def test_per_document_length_distribution_matches_hand_computation() -> None:
    report = _report(_sample())

    # d1：[10, 20, 30, 40] 最小 10、最大 40、中位数 (20+30)/2=25、平均 25。
    assert report["by_document"]["d1"] == {
        "source_name": "a.pdf",
        "chunk_count": 4,
        "oversize_count": 0,
        "length": {"count": 4, "min": 10, "max": 40, "median": 25.0, "mean": 25.0},
    }
    # d2：只有 7 一个值。
    assert report["by_document"]["d2"]["chunk_count"] == 1
    assert report["by_document"]["d2"]["length"] == {"count": 1, "min": 7, "max": 7, "median": 7, "mean": 7.0}


def test_totals_use_all_chunks() -> None:
    report = _report(_sample())

    # 全部长度 [7, 10, 20, 30, 40]：中位数 20，平均 107/5 = 21.4。
    assert report["totals"] == {
        "chunk_count": 5,
        "document_count": 2,
        "oversize_count": 0,
        "length": {"count": 5, "min": 7, "max": 40, "median": 20, "mean": 21.4},
    }


def test_documents_keep_first_appearance_order() -> None:
    report = _report([_chunk("甲", doc_id="z9", source_name="z.md"), _chunk("乙", doc_id="a1", source_name="a.md")])

    assert list(report["by_document"]) == ["z9", "a1"]


def test_source_documents_without_chunks_are_listed_with_zero_counts() -> None:
    report = build_chunking_report(
        _sample(),
        target_chars=450,
        overlap_chars=60,
        max_chars=900,
        table_rows_per_chunk=8,
        source_documents=[("d0", "empty.pdf"), ("d1", "a.pdf"), ("d2", "b.xlsx")],
    )

    assert list(report["by_document"]) == ["d0", "d1", "d2"]
    assert report["by_document"]["d0"] == {
        "source_name": "empty.pdf",
        "chunk_count": 0,
        "oversize_count": 0,
        "length": {"count": 0, "min": None, "max": None, "median": None, "mean": None},
    }
    assert report["totals"]["document_count"] == 3
    assert report["by_document"]["d1"]["chunk_count"] == 4


def test_kind_counts_include_every_kind() -> None:
    report = _report(_sample())

    assert report["by_kind"] == {"prose": 2, "step": 1, "table_group": 2}


def test_grouping_by_knowledge_category_uses_shipped_rules() -> None:
    texts = [
        "适配车型：2019款可以装",  # 车型适配（适配、适配车型）
        "安装步骤：先拆下旧件",  # 安装指导（安装、步骤）
        "报价：含税 1200 元",  # 报价规则（报价、含税）
        "今天天气很好",  # 未分类
        "故障：刹车异响",  # 故障排查（故障、异响）
        "编码 BRK-1234A",  # SKU 查询（编码）
        "适配车型：2020款也能装",  # 第二个车型适配
    ]
    chunks = annotate_categories([_chunk(text) for text in texts], SHIPPED_RULES)
    report = _report(chunks)

    counts = {name: report["by_category"][name]["chunk_count"] for name in report["by_category"]}
    assert counts == {
        "车型适配": 2,
        "SKU 查询": 1,
        "报价规则": 1,
        "安装指导": 1,
        "故障排查": 1,
        "未分类": 1,
    }
    assert report["by_category"]["车型适配"]["length"]["count"] == 2


def test_by_category_lists_all_categories_even_when_empty() -> None:
    report = _report([_chunk("甲" * 10, category="车型适配")])

    assert list(report["by_category"]) == list(CATEGORY_ORDER)
    assert list(report["by_category"]) == [*KNOWLEDGE_CATEGORIES, UNCATEGORIZED]
    assert report["by_category"]["故障排查"] == {
        "chunk_count": 0,
        "oversize_count": 0,
        "length": {"count": 0, "min": None, "max": None, "median": None, "mean": None},
    }


def test_category_length_distribution_is_per_category() -> None:
    chunks = [
        _chunk("甲" * 10, category="报价规则"),
        _chunk("甲" * 30, category="报价规则"),
        _chunk("甲" * 100, category="安装指导"),
    ]
    report = _report(chunks)

    # 报价规则：[10, 30]，中位数 20、平均 20。
    assert report["by_category"]["报价规则"]["length"] == {"count": 2, "min": 10, "max": 30, "median": 20.0, "mean": 20.0}


def test_oversize_items_list_flagged_and_overlong_chunks_with_fields() -> None:
    long_step = _chunk("甲" * 950, kind="step", chunk_id="d1#0002", locations=("p3",), oversize=True, heading_path=("安装指南", "刹车片"))
    normal = _chunk("甲" * 400, kind="table_group", chunk_id="d1#0003", locations=("p4",))
    # 正文超长不应出现；即使 oversize 标志缺失，也应列出。
    overlong_prose = _chunk("甲" * 1000, kind="prose", chunk_id="d1#0004", locations=("p5",), oversize=False)

    report = _report([long_step, normal, overlong_prose])

    assert report["totals"]["oversize_count"] == 2
    assert report["by_document"]["d1"]["oversize_count"] == 2
    assert report["oversize"] == [
        {
            "chunk_id": "d1#0002",
            "doc_id": "d1",
            "source_name": "a.pdf",
            "locations": ["p3"],
            "kind": "step",
            "char_length": 950,
            "heading_path": ["安装指南", "刹车片"],
        },
        {
            "chunk_id": "d1#0004",
            "doc_id": "d1",
            "source_name": "a.pdf",
            "locations": ["p5"],
            "kind": "prose",
            "char_length": 1000,
            "heading_path": [],
        },
    ]
    assert report["by_category"]["未分类"]["oversize_count"] == 2


def test_params_snapshot_matches_arguments() -> None:
    report = build_chunking_report(
        _sample(),
        target_chars=300,
        overlap_chars=120,
        max_chars=700,
        table_rows_per_chunk=4,
    )

    assert report["params"] == {"target_chars": 300, "overlap_chars": 120, "max_chars": 700, "table_rows_per_chunk": 4}


def test_report_is_json_serializable_and_round_trips() -> None:
    chunks = annotate_categories(_sample(), SHIPPED_RULES)
    report = _report([*chunks, _chunk("甲" * 950, kind="step", oversize=True, heading_path=("安装指南",))])

    dumped = json.dumps(report, ensure_ascii=False)

    assert json.loads(dumped) == report


def test_empty_input_produces_zero_counts_without_error() -> None:
    report = _report([])

    assert report["totals"] == {
        "chunk_count": 0,
        "document_count": 0,
        "oversize_count": 0,
        "length": {"count": 0, "min": None, "max": None, "median": None, "mean": None},
    }
    assert report["by_document"] == {}
    assert report["oversize"] == []
    assert report["by_kind"] == {"prose": 0, "step": 0, "table_group": 0}
    assert all(item["chunk_count"] == 0 for item in report["by_category"].values())
    json.dumps(report)


def test_annotate_categories_returns_new_chunks_without_changing_inputs() -> None:
    original = _chunk("适配车型：2019款可以装")
    annotated = annotate_categories([original], SHIPPED_RULES)

    assert annotated[0].knowledge_category == "车型适配"
    assert original.knowledge_category == UNCATEGORIZED
