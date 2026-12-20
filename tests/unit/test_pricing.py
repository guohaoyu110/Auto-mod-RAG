"""价格选择与冲突项（任务 9.1，需求 8.4、8.5）的测试。"""

from __future__ import annotations

from pathlib import Path

from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.query.pricing import (
    PriceRow,
    decide_prices,
    extract_price_rows,
    format_price_block,
    parse_amount,
    sku_from_columns,
)

ROOT = Path(__file__).resolve().parents[2]
REC = KnownSkuRecognizer.from_file(ROOT / "config/sku_prefixes.yaml")
HEADER = "表头：SKU；商品名称；价格(元)；报价口径；安装口径；生效日期；备注\n"


def _rows(*lines: str, cid: int = 1) -> list[PriceRow]:
    return extract_price_rows([(cid, HEADER + "\n".join(lines))], sku_recognizer=REC)


def _line(sku, price, scope="含税", install="仅配件", date="2025-03-01", note=""):
    return f"SKU：{sku}；商品名称：x；价格(元)：{price}；报价口径：{scope}；安装口径：{install}；生效日期：{date}；备注：{note}"


def test_newest_effective_date_wins_and_the_older_price_is_a_conflict():
    decisions = decide_prices(_rows(_line("BRK-1234A", 1280, date="2025-03-01"), _line("BRK-1234A", 1180, date="2024-06-01")))
    assert len(decisions) == 1
    d = decisions[0]
    assert d.adopted.amount == 1280 and d.adopted.effective_date == "2025-03-01"
    assert [c.amount for c in d.conflicts] == [1180]


def test_order_of_rows_does_not_change_the_choice():
    a = decide_prices(_rows(_line("BRK-1234A", 1180, date="2024-06-01"), _line("BRK-1234A", 1280, date="2025-03-01")))
    assert a[0].adopted.amount == 1280


def test_same_amount_repeated_is_not_a_conflict():
    d = decide_prices(_rows(_line("BRK-1234A", 1280), _line("BRK-1234A", 1280, date="2024-01-01")))[0]
    assert d.adopted is not None and d.conflicts == []


def test_different_scopes_are_separate_groups_not_conflicts():
    decisions = decide_prices(_rows(_line("SUS-2201", 5980, scope="不含税"), _line("SUS-2201", 6760, scope="含税")))
    assert len(decisions) == 2
    assert all(d.conflicts == [] for d in decisions)


def test_two_prices_without_any_date_cannot_be_ordered():
    d = decide_prices(_rows(_line("BRK-1234A", 1280, date=""), _line("BRK-1234A", 1180, date="")))[0]
    assert d.adopted is None and d.undecidable
    assert sorted(c.amount for c in d.conflicts) == [1180, 1280]


def test_same_day_different_prices_cannot_be_ordered():
    d = decide_prices(_rows(_line("BRK-1234A", 1280), _line("BRK-1234A", 1180)))[0]
    assert d.adopted is None and d.undecidable


def test_dated_price_beats_undated_one():
    d = decide_prices(_rows(_line("BRK-1234A", 1280, date="2025-03-01"), _line("BRK-1234A", 1180, date="")))[0]
    assert d.adopted.amount == 1280
    assert [c.amount for c in d.conflicts] == [1180]


def test_part_number_suffixes_are_different_products_not_conflicts():
    """真实零件表：080-06A、080-06A-U（二手）、080-06A-KIT（套件）是三个商品。"""
    header = "表头：Part Number；Description；Price\n"
    text = header + "\n".join(
        [
            "Part Number：080-06A；Description：Front axle hub flange；Price：$60.99",
            "Part Number：080-06A-U；Description：USED Front axle hub flange；Price：$35.00",
            "Part Number：080-06A-KIT；Description：Full time 4 wheel drive kit；Price：$130.00",
        ]
    )
    decisions = decide_prices(extract_price_rows([(1, text)], sku_recognizer=REC))
    assert len(decisions) == 3
    assert all(d.conflicts == [] for d in decisions)


