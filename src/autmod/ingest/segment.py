"""片段数据类（设计文档“Data Models”中的 Segment）。

片段是从源文档抽取出的最小结构单元，切块时作为输入。解析器（PDF、DOCX、XLSX、MD、HTML、TXT、CSV）
都输出这一类型。字段含义见设计文档：
- segment_id：f"{doc_id}:{index}"
- location：位置，例如 "p3"、"Sheet2!r14"、"第27段"
- text：当前使用的文字。解析器输出初始值；清洗（任务 2.7）可能删除其中的行；标准化（任务 2.8）
  把它替换为 normalize_text 的结果。抽取、切块、检索只读 text。表格行的 text 为“表头：值”形式。
- raw_text：原始记录，只用于溯源和调试。任何步骤都不修改它，也不从它重建 text。
- row_headers：表格行的表头到单元格值的映射；非表格片段为 None
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

SegmentType = Literal["prose", "heading", "step", "warning", "table_row", "sheet_row"]


@dataclass(frozen=True)
class Segment:
    segment_id: str
    doc_id: str
    source_name: str
    location: str
    segment_type: SegmentType
    text: str
    raw_text: str
    heading_path: tuple[str, ...]
    row_headers: dict[str, str] | None
    content_hash: str
    # 跨页续接合并后，每一页的原文（位置, 文字）。未合并的片段为空元组（任务 4.6）。
    source_parts: tuple[tuple[str, str], ...] = ()
