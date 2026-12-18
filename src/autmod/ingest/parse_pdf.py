"""PDF 解析器（任务 2.1）：用 pdfplumber 抽取正文段落和表格，生成片段。

输出规则：
- prose 片段：每页的正文按行间距分段。表格区域内的文字不进入正文。
- table_row 片段：每个有效表格的每个数据行生成一个片段。表格第一行视为表头，
  row_headers 把每个表头映射到该行的单元格文字（需求 1.3）。
- 页面报告：每页一条记录。页面没有任何可提取文字时标记为 no_text，且不生成片段（需求 1.5）。
- 每个片段记录 source_name、location（"p<页码>"，页码从 1 开始）、doc_id 和 content_hash（需求 1.4）。

本模块不做页眉页脚删除（任务 2.7）、文本标准化（任务 2.8）和切块。
因此本阶段片段的 text 与 raw_text 相同，标准化由清洗步骤写入 text。

解析失败（文件无法读取、损坏、加密、无页面、某一页解析出错）抛出 PdfParseError。
批次报告由上层流程记录，本模块不写报告。
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect

from autmod.ingest.segment import Segment, SegmentType

PageStatus = Literal["ok", "no_text"]

# 两行之间的空隙超过上一行高度的该比例时，视为段落分隔。
_PARAGRAPH_GAP_RATIO = 0.5
# 词的纵坐标差不超过该值（pt）时视为同一行，与 pdfplumber 默认的 y_tolerance 一致。
_LINE_TOLERANCE = 3.0
# 表格单元格之间的分隔符，用于 raw_text。
_RAW_CELL_SEPARATOR = " | "
# 表格行转为 text 时，表头与值之间、各组之间的分隔符。
_KV_SEPARATOR = "："
_KV_JOINER = "；"


class PdfParseError(Exception):
    """PDF 无法解析。消息中包含文件名与原因，由上层批次报告记录（需求 1.2）。"""

    def __init__(self, path: Path, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"无法解析 PDF {path.name}：{reason}")


@dataclass(frozen=True)
class PageReport:
    """单页的解析结果。page_no 从 1 开始。"""

    page_no: int
    location: str  # "p<页码>"
    status: PageStatus
    segment_count: int


@dataclass(frozen=True)
class PdfParseResult:
    doc_id: str
    source_name: str
    content_hash: str
    segments: tuple[Segment, ...]
    pages: tuple[PageReport, ...]

    @property
    def no_text_pages(self) -> tuple[int, ...]:
        """没有可提取文字的页码（从 1 开始），按页序排列。"""
        return tuple(p.page_no for p in self.pages if p.status == "no_text")


@dataclass(frozen=True)
class _Draft:
    """还没有分配 segment_id 的片段草稿。"""

    segment_type: SegmentType
    text: str
    raw_text: str
    row_headers: dict[str, str] | None


def parse_pdf(
    path: str | Path,
    *,
    doc_id: str | None = None,
    source_name: str | None = None,
) -> PdfParseResult:
    """解析一份 PDF，返回片段列表与页面报告。

    doc_id 默认取文件内容 SHA-256 的前 16 位；source_name 默认取文件名。
    解析失败时抛出 PdfParseError。
    """
    file_path = Path(path)
    try:
        data = file_path.read_bytes()
    except OSError as exc:
        raise PdfParseError(file_path, f"无法读取文件（{exc.strerror or exc}）") from exc

    # 哈希与解析使用同一份字节，保证记录的哈希对应被解析的内容。
    content_hash = hashlib.sha256(data).hexdigest()
    resolved_doc_id = doc_id or content_hash[:16]
    resolved_source = source_name or file_path.name

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) == 0:
                raise PdfParseError(file_path, "文件不含任何页面")
            segments: list[Segment] = []
            reports: list[PageReport] = []
            for page_no, page in enumerate(pdf.pages, start=1):
                try:
                    drafts = _page_drafts(page)
                except Exception as exc:  # noqa: BLE001 - 任何页面级错误都作为解析失败报告
                    raise PdfParseError(
                        file_path, f"第 {page_no} 页解析失败（{type(exc).__name__}）"
                    ) from exc
                location = f"p{page_no}"
                if not drafts:
                    reports.append(PageReport(page_no, location, "no_text", 0))
                    continue
                for draft in drafts:
                    segments.append(
                        Segment(
                            segment_id=f"{resolved_doc_id}:{len(segments)}",
                            doc_id=resolved_doc_id,
                            source_name=resolved_source,
                            location=location,
                            segment_type=draft.segment_type,
                            text=draft.text,
                            raw_text=draft.raw_text,
                            heading_path=(),
                            row_headers=draft.row_headers,
                            content_hash=content_hash,
                        )
                    )
                reports.append(PageReport(page_no, location, "ok", len(drafts)))
    except PdfParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - pdfminer 对损坏文件抛出多种异常类型
        raise PdfParseError(file_path, _describe_open_error(exc)) from exc

    return PdfParseResult(
        doc_id=resolved_doc_id,
        source_name=resolved_source,
        content_hash=content_hash,
        segments=tuple(segments),
        pages=tuple(reports),
    )


def _describe_open_error(exc: Exception) -> str:
    if _is_password_error(exc):
        return "文件已加密，需要密码才能读取"
    return f"文件损坏或不是有效的 PDF（{type(exc).__name__}）"


def _is_password_error(exc: BaseException) -> bool:
    """pdfplumber 把 pdfminer 异常包装为 PdfminerException，原始异常在 args 或 __context__ 中。"""
    if isinstance(exc, PDFPasswordIncorrect):
        return True
    if isinstance(exc.__context__, PDFPasswordIncorrect):
        return True
    return any(isinstance(arg, PDFPasswordIncorrect) for arg in exc.args)


def _page_drafts(page: Any) -> list[_Draft]:
    """按页面上从上到下的顺序，返回该页的片段草稿。没有文字时返回空列表。"""
    tables = _valid_tables(page)
    body = _filter_out_tables(page, [t[0] for t in tables])

    blocks: list[tuple[float, list[_Draft]]] = []
    for top, paragraph in _paragraphs(body):
        blocks.append((top, [_Draft("prose", paragraph, paragraph, None)]))
    for bbox, headers, records in tables:
        drafts = [_row_draft(headers, cells) for cells in records]
        blocks.append((bbox[1], drafts))

    blocks.sort(key=lambda block: block[0])
    return [draft for _, group in blocks for draft in group]


def _valid_tables(page: Any) -> list[tuple[tuple[float, float, float, float], list[str], list[list[str]]]]:
    """返回有效表格：(bbox, 表头, 数据行)。

    只有同时具备表头和至少一条非空数据行的表格才视为表格。否则它的文字留在正文中，不会丢失。
    """
    valid = []
    for table in page.find_tables():
        parsed = _table_records(table.extract())
        if parsed is None:
            continue
        headers, records = parsed
        valid.append((tuple(table.bbox), headers, records))
    return valid


def _table_records(rows: list[list[Any]]) -> tuple[list[str], list[list[str]]] | None:
    if len(rows) < 2:
        return None
    width = max(len(row) for row in rows)
    cell_rows = [[_cell_text(value) for value in row] + [""] * (width - len(row)) for row in rows]
    headers = _unique_headers(cell_rows[0])
    records = [row for row in cell_rows[1:] if any(row)]
    if not records:
        return None
    return headers, records


def _unique_headers(raw_headers: list[str]) -> list[str]:
    """表头为空时用"列N"代替；重复的表头加上"#序号"，避免映射时丢失列。"""
    seen: dict[str, int] = {}
    headers: list[str] = []
    for index, name in enumerate(raw_headers, start=1):
        base = name or f"列{index}"
        count = seen.get(base, 0) + 1
        seen[base] = count
        headers.append(base if count == 1 else f"{base}#{count}")
    return headers


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\n", " ").strip()


def _row_draft(headers: list[str], cells: list[str]) -> _Draft:
    row_headers = dict(zip(headers, cells))
    text = _KV_JOINER.join(f"{key}{_KV_SEPARATOR}{value}" for key, value in row_headers.items() if value)
    raw_text = _RAW_CELL_SEPARATOR.join(cells)
    return _Draft("table_row", text, raw_text, row_headers)


def _filter_out_tables(page: Any, bboxes: list[tuple[float, float, float, float]]) -> Any:
    """去掉落在表格区域内的字符，使表格文字只出现在表格片段中。"""
    if not bboxes:
        return page

    def keep(obj: dict[str, Any]) -> bool:
        if obj.get("object_type") != "char":
            return True
        cx = (obj["x0"] + obj["x1"]) / 2
        cy = (obj["top"] + obj["bottom"]) / 2
        return not any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in bboxes)

    return page.filter(keep)


def _text_lines(page: Any) -> list[dict[str, Any]]:
    """把词按纵坐标聚成行，返回从上到下的行列表（每行含 top、bottom、text）。

    这里不用 pdfplumber 的 extract_text_lines，因为它要求 pdfplumber>=0.11，
    而 requirements.txt 的下限是 0.10.0。
    """
    words = sorted(page.extract_words(), key=lambda w: (w["top"], w["x0"]))
    grouped: list[dict[str, Any]] = []
    for word in words:
        if grouped and abs(word["top"] - grouped[-1]["top"]) <= _LINE_TOLERANCE:
            grouped[-1]["words"].append(word)
            grouped[-1]["bottom"] = max(grouped[-1]["bottom"], word["bottom"])
        else:
            grouped.append({"top": word["top"], "bottom": word["bottom"], "words": [word]})

    lines: list[dict[str, Any]] = []
    for group in grouped:
        ordered = sorted(group["words"], key=lambda w: w["x0"])
        text = " ".join(str(w["text"]) for w in ordered).strip()
        lines.append({"top": group["top"], "bottom": group["bottom"], "text": text})
    return lines


def _paragraphs(page: Any) -> list[tuple[float, str]]:
    """把页面文字行合并为段落。返回 (段落顶部坐标, 段落文字)。

    相邻两行的空隙超过上一行高度的一半时视为新段落。段落内的换行保留为 "\\n"。
    """
    paragraphs: list[tuple[float, str]] = []
    current: list[str] = []
    current_top = 0.0
    previous: dict[str, Any] | None = None

    for line in _text_lines(page):
        text = str(line["text"]).strip()
        if not text:
            continue
        if previous is not None:
            gap = line["top"] - previous["bottom"]
            height = previous["bottom"] - previous["top"]
            if gap > _PARAGRAPH_GAP_RATIO * height:
                paragraphs.append((current_top, "\n".join(current)))
                current = []
        if not current:
            current_top = line["top"]
        current.append(text)
        previous = line

    if current:
        paragraphs.append((current_top, "\n".join(current)))
    return paragraphs
