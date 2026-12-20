"""知识类别判定纳入标题路径的单元测试（任务 4.5）。

判定文本由 category_judging_text 给出：heading_path 的各级标题加上知识块文字，标题与正文之间用换行分隔。
XLSX 的 heading_path 是工作表名，不参与判定。类别规则使用 config/category_rules.yaml，规则本身未改动。
"""

from __future__ import annotations

from pathlib import Path

from autmod.category import UNCATEGORIZED, classify_category, load_category_rules
from autmod.ingest.chunk import KnowledgeChunk, annotate_categories, category_judging_text

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RULES = load_category_rules(PROJECT_ROOT / "config" / "category_rules.yaml")


def _chunk(
    text: str,
    *,
    heading_path: tuple[str, ...] = (),
    source_name: str = "guide.docx",
    kind: str = "prose",
) -> KnowledgeChunk:
    return KnowledgeChunk(
        doc_id="d1",
        source_name=source_name,
        heading_path=heading_path,
        section_index=0,
        kind=kind,  # type: ignore[arg-type]
        text=text,
        locations=("p1",),
        segment_ids=("d1:0",),
    )


def _category(chunk: KnowledgeChunk) -> str:
    return annotate_categories([chunk], RULES)[0].knowledge_category


def test_heading_keyword_classifies_body_without_keywords() -> None:
    # 正文“将旧件取下，换上新件。”没有任何关键词，只有标题“安装指南”命中安装指导。
    chunk = _chunk("将旧件取下，换上新件。", heading_path=("安装指南",))

    assert _category(chunk) == "安装指导"


def test_heading_at_any_level_counts() -> None:
    chunk = _chunk("将旧件取下，换上新件。", heading_path=("刹车系统", "前轮刹车", "安装指南"))

    assert _category(chunk) == "安装指导"


def test_no_keyword_in_heading_or_body_stays_uncategorized() -> None:
    chunk = _chunk("这里是一段普通的介绍。", heading_path=("第一章", "概述"))

    assert _category(chunk) == UNCATEGORIZED


def test_tie_between_heading_and_body_follows_config_order() -> None:
    # 标题命中报价规则，正文命中安装指导，各 1 个。报价规则在配置中靠前，与标题和正文的位置无关。
    assert _category(_chunk("需要安装", heading_path=("报价说明",))) == "报价规则"
    assert _category(_chunk("报价与说明", heading_path=("安装说明",))) == "报价规则"


def test_heading_adds_distinct_keywords_to_the_score() -> None:
    # 得分按不同关键词计。正文和标题都只含“安装”一词，得分仍是 1；标题“安装步骤”另含“步骤”，
    # 安装指导的得分变为 2，超过正文“报价”命中的报价规则（1）。
    chunk = _chunk("需要安装，报价另议。", heading_path=("安装步骤",))

    assert _category(chunk) == "安装指导"
    assert _category(_chunk("需要安装，报价另议。", heading_path=("安装说明",))) == "报价规则"


def test_empty_heading_path_behaves_as_before() -> None:
    texts = ["适配车型：2019款可以装", "先拆卸轮胎再安装", "今天天气不错", "报价：含税 1200 元"]
    for text in texts:
        chunk = _chunk(text)
        assert category_judging_text(chunk) == text
        assert _category(chunk) == classify_category(text, RULES)


def test_heading_and_body_are_separated_so_keywords_do_not_join() -> None:
    # 标题“安”与正文“装指导”拼接后不得形成关键词“安装”；两者之间以换行分隔。
    assert category_judging_text(_chunk("装指导", heading_path=("一级", "二级"))) == "一级\n二级\n装指导"
    assert _category(_chunk("装指导", heading_path=("安",))) == UNCATEGORIZED


def test_xlsx_sheet_name_is_not_judged() -> None:
    # 工作表名“零件价格”含“价格”（报价规则）。表格行的 Part Number 与 Price 各命中一次，
    # 同分时按配置顺序 SKU 查询胜出。工作表名不参与判定，结果不变。
    text = "表头：Part Number；Price\nPart Number: 080-60A；Price: $9.26"

    assert category_judging_text(_chunk(text, heading_path=("零件价格",), source_name="parts.xlsx", kind="table_group")) == text
    assert _category(_chunk(text, heading_path=("零件价格",), source_name="parts.xlsx", kind="table_group")) == "SKU 查询"


def test_same_heading_is_judged_for_non_xlsx_sources() -> None:
    # 同样的标题在 .docx 中是章节标题，照常参与判定：“价格”使报价规则得 2 分，超过 SKU 查询的 1 分。
    text = "表头：Part Number；Price\nPart Number: 080-60A；Price: $9.26"

    assert _category(_chunk(text, heading_path=("零件价格",), source_name="parts.docx", kind="table_group")) == "报价规则"
