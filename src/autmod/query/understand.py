"""在线问题理解（任务 6.1 到 6.4，需求 6.1 到 6.6）。

把一个原始问题变成结构化的 ``Understanding``：

- 车型别名替换（6.2）：检索用标准车型名，原问题原样保留用于展示。未命中别名表的车型写法不做猜测；
- SKU 识别与目录查询（6.3 到 6.5）：标准化后查目录。目录里有多个候选时列出来让用户选，不生成结论；
  目录里没有时明说未找到，不生成结论；
- 知识类别（6.1）：与知识块使用同一套规则，没有命中为“未分类”；
- 年款与配置识别，以及追问判断（6.6）：问题问的是“某车能不能装”，而索引里该车型的适配资料覆盖多个年款段
  或多个配置，问题又没有说明时，返回追问，不给适配结论。

追问只在“有适配意图 + 有车型 + 资料里该车型（及问题里的 SKU）的适配结论按年款或配置分叉 + 问题没指明”时触发。
分叉指：把问题已经说明的年款、配置筛掉之后，剩下的适配行结论仍然不止一种。
所以车型有多个年款、但各年款结论相同时不追问；没有“适配结论”列的资料也不会触发追问。
没有提车型的问题（例如“080-60A 多少钱”）不会被追问年款。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from autmod.category import CategoryRules, classify_category
from autmod.ingest.normalize import normalize_text
from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.ingest.year_config import extract_configurations, extract_model_years
from autmod.query.processor import QuestionProcessor
from autmod.store.knowledge_index import FitmentRow, SkuCatalog, year_range_label

Intent = Literal["answer", "sku_ambiguous", "sku_not_found", "needs_clarification"]

# 适配意图：问的是“某车能不能装某个件”。口语写法比 category_rules.yaml 的关键词更宽。
_FITMENT_INTENT = re.compile(
    r"能不能|能否|可不可以|可以.{0,6}(装|用|安装)|能装|装得上|装不上|适配|适用|兼容|通用|匹配|fit|compatib",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SkuMention:
    raw: str  # 问题里的原始写法
    normalized: str
    candidates: tuple[str, ...]  # 目录中的候选（标准化写法）；空表示目录里没有


@dataclass(frozen=True)
class Clarification:
    vehicle: str
    missing: tuple[str, ...]  # "年款"、"配置"
    year_options: tuple[str, ...]
    config_options: tuple[str, ...]

    def message(self) -> str:
        parts = [f"请先确认{'和'.join(self.missing)}，因为 {self.vehicle} 在知识库里的适配结论按"
                 f"{'、'.join(self.missing)}区分："]
        if self.year_options and "年款" in self.missing:
            parts.append(f"年款可选：{'、'.join(self.year_options)}")
        if self.config_options and "配置" in self.missing:
            parts.append(f"配置可选：{'、'.join(self.config_options)}")
        return "\n".join(parts)


@dataclass
class Understanding:
    original_question: str
    search_question: str  # 别名替换后的问题，用于检索
    vehicles: list[str]  # 标准车型名
    unrecognized_vehicle_hint: bool
    skus: list[SkuMention]
    category: str
    years_in_question: list[int]
    configs_in_question: list[str]
    intent: Intent = "answer"
    clarification: Clarification | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def sku_codes(self) -> list[str]:
        return [m.normalized for m in self.skus if m.candidates]

    def trace(self) -> dict:
        return {
            "original_question": self.original_question,
            "search_question": self.search_question,
            "vehicles": self.vehicles,
            "skus": [{"raw": m.raw, "normalized": m.normalized, "candidates": list(m.candidates)} for m in self.skus],
            "category": self.category,
            "years": self.years_in_question,
            "configs": self.configs_in_question,
            "intent": self.intent,
            "notes": self.notes,
        }


class QuestionUnderstander:
    def __init__(
        self,
        *,
        processor: QuestionProcessor,
        sku_recognizer: KnownSkuRecognizer,
        sku_catalog: SkuCatalog,
        category_rules: CategoryRules,
        fitment: list[FitmentRow],
    ) -> None:
        self._processor = processor
        self._skus = sku_recognizer
        self._catalog = sku_catalog
        self._rules = category_rules
        self._fitment = fitment

    def understand(self, question: str) -> Understanding:
        text = normalize_text(question)
        search_question, hits = self._processor.replace_vehicle_aliases(question)
        vehicles = list(dict.fromkeys(h.canonical_model for h in hits))

        sku_mentions: list[SkuMention] = []
        for raw, normalized in self._skus.find(text):
            if any(m.normalized == normalized for m in sku_mentions):
                continue
            candidates = tuple(r.normalized for r in self._catalog.candidates(normalized))
            sku_mentions.append(SkuMention(raw, normalized, candidates))

        years = extract_model_years(text, vehicle_check=lambda _s: bool(vehicles)).model_years
        question_years = sorted({y for r in years for y in range(r.start or r.end or 0, (r.end or r.start or 0) + 1) if y})
        question_configs = extract_configurations(text).configurations

        category = classify_category(question, self._rules)
        understanding = Understanding(
            original_question=question,
            search_question=search_question,
            vehicles=vehicles,
            unrecognized_vehicle_hint=False,
            skus=sku_mentions,
            category=category,
            years_in_question=question_years,
            configs_in_question=question_configs,
        )
        self._decide_intent(understanding)
        return understanding

    # ------------------------------------------------------------------ 决策
    def _decide_intent(self, u: Understanding) -> None:
        # 需求 6.4、6.5：SKU 问题先于其他判断
        for m in u.skus:
            if not m.candidates:
                u.intent = "sku_not_found"
                u.notes.append(f"SKU {m.raw} 不在知识库的 SKU 目录中")
                return
            if len(m.candidates) > 1:
                u.intent = "sku_ambiguous"
                u.notes.append(f"SKU {m.raw} 对应多个候选：{', '.join(m.candidates)}")
                return

        if u.vehicles and _FITMENT_INTENT.search(u.original_question):
            clarification = self._clarification_for(u)
            if clarification is not None:
                u.intent = "needs_clarification"
                u.clarification = clarification

    def _clarification_for(self, u: Understanding) -> Clarification | None:
        """需求 6.6：适配结论按年款或配置分叉，而问题没有指明时追问。多个车型时按顺序，取第一个需要追问的。"""
        question_skus = {m.normalized for m in u.skus if m.candidates}
        for vehicle in u.vehicles:
            rows = [r for r in self._fitment if r.vehicle == vehicle]
            if question_skus:
                rows = [r for r in rows if r.sku in question_skus]
            if not rows:
                continue

            def covers(row: FitmentRow) -> bool:
                if u.years_in_question and row.year_range is not None:
                    start, end = row.year_range
                    if not any((start is None or y >= start) and (end is None or y <= end) for y in u.years_in_question):
                        return False
                if u.configs_in_question and row.configuration is not None:
                    if row.configuration not in u.configs_in_question:
                        return False
                return True

            rows = [r for r in rows if covers(r)]
            if len({r.verdict for r in rows}) < 2:
                continue  # 结论没有分歧，不需要追问

            missing: list[str] = []
            if not u.years_in_question and _dimension_changes_verdict(rows, vary="year_range", hold="configuration"):
                missing.append("年款")
            if not u.configs_in_question and _dimension_changes_verdict(rows, vary="configuration", hold="year_range"):
                missing.append("配置")
            if not missing:
                continue
            year_options = tuple(dict.fromkeys(year_range_label(*r.year_range) for r in rows if r.year_range))
            config_options = tuple(dict.fromkeys(r.configuration for r in rows if r.configuration))
            return Clarification(vehicle, tuple(missing), year_options, config_options)
        return None


def _dimension_changes_verdict(rows: list[FitmentRow], *, vary: str, hold: str) -> bool:
    """固定 ``hold`` 维度，``vary`` 维度不同的行是否给出不同的结论。

    必须固定另一个维度再比较，否则资料没写全会造成假分叉：例如表里只有 2.2T 有 2017 款起的行，
    把 2.2T 和 2.4T 的结论集合直接比较，会得出“配置影响结论”，而实际上是 2.4T 的 2017 款起行没有写。
    只有在同一个 ``hold`` 取值下确实存在两个不同的 ``vary`` 取值，并且结论不同，才算分叉。
    """
    by_hold: dict[object, dict[object, set[str]]] = {}
    for row in rows:
        by_hold.setdefault(getattr(row, hold), {}).setdefault(getattr(row, vary), set()).add(row.verdict)
    for groups in by_hold.values():
        if len(groups) >= 2 and len({frozenset(v) for v in groups.values()}) > 1:
            return True
    return False
