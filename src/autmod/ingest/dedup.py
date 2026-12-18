"""内容哈希去重（任务 2.11，需求 2.4）。
dedupe_documents 按输入顺序遍历文档。每个内容哈希第一次出现的文档保留，之后哈希相同的文档被丢弃，
并生成一条 DuplicateRecord，记录被丢弃的文档以及它所重复的已保留文档。输入列表不会被修改。
写入批次报告由 BatchReport.record_duplicate 完成；build.json 与 batch_report.json 的写出属于任务 5.4。
"""
from __future__ import annotations

from dataclasses import dataclass

from autmod.ingest.parse_source import ParsedDocument


@dataclass(frozen=True)
class DuplicateRecord:
    """一份被丢弃的重复文档。

    source_name、doc_id 是被丢弃文档的信息；duplicate_of_source_name、duplicate_of_doc_id 是它所重复的、
    已保留的文档的信息。content_hash 是两者共同的内容哈希。
    """

    source_name: str
    doc_id: str
    content_hash: str
    duplicate_of_source_name: str
    duplicate_of_doc_id: str


def dedupe_documents(
    documents: list[ParsedDocument],
) -> tuple[list[ParsedDocument], list[DuplicateRecord]]:
    """按内容哈希去重，返回 (保留的文档, 重复记录)。

    保留的文档与输入中的先后顺序一致。重复记录也按输入顺序排列。
    """
    kept: list[ParsedDocument] = []
    first_by_hash: dict[str, ParsedDocument] = {}
    duplicates: list[DuplicateRecord] = []

    for document in documents:
        first = first_by_hash.get(document.content_hash)
        if first is None:
            first_by_hash[document.content_hash] = document
            kept.append(document)
            continue
        duplicates.append(
            DuplicateRecord(
                source_name=document.source_name,
                doc_id=document.doc_id,
                content_hash=document.content_hash,
                duplicate_of_source_name=first.source_name,
                duplicate_of_doc_id=first.doc_id,
            )
        )

    return kept, duplicates
