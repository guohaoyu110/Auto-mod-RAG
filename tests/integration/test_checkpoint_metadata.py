"""任务 3.7 检查点：用 corpus/manifest.yaml 中的全部文档串起解析、清洗与已完成的抽取模块。

流程：解析（parse_source）→ 页眉页脚清洗（remove_repeated_lines）→ 标准化（normalize_text）→
每个片段运行知识类别、生效日期、价格口径、安装口径、年款、配置、SKU（3.3 三类结构）和车型别名。

输出：
- 硬性断言（失败即不通过）：没有函数抛出异常；无文字的文档只能是图片扫描 PDF；片段元数据完整；
  抽取值落在合法取值内；清洗删除的行在标准化后不得出现；生效日期只来自带生效标记的日期，无标记时为空并标"版本未知"；
  两位年份写法 century_assumed=True；明显错误为 0；车型别名样例在语料中有命中。
- 字段统计：每个字段的有值数量与标记为空的数量，按文件格式分组。
- 疑似漏抽、待确认、已知限制：收集到 Finding 列表，只写入报告，不让测试失败。
本检查点不修改已完成模块的抽取规则。改动 1（不带“款”的年份区间须在含车型名的句子中）由 year_config 提供，
检查点只把车型别名表的判断函数传入。改动后的计数与去掉清单写在报告 2.2 节。

只读取 corpus/ 与 config/。车型别名写入临时 SQLite，运行结束后随临时目录删除。

运行方式：
    PYTHONPATH=src .venv/bin/python -m pytest tests/integration/test_checkpoint_metadata.py -p no:cacheprovider -q
    PYTHONPATH=src .venv/bin/python tests/integration/test_checkpoint_metadata.py   # 打印完整报告
"""

from __future__ import annotations

import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from functools import partial
from datetime import date
from pathlib import Path
from typing import Any, Callable, TypeVar

import pytest
import yaml

from autmod.category import UNCATEGORIZED, CategoryRules, classify_category, load_category_rules
from autmod.ingest.clean import RemovedRepeat, remove_repeated_lines
from autmod.ingest.dedup import dedupe_documents
from autmod.ingest.effective_date import VERSION_UNKNOWN, EffectiveDateResult, extract_effective_date
from autmod.ingest.normalize import find_sku_candidates, normalize_segment, normalize_sku, normalize_text
from autmod.ingest.parse_source import ParsedDocument, parse_source
from autmod.ingest.scope import (
    INSTALL_PARTS_ONLY,
    INSTALL_WITH,
    PRICE_TAX_EXCLUDED,
    PRICE_TAX_INCLUDED,
    SCOPE_UNSPECIFIED,
    ScopeFacts,
    extract_install_scope,
    extract_price_scope,
    extract_scopes,
)
from autmod.ingest.segment import Segment
from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.ingest.year_config import (
    ConfigExtraction,
    ModelYearExtraction,
    YearMention,
    YearRange,
    extract_configurations,
    extract_model_years,
)
from autmod.store.catalog import (
    AliasHit,
    AliasSeed,
    VehicleAliasTable,
    alias_match_key,
    load_vehicle_alias_file,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_DIR = REPO_ROOT / "corpus"
RAW_DIR = CORPUS_DIR / "raw"
MANIFEST_PATH = CORPUS_DIR / "manifest.yaml"
CATEGORY_RULES_PATH = REPO_ROOT / "config" / "category_rules.yaml"
SKU_PREFIX_PATH = REPO_ROOT / "config" / "sku_prefixes.yaml"
VEHICLE_ALIAS_PATH = REPO_ROOT / "config" / "vehicle_aliases.yaml"
SOURCE_HTML_PROBE = CORPUS_DIR / "source_html" / "fj_022_html_ccot_fj40_body_parts.html"

# 车型别名样例从 config/vehicle_aliases.yaml 读取（演示数据，见该文件头部说明）。
ALIAS_SEEDS: tuple[AliasSeed, ...] = load_vehicle_alias_file(VEHICLE_ALIAS_PATH)
SEEDED_CANONICALS: frozenset[str] = frozenset(seed.canonical_model for seed in ALIAS_SEEDS)
# 语料中用于确认别名有命中的写法，必须出现在别名文件中。
CORPUS_ALIAS_CHECKS: tuple[str, ...] = ("FJ40", "FJ60")

FORMAT_ORDER: tuple[str, ...] = ("pdf", "docx", "pptx", "xlsx", "csv", "md", "txt")
MIN_PLAUSIBLE_YEAR = 1950
DISPLACEMENT_RANGE = (0.5, 8.0)
ALLOWED_PRICE_SCOPES: frozenset[str] = frozenset({PRICE_TAX_INCLUDED, PRICE_TAX_EXCLUDED, SCOPE_UNSPECIFIED})
ALLOWED_INSTALL_SCOPES: frozenset[str] = frozenset({INSTALL_WITH, INSTALL_PARTS_ONLY, SCOPE_UNSPECIFIED})
ALLOWED_CATEGORIES: frozenset[str] = frozenset(
    {"车型适配", "SKU 查询", "报价规则", "安装指导", "故障排查", UNCATEGORIZED}
)
ALLOWED_SEGMENT_TYPES: frozenset[str] = frozenset(
    {"prose", "heading", "step", "warning", "table_row", "sheet_row"}
)

# 以下正则只用于找"触发位置"（哪里需要复核）。是否识别、识别成什么值，由被检查模块决定。
PRICE_TEXT = re.compile(r"[$¥￥]\s*\d|\d[\d,]*(?:\.\d+)?\s*(?:元|美元|美金|USD|CNY|RMB)", re.IGNORECASE)
PRICE_HEADER = re.compile(r"price|价格|售价|单价|报价|msrp", re.IGNORECASE)
# 年份区间的候选位置（不论有无"款"）：起止两端各为四位年份、"月/年"、或斜杠两年（如 1958-9/75、9/71-9/77、1980-83/84）。
# 已被 3.6 抽取的位置不报告。两端都不是年份的写法（如价格区间）不在此列。
_RANGE_END = r"(?:(?:19|20)\d{2}|\d{1,2}/\d{2,4}|\d{2}/\d{2})"
MISSED_YEAR_RANGE = re.compile(rf"(?<![\d./]){_RANGE_END}\s*[-~–—]\s*{_RANGE_END}(?![\d/])")
_COPYRIGHT_NEAR = re.compile(r"©|copyright|版权", re.IGNORECASE)
YEAR_WITH_KUAN = re.compile(r"(?<![\d.])\d{2,4}\s*(?:年款|款)(?!式)")
DISPLACEMENT_LIKE = re.compile(r"(?<![\d.])\d\.\d\s*(?:T|L|升|TSI|TFSI|GDI|FSI)(?![A-Za-z])", re.IGNORECASE)
FJ_TOKEN = re.compile(r"(?<![A-Za-z0-9])(?:FJ\s?\d{2}|FJ\s?Cruiser|LC\s?\d{2,3})(?![A-Za-z0-9])", re.IGNORECASE)
# 形似日期的写法：ISO 或斜杠（两个分隔符相同，排除 1958-9/75 这类年月区间）、中文年月日、英文月份名。
# 是否解析为日期由 effective_date 决定，这里只检查这些写法是否都被它覆盖。
_MONTH_NAMES = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
    "|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec"
)
DATE_LIKE = re.compile(
    r"(?<!\d)\d{4}(?P<sep>[-/])\s*\d{1,2}\s*(?P=sep)\s*\d{1,2}(?!\d)"
    r"|(?<!\d)\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*[日号]"
    rf"|\b(?:{_MONTH_NAMES})\.?\s+\d{{1,2}},?\s+\d{{4}}"
    rf"|\b\d{{1,2}}\s+(?:{_MONTH_NAMES})\.?,?\s+\d{{4}}",
    re.IGNORECASE,
)
# 英文税费与安装口径的触发词只取词干。判断交给 scope.py：只有 scope.py 返回"未说明"的子句才算疑似漏抽。
TAX_TOKEN = re.compile(r"\btax(?:es)?\b", re.IGNORECASE)
INSTALL_TOKEN = re.compile(r"\binstall\w*", re.IGNORECASE)
# 子句边界：分号、句号（不在数字之间）、换行、竖线等。
_CLAUSE_BREAK = re.compile(r"[;；。!！?？\n|]|(?<!\d)\.|\.(?!\d)")
# 形似 SKU 但不属于三类结构的字母前缀（如 UZJ100）。只用于统计"未列入前缀"的字样。
_UNKNOWN_PREFIX = re.compile(r"([A-Z]{2,4})\d{3,}")

