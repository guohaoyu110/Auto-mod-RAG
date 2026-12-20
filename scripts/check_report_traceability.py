"""检查项目报告第 10 节的数字能否追溯到 artifacts/eval_reports/ 中的报告文件（任务 13.4）。

规则：
- 第 10 节的每个小节（### 10.x）必须写出它所用的来源，即 artifacts/eval_reports/ 下的目录或文件。
  来源路径必须存在。
- 小节中的数字只与该小节引用的来源比较：
  - 百分比（含区间端点）：报告按一位小数显示（如 f"{value:.1%}"），而 report.json 保存四位小数，
    所以一位小数的显示值与来源值的差在 0.055 个百分点以内即视为对应（0.05 的显示精度加上存储误差）。
  - 样本量：n=N、“N 题/道/条/处/块/次/分钟”、“正例 N”、“负例 N”、“N/M”，以及表头含“题数”的表格列中的整数。
    来源中的整数包括 JSON 的整数字段、JSON 列表的长度（如 ids 列表的题数）。
- 95% 是重采样置信区间的水平，属于方法定义，不逐项核对，输出时单独计数。

退出码：0 表示全部数字可追溯，1 表示有无法追溯的数字或引用路径不存在。

用法（在项目根目录执行）：
    env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python scripts/check_report_traceability.py
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "项目报告.md"
EVAL_PREFIX = "artifacts/eval_reports/"
SOURCE_SUFFIXES = {".json", ".md", ".txt"}
PCT_TOLERANCE = 0.055
METHOD_PERCENTS = {95.0}

PATH_RE = re.compile(r"artifacts/[A-Za-z0-9_./\-]+")
PCT_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)%")
INT_RE = re.compile(r"(?<![\d.])\d+(?![\d.])")
N_EQ_RE = re.compile(r"\bn\s*=\s*(\d+)")
UNIT_RE = re.compile(r"(?<![\d.])(\d+)\s*(?:题|道|条|处|块|次|分钟)")
GROUP_RE = re.compile(r"(?:正例|负例)\s*(\d+)")
SLASH_RE = re.compile(r"(?<![\d.])(\d+)\s*/\s*(\d+)(?![\d.])")
SEPARATOR_ROW_RE = re.compile(r"[\s:|\-]+")


@dataclass(frozen=True)
class Claim:
    line: int
    kind: str  # "pct" 或 "int"
    value: float
    text: str


@dataclass
class Pool:
    pcts: list[float] = field(default_factory=list)
    ints: set[int] = field(default_factory=set)


def section_body(numbered: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """返回第 10 节正文（不含标题行），保留原文件的行号。"""
    start = next(i for i, (_, t) in enumerate(numbered) if t.startswith("## 10. "))
    end = next(i for i in range(start + 1, len(numbered)) if numbered[i][1].startswith("## 11. "))
    return numbered[start + 1 : end]


def split_subsections(body: list[tuple[int, str]]) -> list[tuple[str, list[tuple[int, str]]]]:
    subs: list[tuple[str, list[tuple[int, str]]]] = []
    title, buf = "（小节前）", []
    for no, text in body:
        if text.startswith("### "):
            subs.append((title, buf))
            title, buf = text[4:].strip(), []
        else:
            buf.append((no, text))
    subs.append((title, buf))
    return subs


def cited_paths(lines: list[tuple[int, str]]) -> list[str]:
    seen: list[str] = []
    for _, text in lines:
        for m in PATH_RE.finditer(text):
            path = m.group(0).rstrip("/.")
            if path not in seen:
                seen.append(path)
    return seen


def line_claims(line: int, text: str) -> list[Claim]:
    clean = PATH_RE.sub(" ", text)
    out = [Claim(line, "pct", float(m.group(1)), m.group(0)) for m in PCT_RE.finditer(clean)]
    out += [Claim(line, "int", int(m.group(1)), m.group(0)) for m in N_EQ_RE.finditer(clean)]
    out += [Claim(line, "int", int(m.group(1)), m.group(0)) for m in UNIT_RE.finditer(clean)]
    out += [Claim(line, "int", int(m.group(1)), m.group(0)) for m in GROUP_RE.finditer(clean)]
    for m in SLASH_RE.finditer(clean):
        out.append(Claim(line, "int", int(m.group(1)), m.group(0)))
        out.append(Claim(line, "int", int(m.group(2)), m.group(0)))
    return out


def table_count_claims(lines: list[tuple[int, str]]) -> list[Claim]:
    """表头含“题数”的列中的整数，视为样本量。"""
    out: list[Claim] = []
    in_table = False
    count_cols: set[int] = set()
    for no, text in lines:
        s = text.strip()
        if not s.startswith("|"):
            in_table = False
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not in_table:
            in_table = True
            count_cols = {i for i, c in enumerate(cells) if "题数" in c}
            continue
        if SEPARATOR_ROW_RE.fullmatch(s):
            continue
        for i in count_cols:
            if i < len(cells):
                out += [Claim(no, "int", int(m.group()), cells[i]) for m in INT_RE.finditer(cells[i])]
    return out


def add_json(obj, pool: Pool) -> None:
    if obj is None or isinstance(obj, bool):
        return
    if isinstance(obj, int):
        pool.ints.add(obj)
    elif isinstance(obj, float):
        if obj.is_integer():
            pool.ints.add(int(obj))
        if 0.0 <= obj <= 1.0:
            pool.pcts.append(obj * 100)
    elif isinstance(obj, str):
        pool.pcts.extend(float(m.group(1)) for m in PCT_RE.finditer(obj))
    elif isinstance(obj, list):
        pool.ints.add(len(obj))
        for v in obj:
            add_json(v, pool)
    elif isinstance(obj, dict):
        for v in obj.values():
            add_json(v, pool)


def add_text(text: str, pool: Pool) -> None:
    pool.pcts.extend(float(m.group(1)) for m in PCT_RE.finditer(text))
    pool.ints.update(int(m.group()) for m in INT_RE.finditer(text))


def add_source(path: Path, pool: Pool) -> None:
    if path.is_dir():
        files = sorted(f for f in path.rglob("*") if f.is_file() and f.suffix in SOURCE_SUFFIXES)
    else:
        files = [path]
    for f in files:
        content = f.read_text(encoding="utf-8")
        if f.suffix == ".json":
            add_json(json.loads(content), pool)
        else:
            add_text(content, pool)


def is_found(claim: Claim, pool: Pool) -> bool:
    if claim.kind == "pct":
        return any(abs(p - claim.value) <= PCT_TOLERANCE for p in pool.pcts)
    return int(claim.value) in pool.ints


def main() -> int:
    numbered = list(enumerate(REPORT.read_text(encoding="utf-8").splitlines(), 1))
    failures: list[str] = []
    method_count = 0
    checked = {"pct": 0, "int": 0}

    print("第 10 节数字追溯检查")
    for title, sub_lines in split_subsections(section_body(numbered)):
        paths = cited_paths(sub_lines)
        eval_sources = [p for p in paths if p.startswith(EVAL_PREFIX)]
        for p in paths:
            if not (ROOT / p).exists():
                failures.append(f"[{title}] 引用的路径不存在：{p}")
        pool = Pool()
        for p in eval_sources:
            if (ROOT / p).exists():
                add_source(ROOT / p, pool)

        claims = [c for no, text in sub_lines for c in line_claims(no, text)]
        claims += table_count_claims(sub_lines)
        claims = list(dict.fromkeys(claims))

        sub_checked = 0
        for c in claims:
            if c.kind == "pct" and c.value in METHOD_PERCENTS:
                method_count += 1
                continue
            checked[c.kind] += 1
            sub_checked += 1
            if not eval_sources:
                failures.append(f"第 {c.line} 行 [{title}] {c.text}：小节未引用 artifacts/eval_reports/ 中的来源")
            elif not is_found(c, pool):
                failures.append(f"第 {c.line} 行 [{title}] {c.text}：在来源 {', '.join(eval_sources)} 中找不到对应值")
        if sub_checked or eval_sources:
            print(f"- {title}：来源 {len(eval_sources)} 个，检查数字 {sub_checked} 个")

    print(f"合计检查：百分比 {checked['pct']} 个，样本量 {checked['int']} 个；"
          f"方法常数 95%（置信水平）{method_count} 处，不逐项核对")
    if failures:
        print(f"无法追溯 {len(failures)} 处：")
        for f in failures:
            print("  " + f)
        return 1
    print("结果：全部数字可追溯")
    return 0


if __name__ == "__main__":
    sys.exit(main())
