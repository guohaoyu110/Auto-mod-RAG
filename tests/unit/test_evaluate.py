"""评测指标（任务 11.5、11.10、21.2）。用构造好的结果和小型合成索引文字测试，不调用模型。"""

from __future__ import annotations

import math
import random
from dataclasses import replace
from pathlib import Path
from typing import Sequence

import pytest

from autmod.config import EvalConfig, load_pipeline_config
from autmod.eval.evaluate import (
    ALIAS_OR_SKU,
    ANSWER,
    CHUNKING,
    CITATION,
    MIN_QUESTIONS_PER_GROUP,
    PARSE_OR_CLEAN,
    PER_QUESTION_METRICS,
    PRICE,
    REFUSAL,
    RERANK,
    RERANK_NOTE,
    RETRIEVAL,
    UNCLASSIFIED,
    Attribution,
    GoldDocText,
    PriceCatalog,
    QuestionResult,
    amounts_in,
    attribute,
    attribution_summary,
    bootstrap_ci,
    bootstrap_iterations_for,
    bootstrap_means,
    check_prices,
    ci_metric,
    compare_metric,
    compute_metrics,
    deterministic_checks,
    doc_code,
    group_by,
    is_refusal,
    load_gold_docs,
    normalize,
    paired_difference,
    per_question_values,
)
from autmod.ingest.sku_prefix import KnownSkuRecognizer

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DOC = "fj_063"
SRC = "fj_063_csv_sor_front_axle_parts.csv"
REC = KnownSkuRecognizer(["BRK", "SUS"])

# 与入库知识块的表格文字格式一致：表头行加若干数据行
PRICE_CHUNK = (
    "表头：SKU；商品名称；价格(元)；生效日期\n"
    "SKU：BRK-1234A；商品名称：前刹车片；价格(元)：1280；生效日期：2025-03-01\n"
    "SKU：BRK 1234A；商品名称：前刹车片；价格(元)：1180；生效日期：2024-06-01\n"
    "SKU：BRK-1234C；商品名称：后刹车片；价格(元)：980；生效日期：2025-03-01\n"
    "SKU：SUS-2201；商品名称：升高悬挂；价格(元)：5980；生效日期：2025-01-15"
)
PARTS_CHUNK = (
    "表头：Part Number；Description；Price\n"
    "Part Number：080-06A；Description：Front axle hub flange Fits 1958-9/75；Price：$60.99\n"
    "Part Number：080-06A-KIT；Description：Full time 4 wheel drive kit；Price：$130.00"
)


def _catalog() -> PriceCatalog:
    return PriceCatalog.from_texts([PRICE_CHUNK, PARTS_CHUNK], REC)


def _pos(qid="p1", *, evidence=("无关", "包含 Fits 1958-9/75 的证据"), sources=None, chunks=None, quote="Fits 1958-9/75",
         answer="适配 1958-9/75 [C2]", facts=("1958-9/75",), status="ok", category="sku_query", corpus_kind="public",
         **extra):
    sources = list(sources) if sources is not None else [SRC] * len(evidence)
    return QuestionResult(question_id=qid, question="q", category=category, kind="positive", split="test",
                          corpus_kind=corpus_kind, status=status, answer=answer, evidence_texts=list(evidence),
                          evidence_sources=sources, evidence_chunk_texts=list(chunks) if chunks else [],
                          gold_quote=quote, gold_doc=DOC, key_facts=list(facts), **extra)


def _neg(qid="n1", *, status="ok", answer="知识库中没有找到相关信息。", **extra):
    return QuestionResult(question_id=qid, question="q", category="sku_query", kind="negative", split="test",
                          corpus_kind="public", status=status, answer=answer, evidence_texts=["x"],
                          evidence_sources=[SRC], **extra)


# ---------------------------------------------------------------- 标准化
def test_normalize_handles_fullwidth_whitespace_and_case():
    assert normalize("ＢＲＫ－１２３４Ａ  Fits") == "brk-1234afits"
    assert normalize("a\u3000b\n c") == "abc"
    assert normalize("") == "" and normalize(None) == ""  # type: ignore[arg-type]