_T = TypeVar("_T")
_FINDING_KINDS: tuple[str, ...] = ("明显错误", "待确认", "疑似漏抽", "已知限制")


@dataclass(frozen=True)
class Problem:
    """解析、清洗或某个抽取函数抛出的异常。"""

    file: str
    stage: str
    message: str


@dataclass(frozen=True)
class Finding:
    """可疑或错误的抽取结果。kind 为"明显错误"、"待确认"、"疑似漏抽"或"已知限制"。raw 为原文片段，extracted 为抽取结果。"""

    kind: str
    file: str
    field_name: str
    raw: str
    extracted: str


@dataclass
class SegmentRecord:
    file: str
    fmt: str
    location: str
    segment_type: str
    text: str
    has_price: bool
    category: str | None = None
    effective: EffectiveDateResult | None = None
    scopes: ScopeFacts | None = None
    years: ModelYearExtraction | None = None
    configs: ConfigExtraction | None = None
    skus: list[tuple[str, str]] = field(default_factory=list)
    sku_kinds: list[str] = field(default_factory=list)
    unextracted_skus: list[tuple[str, str]] = field(default_factory=list)
    aliases: list[AliasHit] = field(default_factory=list)


@dataclass
class DocRecord:
    file: str
    fmt: str
    topic: str
    vehicle: str
    doc_id: str = ""
    content_hash: str = ""
    parse_error: str | None = None
    parsed_segments: int = 0
    kept_segments: int = 0
    no_text_pages: tuple[int, ...] = ()
    removals: list[RemovedRepeat] = field(default_factory=list)
    cleaned_segments: int = 0
    resurrected_removed_lines: int = 0
    representation_mismatch: int = 0
    segments: list[SegmentRecord] = field(default_factory=list)


@dataclass
class CheckpointResult:
    manifest_version: str
    today: date
    docs: list[DocRecord]
    problems: list[Problem]
    findings: Counter[Finding]
    duplicates: list[str]
    unknown_sku_prefixes: Counter[str]
    generic_sku_codes: Counter[str]


class _Collector:
    def __init__(self) -> None:
        self.problems: list[Problem] = []
        self.findings: Counter[Finding] = Counter()
        self.unknown_sku_prefixes: Counter[str] = Counter()
        self.generic_sku_codes: Counter[str] = Counter()

    def add_finding(self, kind: str, file: str, field_name: str, raw: str, extracted: str) -> None:
        self.findings[Finding(kind, file, field_name, raw, extracted)] += 1


def _call(collector: _Collector, file: str, stage: str, fn: Callable[..., _T], *args: Any) -> _T | None:
    """调用一个抽取函数。异常记录到 collector 并返回 None，使其余字段继续处理。"""
    try:
        return fn(*args)
    except Exception as exc:  # 检查点需要记录所有异常，而不是中途停止
        collector.problems.append(Problem(file, stage, f"{type(exc).__name__}: {exc}"))
        return None


def _vehicle_check(table: VehicleAliasTable) -> Callable[[str], bool]:
    """一句话是否含车型别名表中的任一标准车型名或别名。不带"款"的年份区间以此判断是否计为年款（改动 1）。"""
    return lambda sentence: bool(table.find_vehicle_aliases(sentence))


def _has_price(text: str, row_headers: dict[str, str] | None) -> bool:
    if row_headers:
        for key, value in row_headers.items():
            if PRICE_HEADER.search(key) and str(value).strip():
                return True
    return PRICE_TEXT.search(text) is not None


def _snippet(text: str, needle: str, width: int = 24) -> str:
    index = text.find(needle)
    if index < 0:
        return needle
    return text[max(0, index - width) : index + len(needle) + width]


