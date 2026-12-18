"""表格行的共享辅助函数，供 DOCX 与 PPTX 解析器使用。
- header_names：把表头单元格转为唯一的字段名。
- row_text：把一行的值拼成 "表头：值；表头：值" 形式的 text，每个合并单元格只输出一次。
"""
from __future__ import annotations

_CELL_SEPARATOR = "；"
_KEY_VALUE_SEPARATOR = "："


def header_names(header: list[str]) -> list[str]:
    """表头名称：去掉换行并合并空白；空表头记为"列<序号>"；重复的表头加"#<次序>"后缀，避免映射时丢值。"""
    names: list[str] = []
    counts: dict[str, int] = {}
    for col_index, raw in enumerate(header, start=1):
        name = " ".join(raw.split()) or f"列{col_index}"
        counts[name] = counts.get(name, 0) + 1
        if counts[name] > 1:
            name = f"{name}#{counts[name]}"
        names.append(name)
    return names


def row_text(header_names: list[str], values: list[str], origins: list[int | None]) -> str:
    """表格行的文字：每个非空的物理单元格输出一次"表头：值"，用分号连接。"""
    pairs: list[str] = []
    seen_origins: set[int] = set()
    for name, value, origin in zip(header_names, values, origins):
        if not value:
            continue
        if origin is not None:
            if origin in seen_origins:
                continue
            seen_origins.add(origin)
        pairs.append(f"{name}{_KEY_VALUE_SEPARATOR}{value}")
    return _CELL_SEPARATOR.join(pairs)
