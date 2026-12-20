"""评测指标与报告（任务 11.5、11.10、21.2、21.4，需求 13.2 到 13.6、13.12、13.16、13.17）。

本模块只做计算，不调用模型，所以可以用构造好的结果单独测试。运行（调用问答引擎）见 ``scripts/run_eval.py``。

指标口径（写在这里，报告里照抄，避免事后说不清）：

- 命中判定（只用正例，需求 13.2）：证据的文档编号与黄金证据的 doc_id 相同，且标准化后的黄金引述出现在该知识块的全文中。
  全文指知识块原文，不是证据里可能按年款、配置裁剪过的行。命中率@K（Hit@K）：前 K 条证据里至少有一条命中。
- MRR（只用正例）：第一条命中的证据排名的倒数，没有命中记 0，再对全部正例求平均。
- 关键事实覆盖率（只用正例）：标准化后出现在最终答案里的关键事实所占的比例，再对全部正例求平均。
  它只能说明答案提到了这些事实，不能代替忠实度。
- 拒答率（只用负例）：状态是“没有可靠答案”“需要追问”“SKU 未找到”“SKU 有多个候选”，或答案以
  “知识库中没有找到”开头（去掉 markdown 修饰和“结论：”标签后判断）。误答率 = 1 − 拒答率。
  因为系统目前主要靠模型自己写出“没有找到”来拒答，这个字符串规则有漏判风险，所以报告必须逐条列出误答的负例。
- 引用有效率：引擎没有删除任何引用编号，且最终答案里的 [C#] 都在 1 到证据条数之间的回答所占的比例。
- 价格与 SKU 目录一致（确定性检查，需求 13.16）：答案和证据里的价格，必须能在索引价格行里找到同一 SKU 的同一金额。
  答案里的价格取它所在句子中出现的 SKU；句子里没有 SKU 的价格无法核对，只计数，不判失败。不一致的题记为未通过。
  只检查金额是否存在于目录，不检查是否选了生效日期最新的价格（那由价格块和冲突项负责）。
- 置信区间：按题目有放回重采样，次数由配置 ``eval.bootstrap_iterations`` 决定（不少于 1000，缺省 1000），取 2.5% 与 97.5% 分位数（需求 13.17）。
  两套配置的配对差值对同一批题目同时重采样。忠实度是每题一个支持比例，用 ``ci_metric`` 套用同一方法。
  样本很小时区间很宽，这是如实的，不是缺陷。
- 归因（需求 13.18）：每道未通过的题给一个主类别和若干次类别，规则见 ``attribute()``。
- 对比表（需求 13.4）：多组配置并列，配对差值用 ``compare_metric``，见 ``render_comparison()``。

题目少于 ``MIN_QUESTIONS_PER_GROUP`` 的分组一律标记“样本偏少”（需求 13.6）。
"""

from __future__ import annotations

import math
import random
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autmod.config import DEFAULT_BOOTSTRAP_ITERATIONS, MIN_BOOTSTRAP_ITERATIONS, EvalConfig
from autmod.ingest.parse_source import parse_source
from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.query.pricing import extract_price_rows

MIN_QUESTIONS_PER_GROUP = 30
REFUSAL_STATUSES = frozenset({"no_reliable_answer", "needs_clarification", "sku_not_found", "sku_ambiguous"})
# 生成或检索调用本身失败。这类题不是答案质量问题，不套用九类归因。
SYSTEM_FAILURES = frozenset({"generation_failed", "retrieval_failed"})
KS = (1, 3, 5)

_LEADING_DECORATION = re.compile(r"^[\s*#>_`\-]*(?:结论|答案|回答|总结)?[:：]?[\s*#>_`\-]*")
_CITE_RE = re.compile(r"\[C(\d+)\]")
NOT_FOUND_PREFIX = "知识库中没有找到"


def normalize(text: str) -> str:
    """全角转半角、去空白、转小写。引述、关键事实和被比较的文字用同一个规则。"""
    out = []
    for ch in text or "":
        code = ord(ch)
        if code == 0x3000:
            continue
        if 0xFF01 <= code <= 0xFF5E:
            ch = chr(code - 0xFEE0)
        out.append(ch)
    return re.sub(r"\s+", "", "".join(out)).lower()


def is_refusal(status: str, answer: str | None) -> bool:
    if status in REFUSAL_STATUSES:
        return True
    return _LEADING_DECORATION.sub("", (answer or "").strip(), count=1).startswith(NOT_FOUND_PREFIX)


def doc_code(source_name: str) -> str:
    """文件名的前两段，例如 fj_063_csv_sor_front_axle_parts.csv → fj_063。与 scripts/validate_eval_questions.py 的文档编号规则相同。"""
    return "_".join(source_name.split("_")[:2])


_NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?"
# 金额前有货币符号，或金额后紧跟货币单位。金额前不得紧邻字母、数字、小数点或横杠，
# 所以 SKU 中的数字（BRK-1234）、年款（2012-2016 款）和日期不会被当成价格。
_PRICE_BEFORE = re.compile(rf"(?<![A-Za-z0-9.\-])[$＄¥￥]\s*({_NUMBER})(\s*万)?")
_PRICE_AFTER = re.compile(rf"(?<![A-Za-z0-9.\-])({_NUMBER})(\s*万)?\s*(?:元|美元|人民币|USD)")
_SENTENCE_BREAK = re.compile(r"[\n。；;！!？?]")
PRICE_TOLERANCE = 0.005


def amounts_in(text: str) -> list[float]:
    """文字里的价格金额，不区分元和美元。“万”按 10000 计。"""
    found: list[float] = []
    for pattern in (_PRICE_BEFORE, _PRICE_AFTER):
        for m in pattern.finditer(text):
            value = float(m.group(1).replace(",", ""))
            found.append(value * 10000 if m.group(2) else value)
    return found


class PriceCatalog:
    """索引价格行：标准化 SKU 到出现过的金额。价格行的识别与答案生成器的价格块相同（query.pricing.extract_price_rows）。"""

    def __init__(self, amounts: dict[str, set[float]]) -> None:
        self._amounts = amounts

    @classmethod
    def from_texts(cls, texts: Sequence[str], sku_recognizer: KnownSkuRecognizer) -> PriceCatalog:
        rows = extract_price_rows(list(enumerate(texts, start=1)), sku_recognizer=sku_recognizer)
        amounts: dict[str, set[float]] = defaultdict(set)
        for row in rows:
            amounts[row.sku].add(round(row.amount, 2))
        return cls(dict(amounts))

    def __len__(self) -> int:
        return len(self._amounts)

    def has(self, sku: str, amount: float) -> bool:
        return any(abs(known - amount) < PRICE_TOLERANCE for known in self._amounts.get(sku, ()))

    def variants(self, sku: str) -> list[str]:
        """SKU 本身，加上目录里以它开头的带后缀写法。

        识别器对 088-14A-KIT 只认到 088-14A（后缀 KIT 不属于三类结构），而价格行的 SKU 列是完整编码 08814AKIT。
        答案只写了前半段时，两种写法都要作为候选，否则会把套件的价格算到基础件头上。
        """
        return [sku] + [key for key in self._amounts if key != sku and key.startswith(sku)]


@dataclass
class PriceCheck:
    linked: int = 0  # 能关联到 SKU、参与核对的价格数
    unlinked: int = 0  # 所在句子里没有 SKU，无法核对的价格数
    failures: list[str] = field(default_factory=list)


def _money(amount: float) -> str:
    return f"{amount:,.2f}".rstrip("0").rstrip(".")


def check_prices(
    answer: str | None,
    evidence_texts: Sequence[str],
    catalog: PriceCatalog,
    sku_recognizer: KnownSkuRecognizer,
) -> PriceCheck:
    """答案和证据里的价格是否都能在索引价格行中找到同一 SKU 的同一金额（需求 13.16）。

    答案：每个价格取它所在句子里出现的 SKU。句子里有多个 SKU 时，只要其中一个在索引里有这个金额就算一致。
    这会漏掉“两个 SKU 写在同一句、金额对调”的错误，但不会把正确的同句写法误判为错误。
    证据：表格行的 SKU 列和价格列，同样要在索引里找到同一 SKU 的同一金额。
    """
    result = PriceCheck()
    for sentence in _SENTENCE_BREAK.split(answer or ""):
        amounts = amounts_in(sentence)
        if not amounts:
            continue
        skus = list(dict.fromkeys(normalized for _raw, normalized in sku_recognizer.find(sentence)))
        candidates = {variant for sku in skus for variant in catalog.variants(sku)}
        for amount in amounts:
            if not skus:
                result.unlinked += 1
                continue
            result.linked += 1
            if not any(catalog.has(sku, amount) for sku in candidates):
                message = f"答案「{sentence.strip()[:120]}」中的 {_money(amount)} 在索引里找不到 {'、'.join(skus)} 的这个金额"
                if message not in result.failures:  # 同一句里重复出现的同一金额只报一次
                    result.failures.append(message)
    for row in extract_price_rows(list(enumerate(evidence_texts, start=1)), sku_recognizer=sku_recognizer):
        result.linked += 1
        if not catalog.has(row.sku, row.amount):
            result.failures.append(f"证据 [C{row.cid}] 的 {row.sku} {_money(row.amount)} 在索引价格行中找不到")
    return result


