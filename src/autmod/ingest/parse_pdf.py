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
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect

from autmod.ingest.segment import Segment, SegmentType

# 粗体字体关键词
_BOLD_KEYWORDS = ("bold", "black", "heavy", "semibold", "demi")


def _is_bold_font(font_name: str) -> bool:
    """字体名含粗体关键词即视为粗体（不区分大小写）。"""
    name_lower = font_name.lower()
    return any(keyword in name_lower for keyword in _BOLD_KEYWORDS)


@dataclass(frozen=True)
class HeadingLevel:
    """PDF 标题层级：字号、粗体标志、层级索引（从 1 开始）。"""

    size: float
    bold: bool
    level: int

    def to_dict(self) -> dict[str, Any]:
        return {"size": self.size, "bold": self.bold, "level": self.level}


@dataclass(frozen=True)
class HeadingDetection:
    """PDF 标题识别结果（任务 4.1）。

    status: "detected"（成功识别）、"none"（无标题）、"fallback"（超过 15% 标题行，回退）。
    body_size: 正文字号（pt）。
    heading_count: 识别出的标题数量（不含重复合并的行）。
    line_count: 正文总行数（不含表格、页眉页脚等）。
    levels: 从大到小排序的标题层级列表。
    titles: 所有标题文本列表（按出现顺序）。
    share: 标题行占正文行的比例。
    fallback_reason: 回退原因（仅 fallback 时有值）。
    """

    status: Literal["detected", "none", "fallback"]
    body_size: float
    heading_count: int
    line_count: int
    levels: tuple[HeadingLevel, ...]
    titles: tuple[str, ...]
    share: float
    fallback_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """序列化为 dict。"""
        return {
            "status": self.status,
            "body_size": self.body_size,
            "heading_count": self.heading_count,
            "line_count": self.line_count,
            "levels": [level.to_dict() if hasattr(level, "to_dict") else level for level in self.levels],
            "titles": list(self.titles),
            "share": self.share,
            "fallback_reason": self.fallback_reason,
        }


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
class PageCharInfo:
    """单页的字符信息（用于标题识别）。"""

    page_no: int
    chars: list[dict[str, Any]]


@dataclass(frozen=True)
class PdfParseResult:
    doc_id: str
    source_name: str
    content_hash: str
    segments: tuple[Segment, ...]
    pages: tuple[PageReport, ...]
    page_chars: tuple[PageCharInfo, ...] = ()
    heading_detection: HeadingDetection | None = None

    @property
    def no_text_pages(self) -> tuple[int, ...]:
        """没有可提取文字的页码（从 1 开始），按页序排列。"""
        return tuple(p.page_no for p in self.pages if p.status == "no_text")


@dataclass(frozen=True)
class _Line:
    """正文中的一行，带有标题识别需要的样式。

    size：按字符数加权的众数字号（pt，保留一位小数）。bold_ratio：粗体字符占比。
    paragraph：所属段落的标识（页码、段落序号），同一段落的行连续出现。
    """

    text: str
    size: float
    bold_ratio: float
    page_no: int
    paragraph: tuple[int, int]


