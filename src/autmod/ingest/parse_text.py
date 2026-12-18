"""文本类源文档解析：Markdown、HTML、TXT、CSV（任务 2.4）。

编码：先按 UTF-8 解码（去掉 BOM），失败后回退到 GB18030。实际使用的编码记录在
TextParseResult.encoding 中，供批次报告使用（需求 1.1）。两种编码都失败时抛出 SourceReadError。

片段规则：
- Markdown：`#` 标题生成 heading 片段；段落生成 prose 片段；管道表格的每个数据行生成 table_row 片段。
  代码围栏内的内容原样作为 prose，不做标题或表格识别。
  `data:` URI 图片（如 base64 编码的 SVG）不是文字，解析前整体删除，只保留方括号中的说明文字。
  因此 Markdown 片段的 text 与 raw_text 都不含这些数据。链接本身（如 `[text](/url)`）保留。
- HTML：h1 到 h6 生成 heading；p 生成 prose；table 的每个数据行生成 table_row。表格第一行为表头
  （不论单元格是 th 还是 td）。script 与 style 的内容被忽略。
- TXT：按空行分段，每段生成 prose。文本不识别标题。
- CSV：首行为表头，每个数据行生成 table_row。

heading_path：标题片段的 heading_path 包含它自己，表示它开启的章节路径；其后的片段共享同一路径。

location：
- MD、TXT 为 "para <n>"，HTML 为 "html <n>"，n 是该文档中片段的顺序号（从 1 开始）。
- CSV 为 "row <n>"，n 是数据行在文件中的序号（从 1 开始，不含表头；空行计入序号但不生成片段）。

表格行的 text 写成“表头：值”的形式，各对之间用“；”分隔，空值不输出。raw_text 保留该行的原始写法。
text 目前只做首尾空白去除；全角、空白合并等标准化由清洗步骤（任务 2.8）负责。

doc_id 默认取源文件内容的 SHA-256。content_hash 为源文件字节的 SHA-256（需求 1.4）。
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from autmod.ingest.segment import Segment, SegmentType

FALLBACK_ENCODING = "gb18030"

# 图片的 data: URI（如 base64 编码的 SVG 或 GIF）不是文字。形如 ![说明](data:...) 或 ![说明](data:... "标题")。
# 说明部分可以跨行，data: 部分不含空白和右括号（base64 字符集中没有这些字符）。
_DATA_URI_IMAGE_RE = re.compile(r'!\[([^\]]*)\]\(\s*data:[^\s()]*(?:\s+"[^"]*")?\s*\)')
_HEADING_LINE_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_UNESCAPED_PIPE_RE = re.compile(r"(?<!\\)\|")
_WHITESPACE_RE = re.compile(r"\s+")
_HTML_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_HTML_SKIP_TAGS = frozenset({"script", "style"})


class SourceReadError(Exception):
    """源文档无法读取或无法解码。消息中包含文件名和原因。"""


@dataclass(frozen=True)
class TextParseResult:
    source_name: str
    doc_id: str
    content_hash: str
    encoding: str
    segments: list[Segment] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 读取与解码
# ---------------------------------------------------------------------------


def decode_text(data: bytes, source_name: str = "<bytes>") -> tuple[str, str]:
    """把字节解码为文本，返回 (文本, 实际使用的编码名)。

    先按 UTF-8 解码（utf-8-sig 会去掉 BOM），失败后回退到 GB18030。两者都失败时抛出 SourceReadError。
    """
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode(FALLBACK_ENCODING), FALLBACK_ENCODING
    except UnicodeDecodeError as exc:
        raise SourceReadError(
            f"{source_name}：UTF-8 与 {FALLBACK_ENCODING} 解码均失败（位置 {exc.start}，{exc.reason}）"
        ) from None


def _read_source_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        raise SourceReadError(f"{path.name}：文件不存在（{path}）") from None
    except OSError as exc:
        raise SourceReadError(f"{path.name}：无法读取（{exc.strerror or exc}）") from exc


@dataclass(frozen=True)
class _DocContext:
    doc_id: str
    source_name: str
    content_hash: str


def _load(path: Path | str, doc_id: str | None) -> tuple[_DocContext, str, str]:
    p = Path(path)
    data = _read_source_bytes(p)
    text, encoding = decode_text(data, p.name)
    content_hash = hashlib.sha256(data).hexdigest()
    ctx = _DocContext(doc_id=doc_id or content_hash, source_name=p.name, content_hash=content_hash)
    return ctx, text, encoding


def _segment(
    ctx: _DocContext,
    number: int,
    location: str,
    segment_type: SegmentType,
    text: str,
    raw_text: str,
    heading_path: tuple[str, ...],
    row_headers: dict[str, str] | None = None,
) -> Segment:
    return Segment(
        segment_id=f"{ctx.doc_id}:{number}",
        doc_id=ctx.doc_id,
        source_name=ctx.source_name,
        location=location,
        segment_type=segment_type,
        text=text,
        raw_text=raw_text,
        heading_path=heading_path,
        row_headers=row_headers,
        content_hash=ctx.content_hash,
    )


# ---------------------------------------------------------------------------
# 表格辅助
# ---------------------------------------------------------------------------


def _map_row(headers: Sequence[str], cells: Sequence[str]) -> dict[str, str]:
    """把表头与单元格一一对应。缺失的单元格记为空串；多出的列以“列n”命名。重复表头加“#2”等后缀。"""
    result: dict[str, str] = {}
    for idx in range(max(len(headers), len(cells))):
        key = headers[idx] if idx < len(headers) else ""
        if not key:
            key = f"列{idx + 1}"
        unique = key
        suffix = 2
        while unique in result:
            unique = f"{key}#{suffix}"
            suffix += 1
        result[unique] = cells[idx] if idx < len(cells) else ""
    return result