@dataclass
class QuestionResult:
    """一道题的运行结果，只含评测需要的字段。"""

    question_id: str
    question: str
    category: str
    kind: str  # positive | negative
    split: str
    corpus_kind: str
    status: str
    answer: str | None
    evidence_texts: list[str]
    evidence_sources: list[str]
    deleted_citations: list[int] = field(default_factory=list)
    gold_quote: str | None = None
    gold_doc: str | None = None
    key_facts: list[str] = field(default_factory=list)
    error: str | None = None
    # 命中判定用知识块全文。证据文字可能只含按年款、配置裁剪后的行，所以两者分开记录。
    # 未单独提供时，与 evidence_texts 相同。
    evidence_chunk_texts: list[str] = field(default_factory=list)
    price_linked: int = 0
    price_unlinked: int = 0
    price_failures: list[str] = field(default_factory=list)
    # LLM judge 忠实度（需求 13.14）。judge_state 为空表示尚未判定，取值见 JUDGE_* 常量
    judge_state: str = ""
    faithfulness: float | None = None  # 本题被支持陈述的比例；只有 judge_state 为“已判定”时有值
    statement_total: int = 0
    statement_supported: int = 0
    statement_no_citation: int = 0  # 无引用的陈述，按规则判为不支持
    statement_citation_missing: int = 0  # 引用编号不在证据集中的陈述，按规则判为不支持
    appended_notes_removed: int = 0  # 系统附加的适用说明（非模型生成）在判定前被去掉的次数

    def __post_init__(self) -> None:
        if not self.evidence_chunk_texts:
            self.evidence_chunk_texts = list(self.evidence_texts)

    # ---- 单题指标 ----
    def hit_rank(self) -> int | None:
        """第一条命中黄金证据的排名（从 1 开始）；没有命中返回 None。

        命中 = 文档编号相同，且标准化后的黄金引述出现在该知识块全文中（需求 13.2）。
        """
        if self.kind != "positive" or not self.gold_quote or not self.gold_doc:
            return None
        quote = normalize(self.gold_quote)
        for rank, (source, text) in enumerate(zip(self.evidence_sources, self.evidence_chunk_texts), start=1):
            if doc_code(source) == self.gold_doc and quote and quote in normalize(text):
                return rank
        return None

    def hit_at(self, k: int) -> bool:
        rank = self.hit_rank()
        return rank is not None and rank <= k

    def reciprocal_rank(self) -> float:
        rank = self.hit_rank()
        return 1.0 / rank if rank else 0.0

    def fact_coverage(self) -> float:
        if self.kind != "positive" or not self.key_facts:
            return 0.0
        answer = normalize(self.answer or "")
        return sum(1 for fact in self.key_facts if normalize(fact) in answer) / len(self.key_facts)

    def refused(self) -> bool:
        return is_refusal(self.status, self.answer)

    def citations_valid(self) -> bool:
        """引用编号都在证据集中：引擎没有删除任何编号，且最终答案里的 [C#] 都在 1 到证据条数之间。"""
        if self.deleted_citations:
            return False
        limit = len(self.evidence_texts)
        return all(1 <= int(n) <= limit for n in _CITE_RE.findall(self.answer or ""))

    def failed(self) -> bool:
        """未通过：正例没有在前 5 条里命中引述或答案拒答；负例给出了结论；价格与索引不一致；引用编号无效；生成或检索出错。

        引用无效计入未通过，与价格一致（需求 13.16 把两者并列为确定性检查），这样“引用错误”才能被归因（需求 13.18）。
        引用有效率仍然单独报告。
        """
        if self.status in SYSTEM_FAILURES or self.price_failures or not self.citations_valid():
            return True
        if self.kind == "negative":
            return not self.refused()
        return not self.hit_at(5) or self.refused()


# ---------------------------------------------------------------- 置信区间
RESAMPLE_SEED = 20260101


def bootstrap_iterations_for(eval_cfg: EvalConfig | None) -> int:
    """评测使用的重采样次数：取配置的 eval.bootstrap_iterations；没有配置时用默认值 1000（需求 13.17）。"""
    return DEFAULT_BOOTSTRAP_ITERATIONS if eval_cfg is None else eval_cfg.bootstrap_iterations


def _check_iterations(iterations: int) -> None:
    if iterations < MIN_BOOTSTRAP_ITERATIONS:
        raise ValueError(f"重采样次数 {iterations} 少于 {MIN_BOOTSTRAP_ITERATIONS}（需求 13.17）")


def bootstrap_means(values: Sequence[float], *, iterations: int, seed: int = RESAMPLE_SEED) -> list[float]:
    """按题目有放回重采样 iterations 次，返回每次重采样的均值（从小到大排序）。"""
    _check_iterations(iterations)
    if not values:
        return []
    rng = random.Random(seed)
    n = len(values)
    return sorted(sum(rng.choices(values, k=n)) / n for _ in range(iterations))


