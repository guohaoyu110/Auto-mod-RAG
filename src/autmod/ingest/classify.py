"""章节边界识别与知识类别注记。

章节识别（PDF 专用）
----------------
PDF 文档在切块前，先识别标题层级，作为切块的最高优先级边界。

正文字号统计
    用 pdfplumber 的字符级信息（字号、字体名、是否含 Bold）识别标题。
    统计正文字号：全文档正文字符中出现最多的字号（不含表格区域）。

候选标题识别
    候选标题：字号 ≥ 正文字号 × 1.25，或粗体字符占比 ≥ 0.8 且字号 ≥ 正文字号。
    粗体字体名：含 Bold、Black、Heavy、Semibold、Demi。
    排除：纯数字行、页码行、版本行、3 页以上重复的行。
    同页同样式连续候选合并，超过 80 字符不作为标题。
    标题行数占全部正文行 15% 以上时视为误判，回退为不识别。

层级与 heading_path
    按（字号，是否粗体）从大到小分级；栈维护，标题不进入正文。
    标题之后的正文共享该路径。

阻断续接
    跨页续接合并规则中，heading_path 不同则不合并。

知识类别注记
    知识块写入时，以各级 heading_path（拼接成路径字符串）加知识块文字作为输入。
    category_rules.yaml 的规则不变。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

from autmod.ingest.segment import Segment


# 粗体字体关键词
BOLD_KEYWORDS = ("bold", "black", "heavy", "semibold", "demi")


def _is_bold_font(font_name: str) -> bool:
    """字体名含粗体关键词即视为粗体（不区分大小写）。"""
    name_lower = font_name.lower()
    return any(keyword in name_lower for keyword in BOLD_KEYWORDS)


def _count_chars_by_style(segments: list[Segment]) -> tuple[Counter[float], Counter[float]]:
    """统计每个字号的字符数，返回（所有字符，正文字符）。

    表格区域：segment.segment_type in {"table_row", "sheet_row"} 的字符计为表格。
    """
    all_chars: Counter[float] = Counter()
    prose_chars: Counter[float] = Counter()
    for seg in segments:
        if not hasattr(seg, "char_info"):
            continue  # 仅支持带 char_info 的 PDF 段
        for char in seg.char_info:  # type: ignore[attr-defined]
            font_size = char.get("font_size", 0)
            if font_size <= 0:
                continue
            all_chars[font_size] += 1
            if seg.segment_type == "prose":
                prose_chars[font_size] += 1
    return all_chars, prose_chars


def _detect_heading_style(segments: list[Segment]) -> tuple[float | None, float | None]:
    """检测标题样式：最大字号与最大粗体字号（不含表格）。

    返回 (max_size, max_bold_size)。若无粗体，max_bold_size 为 None。
    """
    max_size: float | None = None
    max_bold_size: float | None = None
    for seg in segments:
        if not hasattr(seg, "char_info") or seg.segment_type == "prose":
            continue
        for char in seg.char_info:
            font_size = char.get("font_size", 0)
            if font_size <= 0:
                continue
            if max_size is None or font_size > max_size:
                max_size = font_size
            if _is_bold_font(char.get("font_name", "")):
                if max_bold_size is None or font_size > max_bold_size:
                    max_bold_size = font_size
    return max_size, max_bold_size


def _extract_text_line(text: str) -> list[str]:
    """按换行拆分文本为行列表，保留空行。"""
    return text.split("\n")


def _is_pure_number(line: str) -> bool:
    """纯数字行（含空格、横杠、点号视为数字的一部分）。"""
    cleaned = re.sub(r"[\s\-\.\,]", "", line)
    return cleaned.isdigit() if cleaned else False


def _is_page_number_line(line: str) -> bool:
    """页码行：整行是页码或带 Page/#、第 # 页 等模式。"""
    stripped = line.strip()
    # 整行是数字
    if stripped.isdigit():
        return True
    # Page 1 of 4 / 第 1 页 等
    if re.fullmatch(r"(?:page\s+)?\d+\s*(?:of\s+\d+)?", stripped, re.IGNORECASE):
        return True
    if re.fullmatch(r"第\s*\d+\s*页", stripped):
        return True
    return False


def _is_version_line(line: str) -> bool:
    """版本行：含 Issued on、as of 等标记词。"""
    stripped = line.strip()
    if re.search(r"(?:Issued\s+on|as\s+of)\s+", stripped, re.IGNORECASE):
        return True
    return False


