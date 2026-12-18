"""批次报告与 parse_batch 的单元测试（任务 2.5）。所有文件都生成在 tmp_path 中。"""

from __future__ import annotations

import json
from pathlib import Path

from reportlab.pdfgen import canvas

from autmod.ingest.batch_report import BatchReport, FileReport, parse_batch
from autmod.ingest.parse_pdf import PdfParseError
from autmod.ingest.parse_source import ParsedDocument
from autmod.ingest.segment import Segment


def test_parse_batch_records_failures_and_keeps_parsing_the_rest(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"not a pdf at all")
    good = tmp_path / "notes.txt"
    good.write_text("第一段。\n\n第二段。\n", encoding="utf-8")
    missing = tmp_path / "missing.docx"

    documents, report = parse_batch([corrupt, good, missing])

    assert [item.file_name for item in report.files] == ["corrupt.pdf", "notes.txt", "missing.docx"]
    assert [item.status for item in report.files] == ["failed", "ok", "failed"]
    assert report.count("ok") == 1
    assert report.count("failed") == 2

    corrupt_entry, good_entry, missing_entry = report.files
    assert corrupt_entry.error_type == PdfParseError.__name__
    assert "corrupt.pdf" in (corrupt_entry.error_message or "")
    assert missing_entry.error_type == "SourceReadError"
    assert "missing.docx" in (missing_entry.error_message or "")
    assert good_entry.segment_count == 2

    assert len(documents) == 1
    document = documents[0]
    assert document.source_name == "notes.txt"
    assert len(document.segments) == 2
    assert all(
        segment.doc_id == document.doc_id
        and segment.source_name == "notes.txt"
        and segment.content_hash == document.content_hash
        and segment.location
        for segment in document.segments
    )


def test_parse_batch_reports_pdf_no_text_pages_per_file(tmp_path: Path) -> None:
    path = tmp_path / "pages.pdf"
    pdf = canvas.Canvas(str(path))
    pdf.drawString(72, 760, "Only the first page has text.")
    pdf.showPage()
    pdf.showPage()  # 第二页没有文字
    pdf.save()

    documents, report = parse_batch([path])

    assert len(documents) == 1
    assert report.files[0].status == "ok"
    assert report.files[0].no_text_pages == (2,)
    assert report.to_dict()["summary"]["no_text_page_count"] == 1


def test_parse_batch_with_no_paths_returns_empty_results() -> None:
    documents, report = parse_batch([])

    assert documents == []
    assert report.files == []
    assert report.to_dict()["summary"]["file_count"] == 0


def test_batch_report_dict_structure_is_stable() -> None:
    report = BatchReport()
    report.record_ok(
        ParsedDocument(
            doc_id="DOC-1",
            source_name="guide.md",
            content_hash="hash-1",
            segments=(
                Segment(
                    segment_id="DOC-1:0",
                    doc_id="DOC-1",
                    source_name="guide.md",
                    location="para 1",
                    segment_type="prose",
                    text="正文",
                    raw_text="正文",
                    heading_path=(),
                    row_headers=None,
                    content_hash="hash-1",
                ),
            ),
        )
    )
    report.record_failed("broken.pdf", PdfParseError(Path("broken.pdf"), "文件损坏"))

    expected = {
        "summary": {
            "file_count": 2,
            "ok": 1,
            "failed": 1,
            "duplicate": 0,
            "segment_count": 1,
            "no_text_page_count": 0,
        },
        "files": [
            {
                "file_name": "guide.md",
                "status": "ok",
                "doc_id": "DOC-1",
                "content_hash": "hash-1",
                "segment_count": 1,
                "no_text_pages": [],
                "error_type": None,
                "error_message": None,
            },
            {
                "file_name": "broken.pdf",
                "status": "failed",
                "doc_id": None,
                "content_hash": None,
                "segment_count": 0,
                "no_text_pages": [],
                "error_type": "PdfParseError",
                "error_message": "无法解析 PDF broken.pdf：文件损坏",
            },
        ],
    }
    assert report.to_dict() == expected
    assert json.loads(json.dumps(report.to_dict())) == expected


def test_file_report_with_no_text_pages_serializes_as_list() -> None:
    entry = FileReport(file_name="scan.pdf", status="ok", no_text_pages=(2, 5))

    assert entry.to_dict()["no_text_pages"] == [2, 5]
