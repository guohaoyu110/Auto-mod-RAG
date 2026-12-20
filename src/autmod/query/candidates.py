"""候选集过滤（任务 7.1、7.2、7.3、7.7，需求 7.2 到 7.5、7.11、7.12）。

先决定“哪些知识块有资格进入检索”，再交给检索器打分。过滤只依赖元数据，不调用任何模型，所以可以单独测试。

规则：

- 车型：问题里有车型时，只保留“主车型”包含该车型的文档的知识块，以及识别不出任何车型的通用文档。
  车型按整份文档判断，不按单个块：一份安装指南通常只讲一个车型，但多数块正文里并不写车型名。
  文档的主车型：至少 3 个块提到它，或者至少 2 个块提到它且占文档块数的 20% 以上。只有一个块顺带提到
  不算：块很少的文档里一次偶然提及就会超过比例，把零件价格表错分给某个车型。都不满足时整份文档视为通用。
  这样问 D90 不会被 FJ40 的资料淹没，通用的安装说明仍然可用；
- 知识类别：``use_category`` 打开时，问题有类别就只保留同类别的块，过滤后少于 ``min_filtered`` 个就去掉类别过滤
  重来，并在追踪里记录（7.2）。**默认关闭。** 类别由关键词规则判定，在真实语料上并不可靠：同一份文档的块被分到
  五六个类别里，把它当硬过滤会把正确答案挡掉（Dobinsons 价格块被分到“报价规则”，问“适配哪些年款”时被
  “车型适配”过滤丢掉；死亡摆振的解决办法块被分到“安装指导”）。车型、年款、配置、SKU 来自别名表和解析规则，
  可靠得多，所以默认只用这四类过滤。分类变准、并在开发集上验证有净收益后，再打开；
- 年款：问题指明年款时，保留年款区间包含该年款的块，以及年款未说明的块；区间的开放端视为不限（7.11）；
- 配置：问题指明配置时，保留包含该配置的块，以及配置未说明的块（7.12）。年款与配置过滤在回退时保留；
- SKU：问题里在目录中的 SKU，其所有知识块直接加入候选，不受向量分数、车型和类别过滤影响（7.3）。
  但年款与配置过滤仍然生效：问 2020 款时，不适用的 2012-2016 款价格行不能因为含这个 SKU 就回到证据里。

表格块（一块多行）的年款和配置是各行的并集，块级判断会放过不适用的行，所以表格块按行裁剪：
只保留年款、配置都符合的行，再重新组成块文字。裁剪后一行都不剩的表格块被排除。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from autmod.ingest.enrich import row_facts, table_rows
from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.query.understand import Understanding

TABLE_HEADER_PREFIX = "表头："


@dataclass
class CandidateSet:
    mask: np.ndarray  # 布尔数组，长度等于知识块数
    forced: list[int]  # 必须进入候选的知识块下标（SKU 纳入）
    texts: dict[int, str]  # 表格块按行裁剪后的文字，键为知识块下标
    trace: dict[str, Any] = field(default_factory=dict)


def _year_ok(year_ranges: Sequence[dict[str, int | None]], years: Sequence[int]) -> bool:
    """块（或行）的年款区间是否包含问题里的任一年款；年款未说明视为符合。"""
    if not year_ranges or not years:
        return True
    for rng in year_ranges:
        start, end = rng.get("start"), rng.get("end")
        if any((start is None or y >= start) and (end is None or y <= end) for y in years):
            return True
    return False


def _config_ok(configs: Sequence[str], wanted: Sequence[str]) -> bool:
    if not configs or not wanted:
        return True
    return any(c in configs for c in wanted)


class CandidateFilter:
    def __init__(
        self,
        chunks: Sequence[Any],
        *,
        vehicles_in_text: Callable[[str], list[str]],
        sku_recognizer: KnownSkuRecognizer,
        vehicle_check: Callable[[str], bool],
        min_filtered: int,
        use_category: bool = False,
    ) -> None:
        self._chunks = list(chunks)
        self._min_filtered = min_filtered
        self._use_category = use_category
        self._sku_recognizer = sku_recognizer
        self._vehicle_check = vehicle_check
        # 文档的主车型：按文件名加正文统计，加载时算一次
        self._vehicles = self._document_vehicles(vehicles_in_text)
        self._is_table = ["表头：" in c.text for c in self._chunks]

    def _document_vehicles(self, vehicles_in_text: Callable[[str], list[str]]) -> list[set[str]]:
        mentions: dict[str, Counter[str]] = defaultdict(Counter)  # 文档 → 车型 → 提到它的块数
        sizes: Counter[str] = Counter()  # 文档 → 总块数
        for chunk in self._chunks:
            sizes[chunk.doc_id] += 1
            for name in vehicles_in_text(f"{chunk.source_name} {chunk.text}"):
                mentions[chunk.doc_id][name] += 1
        main: dict[str, set[str]] = {}
        for doc_id, counter in mentions.items():
            total = sizes[doc_id]
            strong = {name for name, k in counter.items() if k >= 3 or (k >= 2 and k / total >= 0.2)}
            main[doc_id] = strong
        return [main.get(chunk.doc_id, set()) for chunk in self._chunks]

    def vehicles_of(self, index: int) -> set[str]:
        """第 index 个知识块所属文档的主车型；空集合表示通用文档。"""
        return set(self._vehicles[index])

    # ------------------------------------------------------------------ 主入口
    def candidates(self, u: Understanding, sku_chunk_indexes: dict[str, list[int]]) -> CandidateSet:
        n = len(self._chunks)
        trace: dict[str, Any] = {"filters": [], "fallback": None}

        vehicle_mask = np.ones(n, dtype=bool)
        if u.vehicles:
            wanted = set(u.vehicles)
            for i in range(n):
                names = self._vehicles[i]
                vehicle_mask[i] = bool(names & wanted) or not names  # 通用文档（识别不出车型）保留
            trace["filters"].append(f"车型:{sorted(wanted)}")

        year_cfg_mask = np.ones(n, dtype=bool)
        texts: dict[int, str] = {}
        if u.years_in_question or u.configs_in_question:
            for i, chunk in enumerate(self._chunks):
                ok, trimmed = self._year_config_ok(i, chunk, u)
                year_cfg_mask[i] = ok
                if trimmed is not None:
                    texts[i] = trimmed
            if u.years_in_question:
                trace["filters"].append(f"年款:{u.years_in_question}")
            if u.configs_in_question:
                trace["filters"].append(f"配置:{u.configs_in_question}")

        category_mask = np.ones(n, dtype=bool)
        use_category = self._use_category and u.category != "未分类"
        trace["category_filter"] = "开" if self._use_category else "关"
        if use_category:
            category_mask = np.array([c.knowledge_category == u.category for c in self._chunks])
            trace["filters"].append(f"类别:{u.category}")

        mask = vehicle_mask & year_cfg_mask & category_mask
        if use_category and int(mask.sum()) < self._min_filtered:
            # 7.2：过滤后太少，去掉类别过滤重来；车型、年款、配置过滤保留
            mask = vehicle_mask & year_cfg_mask
            trace["fallback"] = f"类别过滤后只剩 {int((vehicle_mask & year_cfg_mask & category_mask).sum())} 个，已去掉类别过滤"

        forced: list[int] = []
        for normalized in u.sku_codes:
            for idx in sku_chunk_indexes.get(normalized, []):
                if idx in forced:
                    continue
                if idx in texts and not texts[idx].strip():
                    continue  # 年款或配置过滤把这个表格块的行全裁掉了：SKU 纳入不能把它放回来
                if not year_cfg_mask[idx]:
                    continue
                forced.append(idx)
        trace["forced_sku_chunks"] = len(forced)
        trace["eligible"] = int(mask.sum())
        return CandidateSet(mask=mask, forced=forced, texts=texts, trace=trace)

    # ------------------------------------------------------------------ 年款与配置
    def _year_config_ok(self, index: int, chunk: Any, u: Understanding) -> tuple[bool, str | None]:
        """返回 (块是否保留, 表格块裁剪后的文字或 None)。"""
        years, configs = u.years_in_question, u.configs_in_question
        if not self._is_table[index]:
            return _year_ok(chunk.model_years, years) and _config_ok(chunk.configurations, configs), None

        header_lines = [ln for ln in chunk.text.splitlines() if ln.startswith(TABLE_HEADER_PREFIX)]
        kept: list[str] = []
        for row in table_rows(chunk.text):
            facts = row_facts(row, segment_type="table_row", sku_recognizer=self._sku_recognizer, vehicle_check=self._vehicle_check)
            if _year_ok(facts.model_years, years) and _config_ok(facts.configurations, configs):
                kept.append(row)
        if not kept:
            return False, ""
        if len(kept) == len(table_rows(chunk.text)):
            return True, None  # 没有裁掉任何行，沿用原文
        return True, "\n".join(header_lines + kept)
