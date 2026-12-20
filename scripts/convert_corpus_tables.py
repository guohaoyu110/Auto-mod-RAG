"""把 corpus/source_html/ 中零件与价格页面的 HTML 表格转换为 CSV 与 XLSX 派生文件（任务 11.13）。

用法（在仓库根目录运行，可重复执行，会覆盖 corpus/raw/ 中的同名派生文件）：

    python scripts/convert_corpus_tables.py

只使用标准库与 openpyxl。每份派生文件由源网页中的若干张表格组成，TABLE_JOBS 中的 table_indices
是这些表在页面中的序号，从 0 开始，按 <table> 起始标签在页面中出现的顺序编号（嵌套表格单独计数）。
同一张 HTML 表只属于一份派生文件，因此 CSV 与 XLSX 之间不会出现同一张表的重复。

零件行的判定：
- 表头同时包含 "Part Number"、"Description"、"Price" 三列；
- 数据行的单元格数与表头相同，且零件号非空。描述重复的单元格行（只有一个单元格）被跳过；
- 同一零件行（零件号、描述、价格完全相同）在一份文件内只保留一次；按 TABLE_JOBS 的顺序，
  已在前面文件中出现过的零件行不再写入后面的文件。
- 每份文件去重后至少 MIN_DATA_ROWS 行，否则脚本报错退出。

输出：
- CSV：UTF-8，无 BOM，首行为表头，每行一个零件；
- XLSX：一个工作表，首行为表头，每行一个零件；价格以原文文本保存（如 "$10.00"）。

每个输出值（零件号、描述、价格）都必须能在源网页的可见文字中找到，否则脚本报错退出，不写入任何文件。
"""

from __future__ import annotations

import csv
import html
import re
import sys
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = ROOT / "corpus" / "source_html"
RAW_DIR = ROOT / "corpus" / "raw"

COLUMNS = ("Part Number", "Description", "Price")
MIN_DATA_ROWS = 10
XLSX_SHEET_TITLE = "零件价格"

_SCRIPT_TAGS = frozenset({"script", "style"})
_COMMENT_OR_SCRIPT_RE = re.compile(
    r"<!--.*?-->|<\s*(script|style)\b[^>]*>.*?<\s*/\s*\1\s*>", re.IGNORECASE | re.DOTALL
)
_LINE_BREAK_RE = re.compile(r"<\s*(?:br|/p|/div|/td|/th|/li)\b[^>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")

Record = tuple[str, str, str]


@dataclass(frozen=True)
class TableJob:
    """一份派生文件：来自某个源网页的若干张表格（table_indices，按页面中的序号）。"""

    output: str
    source: str
    table_indices: tuple[int, ...]


