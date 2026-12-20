"""端到端示例测试：Markdown 样例经过完整的离线切块流程（任务 4.6，需求 4.1 至 4.8）。

流程：parse_source（真实解析器）→ remove_repeated_lines（清洗）→ split_atomic_units（章节与步骤）
→ group_table_rows（表格分组）→ chunk_units（正文切块）→ annotate_categories（知识类别）
→ build_chunking_report（切块报告）。参数为测试固定值（max_chars=900，即调整前的上限），
以便让样例中的超长步骤与整段保留等边界成立；不读取 pipeline.yaml。

期望值由切块规则推算：
- 刹车片更换：段落 1 块；步骤 1、步骤 2（附警告）、步骤 3 连续，合并为 1 块（设计第 4 步，总长远低于 450）；
  10 行表格按每组 8 行分为 2 块。
- 超长步骤：步骤 4 超过 max_chars，整体保留并标记 oversize，共 1 块。
- 普通段落：两段短文字合并为 1 块。
- 长段落：80 个 20 字符的句子共 1600 字符。目标 450、重叠 60，按句子切分，得到 5 块。
合计 11 块：正文 7、步骤 2、表格组 2；oversize 1 块。
"""

from __future__ import annotations

import json
from pathlib import Path

from autmod.category import load_category_rules
from autmod.ingest.chunk import annotate_categories, chunk_units, group_table_rows, split_atomic_units
from autmod.ingest.chunk_report import build_chunking_report
from autmod.ingest.clean import remove_repeated_lines
from autmod.ingest.parse_source import parse_source

ROOT = Path(__file__).resolve().parents[2]
TARGET, OVERLAP, MAX, ROWS = 450, 60, 900, 8

LONG_SENTENCE = "这是一条检查规则，内容用于测试句末切分。"  # 20 字符
OVERSIZE_STEP_BODY = "连同螺栓一起拆下，检查磨损与锈蚀。" * 60  # 16 字符 × 60 = 960，超过 max_chars 900

TABLE_ROWS = "\n".join(f"| BRK-{1000 + i} | {880 + i} |" for i in range(10))

SAMPLE_MD = f"""# 安装指南

## 刹车片更换

拆装前先断开蓄电池负极。
1. 松开车轮螺母。
2. 用千斤顶顶起车辆。
注意：支架必须放在承重点上。
3. 拆下卡钳螺栓。

| 型号 | 价格 |
|---|---|
{TABLE_ROWS}

## 超长步骤

4. {OVERSIZE_STEP_BODY}

## 普通段落

第一段说明内容较短。

第二段说明内容也较短。

## 长段落

{LONG_SENTENCE * 80}
"""


def _run_pipeline(tmp_path: Path) -> tuple[list, dict]:
    path = tmp_path / "install_guide.md"
    path.write_text(SAMPLE_MD, encoding="utf-8")

    parsed = parse_source(path)
    kept, _ = remove_repeated_lines(list(parsed.segments))
    units = group_table_rows(split_atomic_units(kept), rows_per_chunk=ROWS)
    chunks = chunk_units(units, target_chars=TARGET, overlap_chars=OVERLAP, max_chars=MAX)
    rules = load_category_rules(ROOT / "config" / "category_rules.yaml")
    chunks = annotate_categories(chunks, rules)

    report = build_chunking_report(
        chunks,
        target_chars=TARGET,
        overlap_chars=OVERLAP,
        max_chars=MAX,
        table_rows_per_chunk=ROWS,
        source_documents=[(parsed.doc_id, parsed.source_name)],
    )
    return chunks, report


def test_markdown_sample_produces_expected_chunk_counts_and_kinds(tmp_path: Path) -> None:
    chunks, report = _run_pipeline(tmp_path)

    assert len(chunks) == 11
    assert report["totals"]["chunk_count"] == 11
    assert report["totals"]["document_count"] == 1
    assert report["by_kind"] == {"prose": 7, "step": 2, "table_group": 2}

    kinds_by_section = [(c.heading_path[-1], c.kind) for c in chunks]
    assert kinds_by_section == [
        ("刹车片更换", "prose"),
        ("刹车片更换", "step"),
        ("刹车片更换", "table_group"),
        ("刹车片更换", "table_group"),
        ("超长步骤", "step"),
        ("普通段落", "prose"),
        ("长段落", "prose"),
        ("长段落", "prose"),
        ("长段落", "prose"),
        ("长段落", "prose"),
        ("长段落", "prose"),
    ]


def test_steps_and_table_groups_are_whole_and_warning_precedes_step(tmp_path: Path) -> None:
    chunks, _ = _run_pipeline(tmp_path)
    steps = [c.text for c in chunks if c.kind == "step"]

    # 连续的三个步骤合并为一块（设计第 4 步）；警告位于步骤 2 文字之前，步骤本身不拆分。
    assert steps[0] == (
        "1. 松开车轮螺母。\n注意：支架必须放在承重点上。\n2. 用千斤顶顶起车辆。\n3. 拆下卡钳螺栓。"
    )
    # 超长步骤单独成块。
    assert steps[1] == "4. " + OVERSIZE_STEP_BODY
    assert len(steps) == 2

    groups = [c.text.splitlines() for c in chunks if c.kind == "table_group"]
    assert [len(lines) for lines in groups] == [1 + 8, 1 + 2]
    assert all(lines[0] == "表头：型号；价格" for lines in groups)


def test_oversize_step_is_kept_whole_and_flagged_in_report(tmp_path: Path) -> None:
    chunks, report = _run_pipeline(tmp_path)

    oversize_chunks = [c for c in chunks if c.oversize]
    assert len(oversize_chunks) == 1
    (step,) = oversize_chunks
    assert step.kind == "step"
    assert step.text == "4. " + OVERSIZE_STEP_BODY
    assert len(step.text) > MAX

    assert report["totals"]["oversize_count"] == 1
    (entry,) = report["oversize"]
    assert entry["chunk_id"] == step.chunk_id
    assert entry["kind"] == "step"
    assert entry["char_length"] == len(step.text)
    assert entry["heading_path"] == ["安装指南", "超长步骤"]


def test_long_section_is_cut_at_sentence_ends_within_max(tmp_path: Path) -> None:
    chunks, _ = _run_pipeline(tmp_path)
    pieces = [c for c in chunks if c.heading_path[-1] == "长段落"]

    assert len(pieces) == 5
    assert all(len(c.text) <= MAX for c in pieces)
    assert all(len(c.text) % len(LONG_SENTENCE) == 0 for c in pieces)
    assert all(c.text.endswith("。") for c in pieces)
    # 切分点为 0、380、760、1140、1520：相邻块重叠 60 字符，最后一块 80 字符。
    assert [len(c.text) for c in pieces] == [440, 440, 440, 440, 80]
    assert all(
        pieces[i].text[-OVERLAP:] == pieces[i + 1].text[:OVERLAP] for i in range(len(pieces) - 1)
    )


def test_report_counts_match_chunks_and_are_json_serializable(tmp_path: Path) -> None:
    chunks, report = _run_pipeline(tmp_path)

    assert report["params"] == {
        "target_chars": TARGET,
        "overlap_chars": OVERLAP,
        "max_chars": MAX,
        "table_rows_per_chunk": ROWS,
    }
    assert sum(entry["chunk_count"] for entry in report["by_category"].values()) == len(chunks)
    assert report["by_category"]["报价规则"]["chunk_count"] == 2
    assert report["by_document"][chunks[0].doc_id]["chunk_count"] == 11
    assert json.loads(json.dumps(report)) == report