def bootstrap_ci(values: Sequence[float], *, iterations: int, seed: int = RESAMPLE_SEED) -> tuple[float, float, float]:
    """均值及其 95% 重采样区间（2.5% 与 97.5% 分位数）。没有数据返回 (nan, nan, nan)。

    取值里不能有 NaN。没有可判定项的题目应由调用方先排除，否则区间会变成 NaN。
    """
    _check_iterations(iterations)
    if not values:
        return float("nan"), float("nan"), float("nan")
    if any(math.isnan(v) for v in values):
        raise ValueError("取值里有 NaN，调用方应先排除没有可判定项的题目")
    means = bootstrap_means(values, iterations=iterations, seed=seed)
    lo = means[int(0.025 * (iterations - 1))]
    hi = means[int(0.975 * (iterations - 1))]
    return sum(values) / len(values), lo, hi


@dataclass
class Metric:
    name: str
    n: int
    value: float
    low: float
    high: float

    @property
    def small_sample(self) -> bool:
        return self.n < MIN_QUESTIONS_PER_GROUP

    def format(self) -> str:
        if self.n == 0:
            return "无题目"
        flag = "（样本偏少）" if self.small_sample else ""
        return f"{self.value:.1%}（95% 区间 {self.low:.1%} 到 {self.high:.1%}，n={self.n}）{flag}"


def ci_metric(name: str, values: Sequence[float], *, iterations: int, seed: int = RESAMPLE_SEED) -> Metric:
    """任意每题一个数值的列表的均值与 95% 区间。忠实度直接用它：传入每题的支持比例即可（需求 13.14、13.17）。"""
    mean, lo, hi = bootstrap_ci(values, iterations=iterations, seed=seed)
    return Metric(name, len(values), mean, lo, hi)


# 可算置信区间、也可做配对比较的指标：显示名、适用题型（positive 或 negative）、逐题取值。
# compute_metrics 与配对差值共用这一份定义，保证两者口径一致。
PER_QUESTION_METRICS: dict[str, tuple[str, str, Callable[[QuestionResult], float]]] = {
    "hit@1": ("Hit@1", "positive", lambda r: float(r.hit_at(1))),
    "hit@3": ("Hit@3", "positive", lambda r: float(r.hit_at(3))),
    "hit@5": ("Hit@5", "positive", lambda r: float(r.hit_at(5))),
    "mrr": ("MRR", "positive", QuestionResult.reciprocal_rank),
    "fact_coverage": ("关键事实覆盖率", "positive", QuestionResult.fact_coverage),
    "refusal_rate": ("拒答率（负例）", "negative", lambda r: float(r.refused())),
}


def per_question_values(results: Sequence[QuestionResult], metric: str) -> dict[str, float]:
    """指标在每道题上的取值，键为题目编号。只含该指标适用的题：命中率与 MRR 只看正例，拒答率只看负例（需求 13.12）。"""
    _, kind, value = PER_QUESTION_METRICS[metric]
    values: dict[str, float] = {}
    for r in results:
        if r.kind != kind:
            continue
        if r.question_id in values:
            raise ValueError(f"题目编号重复：{r.question_id}")
        values[r.question_id] = value(r)
    return values


def _ci(metric: str, results: Sequence[QuestionResult], iterations: int) -> Metric:
    label = PER_QUESTION_METRICS[metric][0]
    return ci_metric(label, list(per_question_values(results, metric).values()), iterations=iterations)


def compute_metrics(results: Sequence[QuestionResult], *, iterations: int) -> dict[str, Metric]:
    """对一组结果计算全部指标。正例指标只用正例，拒答与误答只用负例（需求 13.12）。

    iterations 应由 bootstrap_iterations_for 从配置取得，不在这里写死。
    """
    pos = [r for r in results if r.kind == "positive"]
    neg = [r for r in results if r.kind == "negative"]
    metrics = {f"hit@{k}": _ci(f"hit@{k}", results, iterations) for k in KS}
    metrics["mrr"] = _ci("mrr", results, iterations)
    metrics["fact_coverage"] = _ci("fact_coverage", results, iterations)
    metrics["refusal_rate"] = _ci("refusal_rate", results, iterations)
    metrics["false_answer_rate"] = ci_metric("误答率（负例）", [0.0 if r.refused() else 1.0 for r in neg], iterations=iterations)
    metrics["positive_refusal_rate"] = ci_metric("正例被拒答比例", [1.0 if r.refused() else 0.0 for r in pos], iterations=iterations)
    metrics["citation_valid"] = ci_metric("引用有效率", [1.0 if r.citations_valid() else 0.0 for r in results], iterations=iterations)
    checked = [r for r in results if r.price_linked]
    metrics["price_consistency"] = ci_metric("价格与 SKU 目录一致", [0.0 if r.price_failures else 1.0 for r in checked], iterations=iterations)
    return metrics


