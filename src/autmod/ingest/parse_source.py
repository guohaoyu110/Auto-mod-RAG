"""统一解析入口（任务 2.5）：按扩展名分派到各格式解析器，返回带来源元数据的 ParsedDocument。

分派规则（扩展名不区分大小写）：
- .pdf → parse_pdf；.docx → parse_docx；.pptx → parse_pptx；.xlsx → parse_xlsx
- .md → parse_markdown；.html、.htm → parse_html；.txt → parse_txt；.csv → parse_csv
其他扩展名抛出 UnsupportedSourceError，且不读取文件。

doc_id 默认取源文件内容 SHA-256 的前 16 位。这与 parse_pdf 的默认值一致；文本解析器的默认值是完整哈希，
入口总是显式传入 doc_id，因此所有格式的默认值一致。

元数据补全：每个片段都必须有 source_name、location、doc_id、content_hash、segment_type 和 heading_path。
解析器已经写入的值保持不变；空值由入口用文档级的值补齐。location 与 segment_type 无法推断，缺失时抛出
IncompleteSegmentError，视为解析器缺陷。

不做去重、清洗、标准化和切块。这些步骤分别属于任务 2.7、2.8、2.11 和第 4 组任务。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import get_args

from autmod.ingest.parse_docx import parse_docx
from autmod.ingest.parse_pdf import HeadingDetection, parse_pdf
from autmod.ingest.parse_pptx import parse_pptx
from autmod.ingest.parse_text import (
    SourceReadError,
    TextParseResult,
    parse_csv,
    parse_html,
    parse_markdown,
    parse_txt,
)
from autmod.ingest.parse_xlsx import parse_xlsx
from autmod.ingest.segment import Segment, SegmentType

DEFAULT_DOC_ID_LENGTH = 16

_TEXT_PARSERS: dict[str, Callable[..., TextParseResult]] = {
    ".md": parse_markdown,
    ".html": parse_html,
    ".htm": parse_html,
    ".txt": parse_txt,
    ".csv": parse_csv,
}
SUPPORTED_SUFFIXES: tuple[str, ...] = (".pdf", ".docx", ".pptx", ".xlsx", *_TEXT_PARSERS)
_SEGMENT_TYPES: frozenset[str] = frozenset(get_args(SegmentType))


class UnsupportedSourceError(ValueError):
    """扩展名不在支持列表中。"""


class IncompleteSegmentError(ValueError):
    """解析器输出的片段缺少无法推断的字段（位置或片段类型），属于解析器缺陷。"""


@dataclass(frozen=True)
class ParsedDocument:
    """一份源文档的解析结果。

    no_text_pages 只对 PDF 有值，列出没有可提取文字的页码（从 1 开始）。其他格式为空元组。
    heading_detection 只对 PDF 有值，记录标题识别的结果（任务 4.1），包括回退为不识别的情况。
    """

    doc_id: str
    source_name: str
    content_hash: str
    segments: tuple[Segment, ...]
    no_text_pages: tuple[int, ...] = ()
    heading_detection: HeadingDetection | None = None


def parse_source(path: str | Path, *, doc_id: str | None = None) -> ParsedDocument:
    """解析一份源文档。

    参数：
        path: 源文件路径。扩展名决定使用哪个解析器。
        doc_id: 文档编号。缺省时取内容哈希的前 16 位。

    异常：
        UnsupportedSourceError: 扩展名不受支持。
        SourceReadError: 文件不存在或无法读取。
        PdfParseError、DocxParseError、PptxParseError、XlsxParseError、SourceReadError: 各解析器的解析失败。
        IncompleteSegmentError: 解析器输出的片段缺少位置或片段类型。
    """
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        supported = "、".join(SUPPORTED_SUFFIXES)
        raise UnsupportedSourceError(
            f"不支持的文件类型 {file_path.name!r}（扩展名 {suffix or '无'}）；支持的类型：{supported}"
        )

    content_hash = hashlib.sha256(_read_bytes(file_path)).hexdigest()
    resolved_doc_id = doc_id or content_hash[:DEFAULT_DOC_ID_LENGTH]
    source_name = file_path.name

    raw_segments, no_text_pages, heading_detection = _dispatch(file_path, suffix, resolved_doc_id, source_name)
    segments = tuple(
        complete_segment_metadata(
            segment,
            doc_id=resolved_doc_id,
            source_name=source_name,
            content_hash=content_hash,
        )
        for segment in raw_segments
    )
    return ParsedDocument(
        doc_id=resolved_doc_id,
        source_name=source_name,
        content_hash=content_hash,
        segments=segments,
        no_text_pages=no_text_pages,
        heading_detection=heading_detection,
    )


def complete_segment_metadata(
    segment: Segment,
    *,
    doc_id: str,
    source_name: str,
    content_hash: str,
) -> Segment:
    """检查并补齐片段的来源元数据，返回补齐后的片段。

    已有的非空值保持不变。空的 doc_id、source_name、content_hash 用文档级的值补齐；
    heading_path 为 None 或列表时转为元组。
    """
    if segment.segment_type not in _SEGMENT_TYPES:
        raise IncompleteSegmentError(
            f"{source_name}：片段 {segment.segment_id!r} 的 segment_type 不合法（{segment.segment_type!r}）"
        )
    if not segment.location:
        raise IncompleteSegmentError(f"{source_name}：片段 {segment.segment_id!r} 缺少位置（location）")

    fills: dict[str, object] = {}
    if not segment.doc_id:
        fills["doc_id"] = doc_id
    if not segment.source_name:
        fills["source_name"] = source_name
    if not segment.content_hash:
        fills["content_hash"] = content_hash
    if not isinstance(segment.heading_path, tuple):
        fills["heading_path"] = tuple(segment.heading_path or ())
    return replace(segment, **fills) if fills else segment


def _dispatch(
    file_path: Path, suffix: str, doc_id: str, source_name: str
) -> tuple[list[Segment], tuple[int, ...], HeadingDetection | None]:
    if suffix == ".pdf":
        result = parse_pdf(file_path, doc_id=doc_id, source_name=source_name)
        return list(result.segments), result.no_text_pages, result.heading_detection
    if suffix == ".docx":
        return parse_docx(file_path, doc_id), (), None
    if suffix == ".pptx":
        return parse_pptx(file_path, doc_id), (), None
    if suffix == ".xlsx":
        xlsx_result = parse_xlsx(file_path, doc_id=doc_id, source_name=source_name)
        return list(xlsx_result.segments), (), None
    text_result = _TEXT_PARSERS[suffix](file_path, doc_id=doc_id)
    return list(text_result.segments), (), None


def _read_bytes(file_path: Path) -> bytes:
    try:
        return file_path.read_bytes()
    except FileNotFoundError:
        raise SourceReadError(f"{file_path.name}：文件不存在（{file_path}）") from None
    except OSError as exc:
        raise SourceReadError(f"{file_path.name}：无法读取（{exc.strerror or exc}）") from exc