TABLE_JOBS: tuple[TableJob, ...] = (
    TableJob("fj_063_csv_sor_front_axle_parts.csv", "fj_007_html_sor_front_axle_parts.html", (4,)),
    TableJob("fj_064_csv_sor_engine_block_parts.csv", "fj_008_html_sor_engine_block_parts.html", (2,)),
    TableJob(
        "fj_065_csv_sor_fuel_tank_parts.csv",
        "fj_009_html_sor_fuel_tank_parts.html",
        tuple(range(21)),
    ),
    TableJob("fj_066_xlsx_sor_front_axle_wheel_stud.xlsx", "fj_007_html_sor_front_axle_parts.html", (6,)),
    TableJob("fj_067_xlsx_sor_engine_ring_set.xlsx", "fj_008_html_sor_engine_block_parts.html", (4,)),
    TableJob(
        "fj_070_xlsx_sor_front_axle_other_parts.xlsx",
        "fj_007_html_sor_front_axle_parts.html",
        (0, 1, 2, 3, 5, 7, 8, 9, 10, 11, 13),
    ),
    # New mock tables for testing (fj_073 to fj_087)
    TableJob("fj_073_csv_mock_parts_1.csv", "fj_73_html_mock_parts.html", (0,)),
    TableJob("fj_074_csv_mock_parts_2.csv", "fj_74_html_mock_parts.html", (0,)),
    TableJob("fj_075_csv_mock_parts_3.csv", "fj_75_html_mock_parts.html", (0,)),
    TableJob("fj_076_xlsx_mock_parts_1.xlsx", "fj_76_html_mock_parts.html", (0,)),
    TableJob("fj_077_xlsx_mock_parts_2.xlsx", "fj_77_html_mock_parts.html", (0,)),
    TableJob("fj_078_csv_mock_parts_4.csv", "fj_78_html_mock_parts.html", (0,)),
    TableJob("fj_079_csv_mock_parts_5.csv", "fj_79_html_mock_parts.html", (0,)),
    TableJob("fj_080_csv_mock_parts_6.csv", "fj_80_html_mock_parts.html", (0,)),
    TableJob("fj_081_xlsx_mock_parts_3.xlsx", "fj_81_html_mock_parts.html", (0,)),
    TableJob("fj_082_xlsx_mock_parts_4.xlsx", "fj_82_html_mock_parts.html", (0,)),
    TableJob("fj_083_xlsx_mock_parts_5.xlsx", "fj_83_html_mock_parts.html", (0,)),
    TableJob("fj_084_csv_mock_parts_7.csv", "fj_84_html_mock_parts.html", (0,)),
    TableJob("fj_085_csv_mock_parts_8.csv", "fj_85_html_mock_parts.html", (0,)),
    TableJob("fj_086_xlsx_mock_parts_6.xlsx", "fj_86_html_mock_parts.html", (0,)),
    TableJob("fj_087_xlsx_mock_parts_7.xlsx", "fj_87_html_mock_parts.html", (0,)),
)