def deterministic_checks(results: Sequence[QuestionResult]) -> dict[str, Any]:
    """确定性检查的汇总，写入报告，逐题结果在 results.jsonl 中（需求 13.16）。"""
    priced = [r for r in results if r.price_linked]
    bad_citations = [r.question_id for r in results if not r.citations_valid()]
    return {
        "citation_valid": {
            "checked": len(results),
            "passed": len(results) - len(bad_citations),
            "failed_ids": bad_citations,
        },
        "price_matches_catalog": {
            "checked": len(priced),
            "passed": sum(1 for r in priced if not r.price_failures),
            "failed": [{"id": r.question_id, "items": r.price_failures} for r in priced if r.price_failures],
            "unlinked": sum(r.price_unlinked for r in results),
        },
    }


def group_by(results: Sequence[QuestionResult], key: Callable[[QuestionResult], str]) -> dict[str, list[QuestionResult]]:
    groups: dict[str, list[QuestionResult]] = defaultdict(list)
    for r in results:
        groups[key(r)].append(r)
    return dict(sorted(groups.items()))


def paired_difference(
    a: Mapping[str, float], b: Mapping[str, float], *, name: str, iterations: int, seed: int = RESAMPLE_SEED,
) -> Metric:
    """两套配置在同一批题目上的逐题差值 a−b 的均值及 95% 区间（需求 13.17）。

    a、b 是题目编号到取值的映射，例如 per_question_values 的结果，或忠实度的逐题比例。
    只用两边都有取值的题目配对。同一批题目对两边同时重采样，所以区间反映的是差值的不确定性。
    """
    diffs = [a[qid] - b[qid] for qid in a if qid in b]
    mean, lo, hi = bootstrap_ci(diffs, iterations=iterations, seed=seed)
    return Metric(name, len(diffs), mean, lo, hi)


def compare_metric(a: Sequence[QuestionResult], b: Sequence[QuestionResult], metric: str, *, iterations: int) -> Metric:
    """两套配置在 PER_QUESTION_METRICS 中某个指标上的配对差值 a−b。"""
    label = PER_QUESTION_METRICS[metric][0]
    return paired_difference(
        per_question_values(a, metric), per_question_values(b, metric),
        name=f"{label} 差值（A−B）", iterations=iterations,
    )


# ---------------------------------------------------------------- 归因（需求 13.18）
PARSE_OR_CLEAN = "解析或清洗错误"
CHUNKING = "切块截断"
ALIAS_OR_SKU = "别名或 SKU 未识别"
RETRIEVAL = "检索未召回"
RERANK = "重排排序错误"
PRICE = "价格选错"
ANSWER = "答案生成错误"
CITATION = "引用错误"
REFUSAL = "拒答错误"
UNCLASSIFIED = "未分类，待人工判定"
# 主类别的优先级，也是流水线的顺序：靠前的环节是根因，排在前面。
ATTRIBUTIONS = (PARSE_OR_CLEAN, CHUNKING, ALIAS_OR_SKU, RETRIEVAL, RERANK, PRICE, ANSWER, CITATION, REFUSAL)
RERANK_NOTE = "未启用重排，不适用"
UNKNOWN_VEHICLE = "未识别车型"
_SKU_STATUSES = frozenset({"sku_not_found", "sku_ambiguous"})
# 问题理解阶段直接返回、没有执行检索的状态。这些题不能归为“检索未召回”。
_NO_RETRIEVAL = _SKU_STATUSES | {"needs_clarification"}


@dataclass(frozen=True)
class GoldDocText:
    """黄金引述所在文档的两份标准化文字。chunks 来自索引，parsed 是 parse_source 重新解析得到的全文。"""

    chunks: tuple[str, ...]
    parsed: str | None  # 为 None 表示取不到全文（文件缺失或解析失败）
    parse_error: str | None = None


@dataclass(frozen=True)
class Attribution:
    primary: str | None  # 主类别；None 表示通过，不需要归因
    secondary: tuple[str, ...] = ()