def _normalize_for_duplication(line: str) -> str:
    """归一化用于重复检测：去首尾空白、全角转半角、小写。"""
    line = line.strip()
    # 全角转半角（简单版：空格 U+3000 -> U+0020）
    line = line.replace("\u3000", " ")
    return line.lower()


def _detect_repeated_lines(segments: list[Segment], min_pages: int = 3) -> set[str]:
    """在至少 min_pages 页重复出现的行（标准化后）。"""
    line_pages: dict[str, set[int]] = {}
    for seg in segments:
        if not hasattr(seg, "location"):
            continue
        # 从 location 提取页码（"p3"、"p12-15" 等）
        page_num = _extract_page_number(seg.location)
        if page_num is None:
            continue
        for line in _extract_text_line(seg.text):
            norm = _normalize_for_duplication(line)
            line_pages.setdefault(norm, set()).add(page_num)
    return {line for line, pages in line_pages.items() if len(pages) >= min_pages}


def _extract_page_number(location: str) -> int | None:
    """从 location 提取页码（"p3"、"p12-15" 等）。"""
    match = re.search(r"p(\d+)", location)
    if match:
        return int(match.group(1))
    return None


def _find_heading_candidates(
    segments: list[Segment],正文_font_size: float, min_pages: int = 3
) -> list[tuple[int, float, bool, str]]:
    """查找候选标题行：(段索引, 字号, 是否粗体, 原始文字)。

    候选条件：字号 ≥ 正文字号 × 1.25，或粗体且字号 ≥ 正文字号。
    排除：纯数字、页码、版本、重复行。
    """
    font_size_threshold = 正文_font_size * 1.25
    repeated = _detect_repeated_lines(segments, min_pages=min_pages)

    candidates: list[tuple[int, float, bool, str]] = []
    for idx, seg in enumerate(segments):
        if seg.segment_type != "prose" or not hasattr(seg, "char_info"):
            continue
        chars = seg.char_info  # type: ignore[attr-defined]
        if not chars:
            continue

        # 统计本行平均字号与粗体占比
        sizes = [c.get("font_size", 0) for c in chars if c.get("font_size", 0) > 0]
        if not sizes:
            continue
        avg_size = sum(sizes) / len(sizes)
        bold_chars = sum(1 for c in chars if _is_bold_font(c.get("font_name", "")))
        bold_ratio = bold_chars / len(chars)

        is_bold = bold_ratio >= 0.8 and avg_size >= 正文_font_size
        is_large = avg_size >= font_size_threshold

        if not (is_large or is_bold):
            continue

        # 排除
        if _is_pure_number(seg.text) or _is_page_number_line(seg.text):
            continue
        if _is_version_line(seg.text):
            continue
        if _normalize_for_duplication(seg.text) in repeated:
            continue
        if len(seg.text) > 80:
            continue

        candidates.append((idx, avg_size, is_bold, seg.text))

    return candidates


def _merge_consecutive_candidates(
    candidates: list[tuple[int, float, bool, str]], segments: list[Segment]
) -> list[tuple[int, int, float, bool]]:
    """合并同页同样式连续候选：返回 (起始索引, 结束索引, 字号, 是否粗体)。

    同页：segments[i].location 页码相同。
    同样式：字号差 ≤ 1 且粗体标志相同。
    """
    merged: list[tuple[int, int, float, bool]] = []
    if not candidates:
        return merged

    # 按段索引排序
    sorted_cands = sorted(candidates, key=lambda x: x[0])
    start, end = 0, 0
    ref_size, ref_bold = sorted_cands[0][1], sorted_cands[0][2]

    for i in range(1, len(sorted_cands)):
        prev_idx, prev_size, prev_bold, _ = sorted_cands[i - 1]
        curr_idx, curr_size, curr_bold, _ = sorted_cands[i]
        curr_seg = segments[curr_idx]

        # 检查同页
        prev_page = _extract_page_number(segments[prev_idx].location)
        curr_page = _extract_page_number(curr_seg.location)
        if prev_page is None or curr_page is None or prev_page != curr_page:
            merged.append((start, end, ref_size, ref_bold))
            start, end = curr_idx, curr_idx
            ref_size, ref_bold = curr_size, curr_bold
            continue

        # 检查样式
        size_diff = abs(curr_size - ref_size)
        same_bold = curr_bold == ref_bold

        if size_diff <= 1 and same_bold:
            end = curr_idx
        else:
            merged.append((start, end, ref_size, ref_bold))
            start, end = curr_idx, curr_idx
            ref_size, ref_bold = curr_size, curr_bold

    merged.append((start, end, ref_size, ref_bold))
    return merged


