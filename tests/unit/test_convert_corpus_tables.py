"""scripts/convert_corpus_tables.py 的单元测试（任务 11.13）。

网页样例写在 tmp_path 中；最后一个测试读取 corpus/raw/ 中已生成的派生文件，确认它们能被解析器读取。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from autmod.ingest.parse_text import parse_csv
from autmod.ingest.parse_xlsx import parse_xlsx

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "convert_corpus_tables.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("convert_corpus_tables", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


convert = _load_script()

HEADER = "<tr><td>Buy</td><td>Part Number</td><td>Description</td><td>Price</td></tr>"


def _product(part: str, desc: str, price: str) -> str:
    return (
        f"<tr><td>Add to Cart</td><td>{part}</td>"
        f"<td>{desc}</td><td>{price}</td></tr>"
    )


PAGE_HTML = (
    "<html><body>"
    "<!-- <table><tr><td>Hidden Part</td></tr></table> -->"
    "<script>var x = 'Script Text';</script>"
    "<table>"
    + HEADER
    + _product("223-25", "Repair <b>Manual</b><br>Disc brake", "$10.00")
    + "<tr><td>Repair Manual Disc brake</td></tr>"
    + _product("223-25", "Repair Manual Disc brake", "$10.00")
    + "</table>"
    "<table><tr><td>Name</td></tr><tr><td>Ignored</td></tr></table>"
    "</body></html>"
)


def _write_page(directory: Path, name: str = "page.html", html: str = PAGE_HTML) -> Path:
    path = directory / name
    path.write_text(html, encoding="utf-8")
    return path


def test_read_tables_returns_tables_in_document_order_and_ignores_comments_and_scripts(tmp_path):
    page = _write_page(tmp_path)

    tables = convert.read_tables(page)

    assert len(tables) == 2
    assert tables[0][0] == ["Buy", "Part Number", "Description", "Price"]
    assert tables[0][1] == ["Add to Cart", "223-25", "Repair Manual Disc brake", "$10.00"]
    assert tables[1] == [["Name"], ["Ignored"]]


def test_extract_parts_keeps_product_rows_and_drops_description_and_duplicate_rows(tmp_path):
    page = _write_page(tmp_path)
    table = convert.read_tables(page)[0]

    parts = convert.extract_parts(table)

    assert parts == [("223-25", "Repair Manual Disc brake", "$10.00")]


def test_extract_parts_rejects_table_without_part_columns():
    rows = [["Name", "Size"], ["Shock", "Rear"]]

    with pytest.raises(ValueError, match="缺少列"):
        convert.extract_parts(rows)


def test_verify_against_source_rejects_text_that_only_appears_in_comments(tmp_path):
    page = _write_page(tmp_path)

    convert.verify_against_source([("223-25", "Repair Manual Disc brake", "$10.00")], page)
    with pytest.raises(ValueError, match="Hidden Part"):
        convert.verify_against_source([("223-25", "Hidden Part", "$10.00")], page)


def test_plan_outputs_removes_rows_already_written_to_earlier_files(tmp_path, monkeypatch):
    html = (
        "<html><body>"
        "<table>" + HEADER
        + _product("P-1", "First", "$1.00")
        + _product("P-2", "Second", "$2.00")
        + "</table>"
        "<table>" + HEADER
        + _product("P-2", "Second", "$2.00")
        + _product("P-3", "Third", "$3.00")
        + _product("P-4", "Fourth", "$4.00")
        + "</table></body></html>"
    )
    _write_page(tmp_path, "two_tables.html", html)
    monkeypatch.setattr(convert, "SOURCE_DIR", tmp_path)
    monkeypatch.setattr(convert, "MIN_DATA_ROWS", 2)
    jobs = (
        convert.TableJob("a.csv", "two_tables.html", (0,)),
        convert.TableJob("b.csv", "two_tables.html", (1,)),
    )

    planned = convert.plan_outputs(jobs)

    assert planned[0][1] == [("P-1", "First", "$1.00"), ("P-2", "Second", "$2.00")]
    assert planned[1][1] == [("P-3", "Third", "$3.00"), ("P-4", "Fourth", "$4.00")]


def test_plan_outputs_fails_when_a_file_has_fewer_rows_than_minimum(tmp_path, monkeypatch):
    _write_page(tmp_path)
    monkeypatch.setattr(convert, "SOURCE_DIR", tmp_path)

    with pytest.raises(ValueError, match="少于"):
        convert.plan_outputs((convert.TableJob("a.csv", "page.html", (0,)),))


def test_csv_and_xlsx_outputs_parse_with_project_parsers(tmp_path):
    records = [
        ("080-06A", "Front axle hub flange", "$60.99"),
        ("080-06A-KIT", "Kit with snap ring", "$130.00"),
    ]
    csv_path = tmp_path / "out.csv"
    xlsx_path = tmp_path / "out.xlsx"

    convert.write_csv(csv_path, records)
    convert.write_xlsx(xlsx_path, records)

    csv_result = parse_csv(csv_path)
    xlsx_result = parse_xlsx(xlsx_path, doc_id="doc-out")
    assert len(csv_result.segments) == 2
    assert csv_result.segments[1].row_headers == {
        "Part Number": "080-06A-KIT",
        "Description": "Kit with snap ring",
        "Price": "$130.00",
    }
    assert [s.sheet_name for s in xlsx_result.sheets] == [convert.XLSX_SHEET_TITLE]
    assert xlsx_result.segments[0].row_headers["Price"] == "$60.99"


def test_generated_corpus_files_exist_and_parse_with_segments():
    raw_dir = convert.RAW_DIR
    for job in convert.TABLE_JOBS:
        path = raw_dir / job.output
        assert path.exists(), job.output
        if job.output.endswith(".csv"):
            count = len(parse_csv(path).segments)
        else:
            count = len(parse_xlsx(path, doc_id=job.output).segments)
        assert count >= convert.MIN_DATA_ROWS, job.output