def test_doc_code_is_the_first_two_name_parts():
    assert doc_code(SRC) == DOC
    assert doc_code("demo_088_csv_shop_price_list.csv") == "demo_088"


# ---------------------------------------------------------------- 命中率与 MRR
def test_hit_rank_is_position_of_first_evidence_containing_the_quote():
    r = _pos()
    assert r.hit_rank() == 2
    assert [r.hit_at(k) for k in (1, 3, 5)] == [False, True, True]
    assert r.reciprocal_rank() == 0.5


def test_quote_match_ignores_spacing_and_fullwidth():
    assert _pos(evidence=("Fits１９５８－９／７５",), quote="Fits 1958-9/75").hit_rank() == 1


def test_no_hit_means_zero_reciprocal_rank():
    r = _pos(evidence=("没有", "任何命中"))
    assert r.hit_rank() is None and r.reciprocal_rank() == 0.0 and not r.hit_at(5)


def test_hit_requires_the_same_document():
    r = _pos(evidence=("包含 Fits 1958-9/75 的证据",), sources=["fj_999_csv_other.csv"])
    assert r.hit_rank() is None


def test_hit_checks_the_full_chunk_text_not_the_trimmed_evidence():
    # 证据文字只留下了按年款裁剪后的行，但知识块全文里有引述，按需求 13.2 应算命中
    r = _pos(evidence=("表头：SKU\n无关的行",), chunks=("表头：SKU\n无关的行\nFits 1958-9/75",), sources=[SRC])
    assert r.hit_rank() == 1


def test_negatives_never_have_hit_metrics():
    assert _neg().hit_rank() is None


# ---------------------------------------------------------------- 拒答
@pytest.mark.parametrize("status", ["no_reliable_answer", "needs_clarification", "sku_not_found", "sku_ambiguous"])
def test_refusal_statuses(status):
    assert is_refusal(status, "任意文字")


@pytest.mark.parametrize("answer,expected", [
    ("知识库中没有找到 X。", True),
    ("**结论：** 知识库中没有找到 X。", True),
    ("080-06A 售价 $60.99 [C1]。补充：知识库中没有找到二手件价格。", False),
    (None, False),
])
def test_refusal_by_answer_text(answer, expected):
    assert is_refusal("ok", answer) is expected


# ---------------------------------------------------------------- 汇总指标
def test_positive_metrics_use_only_positives_and_negative_metrics_only_negatives():
    results = [_pos("p1"), _pos("p2", evidence=("没有",)), _neg("n1"), _neg("n2", answer="BRK-1234A 售价 1280 元 [C1]")]
    m = compute_metrics(results, iterations=1000)
    assert m["hit@5"].n == 2 and m["hit@5"].value == 0.5  # 只数正例
    assert m["refusal_rate"].n == 2 and m["refusal_rate"].value == 0.5  # 只数负例
    assert m["false_answer_rate"].value == 0.5
    assert m["mrr"].value == pytest.approx(0.25)  # (1/2 + 0) / 2


def test_fact_coverage_is_the_share_of_key_facts_found_in_the_answer():
    r = _pos(answer="价格 1280 元", facts=("1280", "含税", "2025-03-01"))
    assert r.fact_coverage() == pytest.approx(1 / 3)


def test_positive_that_is_refused_is_counted_and_failed():
    r = _pos(answer="知识库中没有找到该信息。")
    assert r.refused() and r.failed()
    assert compute_metrics([r], iterations=1000)["positive_refusal_rate"].value == 1.0


def test_citation_validity_counts_deleted_citations():
    ok, bad = _pos("a"), _pos("b", deleted_citations=[9])
    assert compute_metrics([ok, bad], iterations=1000)["citation_valid"].value == 0.5


def test_citation_outside_the_evidence_set_is_invalid_even_without_recorded_deletion():
    assert _pos(answer="见 [C1] 与 [C2]", evidence=("a", "b")).citations_valid()
    assert not _pos(answer="见 [C1] 与 [C3]", evidence=("a", "b")).citations_valid()