def _assign_heading_levels(
    merged: list[tuple[int, int, float, bool]]
) -> dict[tuple[float, bool], int]:
    """按（字号，粗体）从大到小分级：返回 (字号, 是否粗体) -> 层级索引。

    层级索引从 0 开始。
    """
    unique_styles = list({(size, bold) for _, _, size, bold in merged})
    # 按字号降序，粗体优先（True > False）
    unique_styles.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return {style: idx for idx, style in enumerate(unique_styles)}


def _build_heading_stack(
    segments: list[Segment],
    merged: list[tuple[int, int, float, bool]],
    levels: dict[tuple[float, bool], int],
) -> list[list[str]]:
    """为每段构建 heading_path（栈式）。

    返回 len(segments) 个路径列表，每份为 tuple[str, ...]。
    """
    n = len(segments)
    paths: list[list[str]] = [[] for _ in range(n)]
    stack: list[str] = []

    # 候选端点
    ends = {end for _, end, _, _ in merged}

    for i, seg in enumerate(segments):
        if i in ends:
            # 从栈弹出直到找到本段的父级
            curr_style = None
            for s, e, size, bold in merged:
                if s <= i <= e:
                    curr_style = (size, bold)
                    break
            if curr_style is None:
                continue
            curr_level = levels[curr_style]

            # 弹出比当前层级深的标题
            while len(stack) > curr_level:
                stack.pop()

            # 添加当前标题
            stack.append(seg.text.strip())
            paths[i] = list(stack)
        else:
            paths[i] = list(stack)

    return paths


def detect_headings(segments: list[Segment]) -> tuple[list[list[str]], bool]:
    """检测 PDF 段落中的章节标题。

    参数：
        segments: 同一份 PDF 文档的清洗结果（remove_repeated_lines 后）。

    返回：
        (paths, success)
        - paths: 每段的 heading_path 列表（list[list[str]]），长度与 segments 相同。
        - success: 是否成功识别（False 表示回退为不识别）。
    """
    if not segments:
        return ([], True)

    # 统计正文字号
    _, prose_chars = _count_chars_by_style(segments)
    if not prose_chars:
        return ([[] for _ in segments], True)  # 无正文，跳过
    正文字号 = prose_chars.most_common(1)[0][0]

    # 检测候选标题
    candidates = _find_heading_candidates(segments, 正文字号)
    if not candidates:
        return ([[] for _ in segments], True)  # 无标题

    # 合并连续候选
    merged = _merge_consecutive_candidates(candidates, segments)

    # 检查回退条件：标题行数占正文行 15% 以上
    total_prose_lines = sum(1 for seg in segments if seg.segment_type == "prose")
    heading_line_count = sum(end - start + 1 for start, end, _, _ in merged)
    if heading_line_count / max(total_prose_lines, 1) > 0.15:
        return ([[] for _ in segments], False)  # 回退

    # 分配层级
    levels = _assign_heading_levels(merged)

    # 构建栈路径
    paths = _build_heading_stack(segments, merged, levels)

    return (paths, True)


def annotate_headings(segments: list[Segment], paths: list[list[str]]) -> list[Segment]:
    """为片段添加 heading_path 元数据。

    参数：
        segments: 原始片段列表（会被修改）。
        paths: 每段的 heading_path 列表。

    返回：
        修改后的 segments。
    """
    result = []
    for seg, path in zip(segments, paths):
        new_path = tuple(path)
        if seg.heading_path != new_path:
            # 创建新的 Segment 实例（因为是 frozen dataclass）
            seg = seg.__class__(
                segment_id=seg.segment_id,
                doc_id=seg.doc_id,
                source_name=seg.source_name,
                location=seg.location,
                segment_type=seg.segment_type,
                text=seg.text,
                raw_text=seg.raw_text,
                heading_path=new_path,
                row_headers=seg.row_headers,
                content_hash=seg.content_hash,
            )
        result.append(seg)
    return result