def _shorten(text: str, limit: int = 120) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _clause_around(text: str, start: int, end: int) -> str:
    """返回包含 text[start:end] 的子句，子句以标点或文本首尾为边界。"""
    left = 0
    for match in _CLAUSE_BREAK.finditer(text, 0, start):
        left = match.end()
    right = len(text)
    match = _CLAUSE_BREAK.search(text, end)
    if match:
        right = match.start()
    return text[left:right].strip()


def _has_price_cue(clause: str) -> bool:
    return PRICE_TEXT.search(clause) is not None or PRICE_HEADER.search(clause) is not None


def _squash(text: str) -> str:
    """去掉全部空白并统一为半角，用于比较两段写法是否相同。"""
    return re.sub(r"\s+", "", normalize_text(text))


def _format_range(year_range: YearRange) -> str:
    start = "" if year_range.start is None else str(year_range.start)
    end = "" if year_range.end is None else str(year_range.end)
    return f"{start}-{end}"


def _uses_two_digit_year(mention: YearMention) -> bool:
    """原文中某一端不是四位写法时返回 True（即该端为两位年份，或年月写法中的两位结束年）。"""
    raw = normalize_text(mention.raw)
    return any(
        value is not None and str(value) not in raw
        for value in (mention.year_range.start, mention.year_range.end)
    )


def _is_standalone_sku(raw: str, code: str, recognizer: KnownSkuRecognizer) -> bool:
    """raw 单独出现时能被三类结构识别为同一编码。用于判断某个候选在原文上下文中是否漏抽。"""
    return any(m.raw == raw and m.normalized == code for m in recognizer.scan(raw))


def _load_manifest() -> list[dict[str, Any]]:
    data = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    return list(data["documents"])


def _line_key(line: str) -> str:
    """行的比较键：去掉首尾空白，连续空白合并，统一大小写。"""
    return " ".join(line.split()).casefold()


def _removed_line_keys(before: str, after: str) -> set[str]:
    """清洗前后片段文本的差：before 中被删掉的行的比较键（空行不计）。"""
    removed = Counter(_line_key(line) for line in before.split("\n") if _line_key(line))
    removed.subtract(Counter(_line_key(line) for line in after.split("\n") if _line_key(line)))
    return {key for key, count in removed.items() if count > 0}


def _extract_segment(
    file: str,
    fmt: str,
    segment: Segment,
    rules: CategoryRules,
    recognizer: KnownSkuRecognizer,
    table: VehicleAliasTable,
    collector: _Collector,
) -> SegmentRecord:
    text = normalize_text(segment.text)
    record = SegmentRecord(
        file=file,
        fmt=fmt,
        location=segment.location,
        segment_type=segment.segment_type,
        text=text,
        has_price=_has_price(text, segment.row_headers),
    )
    record.category = _call(collector, file, "类别", classify_category, text, rules)
    record.effective = _call(collector, file, "生效日期", extract_effective_date, text)
    record.scopes = _call(collector, file, "价格与安装口径", extract_scopes, text)
    record.years = _call(
        collector,
        file,
        "年款",
        partial(extract_model_years, vehicle_check=_vehicle_check(table), segment_type=segment.segment_type),
        text,
    )
    record.configs = _call(collector, file, "配置", extract_configurations, text)
    matches = _call(collector, file, "SKU", recognizer.scan, text) or []
    record.skus = [(m.raw, m.normalized) for m in matches]
    record.sku_kinds = [m.kind for m in matches]
    record.aliases = _call(collector, file, "车型别名", table.find_vehicle_aliases, text) or []

    # 对比 2.8 的通用候选与 3.3 三类结构的识别结果：
    # - 通用候选结构符合三类、单独也能识别，但在片段中未被 3.3 抽取：记为疑似漏抽。
    # - 字母前缀后接三位以上数字、但三类结构都不符合（如 UZJ100）：按前缀计数，表示未列入前缀的字样。
    recognized = {code for _raw, code in record.skus}
    for raw, code in find_sku_candidates(text):
        collector.generic_sku_codes[code] += 1
        if code in recognized:
            continue
        if _is_standalone_sku(raw, code, recognizer):
            record.unextracted_skus.append((raw, code))
            continue
        prefix = _UNKNOWN_PREFIX.match(code)
        if prefix is not None:
            collector.unknown_sku_prefixes[prefix.group(1)] += 1
    return record