# ---------------------------------------------------------------- 样本偏少与区间
def test_groups_below_the_minimum_are_flagged_small_sample():
    m = compute_metrics([_pos(str(i)) for i in range(5)], iterations=1000)["hit@5"]
    assert m.n < MIN_QUESTIONS_PER_GROUP and m.small_sample
    assert "样本偏少" in m.format()


def test_metric_with_no_questions_does_not_crash_or_invent_a_number():
    m = compute_metrics([_pos()], iterations=1000)["refusal_rate"]  # 没有负例
    assert m.n == 0 and math.isnan(m.value)
    assert m.format() == "无题目"


def test_bootstrap_interval_contains_the_mean_and_is_reproducible():
    values = [1.0] * 7 + [0.0] * 3
    mean, lo, hi = bootstrap_ci(values, iterations=1000)
    assert mean == pytest.approx(0.7) and lo <= mean <= hi
    assert bootstrap_ci(values, iterations=1000) == (mean, lo, hi)  # 固定种子，可复现


def test_interval_covers_the_known_mean_in_about_95_percent_of_synthetic_samples():
    # 总体均值已知为 0.3。从总体中抽 100 批、每批 60 题，95% 区间应有约 95 批覆盖 0.3
    true_mean = 0.3
    covered = 0
    for s in range(100):
        rng = random.Random(s)
        sample = [1.0 if rng.random() < true_mean else 0.0 for _ in range(60)]
        _, lo, hi = bootstrap_ci(sample, iterations=1000)
        if lo <= true_mean <= hi:
            covered += 1
    assert covered >= 85


def test_interval_is_wide_for_few_questions_and_narrow_for_many():
    small = bootstrap_ci([1.0, 0.0] * 3, iterations=1000)
    large = bootstrap_ci([1.0, 0.0] * 150, iterations=1000)
    assert (small[2] - small[1]) > (large[2] - large[1])


def test_bootstrap_of_nothing_is_nan():
    assert all(math.isnan(x) for x in bootstrap_ci([], iterations=1000))


def test_bootstrap_rejects_fewer_than_the_required_resamples():
    with pytest.raises(ValueError, match="1000"):
        bootstrap_ci([1.0, 0.0], iterations=999)
    with pytest.raises(ValueError):
        compute_metrics([_pos()], iterations=10)


def test_resample_count_is_read_from_config_and_defaults_to_1000():
    shipped = load_pipeline_config(PROJECT_ROOT / "config" / "pipeline.yaml").eval
    iterations = bootstrap_iterations_for(shipped)
    assert iterations == shipped.bootstrap_iterations >= 1000
    assert len(bootstrap_means([1.0, 0.0, 1.0], iterations=iterations)) == iterations
    # 配置里改成别的值时，重采样次数跟着变
    other = EvalConfig(bootstrap_iterations=1200, judge_agreement_floor=None, max_false_answer_rate=None)
    assert len(bootstrap_means([1.0, 0.0, 1.0], iterations=bootstrap_iterations_for(other))) == 1200
    # 没有配置时的默认值是 1000
    assert bootstrap_iterations_for(None) == 1000


def test_ci_metric_takes_any_per_question_list_and_rejects_nan():
    # 忠实度就是这种输入：每题一个支持比例
    m = ci_metric("忠实度", [1.0, 0.5, 0.0, 1.0], iterations=1000)
    assert m.n == 4 and m.value == pytest.approx(0.625) and m.low <= m.value <= m.high
    with pytest.raises(ValueError, match="NaN"):
        ci_metric("忠实度", [1.0, float("nan")], iterations=1000)


def test_paired_difference_on_per_question_ratios_pairs_by_id_and_ignores_unmatched():
    a = {"q1": 1.0, "q2": 0.5, "q3": 1.0}
    b = {"q1": 0.5, "q2": 0.5, "q9": 0.0}
    m = paired_difference(a, b, name="忠实度差值", iterations=1000)
    assert m.n == 2 and m.value == pytest.approx(0.25)  # q1：+0.5，q2：0；q3 与 q9 没有配对


