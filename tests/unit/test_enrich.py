"""知识块元数据补全（任务 20.1）的测试。重点是表格块各行口径不同的情况。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from autmod.ingest.chunk import KnowledgeChunk
from autmod.ingest.enrich import enrich_chunk, row_facts, table_rows
from autmod.ingest.sku_prefix import KnownSkuRecognizer

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECOGNIZER = KnownSkuRecognizer.from_file(PROJECT_ROOT / "config/sku_prefixes.yaml")


def _vehicle(sentence: str) -> bool:
    return "Defender" in sentence or "FJ40" in sentence


def _chunk(text: str, *, kind: str = "prose", segment_type: str = "prose") -> KnowledgeChunk:
    return KnowledgeChunk(chunk_id="d#0000", doc_id="d", source_name="t.csv", text=text, kind=kind, segment_type=segment_type)  # type: ignore[arg-type]


def _enrich(chunk: KnowledgeChunk) -> KnowledgeChunk:
    return enrich_chunk(chunk, sku_recognizer=RECOGNIZER, vehicle_check=_vehicle)


HEADER = "表头：SKU；价格(元)；报价口径；安装口径；生效日期\n"


def test_single_priced_row_gets_scope_and_date():
    chunk = _chunk(HEADER + "SKU：BRK-1234A；价格(元)：1280；报价口径：含税；安装口径：仅配件；生效日期：2025-03-01", kind="table_group", segment_type="table_row")
    out = _enrich(chunk)
    assert out.sku_codes == ("BRK1234A",)
    assert out.price_scope == "tax_included"
    assert out.install_scope == "parts_only"
    assert out.effective_date == "2025-03-01"
    assert out.unversioned is False


def test_mixed_tax_scope_rows_leave_block_scope_unspecified():
    """同一块里既有含税又有不含税的行：块级口径不能取其中一种。"""
    rows = (
        "SKU：BRK-1234A；价格(元)：1280；报价口径：含税；生效日期：2025-03-01\n"
        "SKU：SUS-2201；价格(元)：5980；报价口径：不含税；生效日期：2025-03-01"
    )
    out = _enrich(_chunk(HEADER + rows, kind="table_group", segment_type="table_row"))
    assert out.price_scope == "unspecified"
    assert out.effective_date == "2025-03-01"  # 日期一致，仍可写入
    assert set(out.sku_codes) == {"BRK1234A", "SUS2201"}


def test_different_dates_are_not_version_unknown():
    """各行日期不同：块级日期留空，但每行都有日期，不能标成“版本未知”。"""
    rows = (
        "SKU：BRK-1234A；价格(元)：1280；报价口径：含税；生效日期：2025-03-01\n"
        "SKU：BRK-1234A；价格(元)：1180；报价口径：含税；生效日期：2024-06-01"
    )
    out = _enrich(_chunk(HEADER + rows, kind="table_group", segment_type="table_row"))
    assert out.effective_date is None
    assert out.unversioned is False


def test_rows_without_any_date_are_version_unknown():
    out = _enrich(_chunk(HEADER + "SKU：BRK-1234A；价格(元)：1280；报价口径：含税", kind="table_group", segment_type="table_row"))
    assert out.effective_date is None
    assert out.unversioned is True


def test_unpriced_text_never_gets_price_scope():
    out = _enrich(_chunk("卡钳固定螺栓扭矩为 85 N·m，含安装说明。含税与否不适用。"))
    assert out.price_scope == "unspecified"
    assert out.install_scope == "unspecified"


def test_sku_variants_normalize_to_one_code():
    for text in ("BRK-1234A", "brk 1234a", "BRK1234A"):
        assert _enrich(_chunk(f"{text} 前刹车片")).sku_codes == ("BRK1234A",)


def test_vehicle_model_codes_are_not_skus():
    assert _enrich(_chunk("GT86 的离合器片，FJ40 的轮毂")).sku_codes == ()


def test_year_range_needs_vehicle_name_in_the_sentence():
    with_vehicle = _enrich(_chunk("Defender 90 适用 2012-2016 年。"))
    without_vehicle = _enrich(_chunk("本店营业时间 2012-2016 年。"))
    assert with_vehicle.model_years == ({"start": 2012, "end": 2016},)
    assert without_vehicle.model_years == ()


def test_row_facts_reads_each_row_independently():
    rows = table_rows(
        HEADER
        + "SKU：BRK-1234A；价格(元)：1280；报价口径：含税；生效日期：2025-03-01\n"
        + "SKU：SUS-2201；价格(元)：5980；报价口径：不含税；生效日期：2025-01-15"
    )
    facts = [row_facts(r, segment_type="table_row", sku_recognizer=RECOGNIZER, vehicle_check=_vehicle) for r in rows]
    assert [f.price_scope for f in facts] == ["tax_included", "tax_excluded"]
    assert [f.effective_date for f in facts] == ["2025-03-01", "2025-01-15"]


def test_table_rows_drops_header_line():
    assert table_rows(HEADER + "a\nb") == ["a", "b"]


def test_enrich_does_not_mutate_the_input_chunk():
    chunk = _chunk("BRK-1234A")
    _enrich(chunk)
    assert chunk.sku_codes == ()