def _check_segment(record: SegmentRecord, today: date, recognizer: KnownSkuRecognizer, collector: _Collector) -> None:
    """检查抽取结果是否明显错误、是否待确认、是否疑似漏抽，以及已知限制。只记录，不修改记录。"""
    text, file = record.text, record.file

    if record.years is not None:
        for mention in record.years.mentions:
            year_range = mention.year_range
            for year in (year_range.start, year_range.end):
                if year is not None and not (MIN_PLAUSIBLE_YEAR <= year <= today.year + 1):
                    collector.add_finding("明显错误", file, "年款", mention.raw, _format_range(year_range))
            if mention.century_assumed:
                collector.add_finding(
                    "待确认", file, "年款", mention.raw, f"{_format_range(year_range)}（两位年份按枢轴年 26 解析）"
                )
        covered = [_squash(m.raw) for m in record.years.mentions]
        removed = [_squash(s.raw) for s in record.years.suppressed]
        for match in MISSED_YEAR_RANGE.finditer(text):
            if _COPYRIGHT_NEAR.search(text[max(0, match.start() - 12) : match.start()]):
                continue  # 版权声明中的年份段不是年款，3.6 不抽取
            squashed = _squash(match.group(0))
            if any(squashed in c for c in covered):
                continue
            if squashed in removed:
                continue  # 句中无车型名，按改动 1 不计为年款，不算漏抽（见报告 2.2）
            collector.add_finding("疑似漏抽", file, "年款", _snippet(text, match.group(0)), "空（年款未说明）")
        for match in YEAR_WITH_KUAN.finditer(text):
            if not any(_squash(match.group(0)) in c for c in covered):
                collector.add_finding("疑似漏抽", file, "年款", _snippet(text, match.group(0)), "空（年款未说明）")

    if record.effective is not None:
        chosen = record.effective.effective_date
        if chosen is not None and (chosen > today or chosen.year < MIN_PLAUSIBLE_YEAR):
            collector.add_finding("明显错误", file, "生效日期", record.effective.raw or "", chosen.isoformat())
        for match in DATE_LIKE.finditer(text):
            covered_by_date = any(c.start <= match.start() < c.end for c in record.effective.candidates)
            if not covered_by_date:
                collector.add_finding(
                    "疑似漏抽", file, "生效日期", _snippet(text, match.group(0)), "未解析为有效日期（可能是非法日期）"
                )

    if record.has_price and record.scopes is not None:
        # tax 不是动词，片段含价格时即可触发。install 也可作动词（"I installed ..."），scope.py 只在价格语境中把它计为
        # 含安装，因此子句中还必须有价格（金额或 price 字样）才触发。判断仍由 scope.py 对子句的返回值决定。
        for token, field_name, extract, needs_price_cue in (
            (TAX_TOKEN, "价格口径", extract_price_scope, False),
            (INSTALL_TOKEN, "安装口径", extract_install_scope, True),
        ):
            for match in token.finditer(text):
                clause = _clause_around(text, match.start(), match.end())
                if needs_price_cue and not _has_price_cue(clause):
                    continue
                if extract(clause) == SCOPE_UNSPECIFIED:
                    collector.add_finding(
                        "疑似漏抽", file, field_name, _shorten(clause), "未说明（scope.py 对该子句返回未说明）"
                    )

    if record.configs is not None:
        for mention in record.configs.mentions:
            if mention.kind == "displacement":
                value = float(mention.standard[:-1])
                if not DISPLACEMENT_RANGE[0] <= value <= DISPLACEMENT_RANGE[1]:
                    collector.add_finding("明显错误", file, "配置", _snippet(text, mention.raw), mention.standard)
        if not any(m.kind == "displacement" for m in record.configs.mentions):
            for match in DISPLACEMENT_LIKE.finditer(text):
                collector.add_finding("疑似漏抽", file, "配置", _snippet(text, match.group(0)), "空（排量未识别）")

    for raw, code in record.skus:
        if recognizer.pattern.fullmatch(code) is None or not _is_standalone_sku(raw, code, recognizer):
            collector.add_finding("明显错误", file, "SKU", raw, code)
    for raw, _code in record.unextracted_skus:
        collector.add_finding("疑似漏抽", file, "SKU", raw, "未抽取（结构符合三类，但在片段中未被识别）")

    hit_keys = {alias_match_key(hit.matched_text) for hit in record.aliases}
    for match in FJ_TOKEN.finditer(text):
        if alias_match_key(match.group(0)) not in hit_keys:
            collector.add_finding("已知限制", file, "车型别名", _snippet(text, match.group(0)), "未命中别名表（别名仅覆盖样例车型）")


def _process_document(
    entry: dict[str, Any],
    rules: CategoryRules,
    recognizer: KnownSkuRecognizer,
    table: VehicleAliasTable,
    today: date,
    collector: _Collector,
    parsed_docs: list[ParsedDocument],
) -> DocRecord:
    name = entry["file"]
    record = DocRecord(file=name, fmt=entry["format"], topic=entry.get("topic", ""), vehicle=entry.get("vehicle", ""))
    path = RAW_DIR / name

    try:
        parsed = parse_source(path)
    except Exception as exc:
        record.parse_error = f"{type(exc).__name__}: {exc}"
        collector.problems.append(Problem(name, "解析", record.parse_error))
        return record

    parsed_docs.append(parsed)
    record.doc_id, record.content_hash = parsed.doc_id, parsed.content_hash
    record.no_text_pages = parsed.no_text_pages
    record.parsed_segments = len(parsed.segments)

    original_by_id = {segment.segment_id: segment for segment in parsed.segments}
    try:
        kept, removals = remove_repeated_lines(list(parsed.segments))
    except Exception as exc:
        collector.problems.append(Problem(name, "清洗", f"{type(exc).__name__}: {exc}"))
        kept, removals = list(parsed.segments), []
    record.kept_segments = len(kept)
    record.removals = removals

    for segment in kept:
        original = original_by_id.get(segment.segment_id)
        if original is not None and original.text != segment.text:
            record.cleaned_segments += 1
            # 清洗删掉了行。标准化若从 raw_text 重建 text，删掉的行会回来。这里检查标准化之后被删的行是否仍不存在。
            removed_keys = _removed_line_keys(original.text, segment.text)
            try:
                restored = normalize_segment(segment)
            except Exception as exc:
                collector.problems.append(Problem(name, "标准化", f"{type(exc).__name__}: {exc}"))
                restored = segment
            record.resurrected_removed_lines += sum(
                1 for line in restored.text.split("\n") if _line_key(line) in removed_keys
            )
        elif normalize_text(segment.raw_text) != normalize_text(segment.text):
            # 未被清洗的片段：parser 的 text 与 raw_text 标准化后不同，主要是表格行的键值写法。
            record.representation_mismatch += 1

        seg_record = _extract_segment(name, record.fmt, segment, rules, recognizer, table, collector)
        _check_segment(seg_record, today, recognizer, collector)
        record.segments.append(seg_record)
    return record


def run_checkpoint() -> CheckpointResult:
    manifest = _load_manifest()
    manifest_version = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")).get("manifest_version", "")
    rules = load_category_rules(CATEGORY_RULES_PATH)
    recognizer = KnownSkuRecognizer.from_file(SKU_PREFIX_PATH)
    today = date.today()
    collector = _Collector()
    parsed_docs: list[ParsedDocument] = []
    docs: list[DocRecord] = []

    with tempfile.TemporaryDirectory(prefix="autmod_checkpoint_") as tmp:
        with VehicleAliasTable(Path(tmp) / "vehicle_alias.sqlite") as table:
            table.load_file(VEHICLE_ALIAS_PATH, source="config/vehicle_aliases.yaml（演示数据）")
            for entry in manifest:
                docs.append(_process_document(entry, rules, recognizer, table, today, collector, parsed_docs))

    _, duplicate_records = dedupe_documents(parsed_docs)
    duplicates = [
        f"{d.source_name} 与 {d.duplicate_of_source_name} 内容哈希相同（{d.content_hash[:12]}）"
        for d in duplicate_records
    ]
    return CheckpointResult(
        manifest_version=manifest_version,
        today=today,
        docs=docs,
        problems=collector.problems,
        findings=collector.findings,
        duplicates=duplicates,
        unknown_sku_prefixes=collector.unknown_sku_prefixes,
        generic_sku_codes=collector.generic_sku_codes,
    )