def test_sku_mentioned_in_the_note_column_is_not_the_rows_sku():
    row = _line("SVC-INST01", 300, install="含安装", note="与 BRK-1234A 一起购买时按 1580 元含安装报价")
    assert sku_from_columns(row) == "SVCINST01"
    rows = _rows(row, _line("BRK-1234A", 1280))
    assert {r.sku for r in rows} == {"SVCINST01", "BRK1234A"}
    assert all(not d.conflicts for d in decide_prices(rows))


def test_note_text_does_not_leak_into_the_rows_scope():
    """备注里写“含安装”，不能让这一行的安装口径变成含安装。"""
    rows = _rows(_line("BRK-1234A", 1280, install="仅配件", note="与 SVC-INST01 一起购买按 1580 元含安装报价"))
    assert rows[0].install_scope == "仅配件"


def test_row_without_sku_column_or_price_is_ignored():
    text = "表头：车型；说明\n车型：D90；说明：无价格"
    assert extract_price_rows([(1, text)], sku_recognizer=REC) == []
    assert sku_from_columns("车型：D90；价格：100") is None


def test_amount_and_currency_parsing():
    assert parse_amount("价格(元)：1,280；报价口径：含税") == (1280.0, "元")
    assert parse_amount("Price：$9.26") == (9.26, "$")
    assert parse_amount("没有价格列") is None


def test_price_block_lists_adopted_price_and_conflicts_with_citations():
    block = format_price_block(decide_prices(_rows(_line("BRK-1234A", 1280, date="2025-03-01"), _line("BRK-1234A", 1180, date="2024-06-01"), cid=2)))
    assert "BRK-1234A：采用价 1,280 元" in block
    assert "BRK1234A" not in block  # 显示的是原文写法，不是标准化编码
    # 两个口径各用自己的标签，值不能串位：税务口径是含税，安装口径是仅配件
    assert "税务口径（含税或不含税）：含税" in block
    assert "安装口径（含安装或仅配件）：仅配件" in block
    assert "2025-03-01" in block and "[C2]" in block
    assert "冲突项：1,180 元" in block and "2024-06-01" in block


def test_price_block_for_undecidable_group_does_not_pick_one():
    block = format_price_block(decide_prices(_rows(_line("BRK-1234A", 1280, date=""), _line("BRK-1234A", 1180, date=""))))
    assert "采用价" not in block
    assert "无法按生效日期判断" in block


def test_price_block_is_empty_when_there_are_no_price_rows():
    assert format_price_block([]) == ""


def test_price_block_shows_raw_sku_spelling_from_the_sku_column():
    """真实零件表写法 080-60A：价格块显示原文，不显示标准化的 08060A。"""
    header = "表头：Part Number；Description；Price\n"
    text = header + "Part Number: 080-60A；Description: OEM Wheel stud；Price: $9.2"
    block = format_price_block(decide_prices(extract_price_rows([(3, text)], sku_recognizer=REC)))
    assert "080-60A：采用价 $9.2" in block
    assert "08060A" not in block
    assert "出处 [C3]" in block


def test_grouping_uses_normalized_sku_but_block_shows_each_spelling_of_the_adopted_row():
    """080-60A 与 08060A 是同一编码的两种写法：合并成一组比较金额；显示采用价那一行的写法。"""
    header = "表头：Part Number；Description；Price\n"
    text = header + "\n".join(
        [
            "Part Number: 080-60A；Description: x；Price: $9.2；生效日期：2025-03-01",
            "Part Number: 08060A；Description: x；Price: $8.5；生效日期：2024-01-01",
        ]
    )
    decisions = decide_prices(extract_price_rows([(1, text)], sku_recognizer=REC))
    assert len(decisions) == 1
    block = format_price_block(decisions)
    assert "080-60A：采用价 $9.2" in block
    assert "冲突项：$8.5" in block
