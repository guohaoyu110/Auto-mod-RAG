"""批次报告（任务 2.5，需求 1.2、1.5）。

BatchReport 只在内存中记录每个文件的处理结果，并可序列化为 dict。写入 batch_report.json 属于任务 5.4。

- 每个输入文件对应一条 FileReport，顺序与输入顺序一致。
- status 为 "ok"、"failed" 或 "duplicate"。"duplicate" 由任务 2.11 的 record_duplicate 产生，
  这类条目带有 duplicate_of 键，指向已保留的文档。
- 解析失败时记录文件名、异常类型和异常消息，然后继续处理其余文件（需求 1.2）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from autmod.ingest.dedup import DuplicateRecord
from autmod.ingest.parse_source import ParsedDocument, parse_source

FileStatus = Literal["ok", "failed", "duplicate"]


@dataclass(frozen=True)
class FileReport:
    file_name: str
    status: FileStatus
    doc_id: str | None = None
    content_hash: str | None = None
    segment_count: int = 0
    no_text_pages: tuple[int, ...] = ()
    error_type: str | None = None
    error_message: str | None = None
    duplicate_of_source_name: str | None = None
    duplicate_of_doc_id: str | None = None
    # 只对 PDF 有值（任务 4.1）：标题识别的状态、计数和回退原因。其他格式没有这个键。
    heading_detection: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "file_name": self.file_name,
            "status": self.status,
            "doc_id": self.doc_id,
            "content_hash": self.content_hash,
            "segment_count": self.segment_count,
            "no_text_pages": list(self.no_text_pages),
            "error_type": self.error_type,
            "error_message": self.error_message,
        }
        if self.heading_detection is not None:
            data["heading_detection"] = self.heading_detection
        if self.status == "duplicate":
            data["duplicate_of"] = {
                "source_name": self.duplicate_of_source_name,
                "doc_id": self.duplicate_of_doc_id,
            }
        return data


@dataclass
class BatchReport:
    files: list[FileReport] = field(default_factory=list)

    def record_ok(self, document: ParsedDocument) -> FileReport:
        report = FileReport(
            file_name=document.source_name,
            status="ok",
            doc_id=document.doc_id,
            content_hash=document.content_hash,
            segment_count=len(document.segments),
            no_text_pages=document.no_text_pages,
            heading_detection=(
                document.heading_detection.to_dict() if document.heading_detection is not None else None
            ),
        )
        self.files.append(report)
        return report

    def record_failed(self, file_name: str, error: BaseException) -> FileReport:
        report = FileReport(
            file_name=file_name,
            status="failed",
            error_type=type(error).__name__,
            error_message=str(error),
        )
        self.files.append(report)
        return report

    def record_duplicate(self, record: DuplicateRecord) -> FileReport:
        """记录一份因内容哈希重复而未入库的文档。segment_count 为 0，因为该文档的片段不会入库。"""
        report = FileReport(
            file_name=record.source_name,
            status="duplicate",
            doc_id=record.doc_id,
            content_hash=record.content_hash,
            duplicate_of_source_name=record.duplicate_of_source_name,
            duplicate_of_doc_id=record.duplicate_of_doc_id,
        )
        self.files.append(report)
        return report

    def count(self, status: FileStatus) -> int:
        return sum(1 for item in self.files if item.status == status)

    def to_dict(self) -> dict[str, Any]:
        """序列化为 dict。键名和结构固定，即使某个状态的数量为 0 也会输出。"""
        return {
            "summary": {
                "file_count": len(self.files),
                "ok": self.count("ok"),
                "failed": self.count("failed"),
                "duplicate": self.count("duplicate"),
                "segment_count": sum(item.segment_count for item in self.files),
                "no_text_page_count": sum(len(item.no_text_pages) for item in self.files),
            },
            "files": [item.to_dict() for item in self.files],
        }


def parse_batch(paths: Iterable[str | Path]) -> tuple[list[ParsedDocument], BatchReport]:
    """逐个解析文件。单个文件失败时记入报告并继续处理其余文件（需求 1.2）。

    返回 (成功解析的文档列表, 批次报告)。文档列表与输入中成功的文件保持相同的先后顺序。
    捕获的是所有 Exception：未预期的错误也只影响当前文件，并在报告中以异常类型标出，便于排查。
    """
    documents: list[ParsedDocument] = []
    report = BatchReport()
    for raw_path in paths:
        file_path = Path(raw_path)
        try:
            document = parse_source(file_path)
        except Exception as exc:  # noqa: BLE001 - 单文件失败不得中断整批处理
            report.record_failed(file_path.name, exc)
            continue
        documents.append(document)
        report.record_ok(document)
    return documents, report
