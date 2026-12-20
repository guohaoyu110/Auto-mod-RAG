"""语料切块长度的分布测试（任务 4.5，需求 4.6）。

用 corpus/raw 的 35 份源文档经完整的 build_chunks 切块。上限 max_chars 从 config/pipeline.yaml 读取，
本文件不写死任何数值，因此改动配置后测试仍然有效。检查项：

- 标记为 oversize 的知识块恰好是长度超过 max_chars 的块；
- 至少 95% 的表格组不超过上限（选择 max_chars 的依据，见 pipeline.yaml 注释）；
- 正文块不超过上限（切块规则保证）；
- 切块报告中的 oversize_count 与实际标记一致。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from autmod.category import load_category_rules
from autmod.config import load_config
from autmod.ingest.chunk import KnowledgeChunk
from autmod.ingest.chunk_pipeline import build_chunks
from autmod.ingest.chunk_report import build_chunking_report
from autmod.ingest.clean import remove_repeated_lines
from autmod.ingest.parse_source import parse_source

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = REPO_ROOT / "corpus" / "raw"
MIN_TABLE_GROUP_SHARE_WITHIN_MAX = 0.95


@pytest.fixture(scope="module")
def corpus_chunking():
    config = load_config(REPO_ROOT / "config")
    rules = load_category_rules(REPO_ROOT / "config" / "category_rules.yaml")
    documents = []
    sources = []
    for path in sorted(RAW_DIR.iterdir()):
        if path.name.startswith("."):
            continue
        parsed = parse_source(path)
        kept, _ = remove_repeated_lines(list(parsed.segments))
        documents.append(kept)
        sources.append((parsed.doc_id, parsed.source_name))
    chunks = build_chunks(documents, chunking=config.pipeline.chunking, category_rules=rules)
    return config.pipeline.chunking, chunks, sources


def test_oversize_flags_are_exactly_the_chunks_longer_than_configured_max(corpus_chunking) -> None:
    chunking, chunks, _ = corpus_chunking

    assert chunks, "语料应当产生知识块"
    for chunk in chunks:
        assert chunk.oversize == (len(chunk.text) > chunking.max_chars), chunk.chunk_id


def test_most_table_groups_fit_within_configured_max(corpus_chunking) -> None:
    chunking, chunks, _ = corpus_chunking
    tables = [c for c in chunks if c.kind == "table_group"]

    fitting = sum(1 for c in tables if len(c.text) <= chunking.max_chars)
    assert tables
    assert fitting / len(tables) >= MIN_TABLE_GROUP_SHARE_WITHIN_MAX


def test_prose_chunks_never_exceed_configured_max(corpus_chunking) -> None:
    chunking, chunks, _ = corpus_chunking
    prose: list[KnowledgeChunk] = [c for c in chunks if c.kind == "prose"]

    assert prose
    assert all(len(c.text) <= chunking.max_chars for c in prose)


def test_chunking_report_counts_match_oversize_flags(corpus_chunking) -> None:
    chunking, chunks, sources = corpus_chunking
    report = build_chunking_report(
        chunks,
        target_chars=chunking.target_chars,
        overlap_chars=chunking.overlap_chars,
        max_chars=chunking.max_chars,
        table_rows_per_chunk=chunking.table_rows_per_chunk,
        source_documents=sources,
    )

    flagged = {c.chunk_id for c in chunks if c.oversize}
    assert report["totals"]["oversize_count"] == len(flagged)
    assert {item["chunk_id"] for item in report["oversize"]} == flagged
    assert report["totals"]["document_count"] == len(sources)
