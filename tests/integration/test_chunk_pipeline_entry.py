"""切块固定顺序入口 build_chunks 的端到端测试（任务 4.2，供任务 5.4 调用）。

样例是一份 Markdown 文档，经 parse_source（真实解析器）与 remove_repeated_lines 清洗后交给 build_chunks。
切块参数读取项目的 config/pipeline.yaml，知识类别读取 config/category_rules.yaml。
本文件不写索引（那是 5.4 的工作）。

覆盖内容：
- 编号步骤、Important 警告、表格组和段落都出现在输出中，顺序与文档一致；
- 警告附着在前一个步骤上，并放在步骤文字之前；
- 错误顺序（先标准化再切块）会丢失步骤与警告，测试证明这一点；
- 输入校验：同一序列混入多个 doc_id、或两个序列使用同一 doc_id 时报错。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from autmod.category import load_category_rules
from autmod.config import load_config
from autmod.ingest.chunk import chunk_units, group_table_rows, split_atomic_units
from autmod.ingest.chunk_pipeline import build_chunks
from autmod.ingest.clean import remove_repeated_lines
from autmod.ingest.normalize import normalize_segment
from autmod.ingest.parse_source import parse_source
from autmod.ingest.segment import Segment

REPO_ROOT = Path(__file__).resolve().parents[2]

SAMPLE_MD = """\
## 刹车片更换

1. 松开车轮螺母。
2. 用千斤顶顶起车辆。
Important: Support the vehicle on jack stands before going under it.
3. 拆下卡钳螺栓。

段落说明：更换前检查刹车盘厚度，低于最小值须更换。

| 型号 | 价格 |
| --- | --- |
| BRK-1234A | 1280 |
| BRK-1234B | 1380 |
"""


def _cleaned_segments(tmp_path: Path, doc_id: str = "brake") -> list[Segment]:
    path = tmp_path / f"{doc_id}.md"
    path.write_text(SAMPLE_MD, encoding="utf-8")
    parsed = parse_source(path, doc_id=doc_id)
    kept, _ = remove_repeated_lines(list(parsed.segments))
    return kept


@pytest.fixture(scope="module")
def project():
    return load_config(REPO_ROOT / "config"), load_category_rules(REPO_ROOT / "config" / "category_rules.yaml")


def test_build_chunks_emits_steps_warning_table_and_prose_in_document_order(tmp_path: Path, project) -> None:
    config, rules = project
    chunks = build_chunks([_cleaned_segments(tmp_path)], chunking=config.pipeline.chunking, category_rules=rules)

    # 三个连续步骤合并为一块（设计第 4 步）；警告位于步骤 2 文字之前。
    assert [c.kind for c in chunks] == ["step", "prose", "table_group"]
    assert chunks[0].text == (
        "1. 松开车轮螺母。\n"
        "Important: Support the vehicle on jack stands before going under it.\n"
        "2. 用千斤顶顶起车辆。\n"
        "3. 拆下卡钳螺栓。"
    )
    assert chunks[1].text == "段落说明：更换前检查刹车盘厚度，低于最小值须更换。"
    assert chunks[2].text == (
        "表头：型号；价格\n型号：BRK-1234A；价格：1280\n型号：BRK-1234B；价格：1380"
    )


def test_build_chunks_assigns_ids_categories_and_oversize_flags(tmp_path: Path, project) -> None:
    config, rules = project
    chunks = build_chunks([_cleaned_segments(tmp_path)], chunking=config.pipeline.chunking, category_rules=rules)

    assert [c.chunk_id for c in chunks] == [f"brake#{seq:04d}" for seq in range(len(chunks))]
    assert all(c.heading_path == ("刹车片更换",) for c in chunks)
    assert chunks[-1].knowledge_category == "报价规则"
    assert not any(c.oversize for c in chunks)


def test_build_chunks_skips_empty_documents_and_keeps_document_order(tmp_path: Path, project) -> None:
    config, rules = project
    first = _cleaned_segments(tmp_path, doc_id="brake")
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    second = _cleaned_segments(second_dir, doc_id="brake2")

    combined = build_chunks([[], first, second], chunking=config.pipeline.chunking, category_rules=rules)
    alone = build_chunks([first, second], chunking=config.pipeline.chunking, category_rules=rules)
    first_count = len(build_chunks([first], chunking=config.pipeline.chunking, category_rules=rules))

    assert combined == alone
    assert [c.doc_id for c in combined[:first_count]] == ["brake"] * first_count
    assert [c.doc_id for c in combined[first_count:]] == ["brake2"] * (len(combined) - first_count)


def test_normalizing_before_atomizing_merges_steps_and_moves_warning(tmp_path: Path, project) -> None:
    """错误顺序：先标准化再切块。normalize_text 把换行合并为空格，三个编号步骤与警告挤成一行。
    行首的 "1." 让整行被当作一个步骤，结果是步骤 2、3 与警告混在同一块里，警告也不再位于它所针对的步骤之前。
    正确顺序下连续步骤合并为一块，警告附着在步骤 2 之前。这个测试证明两种顺序的结果不同。
    """
    config, rules = project
    segments = _cleaned_segments(tmp_path)
    chunking = config.pipeline.chunking

    wrong_order = [normalize_segment(segment) for segment in segments]
    wrong_units = group_table_rows(split_atomic_units(wrong_order), rows_per_chunk=chunking.table_rows_per_chunk)
    wrong = chunk_units(
        wrong_units,
        target_chars=chunking.target_chars,
        overlap_chars=chunking.overlap_chars,
        max_chars=chunking.max_chars,
    )
    right = build_chunks([segments], chunking=chunking, category_rules=rules)
    right_texts = [c.text for c in right]
    wrong_texts = [c.text for c in wrong]

    right_steps = (
        "1. 松开车轮螺母。\n"
        "Important: Support the vehicle on jack stands before going under it.\n"
        "2. 用千斤顶顶起车辆。\n"
        "3. 拆下卡钳螺栓。"
    )
    assert right_steps in right_texts
    assert "1. 松开车轮螺母。" not in wrong_texts
    assert "3. 拆下卡钳螺栓。" not in wrong_texts
    assert any("2. 用千斤顶顶起车辆。" in t and "3. 拆下卡钳螺栓。" in t for t in wrong_texts)
    assert not any(t.startswith("Important:") for t in wrong_texts)
    assert wrong_texts != right_texts


def test_build_chunks_rejects_mixed_doc_ids_in_one_sequence(tmp_path: Path, project) -> None:
    config, rules = project
    segments = _cleaned_segments(tmp_path)
    mixed = [*segments, replace(segments[0], doc_id="other", segment_id="other:0")]

    with pytest.raises(ValueError, match="只能包含一个 doc_id"):
        build_chunks([mixed], chunking=config.pipeline.chunking, category_rules=rules)


def test_build_chunks_rejects_duplicate_doc_id_across_sequences(tmp_path: Path, project) -> None:
    config, rules = project
    segments = _cleaned_segments(tmp_path)

    with pytest.raises(ValueError, match="重复出现"):
        build_chunks([segments, segments], chunking=config.pipeline.chunking, category_rules=rules)