# ---------------------------------------------------------------------------
# 字段统计
# ---------------------------------------------------------------------------

FieldCount = tuple[int, int]  # (有值, 标记为空或未说明)


def _field_counts(segments: list[SegmentRecord]) -> dict[str, FieldCount]:
    """每个字段的 (有值, 标记为空)。函数异常导致的 None 两者都不计。"""
    counts: dict[str, list[int]] = {
        "知识类别": [0, 0],
        "生效日期": [0, 0],
        "年款": [0, 0],
        "配置": [0, 0],
        "SKU 编码": [0, 0],
        "车型别名": [0, 0],
        "价格口径（含价格片段）": [0, 0],
        "安装口径（含价格片段）": [0, 0],
    }

    def bump(name: str, has: bool) -> None:
        counts[name][0 if has else 1] += 1

    for seg in segments:
        if seg.category is not None:
            bump("知识类别", seg.category != UNCATEGORIZED)
        if seg.effective is not None:
            bump("生效日期", seg.effective.effective_date is not None)
        if seg.years is not None:
            bump("年款", bool(seg.years.mentions))
        if seg.configs is not None:
            bump("配置", bool(seg.configs.mentions))
        bump("SKU 编码", bool(seg.skus))
        bump("车型别名", bool(seg.aliases))
        if seg.has_price and seg.scopes is not None:
            bump("价格口径（含价格片段）", seg.scopes.price_scope != SCOPE_UNSPECIFIED)
            bump("安装口径（含价格片段）", seg.scopes.install_scope != SCOPE_UNSPECIFIED)
    return {name: (values[0], values[1]) for name, values in counts.items()}


def _format_groups(docs: list[DocRecord]) -> dict[str, list[DocRecord]]:
    groups: dict[str, list[DocRecord]] = {fmt: [] for fmt in FORMAT_ORDER}
    for doc in docs:
        groups.setdefault(doc.fmt, []).append(doc)
    return groups


def _all_segments(docs: list[DocRecord]) -> list[SegmentRecord]:
    return [seg for doc in docs for seg in doc.segments]


# ---------------------------------------------------------------------------
# 硬性检查（测试断言）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def checkpoint() -> CheckpointResult:
    return run_checkpoint()


def test_manifest_inventory_covers_seven_formats(checkpoint: CheckpointResult) -> None:
    assert len(checkpoint.docs) == 35
    assert {doc.fmt for doc in checkpoint.docs} == set(FORMAT_ORDER)
    for doc in checkpoint.docs:
        assert (RAW_DIR / doc.file).is_file(), doc.file
        assert Path(doc.file).suffix.lstrip(".").lower() == doc.fmt, doc.file


def test_no_stage_raised_an_exception(checkpoint: CheckpointResult) -> None:
    details = [f"{p.file} [{p.stage}] {p.message}" for p in checkpoint.problems]
    assert details == []


def test_only_image_only_pdfs_produce_no_segments(checkpoint: CheckpointResult) -> None:
    empty = sorted(doc.file for doc in checkpoint.docs if doc.parsed_segments == 0 and doc.parse_error is None)
    assert empty == [
        "fj_033_pdf_2f_emission_control_repair_fj40.pdf",
        "fj_053_pdf_fj_cruiser_product_reference_guide.pdf",
    ]
    for name in empty:
        doc = next(d for d in checkpoint.docs if d.file == name)
        assert doc.fmt == "pdf"
        assert doc.no_text_pages, f"{name} 没有片段，但也没有记录无文字页"


def test_segment_metadata_is_complete(checkpoint: CheckpointResult) -> None:
    for seg in _all_segments(checkpoint.docs):
        assert seg.location, seg.file
        assert seg.segment_type in ALLOWED_SEGMENT_TYPES, (seg.file, seg.segment_type)
        assert seg.text.strip(), (seg.file, seg.location)


def test_extracted_values_are_within_valid_domains(checkpoint: CheckpointResult) -> None:
    for seg in _all_segments(checkpoint.docs):
        assert seg.category in ALLOWED_CATEGORIES, (seg.file, seg.location, seg.category)
        if seg.effective is not None and seg.effective.effective_date is not None:
            assert seg.effective.effective_date <= checkpoint.today, (seg.file, seg.location)
        if seg.scopes is not None:
            assert seg.scopes.price_scope in ALLOWED_PRICE_SCOPES, (seg.file, seg.scopes)
            assert seg.scopes.install_scope in ALLOWED_INSTALL_SCOPES, (seg.file, seg.scopes)
        for raw, code in seg.skus:
            assert code == normalize_sku(raw), (seg.file, raw, code)
        for hit in seg.aliases:
            assert hit.canonical_model in SEEDED_CANONICALS, (seg.file, hit)


def test_cleaned_lines_do_not_reappear_after_normalize(checkpoint: CheckpointResult) -> None:
    """清洗删除的行，在标准化之后不得出现。出现即为检查失败。

    同时确认清洗确实改动过片段，否则这条断言没有意义。
    """
    assert sum(d.cleaned_segments for d in checkpoint.docs) > 0
    leaked = [(d.file, d.resurrected_removed_lines) for d in checkpoint.docs if d.resurrected_removed_lines]
    assert leaked == [], f"清洗删除的行在标准化后重新出现：{leaked}"


def test_effective_date_requires_marker(checkpoint: CheckpointResult) -> None:
    """生效日期只来自带生效标记的日期。没有标记时 effective_date 为空，version_status 为"版本未知"。"""
    for seg in _all_segments(checkpoint.docs):
        if seg.effective is None:
            continue
        eff = seg.effective
        meta = eff.to_metadata()
        marked = [c for c in eff.candidates if c.context is not None]
        if eff.effective_date is None:
            assert not marked, (seg.file, seg.location)
            assert meta["effective_date"] is None, (seg.file, seg.location)
            assert meta["version_status"] == VERSION_UNKNOWN, (seg.file, seg.location)
        else:
            assert eff.selection is not None, (seg.file, seg.location)
            assert any(c.value == eff.effective_date for c in marked), (seg.file, seg.location, eff.raw)
            assert meta["version_status"] is None, (seg.file, seg.location)