@pytest.mark.parametrize("metric", list(PER_QUESTION_METRICS))
def test_paired_difference_interval_contains_zero_when_both_configs_are_identical(metric):
    results = [_pos("p1"), _pos("p2", evidence=("没有",)), _neg("n1"), _neg("n2", answer="知识库中没有找到。")]
    m = compare_metric(results, results, metric, iterations=1000)
    assert m.value == 0 and m.low <= 0 <= m.high


def test_compare_metric_uses_only_questions_of_the_metric_type_and_pairs_by_id():
    # a 命中 3 道正例，b 命中 1 道。负例的答案差异不进入命中率的差值
    a = [_pos("p1"), _pos("p2"), _pos("p3"), _neg("n1", answer="BRK-1234A 1280 元 [C1]")]
    b = [_pos("p1"), _pos("p2", evidence=("没有",)), _pos("p3", evidence=("没有",)), _neg("n1")]
    m = compare_metric(a, b, "hit@5", iterations=1000)
    assert m.n == 3 and m.value == pytest.approx(2 / 3)


def test_per_question_values_rejects_duplicate_question_ids():
    with pytest.raises(ValueError, match="重复"):
        per_question_values([_pos("p1"), _pos("p1")], "hit@5")


def test_group_by_category():
    groups = group_by([_pos("a", category="sku_query"), _pos("b", category="pricing"), _pos("c", category="sku_query")], lambda r: r.category)
    assert {k: len(v) for k, v in groups.items()} == {"pricing": 1, "sku_query": 2}


# ---------------------------------------------------------------- 价格与索引一致
def test_catalog_reads_price_rows_from_index_text_and_keeps_every_amount_for_a_sku():
    catalog = _catalog()
    assert catalog.has("BRK1234A", 1280) and catalog.has("BRK1234A", 1180)  # 新旧两个价格都在目录里
    assert catalog.has("08006A", 60.99)  # Part Number 列与 $ 符号
    assert catalog.has("08006AKIT", 130) and not catalog.has("08006A", 130)  # 套件是另一个写法
    assert not catalog.has("BRK1234A", 1560) and not catalog.has("BRK9999", 1280)
    assert len(catalog) == 5  # BRK1234A、BRK1234C、SUS2201，以及 08006A、08006AKIT


@pytest.mark.parametrize("text,expected", [
    ("售价 $5,980 或 1,280 元", [5980.0, 1280.0]),
    ("约 5 万美元", [50000.0]),
    ("BRK-1234A 适用 2012-2016 款，生效日期 2025-03-01", []),  # 编码、年款与日期不是价格
    ("型号 EXH3305 元", []),  # 金额前紧邻字母的数字不算
])
def test_amounts_in_recognises_currency_forms_only(text, expected):
    assert sorted(amounts_in(text)) == sorted(expected)


def test_answer_price_that_matches_the_index_passes():
    check = check_prices("BRK-1234A 当前采用价 1280 元 [C1]，旧价 1180 元 [C1]。", [], _catalog(), REC)
    assert (check.linked, check.unlinked, check.failures) == (2, 0, [])


def test_answer_price_that_differs_from_the_index_is_a_failure():
    check = check_prices("BRK-1234C 售价 1280 元 [C1]。", [], _catalog(), REC)
    assert check.linked == 1 and len(check.failures) == 1 and "1,280" in check.failures[0]


def test_sku_missing_from_the_index_with_a_price_is_a_failure():
    check = check_prices("BRK-9999 售价 500 元。", [], _catalog(), REC)
    assert check.linked == 1 and len(check.failures) == 1


def test_price_in_a_sentence_without_a_sku_is_unlinked_not_failed():
    check = check_prices("化油器翻新约 300 美元 [C1]。", [], _catalog(), REC)
    assert (check.linked, check.unlinked, check.failures) == (0, 1, [])