def _row_text(row_headers: dict[str, str]) -> str:
    return "；".join(f"{key}：{value}" for key, value in row_headers.items() if value)


def _split_pipe_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [cell.replace("\\|", "|").strip() for cell in _UNESCAPED_PIPE_RE.split(s)]


def _collapse(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def _strip_data_uri_images(text: str) -> str:
    """把 data: URI 图片替换为它的说明文字；没有说明文字时整体删除。"""
    return _DATA_URI_IMAGE_RE.sub(lambda match: match.group(1), text)


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------


def parse_markdown(path: Path | str, *, doc_id: str | None = None) -> TextParseResult:
    """解析 Markdown 文件，输出 heading、prose 和 table_row 片段。

    data: URI 图片在按行切分前整体处理，因为图片说明文字可能跨行。
    """
    ctx, text, encoding = _load(path, doc_id)
    text = _strip_data_uri_images(text)
    segments: list[Segment] = []
    heading_stack: list[tuple[int, str]] = []
    para: list[str] = []

    def current_path() -> tuple[str, ...]:
        return tuple(title for _, title in heading_stack)

    def emit(
        segment_type: SegmentType,
        body: str,
        raw: str,
        path_: tuple[str, ...],
        row: dict[str, str] | None = None,
    ) -> None:
        n = len(segments) + 1
        segments.append(_segment(ctx, n, f"para {n}", segment_type, body.strip(), raw, path_, row))

    def flush_para() -> None:
        if para:
            raw = "\n".join(line.rstrip() for line in para)
            if raw.strip():
                emit("prose", raw, raw, current_path())
            para.clear()

    lines = text.splitlines()
    fence: str | None = None  # 当前打开的围栏标记，例如 "```"
    i = 0
    while i < len(lines):
        line = lines[i]

        if fence is not None:
            para.append(line)
            stripped = line.strip()
            if stripped.startswith(fence[0] * 3) and set(stripped) == {fence[0]}:
                fence = None
            i += 1
            continue

        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            flush_para()
            fence = fence_match.group(1)
            para.append(line)
            i += 1
            continue

        if not line.strip():
            flush_para()
            i += 1
            continue

        heading = _HEADING_LINE_RE.match(line)
        if heading:
            flush_para()
            level = len(heading.group(1))
            title = heading.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            emit("heading", title, line, current_path())
            i += 1
            continue

        if (
            "|" in line
            and i + 1 < len(lines)
            and "|" in lines[i + 1]
            and _TABLE_SEPARATOR_RE.match(lines[i + 1])
        ):
            flush_para()
            headers = _split_pipe_row(line)
            j = i + 2
            while j < len(lines) and lines[j].strip() and "|" in lines[j]:
                cells = _split_pipe_row(lines[j])
                row = _map_row(headers, cells)
                if any(cells):
                    emit("table_row", _row_text(row), lines[j], current_path(), row)
                j += 1
            i = j
            continue

        para.append(line)
        i += 1

    flush_para()
    return TextParseResult(ctx.source_name, ctx.doc_id, ctx.content_hash, encoding, segments)


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------


class _HtmlBlockCollector(HTMLParser):
    """把 HTML 收集为按文档顺序排列的块：("heading", 级别, 文字)、("prose", 文字)、("table", 行列表)。

    嵌套表格的内容被压平到外层单元格中。script 和 style 的内容被忽略。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple] = []
        self._skip_depth = 0
        self._heading_level: int | None = None
        self._heading_buf: list[str] = []
        self._p_buf: list[str] | None = None
        self._table_depth = 0
        self._table_rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    # -- 文本块的开始与结束 -------------------------------------------------

    def _flush_heading(self) -> None:
        if self._heading_level is not None:
            title = _collapse("".join(self._heading_buf))
            if title:
                self.blocks.append(("heading", self._heading_level, title))
            self._heading_level = None
            self._heading_buf = []

    def _flush_paragraph(self) -> None:
        if self._p_buf is not None:
            body = _collapse("".join(self._p_buf))
            if body:
                self.blocks.append(("prose", body))
            self._p_buf = None

    def _flush_text_blocks(self) -> None:
        # 新的块级标签开始时，未闭合的标题或段落按 HTML 的自动关闭规则结束。
        self._flush_heading()
        self._flush_paragraph()

    def _close_cell(self) -> None:
        if self._cell is not None:
            if self._row is None:
                self._row = []
            self._row.append(_collapse("".join(self._cell)))
            self._cell = None

    def _close_row(self) -> None:
        self._close_cell()
        if self._row:
            self._table_rows.append(self._row)
        self._row = None

    def _close_table(self) -> None:
        self._close_row()
        if self._table_rows:
            self.blocks.append(("table", self._table_rows))
        self._table_rows = []

    # -- HTMLParser 回调 ----------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _HTML_SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return

        if tag == "table":
            if self._table_depth == 0:
                self._flush_text_blocks()
            self._table_depth += 1
            return

        if self._table_depth > 1:
            # 嵌套表格：只把文字压平到外层单元格。
            if tag == "br" and self._cell is not None:
                self._cell.append(" ")
            return

        if self._table_depth == 1:
            if tag == "tr":
                self._close_row()
                self._row = []
            elif tag in ("td", "th"):
                self._close_cell()
                if self._row is None:
                    self._row = []
                self._cell = []
            elif tag in ("p", "br") and self._cell is not None:
                self._cell.append(" ")
            return

        if tag in _HTML_HEADING_TAGS:
            self._flush_text_blocks()
            self._heading_level = int(tag[1])
            self._heading_buf = []
        elif tag == "p":
            self._flush_text_blocks()
            self._p_buf = []
        elif tag == "br" and self._p_buf is not None:
            self._p_buf.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _HTML_SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return

        if tag == "table":
            if self._table_depth > 0:
                self._table_depth -= 1
                if self._table_depth == 0:
                    self._close_table()
            return

        if self._table_depth > 1:
            return

        if self._table_depth == 1:
            if tag in ("td", "th"):
                self._close_cell()
            elif tag == "tr":
                self._close_row()
            return

        if tag in _HTML_HEADING_TAGS:
            self._flush_heading()
        elif tag == "p":
            self._flush_paragraph()

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._cell is not None:
            self._cell.append(data)
        elif self._heading_level is not None:
            self._heading_buf.append(data)
        elif self._p_buf is not None:
            self._p_buf.append(data)

    def close(self) -> None:
        super().close()
        self._close_table()
        self._flush_text_blocks()


def parse_html(path: Path | str, *, doc_id: str | None = None) -> TextParseResult:
    """解析 HTML 文件，输出 heading、prose 和 table_row 片段。"""
    ctx, text, encoding = _load(path, doc_id)
    collector = _HtmlBlockCollector()
    collector.feed(text)
    collector.close()

    segments: list[Segment] = []
    heading_stack: list[tuple[int, str]] = []

    def current_path() -> tuple[str, ...]:
        return tuple(title for _, title in heading_stack)

    def emit(
        segment_type: SegmentType,
        body: str,
        raw: str,
        path_: tuple[str, ...],
        row: dict[str, str] | None = None,
    ) -> None:
        n = len(segments) + 1
        segments.append(_segment(ctx, n, f"html {n}", segment_type, body, raw, path_, row))

    for block in collector.blocks:
        kind = block[0]
        if kind == "heading":
            _, level, title = block
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            emit("heading", title, title, current_path())
        elif kind == "prose":
            body = block[1]
            emit("prose", body, body, current_path())
        elif kind == "table":
            rows: list[list[str]] = block[1]
            headers = rows[0]
            for cells in rows[1:]:
                if not any(cells):
                    continue
                row = _map_row(headers, cells)
                emit("table_row", _row_text(row), " | ".join(cells), current_path(), row)

    return TextParseResult(ctx.source_name, ctx.doc_id, ctx.content_hash, encoding, segments)


# ---------------------------------------------------------------------------
# TXT
# ---------------------------------------------------------------------------


def parse_txt(path: Path | str, *, doc_id: str | None = None) -> TextParseResult:
    """解析纯文本：按空行分段，每段生成一个 prose 片段，位置为 "para <n>"。"""
    ctx, text, encoding = _load(path, doc_id)
    segments: list[Segment] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            raw = "\n".join(line.rstrip() for line in para)
            n = len(segments) + 1
            segments.append(_segment(ctx, n, f"para {n}", "prose", raw.strip(), raw, ()))
            para.clear()

    for line in text.splitlines():
        if line.strip():
            para.append(line)
        else:
            flush()
    flush()

    return TextParseResult(ctx.source_name, ctx.doc_id, ctx.content_hash, encoding, segments)


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


def parse_csv(path: Path | str, *, doc_id: str | None = None) -> TextParseResult:
    """解析 CSV：首行为表头，每个非空数据行生成一个 table_row 片段，位置为 "row <n>"。"""
    ctx, text, encoding = _load(path, doc_id)
    segments: list[Segment] = []
    try:
        records = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise SourceReadError(f"{ctx.source_name}：CSV 解析失败（{exc}）") from None

    if records:
        headers = [cell.strip() for cell in records[0]]
        for record_no, record in enumerate(records[1:], start=1):
            cells = [cell.strip() for cell in record]
            if not any(cells):
                continue
            row = _map_row(headers, cells)
            n = len(segments) + 1
            segments.append(
                _segment(
                    ctx,
                    n,
                    f"row {record_no}",
                    "table_row",
                    _row_text(row),
                    ",".join(record),
                    (),
                    row,
                )
            )

    return TextParseResult(ctx.source_name, ctx.doc_id, ctx.content_hash, encoding, segments)