def test_two_digit_years_are_marked_century_assumed(checkpoint: CheckpointResult) -> None:
    """两位年份写法必须 century_assumed=True，且写入年份说明；四位年份写法不得标记。"""
    for seg in _all_segments(checkpoint.docs):
        if seg.years is None:
            continue
        for mention in seg.years.mentions:
            expected = _uses_two_digit_year(mention)
            assert mention.century_assumed == expected, (seg.file, seg.location, mention.raw)
            if expected:
                assert mention.year_note, (seg.file, seg.location, mention.raw)


def test_no_clearly_wrong_values(checkpoint: CheckpointResult) -> None:
    """明显超出范围的年份、未来日期、不合理的排量与不合格的 SKU 编码。误判与漏抽见报告，不在此断言。"""
    clearly_wrong = [f for f in checkpoint.findings if f.kind == "明显错误"]
    assert clearly_wrong == []


def test_unmarked_year_ranges_follow_vehicle_rule(checkpoint: CheckpointResult) -> None:
    """改动 1：保留的不带"款"区间所在句含车型名；去掉的所在句不含车型名。"""
    with VehicleAliasTable(":memory:") as table:
        table.load_file(VEHICLE_ALIAS_PATH, source="config/vehicle_aliases.yaml（演示数据）")
        check = _vehicle_check(table)
        for seg in _all_segments(checkpoint.docs):
            if seg.years is None:
                continue
            for mention in seg.years.mentions:
                if mention.requires_vehicle:
                    assert mention.sentence and check(mention.sentence), (seg.file, seg.location, mention.raw)
            for removed in seg.years.suppressed:
                assert not check(removed.sentence), (seg.file, seg.location, removed.raw)


def test_alias_samples_hit_corpus(checkpoint: CheckpointResult) -> None:
    hits = Counter()
    for seg in _all_segments(checkpoint.docs):
        for hit in seg.aliases:
            hits[hit.canonical_model] += 1
    for alias in CORPUS_ALIAS_CHECKS:
        canonical = next(seed.canonical_model for seed in ALIAS_SEEDS if seed.alias == alias)
        assert hits[canonical] > 0, f"别名 {alias} 在语料中没有命中"


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------


def _cell(counts: FieldCount) -> str:
    has, empty = counts
    return f"{has} / {empty}"


def _known_limit_lines(
    recognizer: KnownSkuRecognizer, docs: list[DocRecord], vehicle_check: Callable[[str], bool]
) -> list[str]:
    """已知限制清单。每条都用被检查模块的实际输出作为证据，不修改模块。"""

    def years(text: str) -> str:
        mentions = extract_model_years(text, vehicle_check=vehicle_check).mentions
        return "；".join(_format_range(m.year_range) for m in mentions) or "空（未识别）"

    lines: list[str] = []
    add = lines.append
    add(f"- 枢轴年写法（决定 2）：2019-22款 → {years('2019-22款')}；19-22款 → {years('19-22款')}；2019-2022款 → {years('2019-2022款')}。两位年份大于 26 按 19xx，否则按 20xx。")
    add(f"- 不带“款”的区间（决定 1）：句中有车型名时，FJ40 1958-1974 → {years('FJ40 1958-1974')}；句中无车型名时，1958-1974 → {years('1958-1974')}（去掉）。")
    add(f"- 年月到年月（决定 1）：FJ40 9/71-9/77 → {years('FJ40 9/71-9/77')}；FJ60 8/80-8/87 → {years('FJ60 8/80-8/87')}；1/06-- → {years('1/06--')}（开放区间不做枢轴解析，保持未说明）。")
    add(f"- 斜杠两年（fj_038 的 1980-83/84）→ {years('FJ40 August 1980-83/84')}。结束年取后一年，待核实。")
    add(f"- 19年起：{years('19年起')}。两位年份的开放端必须带“款”才识别。")
    add(f"- C 类 SKU 尾缀：BRK 1234 and → {recognizer.find('BRK 1234 and')}。尾缀把紧跟前缀数字的英文单词吞进编码。语料中 C 类命中数见第 2.1 节。")
    try:
        parse_source(SOURCE_HTML_PROBE)
        probe = "解析成功"
    except Exception as exc:
        probe = f"{type(exc).__name__}: {exc}"
    add(f"- fj_022（corpus/source_html，HTML 解析）：{probe}。该文件不在 35 份清单中，清单只通过 fj_039 间接使用其转换结果，因此不出现在本次运行的解析错误里。")
    for doc in docs:
        if doc.parsed_segments == 0 and doc.parse_error is None:
            add(f"- {doc.file}：图片扫描 PDF，无文字页 {len(doc.no_text_pages)} 页，无 OCR，未抽取。")
    add(f"- 车型别名覆盖：config/vehicle_aliases.yaml 是演示数据，共 {len(SEEDED_CANONICALS)} 个标准车型、{len(ALIAS_SEEDS)} 条别名（来源见文件注释）。Defender 90 不在语料中。未识别的车型写法见第 3 节“已知限制”中的车型别名条目。")
    return lines