def load_gold_docs(
    results: Sequence[QuestionResult],
    chunk_texts: Mapping[str, Sequence[str]],
    sources: Mapping[str, str],
    corpus_dir: Path,
) -> dict[str, GoldDocText]:
    """为未命中的正例取黄金文档的全文。只重新解析这些文档，不重跑全部语料。

    chunk_texts：文档编号到该文档全部知识块的文字；sources：文档编号到源文件名（即索引中的 source_name）。
    重新解析用的是当前代码。如果索引构建之后改过解析代码，全文可能与索引不一致，失败的文档会在 parse_error 里说明。
    """
    codes = sorted({r.gold_doc for r in results if r.kind == "positive" and r.gold_doc and not r.hit_at(5)})
    docs: dict[str, GoldDocText] = {}
    for code in codes:
        chunks = tuple(normalize(text) for text in chunk_texts.get(code, ()))
        name = sources.get(code)
        if name is None:
            docs[code] = GoldDocText(chunks, None, "索引中没有这个文档的知识块")
            continue
        try:
            document = parse_source(corpus_dir / name)
        except Exception as exc:  # noqa: BLE001 - 单个文档解析失败只影响它的归因，不中断整个报告
            docs[code] = GoldDocText(chunks, None, f"{type(exc).__name__}: {exc}")
            continue
        docs[code] = GoldDocText(chunks, normalize("\n".join(segment.text for segment in document.segments)))
    return docs


def _gold_location(quote: str, gold: GoldDocText) -> str:
    """正例没有命中时，黄金引述卡在哪一层。返回 "parse"（解析或清洗）、"chunk"（切块截断）或 "found"（已在某个知识块里）。

    quote 必须已标准化。
    """
    if not quote:
        return "found"
    in_chunk = any(quote in chunk for chunk in gold.chunks)
    if gold.parsed is None:
        # 取不到全文时，知识块是解析结果的子集：块里都找不到，就视为解析或清洗错误。这一步分不出切块截断。
        return "found" if in_chunk else "parse"
    if quote not in gold.parsed:
        return "parse"
    return "found" if in_chunk else "chunk"


def _candidates(result: QuestionResult, gold_docs: Mapping[str, GoldDocText]) -> set[str]:
    if result.status in SYSTEM_FAILURES:
        return set()
    found: set[str] = set()
    if result.status in _SKU_STATUSES or UNKNOWN_VEHICLE in (result.answer or ""):
        found.add(ALIAS_OR_SKU)
    if result.kind == "positive" and not result.hit_at(5) and result.status not in _NO_RETRIEVAL:
        found.add(RETRIEVAL)
        gold = gold_docs.get(result.gold_doc or "")
        if gold is not None:
            where = _gold_location(normalize(result.gold_quote or ""), gold)
            if where == "parse":
                found.add(PARSE_OR_CLEAN)
            elif where == "chunk":
                found.add(CHUNKING)
    if result.price_failures:
        found.add(PRICE)
    if result.kind == "positive" and result.hit_at(5) and result.refused():
        found.add(ANSWER)
    if not result.citations_valid():
        found.add(CITATION)
    if (result.kind == "negative" and not result.refused()) or (result.kind == "positive" and result.refused()):
        found.add(REFUSAL)
    return found


def attribute(result: QuestionResult, gold_docs: Mapping[str, GoldDocText] | None = None) -> Attribution:
    """给一道题的归因（需求 13.18）。通过的题返回 ``Attribution(None)``。

    每类的判定依据（只用结果里已有的字段；解析与切块还需要 gold_docs，即 load_gold_docs 的结果）：

    - 解析或清洗错误：正例没有命中，黄金引述在解析后的全文里找不到。
    - 切块截断：正例没有命中，黄金引述在全文里找得到，但没有任何一个知识块完整包含它。
      题库要求引述逐字出现在某个知识块里（scripts/validate_eval_questions.py），所以当前题库不会出现这一类。
    - 别名或 SKU 未识别：问答状态为 sku_not_found 或 sku_ambiguous，或答案含“未识别车型”。
      引擎目前不会写出“未识别车型”，这一条实际只由状态触发。
    - 检索未召回：正例的黄金引述在前 5 条证据里都没有命中。SKU 与追问状态没有执行检索，不计入。
    - 重排排序错误：不自动判定。本项目未启用重排（reranking.enabled 为 false），报告中注明“未启用重排，不适用”。
    - 价格选错：价格与 SKU 目录的一致性检查失败（需求 13.16）。
    - 答案生成错误：正例前 5 条里有黄金引述，模型却拒答。“遗漏关键事实”不自动判定，见 attribution_summary 的 key_fact_gaps。
    - 引用错误：引擎删除了引用编号，或最终答案含证据集之外的 [C#]。
    - 拒答错误：应拒答的负例给出了结论，或正例被拒答。
    - 未分类，待人工判定：未通过，但不属于以上任何一类（生成或检索调用本身失败时）。

    一道题可能同时属于几类。主类别取 ATTRIBUTIONS 顺序中的第一个，其余为次要类别。顺序即流水线顺序，
    根因在前时排在前面。例如车型别名没有识别，检索也会漏掉黄金引述，主类别应是“别名或 SKU 未识别”。

    gold_docs 不传时，正例未命中一律记为“检索未召回”，无法区分解析与切块。
    """
    if not result.failed():
        return Attribution(None)
    found = _candidates(result, gold_docs or {})
    if not found:
        return Attribution(UNCLASSIFIED)
    ordered = [category for category in ATTRIBUTIONS if category in found]
    return Attribution(ordered[0], tuple(ordered[1:]))