def test_answer_that_names_the_base_code_of_a_kit_still_matches_the_kit_price():
    # 识别器只认到 080-06A，套件价格在目录的 08006AKIT 下面
    assert check_prices("080-06A-KIT 套件售价 $130.00 [C1]。", [], _catalog(), REC).failures == []
    assert check_prices("080-06A 套件售价 $999 [C1]。", [], _catalog(), REC).failures != []


def test_the_same_amount_repeated_in_one_sentence_is_reported_once():
    check = check_prices("BRK-1234C 售价 1280 元，合计 1280 元。", [], _catalog(), REC)
    assert check.linked == 2 and len(check.failures) == 1


def test_sentence_with_two_skus_passes_when_each_price_belongs_to_one_of_them():
    check = check_prices("BRK-1234A 与 BRK-1234C 分别为 1280 元和 980 元。", [], _catalog(), REC)
    assert (check.linked, check.failures) == (2, [])


def test_thousands_separator_and_full_width_sku_are_normalised():
    check = check_prices("ＳＵＳ－２２０１ 采用价 $5,980 [C1]。", [], _catalog(), REC)
    assert (check.linked, check.failures) == (1, [])


def test_evidence_price_rows_are_checked_against_the_index():
    matching = "表头：SKU；价格(元)\nSKU：BRK-1234C；价格(元)：980"
    wrong = "表头：SKU；价格(元)\nSKU：BRK-1234C；价格(元)：999"
    assert check_prices(None, [matching], _catalog(), REC).failures == []
    check = check_prices(None, [wrong], _catalog(), REC)
    assert check.linked == 1 and check.failures and "[C1]" in check.failures[0]


def test_price_failure_makes_the_question_fail_and_is_attributed_to_price():
    r = _pos(price_linked=1, price_failures=["答案里的价格不对"])
    assert r.failed() and attribute(r).primary == PRICE
    negative = _neg(price_linked=1, price_failures=["x"], answer="知识库中没有找到，但 BRK-1234A 1560 元")
    assert attribute(negative).primary == PRICE


def test_price_consistency_metric_counts_only_questions_with_checkable_prices():
    results = [
        _pos("a", price_linked=1),
        _pos("b", price_linked=1, price_failures=["x"]),
        _pos("c"),  # 没有可核对的价格，不计入
    ]
    m = compute_metrics(results, iterations=1000)["price_consistency"]
    assert m.n == 2 and m.value == pytest.approx(0.5)


def test_deterministic_checks_list_failed_citations_and_prices():
    results = [
        _pos("ok", price_linked=1),
        _pos("badcite", deleted_citations=[9]),
        _pos("badprice", price_linked=2, price_unlinked=1, price_failures=["不一致的价格"]),
    ]
    det = deterministic_checks(results)
    assert det["citation_valid"] == {"checked": 3, "passed": 2, "failed_ids": ["badcite"]}
    assert det["price_matches_catalog"]["checked"] == 2
    assert det["price_matches_catalog"]["passed"] == 1
    assert det["price_matches_catalog"]["failed"] == [{"id": "badprice", "items": ["不一致的价格"]}]
    assert det["price_matches_catalog"]["unlinked"] == 1


# ---------------------------------------------------------------- 归因（需求 13.18）
def _gold(parsed: str | None, chunks: Sequence[str] = ()) -> dict[str, GoldDocText]:
    """DOC 文档的黄金文字。chunks 是知识块文字，parsed 是解析后的全文，两者都会被标准化。"""
    return {DOC: GoldDocText(chunks=tuple(normalize(c) for c in chunks), parsed=None if parsed is None else normalize(parsed))}


def _miss(answer: str = "一个没有依据的结论 [C1]", **extra) -> QuestionResult:
    """正例，前 5 条证据里没有黄金引述，模型照常作答（没有拒答）。"""
    return _pos(evidence=("没有", "也没有"), answer=answer, **extra)


