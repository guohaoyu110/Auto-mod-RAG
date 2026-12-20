"""切分边界优先级的示例测试（任务 4.6，需求 4.7）。

顺序为：章节 > 编号步骤 > 表格行 > 段落 > 字数兜底。样例是一份 Markdown 文档，由真实的 parse_source
解析，然后依次经过清洗、原子切分、表格分组和正文切块。参数为测试固定值：
target_chars=450、overlap_chars=60、max_chars=900、table_rows_per_chunk=8（max_chars 取调整前的上限，
使"超长句"等样例的边界成立；不读取 pipeline.yaml）。

样例中的每个章节只含一种结构，便于逐项断言：
- 刹车片更换：段落内含编号步骤和一条警告，之后是 10 行表格。
- 普通段落：三个约 200 字符的段落。
- 长段落：多个完整句子，总长超过 max_chars。
- 超长句：一个超过 max_chars 的句子，前面有一个短句。
- 整段保留：一个 850 字符、没有句末标点的段落，不超过 max_chars，因此整段保留。
- 保养：一段短文字，用于检查章节边界即使长度允许也不会与前一章节合并。
"""

from __future__ import annotations

from pathlib import Path

from autmod.category import load_category_rules
from autmod.ingest.chunk import KnowledgeChunk, chunk_units, group_table_rows, split_atomic_units
from autmod.ingest.clean import remove_repeated_lines
from autmod.ingest.parse_source import parse_source

ROOT = Path(__file__).resolve().parents[2]
TARGET, OVERLAP, MAX, ROWS = 450, 60, 900, 8

LONG_SENTENCE = "这是一条检查规则，内容用于测试句末切分。"  # 20 字符，以句号结束
TABLE_ROWS = "\n".join(f"| BRK-{1000 + i} | {880 + i} |" for i in range(10))

SAMPLE_MD = f"""# 安装指南

## 刹车片更换

这是刹车片磨损的检查标准，磨损到限即需更换。
1. 松开车轮螺母，先不要完全拆下。
2. 用千斤顶顶起车辆，并放好支架。
注意：支架必须放在承重点上。
3. 拆下卡钳螺栓，把卡钳挂在悬挂上。

| 型号 | 价格 |
|---|---|
{TABLE_ROWS}

## 普通段落

{"甲" * 199 + "。"}

{"辛" * 199 + "。"}

{"壬" * 199 + "。"}

## 长段落

{LONG_SENTENCE * 80}

## 超长句

短句甲。{"乙" * 1200}。短句丙。

## 整段保留

{"庚" * 850 + "。"}

## 保养

保养周期为每五千公里检查一次。
"""


def _chunks(tmp_path: Path) -> list[KnowledgeChunk]:
    path = tmp_path / "priority_sample.md"
    path.write_text(SAMPLE_MD, encoding="utf-8")
    parsed = parse_source(path)
    kept, _ = remove_repeated_lines(list(parsed.segments))
    units = group_table_rows(split_atomic_units(kept), rows_per_chunk=ROWS)
    return chunk_units(units, target_chars=TARGET, overlap_chars=OVERLAP, max_chars=MAX)


def _in_section(chunks: list[KnowledgeChunk], heading: str) -> list[KnowledgeChunk]:
    return [c for c in chunks if c.heading_path and c.heading_path[-1] == heading]


def test_chapter_boundary_is_never_crossed(tmp_path: Path) -> None:
    chunks = _chunks(tmp_path)

    # 每个知识块只属于一个章节，并且它的文字只包含该章节的内容。
    markers = {
        "刹车片更换": "刹车片磨损",
        "普通段落": "甲甲甲",
        "长段落": "测试句末切分",
        "超长句": "短句甲",
        "整段保留": "庚庚庚",
        "保养": "保养周期",
    }
    for chunk in chunks:
        assert len(chunk.heading_path) == 2, chunk.heading_path
        owner = chunk.heading_path[-1]
        for other, marker in markers.items():
            if other != owner and marker in chunk.text:
                raise AssertionError(f"{owner} 的知识块包含 {other} 的文字")

    # 保养章节很短，若只看字数，它本可以与整段保留的块合并，但章节边界必须阻止合并。
    maintenance = _in_section(chunks, "保养")
    assert len(maintenance) == 1
    assert maintenance[0].text == "保养周期为每五千公里检查一次。"
    assert all("庚" not in c.text for c in maintenance)