def attribution_summary(
    results: Sequence[QuestionResult],
    attributions: Mapping[str, Attribution],
    gold_docs: Mapping[str, GoldDocText] | None = None,
) -> dict[str, Any]:
    """未通过题的归因汇总，写入报告。

    categories 每类一行（含未分类）：主类别题数、占未通过题的比例、主类别题号、作为次要类别出现的题号。
    key_fact_gaps：命中且作答，但有关键事实没有逐字出现在答案里的正例。只作人工核对的提示，不计入未通过。
    """
    failed = [r for r in results if attributions[r.question_id].primary is not None]
    total = len(failed)
    categories = []
    for category in (*ATTRIBUTIONS, UNCLASSIFIED):
        ids = [r.question_id for r in failed if attributions[r.question_id].primary == category]
        applicable = category != RERANK
        categories.append({
            "category": category,
            "count": len(ids),
            "share": len(ids) / total if total and applicable else None,
            "ids": ids,
            "secondary_ids": [r.question_id for r in failed if category in attributions[r.question_id].secondary],
            "note": None if applicable else RERANK_NOTE,
        })
    return {
        "failed_total": total,
        "categories": categories,
        "key_fact_gaps": [
            r.question_id for r in results
            if r.kind == "positive" and r.hit_at(5) and not r.refused() and r.key_facts and r.fact_coverage() < 1
        ],
        "gold_doc_parse_errors": {code: g.parse_error for code, g in (gold_docs or {}).items() if g.parse_error},
    }


# ---------------------------------------------------------------- 忠实度汇总（需求 13.14、13.15，任务 13.3）

JUDGE_JUDGED = "已判定"
JUDGE_REFUSAL = "拒答型答案，不计入忠实度"
JUDGE_NO_ANSWER = "无答案（系统错误），不计入忠实度"
JUDGE_NO_STATEMENT = "没有可判定的陈述，不计入忠实度"
FAITHFULNESS_DEFINITION = (
    "忠实度 = 每题中被所引用知识块支持的陈述所占比例，再对已判定的题目取平均（逐题平均，不按陈述加权）。"
    "拒答型答案（不含事实陈述）、系统错误和没有陈述的答案不进入分母，单独计数。"
    "无引用的陈述和引用编号不在证据集中的陈述，按规则判为不支持，计入分母。"
    "系统在答案末尾附加的适用说明不是模型生成的陈述，判定前去掉，只计数。"
)


def metric_dict(m: Metric) -> dict[str, Any]:
    """Metric 转成可写入 report.json 的字典。没有题目时数值为 None。"""
    if m.n == 0:
        return {"name": m.name, "n": 0, "value": None, "ci_low": None, "ci_high": None, "small_sample": True}
    return {
        "name": m.name,
        "n": m.n,
        "value": round(m.value, 4),
        "ci_low": round(m.low, 4),
        "ci_high": round(m.high, 4),
        "small_sample": m.small_sample,
    }


def faithfulness_summary(results: Sequence[QuestionResult], *, iterations: int) -> dict[str, Any]:
    """忠实度的整体与按类别结果、排除的题目数、陈述计数（需求 13.14、13.17）。

    整体与每类都用 ci_metric 给出 95% 区间，重采样次数与其他指标相同。
    """
    judged = [r for r in results if r.judge_state == JUDGE_JUDGED and r.faithfulness is not None]
    overall = ci_metric("忠实度（逐题平均）", [r.faithfulness for r in judged], iterations=iterations)
    by_category = {
        category: metric_dict(ci_metric("忠实度（逐题平均）", [r.faithfulness for r in rs], iterations=iterations))
        for category, rs in group_by(judged, lambda r: r.category).items()
    }
    total = sum(r.statement_total for r in results)
    supported = sum(r.statement_supported for r in results)
    no_citation = sum(r.statement_no_citation for r in results)
    missing = sum(r.statement_citation_missing for r in results)
    return {
        "definition": FAITHFULNESS_DEFINITION,
        "metric": metric_dict(overall),
        "by_category": by_category,
        "judged_questions": len(judged),
        "excluded": {
            state: sum(1 for r in results if r.judge_state == state)
            for state in (JUDGE_REFUSAL, JUDGE_NO_ANSWER, JUDGE_NO_STATEMENT)
        },
        "statements": {
            "total": total,
            "supported": supported,
            "unsupported": total - supported,
            "no_citation": no_citation,
            "citation_missing": missing,
            "llm_judged": total - no_citation - missing,
        },
        "appended_notes_removed": sum(r.appended_notes_removed for r in results),
    }


