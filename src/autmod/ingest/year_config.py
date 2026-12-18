"""年款与配置的抽取（任务 3.6，需求 3.6、3.7、3.8）。

年款（extract_model_years）：
- 识别的写法（匹配前全角转半角）：
  - 带"款"的区间：2019-2022款、2019–2022年款、2019-22款（结束年可为两位）、19-22款。
  - 不带"款"的四位区间：1958-1974、2015–2018、该车型于1958-1974年间生产。
  - 年月到年：1958-9/75、1958-7/80（起始年为四位，结束年可为两位或四位）。
  - 年月到年月：9/71-9/77、8/80-8/87、1/90-1/98。只保留年份，月份忽略。
  - 月/年到四位年：1/98-2007、9/72-1974。只保留年份，月份忽略。
  - 斜杠两年：1980-83/84。结束年取后一年（84 → 1984），后一年必须紧接前一年，否则无效。
  - 开放上端：2019年起、2020年以后、2019年以上、2023款起。
  - 开放下端：2018年前、2018年之前、2018年以前、2018年以下。
  - 单年：2019款、19款、2019年款。
  - 两位年份的单年、开放端与区间（如 79款、79款起、19-22款）必须带"款"，"19年起"不识别。
- 两位年份使用枢轴年 26：大于 26 的按 19xx 解析（79 → 1979），否则按 20xx 解析（19 → 2019，22 → 2022）。
  写法中含两位年份时标记 century_assumed，年份说明写入 year_note，提示需要人工核实原文。
- 区间的起始年晚于结束年时，该写法视为无效，不产生年款。
- 不带"款"的区间（四位区间、年月到年、年月到年月、斜杠两年）只在所在句含车型名时计为年款。
  句以句号、分号、换行切分；表格行（table_row、sheet_row）整行视为一句。车型名由调用方通过
  vehicle_check 判断（通常查车型别名表）。句中没有车型名时，这类区间不计入年款，记入
  ModelYearExtraction.suppressed，年款字段为空并标记"年款未说明"。带"款"的写法和开放端写法不受此限制。
- 开放端的值为 None，表示不限。
- 没有识别到年款时，model_years 为空列表，并带有"年款未说明"标记。
- 不识别的写法：1/06--（只有起始、没有结束的开放区间，不做枢轴解析，保持未说明）、
  2000-2500元（价格区间，结束年不是 19xx 或 20xx 的四位年份）、版权声明中的年份段
  （©、Copyright、版权 之后 12 个字符以内的四位区间不作为年款）。

配置（extract_configurations）：
- 排量：只识别带一位小数的写法，如 2.0T、1.5L、2.0 TSI、1.5升，标准化为 "2.0T"、"1.5L"。
  "2T"这类写法可能指吨位，不识别。
- 驱动形式：四驱、全时四驱、AWD、4WD、4x4 标准化为"四驱"；两驱、二驱、2WD、2x4 标准化为"两驱"。
  前驱、后驱暂不识别。
- 每个命中都保存原词（保留原文的全角字符、大小写和空格），与标准值一一对应。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Literal, TypeVar

YEAR_UNSPECIFIED_MARK = "年款未说明"
# 两位年份的枢轴：大于该值按 19xx，否则按 20xx。
TWO_DIGIT_PIVOT = 26
_CENTURY_19 = 1900
_CENTURY_20 = 2000
CENTURY_ASSUMED_NOTE = "两位年份，按枢轴年 26 解析（大于 26 为 19xx，否则为 20xx），待核实"
MONTH_IGNORED_NOTE = "年月写法，已忽略月份"
SLASH_PAIR_NOTE = "斜杠两年写法（如 83/84），结束年取后一年，待核实"

_T = TypeVar("_T")

# 全角 ASCII（U+FF01 到 U+FF5E）和全角空格转半角。每个字符都一一对应，因此匹配位置仍然指向原文。
# normalize_text 会合并空白，长度会改变，不能用来把位置映射回原文。
_FULLWIDTH_TO_HALFWIDTH: dict[int, int] = {cp: cp - 0xFEE0 for cp in range(0xFF01, 0xFF5F)}
_FULLWIDTH_TO_HALFWIDTH[0x3000] = 0x20


def _halfwidth_same_length(text: str) -> str:
    return text.translate(_FULLWIDTH_TO_HALFWIDTH)


def _unique(items: Iterable[_T]) -> list[_T]:
    return list(dict.fromkeys(items))


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


@dataclass(frozen=True)
class YearRange:
    """年款区间。start 或 end 为 None 时，该端不限。"""

    start: int | None
    end: int | None

    def __post_init__(self) -> None:
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError(f"年款区间起始年 {self.start} 晚于结束年 {self.end}")

    def contains(self, year: int) -> bool:
        return (self.start is None or self.start <= year) and (self.end is None or year <= self.end)


@dataclass(frozen=True)
class YearMention:
    year_range: YearRange
    raw: str  # 原文中的写法，保留全角字符和空格
    century_assumed: bool = False  # 任何一端来自两位年份时为 True
    year_note: str | None = None  # 解析说明，没有需要说明的内容时为 None
    requires_vehicle: bool = False  # 不带"款"的区间：计为年款时所在句已含车型名
    sentence: str | None = None  # requires_vehicle 为 True 时记录所在句的原文


@dataclass(frozen=True)
class SuppressedYearMention:
    """不带"款"的年份区间，因所在句中没有车型名而未计为年款。sentence 为所在句的原文。"""

    raw: str
    year_range: YearRange
    sentence: str


@dataclass(frozen=True)
class ModelYearExtraction:
    mentions: tuple[YearMention, ...]
    suppressed: tuple[SuppressedYearMention, ...] = ()

    @property
    def model_years(self) -> list[YearRange]:
        return _unique(m.year_range for m in self.mentions)

    @property
    def raw_model_years(self) -> list[str]:
        return _unique(m.raw for m in self.mentions)

    @property
    def century_assumed(self) -> bool:
        return any(m.century_assumed for m in self.mentions)

    @property
    def year_note(self) -> str | None:
        notes = _unique(m.year_note for m in self.mentions if m.year_note is not None)
        return "；".join(notes) or None

    @property
    def marks(self) -> list[str]:
        return [] if self.mentions else [YEAR_UNSPECIFIED_MARK]


# 两位或四位年份。四位年份必须以 19 或 20 开头。
_YEAR = r"(?:(?:19|20)\d{2}|\d{2})"
_FOUR_DIGIT_YEAR = r"(?:19|20)\d{2}"
_MONTH = r"(?:1[0-2]|0?[1-9])"
_SEP = r"[-~–—]"

# 年月到年，例如 1958-9/75。起始年必须是四位，月份忽略，结束年可以是两位或四位。
_MONTH_RANGE = re.compile(
    r"(?<![\d.])(?P<start>" + _FOUR_DIGIT_YEAR + r")\s*年?\s*" + _SEP + r"\s*"
    r"(?P<month>" + _MONTH + r")\s*月?\s*/\s*(?P<end>" + _YEAR + r")(?!\d)"
)
# 年月到年月，例如 9/71-9/77、1/90-1/98。起止两端都是"月/年"，只保留年份。
_MONTH_PAIR = re.compile(
    r"(?<![\d./])" + _MONTH + r"\s*/\s*(?P<start>" + _YEAR + r")\s*" + _SEP + r"\s*"
    + _MONTH + r"\s*/\s*(?P<end>" + _YEAR + r")(?![\d/])"
)
# 月/年到四位年，例如 1/98-2007、9/72-1974。起始端为"月/年"，结束端为四位年份（没有月份）。
_MONTH_TO_YEAR = re.compile(
    r"(?<![\d./])" + _MONTH + r"\s*/\s*(?P<start>" + _YEAR + r")\s*" + _SEP + r"\s*"
    r"(?P<end>" + _FOUR_DIGIT_YEAR + r")(?![\d/])"
)
# 斜杠两年，例如 1980-83/84。first 是起始年之后的第一个年份，second 必须紧接在 first 之后。
_SLASH_PAIR = re.compile(
    r"(?<![\d./])(?P<start>" + _FOUR_DIGIT_YEAR + r")\s*年?\s*" + _SEP + r"\s*"
    r"(?P<first>\d{2})\s*/\s*(?P<second>\d{2})(?![\d/])"
)
# 区间必须带"款"或"年款"。不带"款"的四位区间见 _BARE_RANGE。
_YEAR_RANGE = re.compile(
    r"(?<![\d.])(?P<start>" + _YEAR + r")\s*年?\s*[-~/–—至到]\s*(?P<end>" + _YEAR + r")(?!\d)"
    r"\s*(?P<suffix>年款|款)"
)
# 不带"款"的四位区间，例如 1958-1974、2015–2018。两位年份不在此规则内。
_BARE_RANGE = re.compile(
    r"(?<![\d./])(?P<start>" + _FOUR_DIGIT_YEAR + r")\s*年?\s*(?:" + _SEP + r"|至|到)\s*"
    r"(?P<end>" + _FOUR_DIGIT_YEAR + r")(?![\d/])"
)
_OPEN_UP = re.compile(
    rf"(?<![\d.])(?P<start>{_YEAR})\s*(?P<suffix>年款|款|年)\s*"
    r"(?P<kw>及以上|以上|及以后|以后|之后|以来|往后|起(?!步))"
)
_OPEN_DOWN = re.compile(
    rf"(?<![\d.])(?P<start>{_YEAR})\s*(?P<suffix>年款|款|年)\s*"
    r"(?P<kw>及以前|以前|之前|及以下|以下|前(?=$|[\s，。,.；;：:、/()（）)\]】的]))"
)
_SINGLE_YEAR = re.compile(rf"(?<![\d.])(?P<start>{_YEAR})\s*(?P<suffix>年款|款)(?!式)")


def _year_value(token: str) -> int:
    """四位年份原样返回；两位年份按枢轴年 26 换算为 19xx 或 20xx。"""
    if len(token) == 4:
        return int(token)
    value = int(token)
    return _CENTURY_19 + value if value > TWO_DIGIT_PIVOT else _CENTURY_20 + value


def _year_note(*, month: bool, slash: bool, century: bool) -> str | None:
    notes: list[str] = []
    if month:
        notes.append(MONTH_IGNORED_NOTE)
    if slash:
        notes.append(SLASH_PAIR_NOTE)
    if century:
        notes.append(CENTURY_ASSUMED_NOTE)
    return "；".join(notes) or None


def _mention(
    year_range: YearRange,
    text: str,
    span: tuple[int, int],
    *,
    century: bool,
    month: bool = False,
    slash: bool = False,
) -> YearMention:
    return YearMention(
        year_range=year_range,
        raw=text[span[0] : span[1]],
        century_assumed=century,
        year_note=_year_note(month=month, slash=slash, century=century),
    )


def _range_mention(
    match: re.Match[str], text: str, *, month: bool = False, slash: bool = False
) -> YearMention | None:
    start_tok, end_tok = match.group("start", "end")
    start, end = _year_value(start_tok), _year_value(end_tok)
    if start > end:
        return None
    century = len(start_tok) == 2 or len(end_tok) == 2
    return _mention(YearRange(start, end), text, match.span(), century=century, month=month, slash=slash)


def _build_month_range(match: re.Match[str], text: str) -> YearMention | None:
    return _range_mention(match, text, month=True)


def _build_month_pair(match: re.Match[str], text: str) -> YearMention | None:
    return _range_mention(match, text, month=True)


def _build_slash_pair(match: re.Match[str], text: str) -> YearMention | None:
    start_tok, first_tok, second_tok = match.group("start", "first", "second")
    first = _year_value(first_tok)
    second = _year_value(second_tok)
    start = _year_value(start_tok)
    # 83/84 这类写法要求两年相邻；若 first 不大于 12 则它可能是月份，交给其他写法处理。
    if int(first_tok) <= 12 or second != first + 1 or start > first:
        return None
    # 结束年来自两位年份，按规则标记 century_assumed。
    return _mention(YearRange(start, second), text, match.span(), century=True, slash=True)


def _build_range(match: re.Match[str], text: str) -> YearMention | None:
    return _range_mention(match, text)


# 版权声明里的年份段（如 "© Copyright 1996 - 2026"）不是车型年款。
_COPYRIGHT_CONTEXT = re.compile(r"©|copyright|版权", re.IGNORECASE)
_COPYRIGHT_WINDOW = 12


def _build_bare_range(match: re.Match[str], text: str) -> YearMention | None:
    start = match.start()
    if _COPYRIGHT_CONTEXT.search(text[max(0, start - _COPYRIGHT_WINDOW) : start]):
        return None
    return _range_mention(match, text)


def _build_open(match: re.Match[str], text: str, *, upper: bool) -> YearMention | None:
    token, suffix = match.group("start", "suffix")
    if len(token) == 2 and suffix == "年":
        return None
    year = _year_value(token)
    year_range = YearRange(year, None) if upper else YearRange(None, year)
    return _mention(year_range, text, match.span(), century=len(token) == 2)


def _build_open_up(match: re.Match[str], text: str) -> YearMention | None:
    return _build_open(match, text, upper=True)


def _build_open_down(match: re.Match[str], text: str) -> YearMention | None:
    return _build_open(match, text, upper=False)


def _build_single(match: re.Match[str], text: str) -> YearMention | None:
    token = match.group("start")
    year = _year_value(token)
    return _mention(YearRange(year, year), text, match.span(), century=len(token) == 2)


_YearBuilder = Callable[[re.Match[str], str], YearMention | None]

# 优先级从高到低。先匹配的写法占用文字位置，后面的写法不能再匹配同一段文字。
# 第三项为 True 表示不带"款"的区间，需要所在句含车型名才计为年款。
_YEAR_PATTERNS: tuple[tuple[re.Pattern[str], _YearBuilder, bool], ...] = (
    (_MONTH_RANGE, _build_month_range, True),
    (_MONTH_PAIR, _build_month_pair, True),
    (_MONTH_TO_YEAR, _build_month_pair, True),
    (_SLASH_PAIR, _build_slash_pair, True),
    (_YEAR_RANGE, _build_range, False),
    (_BARE_RANGE, _build_bare_range, True),
    (_OPEN_UP, _build_open_up, False),
    (_OPEN_DOWN, _build_open_down, False),
    (_SINGLE_YEAR, _build_single, False),
)

# 句子切分：句号、分号、换行。小数点（如 2.0T）两侧都是数字时不切分。
_SENTENCE_BREAK = re.compile(r"[。；;\n]|(?<!\d)\.|\.(?!\d)")
_TABLE_SEGMENT_TYPES = frozenset({"table_row", "sheet_row"})


def _sentence_spans(text: str, *, whole: bool) -> list[tuple[int, int]]:
    """返回每个句子在 text 中的 [起, 止) 位置。whole 为 True 时整段文字为一句。"""
    if whole:
        return [(0, len(text))]
    spans: list[tuple[int, int]] = []
    left = 0
    for match in _SENTENCE_BREAK.finditer(text):
        spans.append((left, match.start()))
        left = match.end()
    spans.append((left, len(text)))
    return spans


def _sentence_containing(spans: list[tuple[int, int]], position: int, text_length: int) -> tuple[int, int]:
    for start, end in spans:
        if start <= position < end:
            return start, end
    return 0, text_length


def extract_model_years(
    text: str,
    *,
    vehicle_check: Callable[[str], bool] | None = None,
    segment_type: str = "prose",
) -> ModelYearExtraction:
    """从文本中抽取年款区间。返回结果按出现位置排序，原词保留原文写法。

    vehicle_check 判断一句文字是否含车型名（例如 VehicleAliasTable.find_vehicle_aliases 非空）。
    不带"款"的区间只在所在句通过该判断时计为年款；未传入时视为没有任何车型名，这类区间全部记入 suppressed。
    segment_type 为 table_row 或 sheet_row 时，整段文字视为一句。
    """
    hw = _halfwidth_same_length(text)
    spans = _sentence_spans(text, whole=segment_type in _TABLE_SEGMENT_TYPES)
    occupied: list[tuple[int, int]] = []
    found: list[tuple[int, YearMention]] = []
    suppressed: list[tuple[int, SuppressedYearMention]] = []
    for pattern, build, needs_vehicle in _YEAR_PATTERNS:
        for match in pattern.finditer(hw):
            span = match.span()
            if any(_overlaps(span, other) for other in occupied):
                continue
            # 即使写法无效或被去掉也占用这段文字，防止更低优先级的写法把它拆成别的年款。
            occupied.append(span)
            mention = build(match, text)
            if mention is None:
                continue
            if needs_vehicle:
                start, end = _sentence_containing(spans, span[0], len(text))
                sentence = text[start:end]
                if vehicle_check is None or not vehicle_check(sentence):
                    record = SuppressedYearMention(mention.raw, mention.year_range, sentence.strip())
                    suppressed.append((span[0], record))
                    continue
                mention = replace(mention, requires_vehicle=True, sentence=sentence.strip())
            found.append((span[0], mention))
    found.sort(key=lambda item: item[0])
    suppressed.sort(key=lambda item: item[0])
    return ModelYearExtraction(
        tuple(mention for _, mention in found),
        tuple(record for _, record in suppressed),
    )


ConfigKind = Literal["displacement", "drivetrain"]


@dataclass(frozen=True)
class ConfigMention:
    kind: ConfigKind
    raw: str  # 原文中的写法
    standard: str  # 标准值，例如 "2.0T"、"四驱"


@dataclass(frozen=True)
class ConfigExtraction:
    mentions: tuple[ConfigMention, ...]

    @property
    def configurations(self) -> list[str]:
        return _unique(m.standard for m in self.mentions)

    @property
    def raw_configurations(self) -> list[str]:
        return _unique(m.raw for m in self.mentions)


# 排量：一位小数加 T（含 TSI、FSI、GDI 等涡轮标识）或 L、升。
_DISPLACEMENT = re.compile(
    r"(?<![0-9a-z.])(?P<num>\d\.\d)\s*(?:(?P<turbo>t)(?:si|fsi|gdi)?|(?P<litre>l|升))(?![a-z])",
    re.IGNORECASE,
)

_DRIVETRAIN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:全时|分时)?四驱|四轮驱动|全轮驱动"), "四驱"),
    (re.compile(r"(?<![0-9a-z])(?:awd|4wd|4\s*[x×]\s*4)(?![0-9a-z])", re.IGNORECASE), "四驱"),
    (re.compile(r"两驱|二驱|两轮驱动"), "两驱"),
    (re.compile(r"(?<![0-9a-z])(?:2wd|2\s*[x×]\s*4)(?![0-9a-z])", re.IGNORECASE), "两驱"),
)


def extract_configurations(text: str) -> ConfigExtraction:
    """从文本中抽取排量与驱动形式。返回结果按出现位置排序，原词保留原文写法。"""
    hw = _halfwidth_same_length(text)
    found: list[tuple[int, ConfigMention]] = []
    for match in _DISPLACEMENT.finditer(hw):
        unit = "T" if match.group("turbo") else "L"
        mention = ConfigMention(
            kind="displacement",
            raw=text[match.start() : match.end()],
            standard=f"{match.group('num')}{unit}",
        )
        found.append((match.start(), mention))
    for pattern, standard in _DRIVETRAIN_PATTERNS:
        for match in pattern.finditer(hw):
            mention = ConfigMention(
                kind="drivetrain",
                raw=text[match.start() : match.end()],
                standard=standard,
            )
            found.append((match.start(), mention))
    found.sort(key=lambda item: item[0])
    return ConfigExtraction(tuple(mention for _, mention in found))
