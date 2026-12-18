"""单元测试共用的样例文件。所有文件都生成在 pytest 的 tmp_path 中，不写入 corpus/。"""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook
from reportlab.pdfgen import canvas


def _write_pdf(path: Path) -> None:
    pdf = canvas.Canvas(str(path))
    pdf.setFont("Helvetica", 10)
    pdf.drawString(72, 760, "Install the brake pads with the car lifted.")
    xs, ys = [72.0, 192.0, 312.0], [700.0, 678.0, 656.0]
    pdf.grid(xs, ys)
    rows = [["Part", "Price"], ["BRK-1234A", "1200"]]
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            pdf.drawString(xs[c] + 4, ys[r] - 15, value)
    pdf.showPage()
    pdf.save()


def _write_docx(path: Path) -> None:
    document = Document()
    document.add_heading("Install guide", level=1)
    document.add_paragraph("Remove the old pads first.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "SKU"
    table.cell(0, 1).text = "Price"
    table.cell(1, 0).text = "BRK-1234A"
    table.cell(1, 1).text = "1200"
    document.save(str(path))


def _write_xlsx(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "报价"
    sheet.append(["SKU", "价格"])
    sheet.append(["BRK-1234A", 1200])
    workbook.save(str(path))


SAMPLE_TEXT: dict[str, str] = {
    "guide.md": "# 安装指南\n\n先断开蓄电池。\n\n| 型号 | 价格 |\n|---|---|\n| BRK-1234A | 1200 |\n",
    "faq.html": "<h1>故障排查</h1><p>刹车异响。</p><table><tr><th>编码</th></tr><tr><td>BRK-1234A</td></tr></table>",
    "notes.txt": "第一段正文。\n\n第二段正文。\n",
    "prices.csv": "型号,价格\nBRK-1234A,1200\n",
}


@pytest.fixture
def source_samples(tmp_path: Path) -> dict[str, Path]:
    """为每种支持的格式生成一份小样例。返回 {文件名: 路径}。"""
    samples: dict[str, Path] = {}
    pdf_path = tmp_path / "manual.pdf"
    _write_pdf(pdf_path)
    samples["manual.pdf"] = pdf_path

    docx_path = tmp_path / "install.docx"
    _write_docx(docx_path)
    samples["install.docx"] = docx_path

    xlsx_path = tmp_path / "quote.xlsx"
    _write_xlsx(xlsx_path)
    samples["quote.xlsx"] = xlsx_path

    for name, text in SAMPLE_TEXT.items():
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        samples[name] = path
    return samples