def test_retrieval_miss_when_the_quote_is_in_a_chunk_and_in_the_parsed_text():
    gold = _gold(parsed="前言 Fits 1958-9/75 结尾", chunks=("Fits 1958-9/75 结尾",))
    assert attribute(_miss(), gold) == Attribution(RETRIEVAL, ())


def test_parse_error_when_the_quote_is_missing_from_the_parsed_text():
    gold = _gold(parsed="完全不同的文字", chunks=("完全不同的文字",))
    assert attribute(_miss(), gold) == Attribution(PARSE_OR_CLEAN, (RETRIEVAL,))


def test_chunk_truncation_when_the_quote_is_in_the_parsed_text_but_no_single_chunk_has_it():
    gold = _gold(parsed="前半段 Fits 1958-9/75 后半段", chunks=("前半段 Fits 1958", "9/75 后半段"))
    assert attribute(_miss(), gold) == Attribution(CHUNKING, (RETRIEVAL,))


def test_without_gold_document_text_a_miss_is_retrieval_only():
    assert attribute(_miss()) == Attribution(RETRIEVAL, ())


def test_when_the_parsed_text_is_unavailable_the_chunks_stand_in_for_it():
    # 知识块是解析结果的子集：块里都没有引述，就视为解析或清洗错误
    assert attribute(_miss(), _gold(parsed=None, chunks=("无关",))).primary == PARSE_OR_CLEAN
    assert attribute(_miss(), _gold(parsed=None, chunks=("Fits 1958-9/75",))) == Attribution(RETRIEVAL, ())


def test_load_gold_docs_reparses_only_the_gold_documents_of_misses(tmp_path):
    (tmp_path / "fj_063_txt_front_axle.txt").write_text("前言\n引述 Fits 1958-9/75 结尾\n", encoding="utf-8")
    miss = _miss()
    missing_file = replace(miss, question_id="p9", gold_doc="fj_900")
    hit_elsewhere = replace(_pos("p_hit", sources=["fj_777_txt_a.txt", "fj_777_txt_a.txt"]), gold_doc="fj_777")
    docs = load_gold_docs(
        [miss, missing_file, hit_elsewhere],
        chunk_texts={DOC: ["无关"], "fj_900": ["无关"], "fj_777": ["无关"]},
        sources={DOC: "fj_063_txt_front_axle.txt"},
        corpus_dir=tmp_path,
    )
    assert set(docs) == {DOC, "fj_900"}  # 命中的题不需要重新解析
    assert docs["fj_900"].parsed is None and docs["fj_900"].parse_error
    assert normalize("Fits 1958-9/75") in docs[DOC].parsed
    assert attribute(miss, docs) == Attribution(CHUNKING, (RETRIEVAL,))
    assert attribute(missing_file, docs).primary == PARSE_OR_CLEAN


def test_sku_statuses_are_alias_errors_and_skip_retrieval():
    assert attribute(_pos(status="sku_not_found", evidence=(), answer="知识库中没有找到 SKU X。")) == Attribution(ALIAS_OR_SKU, (REFUSAL,))
    assert attribute(_pos(status="sku_ambiguous", evidence=(), answer="请选择具体的 SKU。")) == Attribution(ALIAS_OR_SKU, (REFUSAL,))


def test_unknown_vehicle_text_in_the_answer_is_an_alias_error():
    assert attribute(_miss(answer="未识别车型，无法回答 [C1]")) == Attribution(ALIAS_OR_SKU, (RETRIEVAL,))


def test_answer_error_when_the_evidence_has_the_quote_but_the_answer_refuses():
    assert attribute(_pos(answer="知识库中没有找到该信息。")) == Attribution(ANSWER, (REFUSAL,))


def test_price_failure_is_attributed_to_price_for_a_positive_and_a_negative():
    assert attribute(_pos(price_linked=1, price_failures=["x"])) == Attribution(PRICE, ())
    negative = _neg(price_linked=1, price_failures=["x"], answer="知识库中没有找到，但 BRK-1234A 1560 元")
    assert attribute(negative) == Attribution(PRICE, ())