def _gate_section(docs: list[DocRecord], table: VehicleAliasTable) -> list[str]:
    """2.2 改动 1：不带“款”的年份区间的车型名门槛。计数与清单都来自被检查模块的输出。"""
    check = _vehicle_check(table)
    segments = _all_segments(docs)
    kept = [(seg, m) for seg in segments if seg.years for m in seg.years.mentions if m.requires_vehicle]
    removed = [(seg, s) for seg in segments if seg.years for s in seg.years.suppressed]
    unrestricted = sum(1 for seg in segments if seg.years for m in seg.years.mentions if not m.requires_vehicle)
    before = len(kept) + len(removed)

    lines: list[str] = []
    add = lines.append
    add("## 2.2 改动 1：不带“款”的年份区间（车型名门槛）")
    add("")
    add("规则：四位年份区间、月/年区间、斜杠两年（不带“款”）只在所在句含车型别名表中的标准车型名或别名时计为年款。"
        "句以句号、分号、换行切分；表格行（table_row、sheet_row）整行视为一句。带“款”的写法与开放端写法不受限制。")
    add("")
    add(f"- 改动前：年款写法 {before + unrestricted} 处，其中不带“款”的区间 {before} 处，全部计为年款。"
        f"语料中{'没有' if unrestricted == 0 else '有'}带“款”或开放端的写法（{unrestricted} 处）。")
    add(f"- 改动后：不带“款”的区间保留 {len(kept)} 处，去掉 {len(removed)} 处；年款写法合计 {len(kept) + unrestricted} 处。")
    add("- 去掉的处数按文档：" + "、".join(
        f"{name} {n} 处" for name, n in Counter(seg.file for seg, _ in removed).most_common()
    ) if removed else "- 去掉的处数按文档：无。")
    add("")
    add(f"### 去掉的清单（{len(removed)} 处，文档 ｜ 位置 ｜ 原文 ｜ 所在句）")
    add("")
    for seg, s in removed:
        add(f"- {seg.file}｜{seg.location}｜原文：「{s.raw}」｜所在句：{s.sentence}")
    add("")
    add("### 保留的清单，按文档（fj_042、fj_056、fj_069、fj_072 为重点核对的历史年份文档）")
    add("")
    focus = {"fj_042", "fj_056", "fj_069", "fj_072"}
    for seg, m in kept:
        if not any(seg.file.startswith(f"{key}_") for key in focus):
            continue
        hits = "、".join(sorted({h.matched_text for h in table.find_vehicle_aliases(m.sentence or "")}))
        add(f"- {seg.file}｜{seg.location}｜原文：「{m.raw}」｜{_format_range(m.year_range)}｜句中车型：{hits}｜所在句：{m.sentence}")
    add("")
    add(f"其余保留的不带“款”区间（{len(kept)} 处中未列入上面重点文档的部分）数量：{sum(1 for seg, _ in kept if not any(seg.file.startswith(f'{key}_') for key in focus))} 处。")
    add("")
    return lines


def render_report(result: CheckpointResult) -> str:
    with VehicleAliasTable(":memory:") as table:
        table.load_file(VEHICLE_ALIAS_PATH, source="config/vehicle_aliases.yaml（演示数据）")
        return _render_lines(result, table)