def test_numbered_step_inside_paragraph_is_never_cut(tmp_path: Path) -> None:
    chunks = _chunks(tmp_path)
    section = _in_section(chunks, "刹车片更换")

    # 第一个知识块是编号步骤之前的段落，它不包含任何步骤文字。
    assert section[0].kind == "prose"
    assert section[0].text == "这是刹车片磨损的检查标准，磨损到限即需更换。"

    # 三个连续步骤合并为一块（设计第 4 步，总长远低于 target_chars）。
    # 警告附着在步骤 2 上，并放在步骤文字之前（需求 8.7），因此位于步骤 1 与步骤 2 之间。
    step_texts = [c.text for c in section if c.kind == "step"]
    assert step_texts == [
        "1. 松开车轮螺母，先不要完全拆下。\n注意：支架必须放在承重点上。\n2. 用千斤顶顶起车辆，并放好支架。\n3. 拆下卡钳螺栓，把卡钳挂在悬挂上。",
    ]

    # 步骤的文字只出现在一个知识块中，没有被切开。
    for step in ("1. 松开车轮螺母", "2. 用千斤顶顶起车辆", "3. 拆下卡钳螺栓"):
        assert sum(step in c.text for c in chunks) == 1


def test_table_rows_are_split_only_between_groups(tmp_path: Path) -> None:
    chunks = _chunks(tmp_path)
    groups = [c for c in _in_section(chunks, "刹车片更换") if c.kind == "table_group"]

    # 10 行按每组 8 行切成 8 行和 2 行两组，切分只发生在组与组之间。
    assert [len(g.text.splitlines()) for g in groups] == [1 + 8, 1 + 2]
    for group in groups:
        assert group.text.splitlines()[0] == "表头：型号；价格"

    row_lines = [line for g in groups for line in g.text.splitlines()[1:]]
    assert row_lines == [f"型号：BRK-{1000 + i}；价格：{880 + i}" for i in range(10)]

    # 表格组中没有段落文字，段落也没有混入表格组。
    assert all("磨损" not in g.text and "甲" not in g.text for g in groups)


def test_short_paragraphs_break_only_at_paragraph_boundaries(tmp_path: Path) -> None:
    chunks = _chunks(tmp_path)
    prose = [c for c in _in_section(chunks, "普通段落") if c.kind == "prose"]

    # 前两段合计 401 字符，不超过 target_chars，因此同一块；第三段使总长超过目标，另起一块。
    first = "甲" * 199 + "。\n" + "辛" * 199 + "。"
    assert prose[0].text == first
    assert len(prose) == 2

    # 每个段落都完整出现在某个知识块中，没有在段落中间切开。
    for paragraph in ("甲" * 199 + "。", "辛" * 199 + "。", "壬" * 199 + "。"):
        assert any(paragraph in c.text for c in prose), paragraph


def test_paragraph_above_max_is_cut_only_at_sentence_ends(tmp_path: Path) -> None:
    chunks = _chunks(tmp_path)
    pieces = [c for c in _in_section(chunks, "长段落") if c.kind == "prose"]

    assert len(pieces) >= 2
    for piece in pieces:
        assert len(piece.text) <= MAX
        # 切分在句末进行，每个句子长度相同，因此每块的长度都是句子长度的整数倍，并以句号结尾。
        assert len(piece.text) % len(LONG_SENTENCE) == 0
        assert piece.text.endswith("。")


def test_hard_cut_applies_only_to_a_sentence_still_over_max(tmp_path: Path) -> None:
    chunks = _chunks(tmp_path)
    pieces = [c for c in _in_section(chunks, "超长句") if c.kind == "prose"]

    assert all(len(c.text) <= MAX for c in pieces)
    # 短句甲与短句丙都能在句末切分中保持完整，不应被字符硬切切开。
    assert any("短句甲。" in c.text for c in pieces)
    assert any("短句丙。" in c.text for c in pieces)
    # 超过 max_chars 的句子只能在句子内部切开，因此切分点只能落在句号或超长句内部的"乙"之后。
    for piece in pieces[:-1]:
        assert piece.text[-1] in "。乙"
    # 字符硬切确实发生了：至少有一个知识块在超长句中间结束。
    assert any(c.text.endswith("乙") for c in pieces)


def test_paragraph_within_max_is_kept_whole_even_above_target(tmp_path: Path) -> None:
    chunks = _chunks(tmp_path)
    pieces = [c for c in _in_section(chunks, "整段保留") if c.kind == "prose"]

    # 851 字符超过 target_chars，但未超过 max_chars，因此不进入句末切分，整段保留为一个知识块。
    assert [c.text for c in pieces] == ["庚" * 850 + "。"]