def test_citation_error_when_a_citation_was_deleted_or_points_outside_the_evidence():
    assert attribute(_pos(answer="适配 [C2]", deleted_citations=[9])) == Attribution(CITATION, ())
    assert attribute(_pos(answer="适配 [C5]")) == Attribution(CITATION, ())


def test_refusal_error_when_a_negative_is_answered():
    assert attribute(_neg(answer="价格是 1280 元 [C1]")) == Attribution(REFUSAL, ())


def test_refused_positive_that_missed_retrieval_is_retrieval_with_refusal_as_secondary():
    assert attribute(_pos(evidence=("没有",), answer="知识库中没有找到。")) == Attribution(RETRIEVAL, (REFUSAL,))


def test_primary_category_is_the_earliest_in_the_pipeline_order():
    r = _pos(evidence=("没有",), answer="知识库中没有找到 [C9]", price_linked=1, price_failures=["x"])
    assert attribute(r) == Attribution(RETRIEVAL, (PRICE, CITATION, REFUSAL))


def test_system_failures_are_unclassified_not_retrieval_or_refusal():
    assert attribute(_pos(status="generation_failed", answer=None)) == Attribution(UNCLASSIFIED, ())
    assert attribute(_neg(status="retrieval_failed", answer=None)) == Attribution(UNCLASSIFIED, ())


def test_passing_questions_have_no_attribution():
    assert attribute(_pos()) == Attribution(None, ())
    assert attribute(_neg()) == Attribution(None, ())


def test_reranking_is_never_assigned_because_it_is_disabled():
    gold = _gold(parsed="Fits 1958-9/75", chunks=("Fits 1958-9/75",))
    cases = [
        _pos(evidence=("a", "b", "c", "d", "e", "包含 Fits 1958-9/75 的证据")),  # 第 6 条才命中，属于检索未召回
        _pos(evidence=("没有",), answer="没有依据 [C1]"),
        _neg(answer="价格 1280 元 [C1]"),
    ]
    for r in cases:
        a = attribute(r, gold)
        assert RERANK not in (a.primary, *a.secondary)


def test_summary_counts_each_category_by_primary_and_lists_secondary_ids():
    results = [
        _pos("a", evidence=("没有",), answer="没有依据 [C1]"),  # 检索未召回
        _pos("b", evidence=("没有",), answer="知识库中没有找到。"),  # 检索未召回，拒答为次要
        _pos("c", status="sku_not_found", evidence=(), answer="知识库中没有找到 SKU X。"),  # 别名，拒答为次要
        _pos("d", price_linked=1, price_failures=["x"]),  # 价格选错
        _pos("e"),  # 通过
        _neg("f", status="generation_failed", answer=None),  # 未分类
    ]
    attributions = {r.question_id: attribute(r) for r in results}
    summary = attribution_summary(results, attributions)
    rows = {row["category"]: row for row in summary["categories"]}
    assert summary["failed_total"] == 5
    assert rows[RETRIEVAL]["ids"] == ["a", "b"] and rows[RETRIEVAL]["share"] == pytest.approx(2 / 5)
    assert rows[ALIAS_OR_SKU]["ids"] == ["c"] and rows[PRICE]["ids"] == ["d"] and rows[UNCLASSIFIED]["ids"] == ["f"]
    assert rows[REFUSAL]["count"] == 0 and rows[REFUSAL]["secondary_ids"] == ["b", "c"]
    assert rows[RERANK]["share"] is None and rows[RERANK]["note"] == RERANK_NOTE
    assert all("e" not in row["ids"] for row in summary["categories"])


def test_key_fact_gaps_list_answered_hits_with_missing_facts_without_failing_them():
    gap = _pos("g", answer="价格 1280 元 [C2]", facts=("1280", "2025-03-01"))
    full = _pos("h", answer="价格 1280 元，生效日期 2025-03-01 [C2]", facts=("1280", "2025-03-01"))
    summary = attribution_summary([gap, full], {"g": attribute(gap), "h": attribute(full)})
    assert summary["key_fact_gaps"] == ["g"]
    assert attribute(gap).primary is None
