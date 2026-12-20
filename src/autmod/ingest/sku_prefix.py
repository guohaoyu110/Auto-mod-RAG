r"""SKU 编码识别（任务 3.3，需求 3.3）。

一个片段中的候选，满足下面任一结构即为 SKU。三类结构之外的字符串一律不是 SKU。

- A 类 原厂编号：``\d{5}-\d{5}``，例如 15115-56030。
- B 类 供应商编号，两种形式：``\d{3}-\d{2}[A-Z]``（例如 080-06A），
  或 ``\d{3}-\d{2}-[A-Z0-9]{2,6}-[A-Z0-9]{1,4}``（例如 034-03-FJ25-S）。
- C 类 已知前缀编号：前缀来自 config/sku_prefixes.yaml，后接可选分隔符（空格、横杠、下划线）与数字段，
  数字段后可接一个字母数字尾缀，例如 BRK-1234、BRK 1234、BRK-1234-A。尾缀只能直接相连或由横杠、下划线连接，
  不能由空格连接，因此空白结束编码（"BRK 1234 and" 的结果是 BRK1234，不含 and）。

规则：
- 前缀读入后去掉首尾空白、全角转半角、转大写并去重。前缀只能包含字母和数字，且至少含一个字母。
- 识别在标准化后的文本上进行。每个字符先经 normalize_text 转为半角，连续空白合并为一个空格，
  ASCII 字母转大写。原文位置通过映射保留，返回的原始写法取自输入文本。
- 边界：命中文本前后不得紧邻 ASCII 字母或数字（全角字母数字先转半角再判断）。这一条同时排除日期
  （如 2026-05-18）、年款区间（如 1958-9/75）和 100-20 PSI。B 类要求字母后缀，因此 100-20 不命中。
  GT86、AE86、FJ40 这类不属于三类结构的型号也不命中。
- 标准化写法使用 normalize_sku（去掉空格、横杠、下划线并大写）。080-06A 与 08006A 的标准化结果相同。
- C 类允许前缀与数字之间有空格，但数字段之后的空格会结束编码，因此 "ECU 1234 2025年款" 得到 ECU1234，
  "2025" 不并入编码。
- 结果按出现顺序返回。同一编码出现多次时全部返回，去重由调用方决定。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from autmod.config import ConfigError
from autmod.ingest.normalize import normalize_sku, normalize_text

SKU_KIND_LABELS: dict[str, str] = {
    "A": "原厂编号",
    "B": "供应商编号",
    "C": "已知前缀编号",
}

_PREFIX_FORMAT = re.compile(r"[A-Z0-9]+")
_WHITESPACE_CHAR = re.compile(r"\s")

# A 类与 B 类的原文形式。字母只允许 ASCII 大写，因为 _fold 已经把字母转为大写。
_A_RAW = r"[0-9]{5}-[0-9]{5}"
_B_RAW = r"[0-9]{3}-[0-9]{2}(?:[A-Z]|-[A-Z0-9]{2,6}-[A-Z0-9]{1,4})"


@dataclass(frozen=True)
class SkuMatch:
    """一个 SKU 候选。raw 是输入文本中的原始写法，normalized 是 normalize_sku 的结果，kind 为 A、B 或 C。"""

    raw: str
    normalized: str
    kind: str


def parse_sku_prefixes(items: Any, source: str) -> tuple[str, ...]:
    """校验并标准化前缀列表。source 只用于错误信息中的文件名。

    返回大写、去重后的前缀，保持原有顺序。列表为空、项不是字符串，或前缀格式不合法时抛出 ConfigError。
    """
    if not isinstance(items, list) or not items:
        raise ConfigError(f"{source} 顶层应为非空列表，每项是一个 SKU 前缀字符串")

    prefixes: list[str] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, str):
            # YAML 会把未加引号的 NO、ON 等解析为布尔值，因此提示加引号。
            raise ConfigError(
                f"{source} 第 {index} 项应为字符串，实际为 {type(item).__name__}。"
                "如果前缀是 NO、ON 等词，请加引号。"
            )
        prefix = normalize_text(item).upper()
        if _PREFIX_FORMAT.fullmatch(prefix) is None or not any(c.isalpha() for c in prefix):
            raise ConfigError(
                f"{source} 第 {index} 项 {item!r} 不合法：前缀只能包含字母和数字，且至少含一个字母"
            )
        if prefix not in prefixes:
            prefixes.append(prefix)
    return tuple(prefixes)


def load_sku_prefixes(path: Path | str) -> tuple[str, ...]:
    """读取 sku_prefixes.yaml 并返回标准化后的前缀。文件缺失或格式错误时抛出 ConfigError。"""
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"SKU 前缀文件不存在：{p}")
    try:
        with p.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError:
        # 不回显文件内容，只报告文件名。
        raise ConfigError(f"SKU 前缀文件 {p.name} 解析失败") from None
    return parse_sku_prefixes(data, p.name)


def _fold(text: str) -> tuple[str, list[int], list[int]]:
    """返回 (匹配用文本, 每个字符在原文中的起点, 终点)。

    全角转半角沿用 normalize_text 的字符映射。连续空白合并为一个空格，其在原文中的范围是整段空白。
    ASCII 字母转大写，供区分大小写的正则使用。
    """
    folded: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    i = 0
    while i < len(text):
        if _WHITESPACE_CHAR.match(text[i]):
            j = i + 1
            while j < len(text) and _WHITESPACE_CHAR.match(text[j]):
                j += 1
            folded.append(" ")
            starts.append(i)
            ends.append(j)
            i = j
            continue
        for out in normalize_text(text[i]):
            folded.append(out.upper() if out.isascii() else out)
            starts.append(i)
            ends.append(i + 1)
        i += 1
    return "".join(folded), starts, ends


def _prefix_alternation(prefixes: tuple[str, ...]) -> str:
    # 长前缀排在前面，使正则优先尝试更具体的前缀。
    return "|".join(re.escape(p) for p in sorted(prefixes, key=lambda p: (-len(p), p)))


def _build_pattern(prefixes: tuple[str, ...]) -> re.Pattern[str]:
    """原文搜索用的正则。三类结构放在同一个分组中，外层边界对三者都生效。

    边界放在分组外，因此某一类在某个位置命中但紧邻字母数字时，正则会回溯尝试其他类，
    不会截取命中文本的一部分。
    """
    # 尾缀前只允许横杠、下划线或不加分隔符。空格不能连接尾缀，否则 "BRK 1234 and" 会吞掉 and。
    c_raw = rf"(?:{_prefix_alternation(prefixes)})[ \-_]*[0-9]{{3,8}}(?:[\-_]*[A-Z0-9]{{1,6}})?"
    return re.compile(
        rf"(?<![A-Z0-9])(?:(?P<A>{_A_RAW})|(?P<B>{_B_RAW})|(?P<C>{c_raw}))(?![A-Z0-9])"
    )


def _build_normalized_pattern(prefixes: tuple[str, ...]) -> re.Pattern[str]:
    """标准化编码的结构正则，用于 fullmatch 检查一个标准化编码是否符合三类结构之一。

    标准化后分隔符已去掉，所以这里的规则比原文正则宽松，只检查形状。
    """
    return re.compile(
        rf"(?:[0-9]{{10}}"
        rf"|[0-9]{{5}}(?:[A-Z]|[A-Z0-9]{{3,10}})"
        rf"|(?:{_prefix_alternation(prefixes)})[0-9]{{3,8}}(?:[A-Z0-9]{{1,6}})?)"
    )


class KnownSkuRecognizer:
    """识别 SKU 编码的三类结构（A 原厂编号、B 供应商编号、C 已知前缀编号）。

    类名保留自任务 3.3 的第一版（当时只识别已知前缀），集成检查点已导入该名称，因此不改名。
    C 类前缀在构造时校验，正则只编译一次。
    """

    def __init__(self, prefixes: Iterable[str]) -> None:
        self._prefixes = parse_sku_prefixes(list(prefixes), "SKU 前缀")
        self._pattern = _build_pattern(self._prefixes)
        self._normalized_pattern = _build_normalized_pattern(self._prefixes)

    @classmethod
    def from_file(cls, path: Path | str) -> KnownSkuRecognizer:
        return cls(load_sku_prefixes(path))

    @property
    def prefixes(self) -> tuple[str, ...]:
        return self._prefixes

    @property
    def pattern(self) -> re.Pattern[str]:
        """标准化编码的结构正则。对 normalize_sku 的结果做 fullmatch，判断它是否符合三类结构之一。

        这个正则不用于在原文中搜索，原文搜索使用 scan 与 find。
        """
        return self._normalized_pattern

    def locate(self, text: str) -> list[tuple[int, int, SkuMatch]]:
        """返回每个 SKU 候选在原文中的 (起点, 终点, 匹配)，终点不含，按出现顺序排列。

        起点和终点是 text 中的下标，text[起点:终点] 即 match.raw。
        """
        folded, starts, ends = _fold(text)
        results: list[tuple[int, int, SkuMatch]] = []
        for match in self._pattern.finditer(folded):
            start, end = starts[match.start()], ends[match.end() - 1]
            raw = text[start:end]
            if match.group("A") is not None:
                kind = "A"
            elif match.group("B") is not None:
                kind = "B"
            else:
                kind = "C"
            results.append((start, end, SkuMatch(raw=raw, normalized=normalize_sku(raw), kind=kind)))
        return results

    def scan(self, text: str) -> list[SkuMatch]:
        """返回文本中所有 SKU 候选，按出现顺序排列，附带结构类别。未命中时返回空列表。"""
        return [match for _start, _end, match in self.locate(text)]

    def find(self, text: str) -> list[tuple[str, str]]:
        """返回文本中所有 SKU 的 (原始写法, 标准化写法)。未命中时返回空列表。"""
        return [(m.raw, m.normalized) for m in self.scan(text)]