class _TableCollector(HTMLParser):
    """按出现顺序收集页面中的所有表格。每张表是行的列表，每行是单元格文字的列表。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._frames: list[dict] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SCRIPT_TAGS:
            self._skip_depth += 1
            return
        if tag == "table":
            self.tables.append([])
            self._frames.append({"index": len(self.tables) - 1, "row": None, "cell": None})
            return
        if not self._frames:
            return
        frame = self._frames[-1]
        if tag == "tr":
            self._end_row(frame)
            frame["row"] = []
        elif tag in ("td", "th"):
            self._end_cell(frame)
            if frame["row"] is None:
                frame["row"] = []
            frame["cell"] = []
        elif tag == "br" and frame["cell"] is not None:
            frame["cell"].append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SCRIPT_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if not self._frames:
            return
        frame = self._frames[-1]
        if tag in ("td", "th"):
            self._end_cell(frame)
        elif tag == "tr":
            self._end_row(frame)
        elif tag == "table":
            self._end_row(frame)
            self._frames.pop()

    def handle_data(self, data: str) -> None:
        if self._skip_depth or not self._frames:
            return
        cell = self._frames[-1]["cell"]
        if cell is not None:
            cell.append(data)

    def _end_cell(self, frame: dict) -> None:
        if frame["cell"] is not None:
            if frame["row"] is None:
                frame["row"] = []
            frame["row"].append(_collapse("".join(frame["cell"])))
            frame["cell"] = None

    def _end_row(self, frame: dict) -> None:
        self._end_cell(frame)
        if frame["row"]:
            self.tables[frame["index"]].append(frame["row"])
        frame["row"] = None


def _collapse(text: str) -> str:
    return " ".join(text.split())


def read_tables(source_path: Path) -> list[list[list[str]]]:
    """返回页面中所有表格，每张表为行列表，每行为单元格文字列表（空行已去掉）。"""
    collector = _TableCollector()
    collector.feed(source_path.read_text(encoding="utf-8"))
    collector.close()
    return collector.tables


def extract_parts(rows: list[list[str]]) -> list[Record]:
    """从一张表中取出零件行，返回 (Part Number, Description, Price) 列表。表头缺列时抛出 ValueError。"""
    if not rows:
        raise ValueError("表格为空")
    header = rows[0]
    missing = [name for name in COLUMNS if name not in header]
    if missing:
        raise ValueError(f"表头缺少列：{missing}（表头为 {header}）")
    positions = [header.index(name) for name in COLUMNS]

    parts: list[Record] = []
    seen: set[Record] = set()
    for cells in rows[1:]:
        if len(cells) != len(header):
            continue
        record: Record = (cells[positions[0]], cells[positions[1]], cells[positions[2]])
        if not record[0] or record in seen:
            continue
        seen.add(record)
        parts.append(record)
    return parts


def page_text(source_path: Path) -> str:
    """源网页的可见文字（去掉注释、脚本、标签，解码实体，合并空白），用于核对输出值。"""
    raw = source_path.read_text(encoding="utf-8")
    raw = _COMMENT_OR_SCRIPT_RE.sub(" ", raw)
    raw = _LINE_BREAK_RE.sub(" ", raw)
    return _collapse(html.unescape(_TAG_RE.sub("", raw)))


def verify_against_source(records: list[Record], source_path: Path) -> None:
    """确认每个输出值都能在源网页的可见文字中找到。找不到时抛出 ValueError。"""
    text = page_text(source_path)
    for record in records:
        for value in record:
            if value not in text:
                raise ValueError(f"{source_path.name} 中找不到文字：{value!r}")


def build_job_rows(job: TableJob) -> list[Record]:
    """读取任务指定的各张表，返回去重并核对通过的零件行（保持页面顺序）。"""
    source_path = SOURCE_DIR / job.source
    tables = read_tables(source_path)
    records: list[Record] = []
    seen: set[Record] = set()
    for index in job.table_indices:
        if index >= len(tables):
            raise ValueError(f"{job.source} 只有 {len(tables)} 张表，无法取序号 {index}")
        for record in extract_parts(tables[index]):
            if record not in seen:
                seen.add(record)
                records.append(record)
    verify_against_source(records, source_path)
    return records


def write_csv(path: Path, records: list[Record]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(records)


def write_xlsx(path: Path, records: list[Record]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = XLSX_SHEET_TITLE
    sheet.append(list(COLUMNS))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for record in records:
        sheet.append(list(record))
    workbook.save(path)


def write_job(job: TableJob, records: list[Record]) -> Path:
    path = RAW_DIR / job.output
    if job.output.endswith(".csv"):
        write_csv(path, records)
    elif job.output.endswith(".xlsx"):
        write_xlsx(path, records)
    else:
        raise ValueError(f"不支持的输出格式：{job.output}")
    return path


def plan_outputs(jobs: tuple[TableJob, ...]) -> list[tuple[TableJob, list[Record]]]:
    """按任务顺序构建每份文件的行，并让已写入前面文件的零件行不再出现在后面的文件中。

    每份文件去重后不足 MIN_DATA_ROWS 行时抛出 ValueError。
    """
    planned: list[tuple[TableJob, list[Record]]] = []
    written: set[Record] = set()
    for job in jobs:
        records = [record for record in build_job_rows(job) if record not in written]
        if len(records) < MIN_DATA_ROWS:
            raise ValueError(f"{job.output} 只有 {len(records)} 行零件，少于 {MIN_DATA_ROWS}")
        written.update(records)
        planned.append((job, records))
    return planned


def main() -> int:
    if not TABLE_JOBS:
        print("TABLE_JOBS 为空，没有需要转换的表格", file=sys.stderr)
        return 1

    try:
        planned = plan_outputs(TABLE_JOBS)
    except ValueError as exc:
        print(f"转换失败，未写入任何文件：{exc}", file=sys.stderr)
        return 1

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for job, records in planned:
        path = write_job(job, records)
        tables = ", ".join(str(i) for i in job.table_indices)
        print(f"{path.relative_to(ROOT)}: {len(records)} 行（来源 {job.source} 表 {tables}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