# ---------------------------------------------------------------- 报告字段与对比表（任务 11.9）

# 对比表中展示的指标（按这个顺序）。
COMPARISON_METRICS: tuple[str, ...] = (
    "hit@1", "hit@3", "hit@5", "mrr", "fact_coverage", "refusal_rate", "false_answer_rate", "citation_valid", "price_consistency",
)
# 配对差值只对逐题可比的指标计算，即 PER_QUESTION_METRICS 中的指标（需求 13.17）。
PAIRED_METRICS: tuple[str, ...] = ("hit@1", "hit@3", "hit@5", "mrr", "fact_coverage", "refusal_rate")


def subset_summary(results: Sequence[QuestionResult]) -> dict[str, Any]:
    """指标所用子集的题数（需求 13.5、13.6）。

    整体和每个类别都给出题数、正例数、负例数。题数少于 MIN_QUESTIONS_PER_GROUP 时标记 small_sample。
    正例指标（命中率、MRR）只用正例数，拒答率只用负例数，所以两个数都要记录。
    """

    def counts(rs: Sequence[QuestionResult]) -> dict[str, Any]:
        positives = sum(1 for r in rs if r.kind == "positive")
        return {
            "questions": len(rs),
            "positives": positives,
            "negatives": len(rs) - positives,
            "small_sample": len(rs) < MIN_QUESTIONS_PER_GROUP,
        }

    return {
        "overall": counts(results),
        "by_category": {category: counts(rs) for category, rs in group_by(results, lambda r: r.category).items()},
    }


@dataclass(frozen=True)
class ComparisonRun:
    """对比表中的一组：结果、覆盖项说明、索引说明和报告位置。"""

    name: str
    results: Sequence[QuestionResult]
    settings: str
    index: str
    report: str


def format_difference(metric: Metric) -> str:
    """配对差值的显示：带正负号的百分点，区间与题数同 Metric.format。"""
    if metric.n == 0:
        return "无题目"
    flag = "（样本偏少）" if metric.small_sample else ""
    return f"{metric.value:+.1%}（95% 区间 {metric.low:+.1%} 到 {metric.high:+.1%}，n={metric.n}）{flag}"


def render_comparison(
    runs: Sequence[ComparisonRun],
    *,
    baseline: str,
    iterations: int,
    header: Sequence[str] = (),
) -> str:
    """生成对比表 comparison.md（需求 13.4）。

    每组的指标并列显示，附 95% 区间。除基准组外，每组再与基准组做配对差值（该组减去基准组），
    同一批题目同时重采样。基准组必须存在，组名不能重复。
    """
    names = [run.name for run in runs]
    if len(set(names)) != len(names):
        raise ValueError(f"对比表中的组名重复：{names}")
    if baseline not in names:
        raise ValueError(f"对比表缺少基准组 {baseline!r}")
    base = next(run for run in runs if run.name == baseline)
    metrics = {run.name: compute_metrics(run.results, iterations=iterations) for run in runs}
    subset = subset_summary(base.results)["overall"]

    lines = [
        "# 对比表",
        "",
        *[line for line in header if line],
        f"- 基准组：{baseline}。差值为该组减去基准组。",
        f"- 置信区间为 95% 重采样区间，重采样 {iterations} 次，种子固定。题数少于 {MIN_QUESTIONS_PER_GROUP} 的指标标记“样本偏少”（需求 13.6）。",
        "",
        "## 各组设置与索引",
        "",
        "| 组 | 覆盖项 | 索引 | 报告 |",
        "|---|---|---|---|",
    ]
    for run in runs:
        label = f"{run.name}（基准）" if run.name == baseline else run.name
        lines.append(f"| {label} | {run.settings} | {run.index} | {run.report} |")

    lines += ["", "## 指标", "", "| 指标 | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for key in COMPARISON_METRICS:
        label = metrics[baseline][key].name
        cells = [metrics[run.name][key].format() for run in runs]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")

    others = [run for run in runs if run.name != baseline]
    if others:
        lines += [
            "",
            f"## 与基准组 {baseline} 的配对差值（该组减去基准组）",
            "",
            "| 指标 | " + " | ".join(f"{run.name} − {baseline}" for run in others) + " |",
            "|---|" + "---|" * len(others),
        ]
        for key in PAIRED_METRICS:
            label = PER_QUESTION_METRICS[key][0]
            cells = [format_difference(compare_metric(run.results, base.results, key, iterations=iterations)) for run in others]
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        lines += [
            "",
            "- 差值区间由题目成对重采样得到。区间包含 0，表示这批题目上两组没有可区分的差异。",
        ]
    lines += ["", f"基准组题数：{subset['questions']}（正例 {subset['positives']}，负例 {subset['negatives']}）。"]
    return "\n".join(lines) + "\n"
