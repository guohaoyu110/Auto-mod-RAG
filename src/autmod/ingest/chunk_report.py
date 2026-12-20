"""切块报告（任务 4.5，需求 4.6）。

build_chunking_report 把知识块列表汇总为一份可 JSON 序列化的字典。它只生成数据，不写文件；
chunking_report.json 的写出由任务 5.4 的索引构建完成。

报告结构：

{
  "params": {"target_chars", "overlap_chars", "max_chars", "table_rows_per_chunk"},
  "totals": {"chunk_count", "document_count", "oversize_count", "length": <统计>},
  "by_document": {doc_id: {"source_name", "chunk_count", "oversize_count", "length": <统计>}},
  "by_category": {类别名: {"chunk_count", "oversize_count", "length": <统计>}},
  "by_kind": {"prose": n, "step": n, "table_group": n},
  "oversize": [{"chunk_id", "doc_id", "source_name", "locations", "kind", "char_length", "heading_path"}]
}

<统计> 为 {"count", "min", "max", "median", "mean"}，长度单位为字符。没有知识块时，
min、max、median、mean 为 None。mean 保留两位小数，median 可能是 .5 结尾的小数。

by_category 固定包含五个知识类别和“未分类”，顺序与术语表一致，没有知识块的类别计数为 0。
by_document 的顺序与 source_documents 一致；没有 source_documents 时按知识块中首次出现的顺序。
传入 source_documents 时，没有知识块的文档也列出，计数为 0。

oversize 列出满足以下任一条件的知识块：chunk.oversize 为 True，或文字长度超过 max_chars。
第二个条件用于正文超长的情况：正文超长不应出现，列出它能让问题暴露在报告中。
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from typing import Any

from autmod.category import KNOWLEDGE_CATEGORIES, UNCATEGORIZED
from autmod.ingest.chunk import KnowledgeChunk

CHUNK_KINDS: tuple[str, ...] = ("prose", "step", "table_group")
CATEGORY_ORDER: tuple[str, ...] = (*KNOWLEDGE_CATEGORIES, UNCATEGORIZED)


def _length_stats(lengths: Sequence[int]) -> dict[str, Any]:
    """长度的 count、min、max、median、mean。没有数据时数值字段为 None。"""
    if not lengths:
        return {"count": 0, "min": None, "max": None, "median": None, "mean": None}
    return {
        "count": len(lengths),
        "min": min(lengths),
        "max": max(lengths),
        "median": statistics.median(lengths),
        "mean": round(sum(lengths) / len(lengths), 2),
    }


def _is_oversize(chunk: KnowledgeChunk, max_chars: int) -> bool:
    return chunk.oversize or len(chunk.text) > max_chars


def _group_summary(chunks: Sequence[KnowledgeChunk], max_chars: int) -> dict[str, Any]:
    return {
        "chunk_count": len(chunks),
        "oversize_count": sum(1 for chunk in chunks if _is_oversize(chunk, max_chars)),
        "length": _length_stats([len(chunk.text) for chunk in chunks]),
    }


def build_chunking_report(
    chunks: Iterable[KnowledgeChunk],
    *,
    target_chars: int,
    overlap_chars: int,
    max_chars: int,
    table_rows_per_chunk: int,
    source_documents: Iterable[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """汇总知识块，返回切块报告（见模块说明）。

    参数：
        chunks: chunk_units（和 annotate_categories）的输出。
        target_chars、overlap_chars、max_chars、table_rows_per_chunk：切块参数，原样写入 params，
            与 pipeline.yaml 的 chunking 配置一致。max_chars 同时用于判断正文超长。
        source_documents: 本次入库的每份源文档，形式为 (doc_id, source_name)。提供时，
            没有产生知识块的文档也会出现在 by_document 中，计数为 0，使空文档可以被看见。
            缺省时只列出有知识块的文档。

    返回：
        可以直接传给 json.dumps 的字典。空输入返回计数为 0、统计为 None 的报告，不报错。
    """
    items = list(chunks)

    # 文档名称按首次出现顺序记录：先是源文档清单，再是只出现在知识块中的文档。
    document_names: dict[str, str] = {}
    for doc_id, source_name in source_documents or ():
        document_names.setdefault(doc_id, source_name)
    for chunk in items:
        document_names.setdefault(chunk.doc_id, chunk.source_name)

    documents: dict[str, list[KnowledgeChunk]] = {doc_id: [] for doc_id in document_names}
    for chunk in items:
        documents[chunk.doc_id].append(chunk)

    categories: dict[str, list[KnowledgeChunk]] = {name: [] for name in CATEGORY_ORDER}
    for chunk in items:
        categories.setdefault(chunk.knowledge_category, []).append(chunk)

    kinds: dict[str, int] = {name: 0 for name in CHUNK_KINDS}
    for chunk in items:
        kinds[chunk.kind] = kinds.get(chunk.kind, 0) + 1

    by_document: dict[str, Any] = {
        doc_id: {"source_name": document_names[doc_id], **_group_summary(doc_chunks, max_chars)}
        for doc_id, doc_chunks in documents.items()
    }

    oversize_items = [
        {
            "chunk_id": chunk.chunk_id,
            "doc_id": chunk.doc_id,
            "source_name": chunk.source_name,
            "locations": list(chunk.locations),
            "kind": chunk.kind,
            "char_length": len(chunk.text),
            "heading_path": list(chunk.heading_path),
        }
        for chunk in items
        if _is_oversize(chunk, max_chars)
    ]

    return {
        "params": {
            "target_chars": target_chars,
            "overlap_chars": overlap_chars,
            "max_chars": max_chars,
            "table_rows_per_chunk": table_rows_per_chunk,
        },
        "totals": {
            "chunk_count": len(items),
            "document_count": len(document_names),
            "oversize_count": len(oversize_items),
            "length": _length_stats([len(chunk.text) for chunk in items]),
        },
        "by_document": by_document,
        "by_category": {name: _group_summary(group, max_chars) for name, group in categories.items()},
        "by_kind": kinds,
        "oversize": oversize_items,
    }