def _render_lines(result: CheckpointResult, table: VehicleAliasTable) -> str:
    lines: list[str] = []
    add = lines.append
    docs = result.docs
    segments = _all_segments(docs)
    recognizer = KnownSkuRecognizer.from_file(SKU_PREFIX_PATH)

    add(f"# 任务 3.7 检查点报告（语料清单 {result.manifest_version}，运行日期 {result.today.isoformat()}）")
    add("")
    parsed_ok = sum(1 for d in docs if d.parse_error is None)
    add(f"- 文档：{len(docs)} 份；解析成功 {parsed_ok} 份；解析失败 {len(docs) - parsed_ok} 份。")
    add(f"- 片段：解析后 {sum(d.parsed_segments for d in docs)} 个；清洗后保留 {sum(d.kept_segments for d in docs)} 个；"
        f"被页眉页脚清洗改动 {sum(d.cleaned_segments for d in docs)} 个。")
    add(f"- 函数异常：{len(result.problems)} 次。")
    add(f"- 清洗删除的行在标准化后重新出现：{sum(d.resurrected_removed_lines for d in docs)} 处（硬性断言，必须为 0）。")
    add(f"- 重复文档：{len(result.duplicates)} 组。")
    lines.extend(f"  - {duplicate}" for duplicate in result.duplicates)
    add("")

    add("## 1 字段统计（每格为 有值 / 标记为空）")
    add("")
    add("标记为空：知识类别为“未分类”；生效日期为“版本未知”；年款为“年款未说明”；配置、SKU 与车型别名为未识别。"
        "价格与安装口径只统计含价格的片段。")
    add("")
    header = "| 字段 | " + " | ".join(FORMAT_ORDER) + " | 合计 |"
    add(header)
    add("|" + "---|" * (len(FORMAT_ORDER) + 2))
    groups = _format_groups(docs)
    per_format = {fmt: _field_counts(_all_segments(groups[fmt])) for fmt in FORMAT_ORDER}
    total = _field_counts(segments)
    for name in total:
        cells = [_cell(per_format[fmt][name]) for fmt in FORMAT_ORDER]
        add(f"| {name} | " + " | ".join(cells) + f" | {_cell(total[name])} |")
    seg_counts = [str(len(_all_segments(groups[fmt]))) for fmt in FORMAT_ORDER]
    add("| 片段数 | " + " | ".join(seg_counts) + f" | {len(segments)} |")
    add("")

    dated = [c for seg in segments if seg.effective for c in seg.effective.candidates]
    marked = [c for c in dated if c.context is not None]
    unmarked = Counter(c.raw for c in dated if c.context is None)
    two_digit_years = sum(1 for seg in segments if seg.years for m in seg.years.mentions if m.century_assumed)
    add("### 1.1 标记统计")
    add("")
    add(f"- 生效日期：文本中可解析的日期 {len(dated)} 处，其中带生效标记 {len(marked)} 处。无标记的日期 {sum(unmarked.values())} 处，全部写为“版本未知”。")
    add("- 无标记的日期样例：" + "、".join(f"{k}×{v}" for k, v in unmarked.most_common(10)) if unmarked else "- 无标记的日期：无。")
    add(f"- 年款：两位年份写法（century_assumed=True）{two_digit_years} 处。")
    add("")

    add("## 2 解析与清洗（按格式）")
    add("")
    add("| 格式 | 文档数 | 解析成功 | 解析后片段 | 清洗后片段 | 删除行数 | 被清洗改动的片段 | 标准化后残留的被删行（须为 0） | 未清洗但 text 与 raw_text 表示不同的 | 无文字页数 | 有生效日期的文档 |")
    add("|---|---|---|---|---|---|---|---|---|---|---|")
    for fmt in FORMAT_ORDER:
        group = groups[fmt]
        removed_lines = sum(r.removed_line_count for d in group for r in d.removals)
        dated_docs = sum(1 for d in group if any(s.effective and s.effective.effective_date for s in d.segments))
        add(
            f"| {fmt} | {len(group)} | {sum(1 for d in group if d.parse_error is None)} | "
            f"{sum(d.parsed_segments for d in group)} | {sum(d.kept_segments for d in group)} | {removed_lines} | "
            f"{sum(d.cleaned_segments for d in group)} | {sum(d.resurrected_removed_lines for d in group)} | "
            f"{sum(d.representation_mismatch for d in group)} | "
            f"{sum(len(d.no_text_pages) for d in group)} | {dated_docs} |"
        )
    add("")

    add("## 2.1 类别、年款、配置、SKU 与车型别名的抽取明细（去重）")
    add("")
    add("- 非“未分类”的片段：")
    for doc in docs:
        for seg in doc.segments:
            if seg.category not in (None, UNCATEGORIZED):
                add(f"  - {doc.file}｜{seg.location}｜{seg.category}｜{seg.text[:60]}…")
    year_counts = Counter(
        f"{m.raw} → {_format_range(m.year_range)}" for seg in segments if seg.years for m in seg.years.mentions
    )
    add(f"- 年款区间（{len(year_counts)} 种写法）：" + "；".join(f"{k}×{v}" for k, v in year_counts.most_common()))
    config_counts = Counter(
        f"{m.raw} → {m.standard}" for seg in segments if seg.configs for m in seg.configs.mentions
    )
    add(f"- 配置（{len(config_counts)} 种写法）：" + "；".join(f"{k}×{v}" for k, v in config_counts.most_common()))
    sku_counts = Counter(
        (code, kind) for seg in segments for (_raw, code), kind in zip(seg.skus, seg.sku_kinds)
    )
    kind_totals = Counter(kind for seg in segments for kind in seg.sku_kinds)
    add(f"- SKU（3.3 三类结构）：共 {sum(kind_totals.values())} 次，A 类 {kind_totals['A']}、B 类 {kind_totals['B']}、C 类 {kind_totals['C']}。")
    add("  - 明细：" + "；".join(f"{code}（{kind}类）×{n}" for (code, kind), n in sku_counts.most_common()))
    alias_counts = Counter(
        f"{hit.matched_text}→{hit.canonical_model}" for seg in segments for hit in seg.aliases
    )
    add("- 车型别名命中：" + ("；".join(f"{k}×{v}" for k, v in alias_counts.most_common()) or "无"))
    add("")

    lines.extend(_gate_section(docs, table))

    add("## 3 异常与缺陷")
    add("")
    if result.problems:
        for problem in result.problems:
            add(f"- 异常：{problem.file} [{problem.stage}] {problem.message}")
    else:
        add("- 函数异常与解析失败：无。")
    add("")
    by_kind: dict[str, list[tuple[Finding, int]]] = {}
    for finding, count in sorted(result.findings.items(), key=lambda kv: (kv[0].kind, kv[0].file, kv[0].field_name)):
        by_kind.setdefault(finding.kind, []).append((finding, count))
    for kind in _FINDING_KINDS:
        items = by_kind.get(kind, [])
        add(f"### {kind}（{len(items)} 类，共 {sum(c for _, c in items)} 次）")
        add("")
        if not items:
            add("无。")
        for finding, count in items:
            times = f"（出现 {count} 次）" if count > 1 else ""
            add(f"- {finding.file}｜字段：{finding.field_name}｜原文：「{finding.raw}」｜抽取结果：{finding.extracted}{times}")
        add("")

    add("### 通用 SKU 识别（2.8 的 find_sku_candidates）与三类结构识别（3.3）的差异")
    add("")
    add(f"- 2.8 通用候选：共 {sum(result.generic_sku_codes.values())} 次，去重后 {len(result.generic_sku_codes)} 种。"
        "生效的 SKU 字段使用 3.3 的三类结构识别，通用候选只用于对比。")
    add("- 通用候选样例（出现次数最多的前 15 个）：" + "、".join(f"{code}×{n}" for code, n in result.generic_sku_codes.most_common(15)))
    add("- 字母前缀后接三位以上数字、但不符合三类结构（未列入前缀）的字样（按前缀计数）：" + "、".join(f"{p}×{n}" for p, n in result.unknown_sku_prefixes.most_common(15)))
    add("")

    add("## 4 方法说明")
    add("")
    add("- 价格判定：文字中出现 $、¥、￥ 加数字，或数字加“元”“美元”“USD”等；或表格列名含 price、价格、售价、单价、报价、MSRP 且有值。这是检查脚本的辅助规则，不是被检查模块的功能。")
    add("- 明显错误：年份超出 1950 至次年范围；排量超出 0.5–8.0；生效日期晚于今天或早于 1950；3.3 抽取的编码不符合结构正则 fullmatch，或原文不能单独被三类结构识别。")
    add("- 待确认：写法含两位年份（century_assumed=True，按枢轴年 26 解析：大于 26 为 19xx，否则 20xx），需要人工核实原文年份。斜杠两年写法（如 1980-83/84）的结束年取后一年，同样列入待确认。")
    add("- 疑似漏抽：年份区间（四位起止、年月到年、年月到年月、斜杠两年，有无“款”均计）中未被 3.6 抽取的写法（句中无车型名而被去掉的不带款区间除外，见 2.2）；含“款”的年份未被抽取；形似日期（ISO、斜杠、中文年月日、英文月份）但未被 3.4 解析；含英文 tax 的价格片段子句，或含价格的 install 子句，经 scope.py 判定为未说明；2.8 通用候选结构符合三类但未被 3.3 抽取。")
    add("- 已知限制：车型别名仅覆盖样例车型，其他 FJ 型号未命中。这类未命中不计为错误。")
    add("- 价格判断中出现的未说明：表格的价格列只有数字和货币符号，没有口径信息，因此按 3.5 写为未说明。")
    add("- 3.3 的 pattern 属性是标准化编码的结构正则，比原文规则宽松，例如 8 位日期 20260518 也能 fullmatch。因此“明显错误”的判断同时要求原文能被三类结构单独识别。")
    add("")

    add("## 5 已知限制")
    add("")
    lines.extend(_known_limit_lines(recognizer, docs, _vehicle_check(table)))
    return "\n".join(lines)


if __name__ == "__main__":
    print(render_report(run_checkpoint()))