@dataclass(frozen=True)
class _Draft:
    """还没有分配 segment_id 的片段草稿。正文草稿的 lines 保存每一行，供标题识别使用。"""

    segment_type: SegmentType
    text: str
    raw_text: str
    row_headers: dict[str, str] | None
    lines: tuple[_Line, ...] = ()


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

    page_drafts: list[tuple[int, list[_Draft]]] = []
    page_chars_list: list[PageCharInfo] = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) == 0:
                raise PdfParseError(file_path, "文件不含任何页面")
            for page_no, page in enumerate(pdf.pages, start=1):
                try:
                    drafts = _page_drafts(page, page_no)
                except Exception as exc:  # noqa: BLE001 - 任何页面级错误都作为解析失败报告
                    raise PdfParseError(
                        file_path, f"第 {page_no} 页解析失败（{type(exc).__name__}）"
                    ) from exc
                page_drafts.append((page_no, drafts))
                # 字符信息只在有文字的页面抽取，无文字页为空列表。
                page_chars_list.append(PageCharInfo(page_no, _extract_page_chars(page) if drafts else []))
    except PdfParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - pdfminer 对损坏文件抛出多种异常类型
        raise PdfParseError(file_path, _describe_open_error(exc)) from exc

    # 标题识别需要整份文档的正文字号与重复行，因此在所有页面读完之后再组装片段（任务 4.1）。
    segments, heading_detection, counts_by_page = _assemble_segments(
        page_drafts, doc_id=resolved_doc_id, source_name=resolved_source, content_hash=content_hash
    )
    reports = tuple(
        PageReport(page_no, f"p{page_no}", "ok" if drafts else "no_text", counts_by_page.get(page_no, 0))
        for page_no, drafts in page_drafts
    )

    return PdfParseResult(
        doc_id=resolved_doc_id,
        source_name=resolved_source,
        content_hash=content_hash,
        segments=tuple(segments),
        pages=reports,
        page_chars=tuple(page_chars_list),
        heading_detection=heading_detection,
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


def _page_drafts(page: Any, page_no: int) -> list[_Draft]:
    """按页面上从上到下的顺序，返回该页的片段草稿。没有文字时返回空列表。

    正文草稿的 text 是段落各行以换行连接的结果；lines 保留每一行的样式，供标题识别拆分段落。
    """
    tables = _valid_tables(page)
    body = _filter_out_tables(page, [t[0] for t in tables])

    blocks: list[tuple[float, list[_Draft]]] = []
    for top, lines in _paragraphs(body, page_no):
        text = "\n".join(line.text for line in lines)
        blocks.append((top, [_Draft("prose", text, text, None, tuple(lines))]))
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
    """把词按纵坐标聚成行，返回从上到下的行列表（每行含 top、bottom、text、size、bold_ratio）。

    size 与 bold_ratio 由行内的词决定，供标题识别使用。
    这里不用 pdfplumber 的 extract_text_lines，因为它要求 pdfplumber>=0.11，
    而 requirements.txt 的下限是 0.10.0。
    """
    words = sorted(page.extract_words(extra_attrs=["fontname", "size"]), key=lambda w: (w["top"], w["x0"]))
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
        size, bold_ratio = _line_style(ordered)
        lines.append(
            {"top": group["top"], "bottom": group["bottom"], "text": text, "size": size, "bold_ratio": bold_ratio}
        )
    return lines


def _line_style(words: list[dict[str, Any]]) -> tuple[float, float]:
    """返回一行的 (字号, 粗体字符占比)。字号按字符数加权取众数，保留一位小数。"""
    sizes: Counter[float] = Counter()
    bold_chars = 0
    total_chars = 0
    for word in words:
        length = len(str(word["text"]))
        sizes[round(float(word.get("size") or 0.0), 1)] += length
        total_chars += length
        if _is_bold_font(str(word.get("fontname") or "")):
            bold_chars += length
    size = sizes.most_common(1)[0][0] if sizes else 0.0
    bold_ratio = bold_chars / total_chars if total_chars else 0.0
    return size, bold_ratio


def _paragraphs(page: Any, page_no: int) -> list[tuple[float, list[_Line]]]:
    """把页面文字行合并为段落。返回 (段落顶部坐标, 段落中的行)。

    相邻两行的空隙超过上一行高度的一半时视为新段落。段落的标识为 (页码, 段落序号)。
    """
    paragraphs: list[tuple[float, list[_Line]]] = []
    current: list[_Line] = []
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
                paragraphs.append((current_top, current))
                current = []
        if not current:
            current_top = line["top"]
        current.append(_Line(text, float(line["size"]), float(line["bold_ratio"]), page_no, (page_no, len(paragraphs))))
        previous = line

    if current:
        paragraphs.append((current_top, current))
    return paragraphs


def _extract_page_chars(page: Any) -> list[dict[str, Any]]:
    """抽取页面所有字符的字号、字体名等信息。

    返回：
        字符列表，每个元素是 {
            "text": str,
            "font_size": float,
            "font_name": str,
            "x0": float,
            "top": float,
            "bottom": float,
        }
    """
    chars: list[dict[str, Any]] = []
    for char in page.chars:
        chars.append({
            "text": char.get("text", ""),
            "font_size": char.get("size", 0),
            "font_name": char.get("fontname", ""),
            "x0": char.get("x0", 0),
            "top": char.get("top", 0),
            "bottom": char.get("bottom", 0),
        })
    return chars


# ============================================================================
# 标题识别（任务 4.1，需求 4.1）
# ============================================================================
#
# 规则（设计文档“PDF 标题识别”）：
# - 正文字号：全文档正文字符中出现最多的字号（表格区域已排除）。
# - 候选：字号 ≥ 正文字号 × 1.25；或粗体字符占比 ≥ 0.8 且字号 ≥ 正文字号。
# - 排除：纯数字行、页码行、版本行、在 3 页以上重复出现的行、超过 80 字符的行。
# - 同一段落内、同一样式的连续候选行合并为一个标题。
# - 层级按（字号，是否粗体）从大到小编号，从 1 开始；heading_path 用栈维护，包含标题自身。
# - 标题行占全部正文行 15% 以上时视为误判，整份文档不识别标题（status 为 fallback）。

_HEADING_LARGE_RATIO = 1.25
_HEADING_BOLD_RATIO = 0.8
_HEADING_MAX_CHARS = 80
_HEADING_REPEAT_PAGES = 3
_HEADING_SHARE_LIMIT = 0.15

_HeadingStyle = tuple[float, bool]


@dataclass(frozen=True)
class _HeadingPlan:
    """标题识别的结果，供片段组装使用。

    line_runs 与所有正文行一一对应（按页、按草稿、按行的顺序）：正文行为 None，标题行为所属标题段的编号。
    run_levels 是每个标题段的层级（从 1 开始）。
    """

    detection: HeadingDetection
    line_runs: tuple[int | None, ...]
    run_levels: tuple[int, ...]


def _line_key(text: str) -> str:
    """行的比较键：连续空白合并，统一大小写。"""
    return " ".join(text.split()).casefold()


def _is_numbers_only(text: str) -> bool:
    """纯数字行（数字之间允许空格、横杠、点号、逗号）。"""
    cleaned = re.sub(r"[\s\-.,]", "", text)
    return cleaned.isdigit()


def _body_size(lines: list[_Line]) -> float:
    """正文字号：正文字符中出现最多的字号。没有有效字号时返回 0。"""
    counts: Counter[float] = Counter()
    for line in lines:
        if line.size > 0:
            counts[line.size] += len(line.text)
    return counts.most_common(1)[0][0] if counts else 0.0


def _repeated_line_keys(lines: list[_Line]) -> set[str]:
    """在至少 _HEADING_REPEAT_PAGES 页出现的行（比较键）。页眉、页脚都在这里。"""
    pages_by_key: dict[str, set[int]] = {}
    for line in lines:
        pages_by_key.setdefault(_line_key(line.text), set()).add(line.page_no)
    return {key for key, pages in pages_by_key.items() if len(pages) >= _HEADING_REPEAT_PAGES}


def _heading_style(line: _Line, body_size: float, repeated: set[str]) -> _HeadingStyle | None:
    """行是标题候选时返回 (字号, 是否粗体)，否则返回 None。"""
    if len(line.text) > _HEADING_MAX_CHARS:
        return None
    is_bold = line.bold_ratio >= _HEADING_BOLD_RATIO
    is_large = line.size >= body_size * _HEADING_LARGE_RATIO
    if not (is_large or (is_bold and line.size >= body_size)):
        return None
    if _is_numbers_only(line.text) or _is_page_number_line(line.text) or _is_version_line(line.text):
        return None
    if _line_key(line.text) in repeated:
        return None
    return (line.size, is_bold)


def _heading_runs(lines: list[_Line], styles: list[_HeadingStyle | None]) -> list[list[int]]:
    """同一段落内、同一样式、连续的候选行合并为一个标题段。返回每段的行下标。"""
    runs: list[list[int]] = []
    for index, style in enumerate(styles):
        if style is None:
            continue
        continues = (
            bool(runs)
            and runs[-1][-1] == index - 1
            and styles[index - 1] == style
            and lines[index - 1].paragraph == lines[index].paragraph
        )
        if continues:
            runs[-1].append(index)
        else:
            runs.append([index])
    return runs


def _plan_headings(page_drafts: list[tuple[int, list[_Draft]]]) -> _HeadingPlan:
    """对整份文档做标题识别（任务 4.1）。"""
    lines = [line for _, drafts in page_drafts for draft in drafts for line in draft.lines]
    if not lines:
        return _HeadingPlan(HeadingDetection("none", 0.0, 0, 0, (), (), 0.0), (), ())

    body_size = _body_size(lines)
    repeated = _repeated_line_keys(lines)
    styles = [_heading_style(line, body_size, repeated) if body_size > 0 else None for line in lines]
    runs = _heading_runs(lines, styles)
    no_runs: tuple[int | None, ...] = (None,) * len(lines)

    if not runs:
        return _HeadingPlan(HeadingDetection("none", body_size, 0, len(lines), (), (), 0.0), no_runs, ())

    heading_line_count = sum(1 for style in styles if style is not None)
    share = heading_line_count / len(lines)
    titles = tuple("\n".join(lines[i].text for i in run) for run in runs)

    if share >= _HEADING_SHARE_LIMIT:
        reason = f"标题行占正文行 {share:.0%}，达到 {_HEADING_SHARE_LIMIT:.0%}，整份文档不识别标题"
        detection = HeadingDetection(
            "fallback", body_size, len(runs), len(lines), (), titles, share, fallback_reason=reason
        )
        return _HeadingPlan(detection, no_runs, ())

    run_styles = [styles[run[0]] for run in runs]
    ordered_styles = sorted({style for style in run_styles if style is not None}, key=lambda s: (s[0], s[1]), reverse=True)
    level_of = {style: index + 1 for index, style in enumerate(ordered_styles)}
    levels = tuple(HeadingLevel(size=size, bold=bold, level=level_of[(size, bold)]) for size, bold in ordered_styles)

    line_runs: list[int | None] = [None] * len(lines)
    for run_no, run in enumerate(runs):
        for index in run:
            line_runs[index] = run_no
    run_levels = tuple(level_of[style] for style in run_styles if style is not None)

    detection = HeadingDetection("detected", body_size, len(runs), len(lines), levels, titles, share)
    return _HeadingPlan(detection, tuple(line_runs), run_levels)


def _assemble_segments(
    page_drafts: list[tuple[int, list[_Draft]]], *, doc_id: str, source_name: str, content_hash: str
) -> tuple[list[Segment], HeadingDetection, dict[int, int]]:
    """把草稿组装为片段，并写入 heading_path。

    标题行拆成 segment_type 为 "heading" 的片段；正文行按标题拆开后仍是 "prose" 片段。
    返回 (片段列表, 标题识别结果, 每页的片段数)。
    """
    plan = _plan_headings(page_drafts)
    segments: list[Segment] = []
    counts: Counter[int] = Counter()
    stack: list[str] = []
    flat = 0

    def add(page_no: int, segment_type: SegmentType, text: str, raw_text: str,
            row_headers: dict[str, str] | None, heading_path: tuple[str, ...]) -> None:
        segments.append(
            Segment(
                segment_id=f"{doc_id}:{len(segments)}",
                doc_id=doc_id,
                source_name=source_name,
                location=f"p{page_no}",
                segment_type=segment_type,
                text=text,
                raw_text=raw_text,
                heading_path=heading_path,
                row_headers=row_headers,
                content_hash=content_hash,
            )
        )
        counts[page_no] += 1

    def flush(page_no: int, texts: list[str], run: int | None) -> None:
        text = "\n".join(texts)
        if run is None:
            add(page_no, "prose", text, text, None, tuple(stack))
            return
        level = plan.run_levels[run]
        while len(stack) >= level:
            stack.pop()
        stack.append(text)
        add(page_no, "heading", text, text, None, tuple(stack))

    for page_no, drafts in page_drafts:
        for draft in drafts:
            if not draft.lines:
                add(page_no, draft.segment_type, draft.text, draft.raw_text, draft.row_headers, tuple(stack))
                continue
            pending: list[str] = []
            pending_run: int | None = None
            for line in draft.lines:
                run = plan.line_runs[flat]
                flat += 1
                if pending and run != pending_run:
                    flush(page_no, pending, pending_run)
                    pending = []
                pending.append(line.text)
                pending_run = run
            if pending:
                flush(page_no, pending, pending_run)

    return segments, plan.detection, dict(counts)


# ============================================================================
# 跨页段落续接（任务 4.6）
# ============================================================================


def join_cross_page_paragraphs(segments: list[Segment]) -> list[Segment]:
    """跨页续接合并（任务 4.6）。

    合并条件（都满足才合并，相邻的两个 prose 片段之间）：
        - 页码连续（第 n 页与第 n+1 页）
        - heading_path 相同（标题阻断续接，需求 4.1）
        - 上一段的末尾不是句末标点（。！？；. ! ? ;，允许其后有右引号或右括号）
        - 下一段开头不是项目符号或编号（如 "• "、"1."、"a)"、"第3步"、"Step 4"）
        - 两段的边缘行（上一段最后一行、下一段第一行）不是版本行、页码行或重复行

    重复行：在同一文档的另一页也出现的行，比较时数字统一替换为 #，所以两页文档中
    "Publication Date: 09/17/2025 1" 与 "... 2" 视为同一行。页眉、页脚在两页文档中不会被清洗删除，靠这条规则挡住。

    表格片段不参与续接。合并后 location 为 "pX-Y"，source_parts 记录每页的 (位置, 文字)，
    segment_id 沿用第一段。输入片段不会被修改。
    """
    if not segments:
        return []

    repeated_pages = _repeated_edge_pages(segments)
    result: list[Segment] = []
    buffer: list[Segment] = []
    for seg in segments:
        if buffer and _can_merge(buffer[-1], seg, repeated_pages):
            buffer.append(seg)
            continue
        if buffer:
            result.append(_join_buffer(buffer))
        buffer = [seg]
    if buffer:
        result.append(_join_buffer(buffer))
    return result


def _join_buffer(buffer: list[Segment]) -> Segment:
    """把一组可续接的片段合并为一个片段；只有一个片段时原样返回。"""
    if len(buffer) == 1:
        return buffer[0]

    first = buffer[0]
    first_page = _extract_page_number(first.location)
    last_page = _extract_page_number(buffer[-1].location)
    if first_page is not None and last_page is not None:
        merged_location = f"p{first_page}-{last_page}"
    else:
        merged_location = first.location

    return Segment(
        segment_id=first.segment_id,
        doc_id=first.doc_id,
        source_name=first.source_name,
        location=merged_location,
        segment_type=first.segment_type,
        text="\n".join(seg.text for seg in buffer),
        raw_text="\n".join(seg.raw_text for seg in buffer),
        heading_path=first.heading_path,
        row_headers=first.row_headers,
        content_hash=first.content_hash,
        source_parts=tuple((seg.location, seg.text) for seg in buffer),
    )


_SENTENCE_END_CHARS = frozenset("。！？；.!?;")
_CLOSING_CHARS = frozenset("”’」』）)]】》\"'")


def _ends_sentence(text: str) -> bool:
    """文字末尾是否为句末标点。末尾的右引号、右括号会先被去掉再判断。"""
    stripped = text.rstrip()
    while stripped and stripped[-1] in _CLOSING_CHARS:
        stripped = stripped[:-1].rstrip()
    return bool(stripped) and stripped[-1] in _SENTENCE_END_CHARS


def _masked_line_key(line: str) -> str:
    """重复行的比较键：连续空白合并，大小写统一，数字替换为 #。"""
    return re.sub(r"\d+", "#", " ".join(line.split()).casefold())


def _repeated_edge_pages(segments: list[Segment]) -> dict[str, set[int]]:
    """每个比较键出现的页码集合，用于判断边缘行是否在其他页重复出现。"""
    pages_by_key: dict[str, set[int]] = {}
    for seg in segments:
        page = _extract_page_number(seg.location)
        if page is None:
            continue
        for line in seg.text.split("\n"):
            if line.strip():
                pages_by_key.setdefault(_masked_line_key(line), set()).add(page)
    return pages_by_key


def _is_repeated_edge(line: str, page: int, pages_by_key: dict[str, set[int]]) -> bool:
    """边缘行是否在本页以外的其他页也出现。"""
    if not line.strip():
        return False
    return any(other != page for other in pages_by_key.get(_masked_line_key(line), ()))


def _can_merge(prev: Segment, curr: Segment, repeated_pages: dict[str, set[int]]) -> bool:
    """判断 prev 和 curr 是否可以续接合并。"""
    if prev.segment_type != "prose" or curr.segment_type != "prose":
        return False

    prev_page = _extract_page_number(prev.location)
    curr_page = _extract_page_number(curr.location)
    if prev_page is None or curr_page is None or curr_page != prev_page + 1:
        return False

    if prev.heading_path != curr.heading_path:
        return False

    if _ends_sentence(prev.text):
        return False

    prev_last_line = prev.text.rstrip().split("\n")[-1]
    curr_first_line = curr.text.lstrip().split("\n")[0]

    if _is_bullet_or_numbered(curr_first_line):
        return False
    if _is_version_line(prev_last_line) or _is_version_line(curr_first_line):
        return False
    if _is_page_number_line(prev_last_line) or _is_page_number_line(curr_first_line):
        return False
    if _is_repeated_edge(prev_last_line, prev_page, repeated_pages):
        return False
    if _is_repeated_edge(curr_first_line, curr_page, repeated_pages):
        return False

    return True


# 项目符号与编号：1.、1)、(1)、一、、（一）、a)、A.、第3步、步骤4、Step 4、•、·、-、*
_LIST_MARKER = re.compile(
    r"^(?:\d+[.)]|\(\d+\)|[A-Za-z][.)](?=\s)|[一二三四五六七八九十]+[、。]|[（(][一二三四五六七八九十]+[）)]"
    r"|第\s*\d+\s*步|步骤\s*\d+|step\s*\d+|[-•·・*])",
    re.IGNORECASE,
)


def _is_bullet_or_numbered(line: str) -> bool:
    """是否为项目符号或编号开头的行。"""
    return _LIST_MARKER.match(line) is not None


def _is_version_line(text: str) -> bool:
    """版本行：含 Issued on、as of、Effective date 等生效标记（英文，不区分大小写）。"""
    if not text:
        return False
    return re.search(r"(?<![A-Za-z])(?:issued\s+on|as\s+of|effective\s+date)(?![A-Za-z])", text, re.IGNORECASE) is not None


def _is_page_number_line(text: str) -> bool:
    """页码行：整行是页码或带 Page/#、第 # 页 等模式。"""
    if not text:
        return False
    stripped = text.strip()
    # 整行是数字
    if stripped.isdigit():
        return True
    # Page 1 of 4 / 第 1 页 等
    if re.fullmatch(r"(?:page\s+)?\d+\s*(?:of\s+\d+)?", stripped, re.IGNORECASE):
        return True
    if re.fullmatch(r"第\s*\d+\s*页", stripped):
        return True
    return False


def _extract_page_number(location: str) -> int | None:
    """从 location 提取页码（"p3"、"p12-15" 等）。"""
    match = re.search(r"p(\d+)", location)
    if match:
        return int(match.group(1))
    return None
