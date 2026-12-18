"""内容哈希去重与批次报告重复记录的单元测试（任务 2.11，需求 2.4）。
文档在内存中构造，不读取文件。只有最后一个用例使用 tmp_path 中的真实文件。
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from autmod.ingest.batch_report import BatchReport, parse_batch
from autmod.ingest.dedup import DuplicateRecord, dedupe_documents
from autmod.ingest.parse_source import ParsedDocument


def _doc(source_name: str, content_hash: str, doc_id: str | None = None) -> ParsedDocument:
    return ParsedDocument(
        doc_id=doc_id or f"doc-{source_name}",
        source_name=source_name,
        content_hash=content_hash,
        segments=(),
    )


def test_dedupe_keeps_everything_when_no_hashes_repeat() -> None:
    documents = [_doc("a.md", "h1"), _doc("b.txt", "h2"), _doc("c.csv", "h3")]

    kept, duplicates = dedupe_documents(documents)

    assert kept == documents
    assert duplicates == []


def test_dedupe_with_empty_input_returns_empty_results() -> None:
    kept, duplicates = dedupe_documents([])

    assert kept == []
    assert duplicates == []


def test_dedupe_keeps_only_first_of_two_identical_hashes() -> None:
    first = _doc("first.md", "same")
    second = _doc("second.md", "same")

    kept, duplicates = dedupe_documents([first, second])

    assert kept == [first]
    assert duplicates == [
        DuplicateRecord(
            source_name="second.md",
            doc_id="doc-second.md",
            content_hash="same",
            duplicate_of_source_name="first.md",
            duplicate_of_doc_id="doc-first.md",
        )
    ]


def test_dedupe_with_three_documents_and_two_identical_hashes() -> None:
    a = _doc("a.md", "h1")
    b = _doc("b.md", "h2")
    c = _doc("c.md", "h1")

    kept, duplicates = dedupe_documents([a, b, c])

    assert kept == [a, b]
    assert len(duplicates) == 1
    assert duplicates[0].source_name == "c.md"
    assert duplicates[0].duplicate_of_source_name == "a.md"


def test_dedupe_keeps_input_order_and_points_duplicates_at_first_occurrence() -> None:
    x = _doc("x.md", "h1")
    y = _doc("y.md", "h2")
    z = _doc("z.md", "h1")
    w = _doc("w.md", "h2")
    v = _doc("v.md", "h1")

    kept, duplicates = dedupe_documents([x, y, z, w, v])

    assert kept == [x, y]
    assert [record.source_name for record in duplicates] == ["z.md", "w.md", "v.md"]
    assert [record.duplicate_of_source_name for record in duplicates] == ["x.md", "y.md", "x.md"]
    assert [record.duplicate_of_doc_id for record in duplicates] == [
        "doc-x.md",
        "doc-y.md",
        "doc-x.md",
    ]


def test_duplicate_record_fields_are_filled_from_both_documents() -> None:
    kept_doc = _doc("kept.pdf", "hash-A", doc_id="DOC-KEPT")
    dropped_doc = _doc("dropped.pdf", "hash-A", doc_id="DOC-DROPPED")

    _, duplicates = dedupe_documents([kept_doc, dropped_doc])

    (record,) = duplicates
    assert record.source_name == "dropped.pdf"
    assert record.doc_id == "DOC-DROPPED"
    assert record.content_hash == "hash-A"
    assert record.duplicate_of_source_name == "kept.pdf"
    assert record.duplicate_of_doc_id == "DOC-KEPT"


def test_duplicate_record_is_frozen() -> None:
    _, duplicates = dedupe_documents([_doc("a.md", "h"), _doc("b.md", "h")])

    with pytest.raises(dataclasses.FrozenInstanceError):
        duplicates[0].source_name = "changed.md"  # type: ignore[misc]


def test_dedupe_does_not_modify_input_list() -> None:
    documents = [_doc("a.md", "h1"), _doc("b.md", "h1"), _doc("c.md", "h2")]
    snapshot = list(documents)

    kept, _ = dedupe_documents(documents)

    assert documents == snapshot
    assert kept is not documents
    assert len(documents) == 3


def test_record_duplicate_updates_summary_and_entry() -> None:
    report = BatchReport()
    kept_doc = _doc("kept.md", "h1", doc_id="DOC-KEPT")
    report.record_ok(kept_doc)

    kept, duplicates = dedupe_documents([kept_doc, _doc("copy.md", "h1", doc_id="DOC-COPY")])
    assert kept == [kept_doc]
    for record in duplicates:
        report.record_duplicate(record)

    summary = report.to_dict()["summary"]
    assert summary["file_count"] == 2
    assert summary["ok"] == 1
    assert summary["duplicate"] == 1
    assert summary["failed"] == 0

    entry = report.to_dict()["files"][1]
    assert entry == {
        "file_name": "copy.md",
        "status": "duplicate",
        "doc_id": "DOC-COPY",
        "content_hash": "h1",
        "segment_count": 0,
        "no_text_pages": [],
        "error_type": None,
        "error_message": None,
        "duplicate_of": {"source_name": "kept.md", "doc_id": "DOC-KEPT"},
    }


def test_record_duplicate_returns_file_report_with_duplicate_status() -> None:
    report = BatchReport()
    record = DuplicateRecord(
        source_name="b.md",
        doc_id="doc-b",
        content_hash="h",
        duplicate_of_source_name="a.md",
        duplicate_of_doc_id="doc-a",
    )

    entry = report.record_duplicate(record)

    assert entry.status == "duplicate"
    assert entry.file_name == "b.md"
    assert entry.duplicate_of_source_name == "a.md"
    assert entry.duplicate_of_doc_id == "doc-a"
    assert report.files == [entry]


def test_identical_files_on_disk_are_deduplicated_end_to_end(tmp_path: Path) -> None:
    text = "第一段正文。\n\n第二段正文。\n"
    first = tmp_path / "guide_a.txt"
    second = tmp_path / "guide_b.txt"
    other = tmp_path / "other.txt"
    first.write_text(text, encoding="utf-8")
    second.write_text(text, encoding="utf-8")
    other.write_text("不同的内容。\n", encoding="utf-8")

    documents, _ = parse_batch([first, second, other])
    kept, duplicates = dedupe_documents(documents)

    report = BatchReport()
    for document in kept:
        report.record_ok(document)
    for record in duplicates:
        report.record_duplicate(record)

    assert [doc.source_name for doc in kept] == ["guide_a.txt", "other.txt"]
    assert len(duplicates) == 1
    assert duplicates[0].source_name == "guide_b.txt"
    assert duplicates[0].duplicate_of_source_name == "guide_a.txt"
    assert duplicates[0].content_hash == kept[0].content_hash
    assert report.count("ok") == 2
    assert report.count("duplicate") == 1
    assert report.to_dict()["summary"]["file_count"] == 3
