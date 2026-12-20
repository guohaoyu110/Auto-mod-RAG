"""运行评测（任务 11.9，承接 21.2、21.4；需求 13.2 到 13.8、13.16 到 13.18）。

两种模式，都会真实调用对话与向量模型，每题约 3 次模型调用，会产生少量费用。

单组（不加 --experiments）：用 artifacts/index_builds/latest 和 config/pipeline.yaml 的当前值评测一次。
  .venv/bin/python scripts/run_eval.py --split dev
  报告写到 artifacts/eval_reports/<run_id>/（report.json、report.md、results.jsonl）。

批量实验（--experiments）：读取实验文件，逐组应用覆盖项，需要时构建索引，逐组评测，最后写对比表。
  .venv/bin/python scripts/run_eval.py --split dev --experiments config/experiments.yaml
  - 切块参数与 config/pipeline.yaml 相同的组，直接使用 artifacts/index_builds/latest，不重建。
  - 切块参数不同的组，构建索引到 artifacts/index_builds/exp_<组名>/，不覆盖 latest。切块参数相同的组共用一份。
  - 只改检索参数的组共用 latest。
  - 每组报告写到 artifacts/eval_reports/<run_id>/<组名>/，对比表写到 artifacts/eval_reports/<run_id>/comparison.md。

--split 必填。dev 用来选参数；test 只用来报告最终数字，之后不得据此调参（需求 13.8、13.9）。
--limit N 只跑前 N 题，用来检查脚本，报告会标注为不完整。
--min-relevance 只用于单组模式。批量模式的阈值写在实验组的 retrieval.min_relevance 中（见 config/experiments.yaml）。

运行前先校验评测集。任何一条黄金引述在对应索引的知识块里找不到，就拒绝运行，不产生任何数字。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from autmod.category import load_category_rules  # noqa: E402
from autmod.config import AppConfig, config_hash, load_config  # noqa: E402
from autmod.corpus_manifest import load_manifest  # noqa: E402
from autmod.envfile import load_env_file  # noqa: E402
from autmod.eval.evaluate import (  # noqa: E402
    JUDGE_JUDGED,
    JUDGE_NO_ANSWER,
    JUDGE_NO_STATEMENT,
    JUDGE_REFUSAL,
    SYSTEM_FAILURES,
    Attribution,
    ComparisonRun,
    PriceCatalog,
    QuestionResult,
    attribute,
    attribution_summary,
    bootstrap_iterations_for,
    check_prices,
    compute_metrics,
    deterministic_checks,
    doc_code,
    faithfulness_summary,
    group_by,
    load_gold_docs,
    render_comparison,
    subset_summary,
)
from autmod.eval.faithfulness import (  # noqa: E402
    LABEL_CITATION_MISSING,
    LABEL_NO_CITATION,
    FaithfulnessResult,
    judge_answer,
)
from autmod.eval.human_check import (  # noqa: E402
    AGREEMENT_OK,
    DEFAULT_SAMPLE_SIZE,
    DEFAULT_SEED,
    PENDING_HUMAN,
    JudgedStatement,
    check_faithfulness,
    export_human_check_csv,
    judged_statements,
)
from autmod.ingest.batch_report import BatchReport, parse_batch  # noqa: E402
from autmod.ingest.chunk_pipeline import build_chunks  # noqa: E402
from autmod.ingest.enrich import enrich_chunks  # noqa: E402
from autmod.ingest.index_build import (  # noqa: E402
    EmbeddingCache,
    EmbeddingCacheKey,
    IndexBuild,
    _compute_chunk_hash,
    build_index,
)
from autmod.ingest.sku_prefix import KnownSkuRecognizer  # noqa: E402
from autmod.query.rag import APPLICABILITY_NOTE, build_engine, build_gateway  # noqa: E402
from autmod.store.catalog import VehicleAliasTable  # noqa: E402
from validate_eval_questions import document_chunks, load_questions, validate  # noqa: E402

QUESTIONS = PROJECT_ROOT / "eval" / "questions.jsonl"
CORPUS_RAW = PROJECT_ROOT / "corpus" / "raw"
REPORT_ROOT = PROJECT_ROOT / "artifacts" / "eval_reports"
BASELINE = "default"  # 配对差值的基准组，实验文件中必须存在
LATEST = "latest"  # 当前活动的索引构建版本目录名，批量实验中切块参数与基准相同的组使用它，不写入
MODEL_VERSION_NOTE = "未记录（网关只返回文字，见 src/autmod/models/gateway.py）"
NAME_RE = re.compile(r"[A-Za-z0-9_-]+")

# 实验文件允许覆盖的键 -> (最小值, 最大值)。最大值为 None 表示不限。
# 每个键都已核对会被代码读取（见 config/experiments.yaml 开头的说明）。
OVERRIDABLE: dict[str, dict[str, tuple[float, float | None]]] = {
    "chunking": {
        "target_chars": (1, None),
        "overlap_chars": (0, None),
        "max_chars": (1, None),
        "table_rows_per_chunk": (1, None),
    },
    "retrieval": {
        "top_k": (1, None),
        "m_evidence": (1, None),
        "lexical_top_k": (1, None),
        "rrf_k": (1, None),
        "fusion_top_n": (1, None),
        "min_filtered": (0, None),
        # 引擎参数，不在 pipeline.yaml 中。本脚本读取后传给 build_engine（需求 7.8）
        "min_relevance": (0.0, 1.0),
    },
}
FLOAT_KEYS = {("retrieval", "min_relevance")}
ENGINE_KEYS = {("retrieval", "min_relevance")}  # 不写入 AppConfig，只传给问答引擎
ENGINE_DEFAULTS = {"min_relevance": 0.0}  # 引擎默认值：0 表示不拒答

ZH_CATEGORY = {
    "vehicle_compatibility": "车型适配",
    "sku_query": "SKU 查询",
    "pricing": "报价规则",
    "installation": "安装指导",
    "troubleshooting": "故障排查",
    "unclassified": "未分类",
}


class RunError(RuntimeError):
    """运行被拒绝（校验未通过、索引缺失、实验文件不合法等）。消息直接展示给用户。"""


# ---------------------------------------------------------------- 通用小工具


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def git_revision() -> str:
    try:
        head = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=5
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=5
        ).stdout.strip()
        return (head or "未知") + ("（工作区有未提交的改动）" if dirty else "")
    except Exception:  # noqa: BLE001 - 版本信息只是附加信息，取不到不影响评测
        return "未知"


def chat_model_name(config: AppConfig) -> str:
    models = config.models
    return models.ollama.chat_model if models.backend == "ollama" else models.openai.chat_model


def base_value(base: AppConfig, section: str, key: str) -> Any:
    """基准值：pipeline.yaml 中的值。引擎参数（不在 pipeline.yaml 中）取引擎默认值。"""
    if (section, key) in ENGINE_KEYS:
        return ENGINE_DEFAULTS[key]
    return getattr(getattr(base.pipeline, section), key)


def changed_settings(overrides: Mapping[str, Mapping[str, Any]], base: AppConfig) -> dict[str, dict[str, tuple[Any, Any]]]:
    """只列出与基准不同的设置，值为 (基准值, 组内值)。没有改动的组返回空字典。"""
    changes: dict[str, dict[str, tuple[Any, Any]]] = {}
    for section, values in overrides.items():
        for key, value in values.items():
            current = base_value(base, section, key)
            if current != value:
                changes.setdefault(section, {})[key] = (current, value)
    return changes


def describe_changes(changes: Mapping[str, Mapping[str, Sequence[Any]]]) -> str:
    if not changes:
        return "无（与 config/pipeline.yaml 一致）"
    return "，".join(
        f"{section}.{key} {old}→{new}" for section, values in changes.items() for key, (old, new) in values.items()
    )


def effective_config(config: AppConfig) -> dict[str, Any]:
    """写进报告的配置值。只含切块、检索、评测参数、文件路径和模型名称。

    不含密钥、占位符和服务地址（需求 10.5）。这里逐个列出字段，不做整体序列化，避免把密钥带进报告。
    """
    p, m = config.pipeline, config.models
    return {
        "chunking": asdict(p.chunking),
        "retrieval": asdict(p.retrieval),
        "reranking": asdict(p.reranking),
        "eval": asdict(p.eval),
        "metadata": asdict(p.metadata),
        "output": asdict(p.output),
        "models": {
            "backend": m.backend,
            "chat_model": chat_model_name(config),
            "embedding_model": m.embedding_model,
            "ollama": {
                "chat_model": m.ollama.chat_model,
                "embedding_model": m.ollama.embedding_model,
                "embedding_dim": m.ollama.embedding_dim,
            },
            "openai": {"chat_model": m.openai.chat_model, "embedding_model": m.openai.embedding_model},
            "local_models": asdict(m.local_models),
        },
    }


# ---------------------------------------------------------------- 实验文件与覆盖项


@dataclass(frozen=True)
class Experiment:
    name: str
    overrides: dict[str, dict[str, Any]]


def _check_one(section: str, key: str, value: Any) -> None:
    minimum, maximum = OVERRIDABLE[section][key]
    is_float = (section, key) in FLOAT_KEYS
    numeric = isinstance(value, (int, float)) if is_float else isinstance(value, int)
    if isinstance(value, bool) or not numeric:
        kind = "数值" if is_float else "整数"
        raise ValueError(f"{section}.{key} 应为{kind}，实际为 {value!r}")
    if value < minimum or (maximum is not None and value > maximum):
        upper = "不限" if maximum is None else str(maximum)
        raise ValueError(f"{section}.{key} 应在 {minimum} 到 {upper} 之间，实际为 {value!r}")


def check_overrides(overrides: Mapping[str, Any]) -> None:
    """只接受 OVERRIDABLE 中的键，并检查类型与取值范围。错误信息只说明键名和取值。"""
    for section, values in overrides.items():
        if section not in OVERRIDABLE:
            raise ValueError(f"不支持覆盖配置节 {section!r}，可覆盖的配置节：{'、'.join(OVERRIDABLE)}")
        if not isinstance(values, Mapping):
            raise ValueError(f"{section} 下应为“键: 值”的映射")
        for key, value in values.items():
            if key not in OVERRIDABLE[section]:
                raise ValueError(f"不支持覆盖 {section}.{key}，可覆盖的键：{'、'.join(OVERRIDABLE[section])}")
            _check_one(section, key, value)


def apply_overrides(config: AppConfig, overrides: Mapping[str, Mapping[str, Any]]) -> AppConfig:
    """把覆盖项应用到配置副本上并返回新对象，原配置不变。键或取值不合法时抛出 ValueError。

    引擎参数（retrieval.min_relevance）不写入配置对象，由调用方读取。
    """
    check_overrides(overrides)
    pipeline = config.pipeline
    chunking = replace(pipeline.chunking, **dict(overrides.get("chunking", {})))
    retrieval_values = {k: v for k, v in overrides.get("retrieval", {}).items() if ("retrieval", k) not in ENGINE_KEYS}
    retrieval = replace(pipeline.retrieval, **retrieval_values)
    if not chunking.overlap_chars < chunking.target_chars <= chunking.max_chars:
        raise ValueError(
            "切块参数需满足 overlap_chars < target_chars <= max_chars，"
            f"实际为 {chunking.overlap_chars}、{chunking.target_chars}、{chunking.max_chars}"
        )
    return replace(config, pipeline=replace(pipeline, chunking=chunking, retrieval=retrieval))


def engine_min_relevance(overrides: Mapping[str, Mapping[str, Any]]) -> float:
    return float(overrides.get("retrieval", {}).get("min_relevance", ENGINE_DEFAULTS["min_relevance"]))


def load_experiments(path: Path) -> list[Experiment]:
    if not path.is_file():
        raise RunError(f"实验文件不存在：{display_path(path)}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise RunError(f"实验文件 {path.name} 不是合法的 YAML：{exc}") from None
    groups = data.get("experiments") if isinstance(data, dict) else None
    if not isinstance(groups, dict) or not groups:
        raise RunError(f"{path.name} 中缺少 experiments 映射")
    if BASELINE not in groups:
        raise RunError(f"{path.name} 必须包含名为 {BASELINE!r} 的基准组")
    experiments: list[Experiment] = []
    for name, overrides in groups.items():
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise RunError(f"实验组名 {name!r} 不合法，只能用字母、数字、下划线和横杠")
        overrides = overrides or {}
        if not isinstance(overrides, dict):
            raise RunError(f"实验组 {name} 应为“配置节: 键值”的映射")
        try:
            check_overrides(overrides)
        except ValueError as exc:
            raise RunError(f"实验组 {name}：{exc}") from None
        experiments.append(Experiment(name, overrides))
    return experiments


def check_baseline(experiments: Sequence[Experiment], base: AppConfig) -> None:
    """基准组列出的值必须与 config/pipeline.yaml 当前值相同。否则配对差值的基准就不是当前配置。"""
    default = next(e for e in experiments if e.name == BASELINE)
    changes = changed_settings(default.overrides, base)
    if changes:
        raise RunError(
            f"基准组 {BASELINE} 与 config/pipeline.yaml 不一致：{describe_changes(changes)}。"
            "两者必须相同，或修改基准组。"
        )


# ---------------------------------------------------------------- 索引规划与构建


@dataclass(frozen=True)
class GroupPlan:
    name: str | None  # 实验组名；单组模式为 None
    config: AppConfig
    overrides: dict[str, dict[str, Any]]  # 实验文件中写的全部值
    changes: dict[str, dict[str, tuple[Any, Any]]]  # 与基准不同的值，值为 (基准值, 组内值)
    min_relevance: float
    index_dir: Path
    needs_build: bool  # 本次运行要构建这个目录
    index_source: str  # 索引来源说明，写入报告与对比表


def index_key(config: AppConfig) -> str:
    """索引内容由切块参数和向量模型决定。检索参数不影响索引内容，所以只改检索参数的组可以共用索引。"""
    return json.dumps(
        {
            "chunking": asdict(config.pipeline.chunking),
            "backend": config.models.backend,
            "embedding_model": config.models.embedding_model,
        },
        sort_keys=True,
    )


def index_mismatch(index_dir: Path, config: AppConfig) -> str | None:
    """索引目录的切块参数与向量模型是否与 config 一致。一致返回 None，不一致返回原因。

    切块参数读自 chunking_report.json 的 params，向量模型读自 build.json。
    """
    build_file, report_file = index_dir / "build.json", index_dir / "chunking_report.json"
    if not build_file.exists() or not report_file.exists():
        return "缺少 build.json 或 chunking_report.json"
    build = json.loads(build_file.read_text(encoding="utf-8"))
    params = json.loads(report_file.read_text(encoding="utf-8")).get("params", {})
    wanted = asdict(config.pipeline.chunking)
    if params != wanted:
        return f"切块参数为 {params}，实验组需要 {wanted}"
    if build.get("embedding_model") != config.models.embedding_model:
        return f"向量模型为 {build.get('embedding_model')}，实验组需要 {config.models.embedding_model}"
    return None


def plan_indexes(experiments: Sequence[Experiment], base: AppConfig, index_root: Path) -> list[GroupPlan]:
    """决定每组用哪个索引目录，以及是否需要构建。不读取语料，也不调用模型。

    - 切块参数与基准相同：使用 index_root/latest，不构建，也不写入。
    - 切块参数不同：构建到 index_root/exp_<组名>/。同一切块参数的组共用一个目录。
    - 目录已存在但与实验组不一致：拒绝运行，不覆盖。
    """
    latest = index_root / LATEST
    base_key = index_key(base)
    plans: list[GroupPlan] = []
    owners: dict[str, GroupPlan] = {}
    for exp in experiments:
        config = apply_overrides(base, exp.overrides)
        changes = changed_settings(exp.overrides, base)
        min_relevance = engine_min_relevance(exp.overrides)
        key = index_key(config)

        if key == base_key:
            if not (latest / "build.json").exists():
                raise RunError(
                    f"没有找到 {display_path(latest)}，请先运行 python -m autmod.cli ingest 生成活动索引。"
                )
            problem = index_mismatch(latest, base)
            if problem:
                raise RunError(f"活动索引 {display_path(latest)} 与 config/pipeline.yaml 不一致（{problem}）。请重新运行入库。")
            plans.append(GroupPlan(exp.name, config, exp.overrides, changes, min_relevance, latest, False, "latest（已有，未重建）"))
            continue

        if key in owners:
            owner = owners[key]
            plans.append(GroupPlan(
                exp.name, config, exp.overrides, changes, min_relevance, owner.index_dir, False,
                f"与 {owner.name} 共用（同一切块参数，未重建）",
            ))
            continue

        target = index_root / f"exp_{exp.name}"
        if (target / "build.json").exists():
            problem = index_mismatch(target, config)
            if problem:
                raise RunError(
                    f"索引目录 {display_path(target)} 已存在，但与实验组 {exp.name} 不一致（{problem}）。"
                    "请删除该目录，或换一个实验组名。"
                )
            needs_build, source = False, "已有，未重建"
        else:
            needs_build, source = True, "本次构建"
        plan = GroupPlan(
            exp.name, config, exp.overrides, changes, min_relevance, target, needs_build, f"{target.name}（{source}）"
        )
        owners[key] = plan
        plans.append(plan)
    return plans


class _Corpus:
    """每份源文档只解析一次。各组切块参数不同，但解析结果相同。"""

    def __init__(self, paths: Sequence[Path]) -> None:
        self._paths = list(paths)
        self._parsed: tuple[list[Any], BatchReport] | None = None

    def get(self) -> tuple[list[Any], BatchReport]:
        if self._parsed is None:
            self._parsed = parse_batch(self._paths)
        return self._parsed


def gateway_for(config: AppConfig, gateway_factory: Callable[[], Any] | None) -> Callable[[], Any]:
    return gateway_factory or (lambda: build_gateway(config.models))


# 预计算时同时进行的单条向量请求数。每个请求仍只含一段文本，与 build_index 逐条调用的请求相同，所以结果不变。
PREWARM_CONCURRENCY = 4


async def prewarm_embedding_cache(
    chunks: Sequence[Any],
    *,
    gateway: Any,
    cache: EmbeddingCache,
    config_hash: str,
) -> int:
    """并发算出尚未缓存的知识块向量，写入缓存。返回写入的条数。

    build_index 逐条调用向量接口，每次约 0.8 秒，每组切块约 900 次，串行约 12 分钟。这里用 PREWARM_CONCURRENCY 个
    并发请求先算好，build_index 随后全部命中缓存。每个请求只含一段文本，与 build_index 发出的请求完全相同，
    存入缓存的键与数值也相同，因此结果与逐条调用一致（样本核对见 artifacts/eval_reports/dev_sweep/batch_equivalence_check.json）。

    某条请求失败时跳过：build_index 会对这条知识块逐条重试，仍失败则在批次报告里记录。
    """
    pending: list[tuple[EmbeddingCacheKey, str]] = []
    for chunk in chunks:
        key = EmbeddingCacheKey(_compute_chunk_hash(chunk), config_hash, gateway.embedding_model)
        if not cache.contains(key):
            pending.append((key, chunk.text))

    semaphore = asyncio.Semaphore(PREWARM_CONCURRENCY)

    async def fetch(key: EmbeddingCacheKey, text: str) -> tuple[EmbeddingCacheKey, np.ndarray | None]:
        async with semaphore:
            try:
                vector = (await gateway.embed([text]))[0]
            except Exception:  # 留给 build_index 逐条重试，并在批次报告中记录最终失败
                return key, None
        return key, np.array(vector, dtype=np.float32)

    fetched = await asyncio.gather(*(fetch(key, text) for key, text in pending))
    written = 0
    for key, vector in fetched:
        if vector is not None:
            cache.set(key, vector)
            written += 1
    if written < len(fetched):
        print(f"  预计算失败 {len(fetched) - written} 条，由 build_index 逐条重试")
    return written


def build_index_version(
    config: AppConfig,
    documents: Sequence[Any],
    batch_report: BatchReport,
    *,
    gateway_factory: Callable[[], Any],
    output_dir: Path,
    cache_path: Path | None,
) -> None:
    """与 src/autmod/cli.py 的 ingest 相同的入库步骤，但输出到指定目录，不写 latest。

    cli 的 ingest 写死输出到 latest，所以批量实验在这里按组重做一遍。两处的步骤要保持一致。
    """
    category_rules = load_category_rules(config.pipeline.metadata.category_rules_file)
    chunks = build_chunks([doc.segments for doc in documents], chunking=config.pipeline.chunking, category_rules=category_rules)
    sku_recognizer = KnownSkuRecognizer.from_file(config.pipeline.metadata.sku_prefixes_file)
    alias_table = VehicleAliasTable(":memory:")
    try:
        alias_table.load_file(config.pipeline.metadata.vehicle_alias_file)
        chunks = enrich_chunks(
            chunks,
            sku_recognizer=sku_recognizer,
            vehicle_check=lambda sentence: bool(alias_table.find_vehicle_aliases(sentence)),
        )
    finally:
        alias_table.close()
    if not chunks:
        raise RunError("入库后没有任何知识块，不能构建索引")

    cache = EmbeddingCache(cache_path) if cache_path is not None else None
    chunking = asdict(config.pipeline.chunking)
    cfg_hash = config_hash(config)

    async def run_build() -> None:
        gateway = gateway_factory()
        try:
            if cache is not None:
                written = await prewarm_embedding_cache(chunks, gateway=gateway, cache=cache, config_hash=cfg_hash)
                print(f"  向量并发预计算：写入缓存 {written} 条")
            await build_index(
                chunks=chunks,
                gateway=gateway,
                config_hash=cfg_hash,
                output_dir=str(output_dir),
                cache=cache,
                chunking_config=chunking,
                corpus_manifest_version=config.corpus_manifest_version,
                batch_report=batch_report.to_dict(),
            )
        finally:
            close = getattr(gateway, "aclose", None)
            if callable(close):
                await close()

    try:
        asyncio.run(run_build())
    finally:
        if cache is not None:
            cache.close()


# ---------------------------------------------------------------- 评测一组


def to_result(
    row: dict,
    qa: Any,
    chunk_texts: dict[str, str],
    recognizer: KnownSkuRecognizer,
    catalog: PriceCatalog,
) -> QuestionResult:
    gold = row.get("gold_evidence") or {}
    evidence_texts = [e.text for e in qa.evidence]
    prices = check_prices(qa.answer, evidence_texts, catalog, recognizer)
    return QuestionResult(
        question_id=row["id"], question=row["question"], category=row["category"], kind=row["kind"],
        split=row["split"], corpus_kind=row["corpus_kind"], status=qa.status, answer=qa.answer,
        evidence_texts=evidence_texts, evidence_sources=[e.source_name for e in qa.evidence],
        evidence_chunk_texts=[chunk_texts.get(e.chunk_id, e.text) for e in qa.evidence],
        deleted_citations=list(qa.deleted_citations), gold_quote=gold.get("quoted_text"), gold_doc=gold.get("doc_id"),
        key_facts=list(row.get("key_facts") or []), error=qa.error,
        price_linked=prices.linked, price_unlinked=prices.unlinked, price_failures=prices.failures,
    )


def metric_rows(metrics: Mapping[str, Any]) -> list[dict]:
    return [
        {"key": key, "name": m.name, "n": m.n, "value": None if m.n == 0 else round(m.value, 4),
         "ci_low": None if m.n == 0 else round(m.low, 4), "ci_high": None if m.n == 0 else round(m.high, 4),
         "small_sample": m.small_sample}
        for key, m in metrics.items()
    ]


@dataclass
class GroupRun:
    plan: GroupPlan
    results: list[QuestionResult]
    attributions: dict[str, Attribution]
    report: dict[str, Any]


def build_report(
    *,
    run_id: str,
    plan: GroupPlan,
    split: str,
    split_total: int,
    questions_total: int,
    questions_path: Path,
    results: list[QuestionResult],
    attributions: dict[str, Attribution],
    gold_docs: Mapping[str, Any],
    catalog_size: int,
    index_meta: Mapping[str, Any],
    index_seconds: float | None,
    eval_seconds: float,
    started_at: str,
    iterations: int,
    complete: bool,
    faithfulness: Mapping[str, Any] | None = None,
    human_check: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """组装 report.json 的内容（需求 13.5、13.6、13.8、13.14 到 13.18）。"""
    duration = (index_seconds or 0.0) + eval_seconds
    return {
        "run_id": run_id,
        "experiment": plan.name,
        "split": split,
        "complete": complete,
        "iterations": iterations,
        "faithfulness": dict(faithfulness) if faithfulness is not None else {},
        "human_check": dict(human_check) if human_check is not None else None,
        "subset": {"split": split, "split_total": split_total, **subset_summary(results)},
        "config": {
            "declared_overrides": plan.overrides,
            "changed_vs_pipeline": plan.changes,
            "engine": {"min_relevance": plan.min_relevance},
            "effective": effective_config(plan.config),
        },
        "environment": {
            "index_build_id": index_meta["build_id"],
            "index_created_at": index_meta["created_at"],
            "index_dir": display_path(plan.index_dir),
            "index_source": plan.index_source,
            "index_built_in_this_run": plan.needs_build,
            "index_config_hash": index_meta["pipeline_config_hash"],
            "corpus_manifest_version": index_meta.get("corpus_manifest_version"),
            "config_hash": config_hash(plan.config),
            "chat_model": chat_model_name(plan.config),
            "chat_model_version": MODEL_VERSION_NOTE,
            "embedding_model": index_meta["embedding_model"],
            "embedding_dim": index_meta["embedding_dim"],
            "embedding_model_version": MODEL_VERSION_NOTE,
            "min_relevance": plan.min_relevance,
            "started_at": started_at,
            "finished_at": now_iso(),
            "index_seconds": None if index_seconds is None else round(index_seconds, 1),
            "eval_seconds": round(eval_seconds, 1),
            "duration_s": round(duration, 1),
            "git_revision": git_revision(),
            "python": platform.python_version(),
        },
        "dataset": {"path": display_path(questions_path), "total": questions_total, "validated": True},
        "overall": metric_rows(compute_metrics(results, iterations=iterations)),
        "by_corpus_kind": {
            key: metric_rows(compute_metrics(rs, iterations=iterations))
            for key, rs in group_by(results, lambda r: r.corpus_kind).items()
        },
        "by_category": {
            key: metric_rows(compute_metrics(rs, iterations=iterations))
            for key, rs in group_by(results, lambda r: r.category).items()
        },
        "deterministic_checks": deterministic_checks(results),
        "price_catalog": {"skus": catalog_size},
        "attribution": attribution_summary(results, attributions, gold_docs),
    }


def evaluate_group(
    plan: GroupPlan,
    index: IndexBuild,
    *,
    run_id: str,
    split: str,
    split_rows: Sequence[dict],
    rows: Sequence[dict],
    questions_path: Path,
    questions_total: int,
    corpus_dir: Path,
    gateway_factory: Callable[[], Any] | None,
    iterations: int,
    index_seconds: float | None,
    complete: bool,
    out_dir: Path | None = None,
) -> GroupRun:
    """评测一组：逐题问答、规则指标、LLM judge 忠实度与人工抽检导出。

    out_dir 给出时，人工抽检表 human_check.csv 写入该目录。
    """
    started_at = now_iso()
    label = plan.name or "单组"
    recognizer = KnownSkuRecognizer.from_file(plan.config.pipeline.metadata.sku_prefixes_file)
    catalog = PriceCatalog.from_texts([item.chunk.text for item in index.chunks], recognizer)
    chunk_texts = {item.chunk.chunk_id: item.chunk.text for item in index.chunks}

    engine = build_engine(index, plan.config, gateway_factory=gateway_factory, min_relevance=plan.min_relevance)
    eval_started = time.perf_counter()
    results: list[QuestionResult] = []
    qas: list[Any] = []
    for i, row in enumerate(rows, start=1):
        qa = engine.ask(row["question"])
        qas.append(qa)
        results.append(to_result(row, qa, chunk_texts, recognizer, catalog))
        print(f"  [{label} {i}/{len(rows)}] {row['id']} {qa.status:20} {row['question'][:40]}")
    eval_seconds = time.perf_counter() - eval_started

    judge_started = time.perf_counter()
    pool = judge_group(results, qas, chunk_texts, gateway_for(plan.config, gateway_factory))
    faith = faithfulness_summary(results, iterations=iterations)
    human = export_human_pool(pool, out_dir) if out_dir is not None else None
    print(f"  [{label}] LLM judge 完成：{len(pool)} 条陈述待人工抽检，用时 {time.perf_counter() - judge_started:.0f} 秒")

    sources = {doc_code(item.chunk.source_name): item.chunk.source_name for item in index.chunks}
    gold_docs = load_gold_docs(results, document_chunks(index), sources, corpus_dir)
    attributions = {r.question_id: attribute(r, gold_docs) for r in results}
    index_meta = json.loads((plan.index_dir / "build.json").read_text(encoding="utf-8"))
    report = build_report(
        run_id=run_id, plan=plan, split=split, split_total=len(split_rows), questions_total=questions_total,
        questions_path=questions_path, results=results, attributions=attributions, gold_docs=gold_docs,
        catalog_size=len(catalog), index_meta=index_meta, index_seconds=index_seconds, eval_seconds=eval_seconds,
        started_at=started_at, iterations=iterations, complete=complete, faithfulness=faith, human_check=human,
    )
    return GroupRun(plan, results, attributions, report)


# ---------------------------------------------------------------- LLM judge、人工抽检与演示验收（任务 13.3）

HUMAN_CHECK_FILE = "human_check.csv"
DEV_DEFAULT_REPORT = REPORT_ROOT / "dev_sweep" / "20261220-032005-dev-experiments" / "default" / "report.json"
DEMO_QUESTION_COUNT = 10  # 演示问题清单的题数（需求 14.6）
DEMO_CHECK_RUNS = 3  # check_demo_questions.py 的重复次数（需求 14.6）
# 演示验收线的阈值（需求 14.6 与任务 13.3 的登记）。比较的是点估计，不是区间下限。
THRESHOLDS = {
    "citation_valid": 1.0,
    "dev_false_answer_rate_max": 0.10,
    "hit@5": 0.80,
    "fact_coverage": 0.70,
    "faithfulness": 0.90,
}


@dataclass(frozen=True)
class JudgeInput:
    question_id: str
    state: str  # JUDGE_JUDGED、JUDGE_REFUSAL 或 JUDGE_NO_ANSWER
    answer: str  # 已去掉系统附加的适用说明
    evidence: dict[int, str]  # 证据编号到知识块全文。来自索引（按 chunk_id 取），不用裁剪后的证据文字


def strip_system_note(answer: str) -> tuple[str, int]:
    """去掉问答引擎在答案末尾追加的适用说明（rag.APPLICABILITY_NOTE）。返回去掉后的答案与去掉的次数（0 或 1）。

    这句话是系统自己加的，没有引用，不是模型生成的陈述，所以不交给 LLM judge 判定。
    """
    suffix = "\n\n" + APPLICABILITY_NOTE
    if answer.endswith(suffix):
        return answer[: -len(suffix)], 1
    return answer, 0


async def run_judge(inputs: Sequence[JudgeInput], make_gateway: Callable[[], Any]) -> dict[str, FaithfulnessResult]:
    """只判定 state 为 JUDGE_JUDGED 的题目，温度 0（需求 13.14）。网关与调用在同一个事件循环中完成。"""
    gateway = make_gateway()
    try:
        verdicts: dict[str, FaithfulnessResult] = {}
        for item in inputs:
            if item.state == JUDGE_JUDGED:
                verdicts[item.question_id] = await judge_answer(gateway, item.answer, item.evidence)
        return verdicts
    finally:
        close = getattr(gateway, "aclose", None)
        if callable(close):
            await close()


def judge_group(
    results: list[QuestionResult],
    qas: Sequence[Any],
    chunk_texts: Mapping[str, str],
    make_gateway: Callable[[], Any],
) -> list[JudgedStatement]:
    """对本组每题的答案做 LLM judge 判定，结果写入 results。返回送去人工抽检的陈述。

    口径（任务 13.3 登记）：拒答型答案和系统错误的答案不判定，只计数；其余答案逐题判定。
    无引用、引用不在证据集中的陈述由 judge_answer 按规则判为不支持，并分别计数。
    """
    items: list[JudgeInput] = []
    for result, qa in zip(results, qas):
        answer, removed = strip_system_note(qa.answer or "")
        result.appended_notes_removed = removed
        evidence = {e.cid: chunk_texts[e.chunk_id] for e in qa.evidence if e.chunk_id in chunk_texts}
        if qa.status in SYSTEM_FAILURES or not answer.strip():
            state = JUDGE_NO_ANSWER
        elif result.refused():
            state = JUDGE_REFUSAL
        else:
            state = JUDGE_JUDGED
        result.judge_state = state
        items.append(JudgeInput(result.question_id, state, answer, evidence))

    verdicts = asyncio.run(run_judge(items, make_gateway))
    pool: list[JudgedStatement] = []
    for result, item in zip(results, items):
        verdict = verdicts.get(item.question_id)
        if verdict is None:
            continue
        result.statement_total = len(verdict.verdicts)
        result.statement_supported = verdict.supported_count
        result.statement_no_citation = sum(1 for v in verdict.verdicts if v.label == LABEL_NO_CITATION)
        result.statement_citation_missing = sum(1 for v in verdict.verdicts if v.label == LABEL_CITATION_MISSING)
        result.faithfulness = verdict.ratio
        if verdict.ratio is None:
            result.judge_state = JUDGE_NO_STATEMENT
            continue
        pool += judged_statements(item.question_id, verdict, item.evidence)
    return pool


def export_human_pool(pool: Sequence[JudgedStatement], out_dir: Path) -> dict[str, Any]:
    """导出人工抽检表并读取一致率状态（需求 13.15）。一致率只在人工判定全部填写后才计算，这里不估算。"""
    summary = export_human_check_csv(pool, out_dir / HUMAN_CHECK_FILE, min_sample=DEFAULT_SAMPLE_SIZE, seed=DEFAULT_SEED)
    gate = check_faithfulness(out_dir / HUMAN_CHECK_FILE)
    return {
        "file": HUMAN_CHECK_FILE,
        "pool_size": summary.pool_size,
        "sample_size": summary.sample_size,
        "min_sample": DEFAULT_SAMPLE_SIZE,
        "seed": DEFAULT_SEED,
        "note": summary.note,
        "judged_rows": gate.agreement.judged,
        "total_rows": gate.agreement.total,
        "agreement_rate": gate.rate,
        "floor": gate.floor,
        "status": gate.status,
    }


def parse_demo_check(path: Path | None) -> dict[str, Any] | None:
    """读取 check_demo_questions.py 的输出文件：通过与未通过的题数，以及每题运行次数。读不出时返回 None。"""
    if path is None or not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    runs = re.search(r"每个运行 (\d+) 次", text)
    passed, failed = text.count("[通过]"), text.count("[未通过]")
    if runs is None or passed + failed == 0:
        return None
    return {"runs": int(runs.group(1)), "passed": passed, "failed": failed, "file": display_path(path)}


def _pct(value: float | None) -> str:
    return "无题目" if value is None else f"{value:.1%}"


def _worst(statuses: Sequence[str]) -> str:
    if "未达标" in statuses:
        return "未达标"
    return "待定" if "待定" in statuses else "达标"


def faithfulness_status(value: float | None, human_status: str) -> str:
    """忠实度 ≥ 90% 且人工一致率已达下限才算达标；未经人工校准时最多是待定（需求 13.15）。"""
    if value is None:
        return "待定"
    if value < THRESHOLDS["faithfulness"]:
        return "未达标"
    return "达标" if human_status == AGREEMENT_OK else "待定"


def acceptance_table(report: Mapping[str, Any], *, demo_check: Mapping[str, Any] | None, dev_report: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """演示验收的六条标准，每条给出状态与实际数字（需求 14.6 与 13.3 的登记）。

    状态只有三种：达标、未达标、待定。阈值与判定规则见 THRESHOLDS 和各条的注释。
    """
    overall = {row["key"]: row for row in report["overall"]}
    det = report["deterministic_checks"]
    human = report["human_check"]
    faith = report["faithfulness"]["metric"]
    items: list[dict[str, Any]] = []

    # (1) 演示问题清单：引用 check_demo_questions.py 的输出文件，不在本次评测中重算
    if demo_check is None:
        status, actual, source = "待定", "没有可用的结果文件", ""
    else:
        passed, failed, runs = demo_check["passed"], demo_check["failed"], demo_check["runs"]
        actual = f"{passed}/{passed + failed}，每题运行 {runs} 次"
        source = demo_check["file"]
        if failed > 0:
            status = "未达标"
        elif passed == DEMO_QUESTION_COUNT and runs == DEMO_CHECK_RUNS:
            status = "达标"
        else:
            status = "待定"  # 题数或次数与登记的不同，无法直接判定
    items.append({
        "id": 1, "criterion": "演示问题清单每题重复 3 次全部通过（10/10）", "threshold": "10/10",
        "actual": actual, "status": status, "source": source,
    })

    # (2) 引用有效率
    cit = overall["citation_valid"]
    cit_value = cit["value"]
    items.append({
        "id": 2, "criterion": "引用有效率", "threshold": "100%",
        "actual": f"{_pct(cit_value)}（{cit['n']} 题）",
        "status": "待定" if cit_value is None else ("达标" if cit_value >= THRESHOLDS["citation_valid"] else "未达标"),
        "source": f"{report['run_id']}/report.json overall.citation_valid",
    })

    # (3) 价格与 SKU 目录一致性：不一致为 0，或每处有说明。有不一致时保持“待定”，直到逐处说明
    price = det["price_matches_catalog"]
    failures = len(price["failed"])
    items.append({
        "id": 3, "criterion": "价格与 SKU 目录一致（不一致数为 0，或每处有说明）", "threshold": "不一致 0 处",
        "actual": f"核对 {price['checked']} 题，不一致 {failures} 题；无法核对的价格 {price['unlinked']} 处",
        "status": "达标" if failures == 0 else "待定",
        "source": f"{report['run_id']}/report.json deterministic_checks.price_matches_catalog",
    })

    # (4) 开发集负例误答率，引用 13.2 的开发集默认组报告
    dev_row = None if dev_report is None else next((r for r in dev_report["overall"] if r["key"] == "false_answer_rate"), None)
    dev_value = None if dev_row is None else dev_row["value"]
    items.append({
        "id": 4, "criterion": "开发集负例误答率", "threshold": "≤ 10%",
        "actual": "无数据" if dev_row is None else f"{_pct(dev_value)}（开发集负例 {dev_row['n']} 道）",
        "status": "待定" if dev_value is None else ("达标" if dev_value <= THRESHOLDS["dev_false_answer_rate_max"] else "未达标"),
        "source": display_path(DEV_DEFAULT_REPORT),
    })

    # (5) 测试集三项：正例 Hit@5、关键事实覆盖率、忠实度。三项都达标才算达标
    hit, fact = overall["hit@5"], overall["fact_coverage"]
    hit_status = "待定" if hit["value"] is None else ("达标" if hit["value"] >= THRESHOLDS["hit@5"] else "未达标")
    fact_status = "待定" if fact["value"] is None else ("达标" if fact["value"] >= THRESHOLDS["fact_coverage"] else "未达标")
    faith_stat = faithfulness_status(faith["value"], human["status"])
    items.append({
        "id": 5, "criterion": "测试集正例 Hit@5 ≥ 80%，关键事实覆盖率 ≥ 70%，忠实度 ≥ 90%",
        "threshold": "80% / 70% / 90%",
        "actual": (
            f"Hit@5 {_pct(hit['value'])}（n={hit['n']}，{hit_status}）；"
            f"关键事实覆盖率 {_pct(fact['value'])}（n={fact['n']}，{fact_status}）；"
            f"忠实度 {_pct(faith['value'])}（n={faith['n']}，{faith_stat}，人工一致率：{human['status']}）"
        ),
        "status": _worst([hit_status, fact_status, faith_stat]),
        "source": f"{report['run_id']}/report.json overall, faithfulness",
    })

    # (6) 样本偏少与待人工判定的标注。标注在报告中是固定的；人工一致率未判定时标注“待人工判定”
    small = [cat for cat, counts in report["subset"]["by_category"].items() if counts["small_sample"]]
    items.append({
        "id": 6, "criterion": "样本少于 30 的类别标注“样本偏少”，人工一致率标注“待人工判定”", "threshold": "标注完整",
        "actual": f"{len(small)} 个类别标注样本偏少（{'、'.join(small) or '无'}）；人工一致率：{human['status']}",
        "status": "达标" if human["status"] == PENDING_HUMAN else "待定",
        "source": f"{report['run_id']}/report.json subset, human_check",
    })
    return items


def load_json(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


# ---------------------------------------------------------------- 报告文件


def result_row(r: QuestionResult, attribution: Attribution) -> dict[str, Any]:
    return {
        **r.__dict__,
        "evidence_texts": [t[:200] for t in r.evidence_texts],
        "evidence_chunk_texts": [t[:200] for t in r.evidence_chunk_texts],
        "hit_rank": r.hit_rank(),
        "refused": r.refused(),
        "citations_valid": r.citations_valid(),
        "failed": r.failed(),
        "attribution": attribution.primary,
        "attribution_secondary": list(attribution.secondary),
    }


def _fmt(row: dict) -> str:
    if row["n"] == 0 or row["value"] is None:
        return "无题目"
    flag = "（样本偏少）" if row["small_sample"] else ""
    return f"{row['value']:.1%}（95% 区间 {row['ci_low']:.1%} 到 {row['ci_high']:.1%}，n={row['n']}）{flag}"


def _render_checks(report: dict) -> list[str]:
    det = report["deterministic_checks"]
    cit, price = det["citation_valid"], det["price_matches_catalog"]
    lines = [
        "## 确定性检查（需求 13.16）", "",
        f"- 引用编号都在证据集中：{cit['passed']}/{cit['checked']} 题通过。"
        + (f"未通过：{'、'.join(cit['failed_ids'])}。" if cit["failed_ids"] else ""),
        f"- 价格与 SKU 目录一致：{price['checked']} 题的答案或证据里有能关联到 SKU 的价格，其中 {price['passed']} 题全部一致。"
        f"另有 {price['unlinked']} 处价格所在句子里没有 SKU，无法核对，未计入。",
    ]
    if price["failed"]:
        lines += ["", "不一致的价格（请对照原文判断是价格选错、目录缺漏，还是价格写在备注里）：", ""]
        for item in price["failed"]:
            lines.append(f"- **{item['id']}**")
            lines += [f"  - {text}" for text in item["items"]]
    return lines + [""]


def _render_attribution(summary: dict, results: list[QuestionResult], attributions: dict[str, Attribution]) -> list[str]:
    """归因汇总与未通过题的逐题列表（需求 13.18）。"""
    lines = [
        "## 归因汇总（需求 13.18）", "",
        f"未通过 {summary['failed_total']} 题。每题取一个主类别，按流水线顺序排第一的类别，其余列为次要类别（不计入主类别题数）。"
        "判定依据见 src/autmod/eval/evaluate.py 的 attribute()。", "",
        "| 类别 | 题数（主类别） | 占未通过比例 | 题号（主类别） | 作为次要类别出现的题号 |",
        "|---|---|---|---|---|",
    ]
    for row in summary["categories"]:
        count = row["note"] or str(row["count"])
        share = "—" if row["share"] is None else f"{row['share']:.1%}"
        lines.append(f"| {row['category']} | {count} | {share} | {'、'.join(row['ids']) or '无'} | {'、'.join(row['secondary_ids']) or '无'} |")
    lines += [
        "",
        f"- 命中且作答但有关键事实没有逐字出现在答案里的正例：{'、'.join(summary['key_fact_gaps']) or '无'}。"
        "这些题不计入未通过，多为写法或译法不同（如 5980 与 5,980，英文关键事实对中文答案），需人工核对。",
    ]
    if summary["gold_doc_parse_errors"]:
        errors = "；".join(f"{code}（{error}）" for code, error in summary["gold_doc_parse_errors"].items())
        lines.append(f"- 以下黄金文档没能重新解析，解析或切块的归因只用索引里的知识块判断：{errors}。")
    lines += ["", "## 未通过的题（badcase）", ""]
    failed = [r for r in results if attributions[r.question_id].primary is not None]
    if not failed:
        lines.append("无。")
    else:
        lines += ["| 题号 | 问题 | 主类别 | 次要类别 |", "|---|---|---|---|"]
        for r in failed:
            a = attributions[r.question_id]
            lines.append(f"| {r.question_id} | {r.question} | {a.primary} | {'、'.join(a.secondary) or '无'} |")
    return lines + [""]


def _render_acceptance(items: list[dict[str, Any]]) -> list[str]:
    """演示验收表（需求 14.6，任务 13.3）。状态与阈值在运行前登记，见 artifacts/eval_reports/test_final_registration.md。"""
    lines = [
        "## 演示验收（任务 13.3）", "",
        "| 编号 | 验收标准 | 阈值 | 实际 | 状态 | 来源 |", "|---|---|---|---|---|---|",
    ]
    for item in items:
        lines.append(
            f"| {item['id']} | {item['criterion']} | {item['threshold']} | {item['actual']} | **{item['status']}** | {item['source']} |"
        )
    return lines + ["", "状态只有达标、未达标、待定三种。未达标的项如实保留，没有调整参数。", ""]


def _render_faithfulness(report: dict[str, Any]) -> list[str]:
    """LLM judge 忠实度：口径、排除计数、陈述计数与按类别结果（需求 13.14）。"""
    faith = report.get("faithfulness") or {}
    if not faith:
        return []
    st, ex, human = faith["statements"], faith["excluded"], report.get("human_check") or {}
    lines = [
        "## LLM judge 忠实度（需求 13.14）", "",
        f"- 口径：{faith['definition']}",
        f"- 忠实度（逐题平均，95% 区间）：{_fmt(faith['metric'])}",
        f"- 参与判定 {faith['judged_questions']} 题。排除（不进入分母）：拒答型答案 {ex[JUDGE_REFUSAL]} 题，"
        f"系统错误 {ex[JUDGE_NO_ANSWER]} 题，没有可判定陈述 {ex[JUDGE_NO_STATEMENT]} 题。",
        f"- 陈述共 {st['total']} 条：LLM judge 判定支持 {st['supported']} 条，不支持 {st['unsupported']} 条。"
        f"其中无引用 {st['no_citation']} 条、引用编号不在证据集中 {st['citation_missing']} 条，按规则判为不支持，未调用模型；"
        f"送 LLM judge 判定 {st['llm_judged']} 条。",
        f"- 系统附加的适用说明（非模型生成）在判定前去掉 {faith['appended_notes_removed']} 次。",
        f"- 人工一致率：**{human.get('status', '未导出')}**。忠实度数字是 LLM judge 的结果，人工一致率确认之前不作为定论。",
        "", "| 类别 | 忠实度（95% 区间，n） |", "|---|---|",
    ]
    lines += [f"| {ZH_CATEGORY.get(cat, cat)}（{cat}） | {_fmt(row)} |" for cat, row in faith["by_category"].items()]
    return lines + [""]


def _render_human(report: dict[str, Any]) -> list[str]:
    """人工抽检：抽样规则、文件位置与一致率状态（需求 13.15）。一致率未计算时不给出数字。"""
    human = report.get("human_check")
    if not human:
        return []
    floor = "未配置" if human["floor"] is None else str(human["floor"])
    return [
        "## 人工抽检（需求 13.15）", "",
        f"- {human['note']}",
        f"- 抽检表：{human['file']}（与本报告同目录）。人工判定列留空，填写“支持”或“不支持”后计算一致率。",
        f"- 一致率：**{human['status']}**（已人工判定 {human['judged_rows']}/{human['total_rows']} 条）。"
        f"一致率下限 eval.judge_agreement_floor：{floor}。",
        "",
    ]


def render_markdown(report: dict[str, Any], results: list[QuestionResult], attributions: dict[str, Attribution]) -> str:
    env = report["environment"]
    split = report["split"]
    overall = report["subset"]["overall"]
    title = f"# 评测报告 {report['run_id']}" + (f"（实验组 {report['experiment']}）" if report["experiment"] else "")
    lines = [
        title, "",
        f"- 子集：**{split}**，本次运行 {overall['questions']} 题（正例 {overall['positives']}，负例 {overall['negatives']}），"
        f"该子集共 {report['subset']['split_total']} 题。"
        + ("测试集结果，之后不得据此调整参数。" if split == "test" else ""),
        f"- 相对 config/pipeline.yaml 的改动：{describe_changes(report['config']['changed_vs_pipeline'])}；"
        f"最低相关度阈值 min_relevance = {env['min_relevance']}",
        f"- 索引构建版本：{env['index_build_id']}；目录 {env['index_dir']}；来源：{env['index_source']}；"
        f"语料清单版本：{env['corpus_manifest_version']}；配置哈希：{env['config_hash'][:12]}",
        f"- 模型：对话 {env['chat_model']}，版本标识{MODEL_VERSION_NOTE}；"
        f"向量 {env['embedding_model']}，维度 {env['embedding_dim']}，版本标识{MODEL_VERSION_NOTE}",
        f"- 运行时间：{env['started_at']} 开始，{env['finished_at']} 结束；建索引 "
        f"{'未建' if env['index_seconds'] is None else str(env['index_seconds']) + ' 秒'}，评测 {env['eval_seconds']} 秒；"
        f"代码版本 {env['git_revision']}",
        f"- 题库：{report['dataset']['path']}（共 {report['dataset']['total']} 题，黄金引述已逐字校验）",
        "- 命中判定：证据的文档编号与黄金证据相同，且标准化后的黄金引述出现在该知识块全文中。",
        "- 拒答判定：状态为“没有可靠答案”“需要追问”“SKU 未找到”“SKU 有多个候选”，或答案以“知识库中没有找到”开头。",
        "- **标注状态：黄金引述由 AI 摘自原文并经程序逐字核对，尚未经人工审核。**", "",
    ]
    if report.get("acceptance"):
        lines += _render_acceptance(report["acceptance"])
    lines += ["## 整体", "", "| 指标 | 数值 |", "|---|---|"]
    lines += [f"| {row['name']} | {_fmt(row)} |" for row in report["overall"]]
    lines += ["", "## 按语料类型（公开资料与合成数据分开统计）", ""]
    for kind, rows in report["by_corpus_kind"].items():
        lines += [f"### {kind}", "", "| 指标 | 数值 |", "|---|---|"] + [f"| {r['name']} | {_fmt(r)} |" for r in rows if r["n"]] + [""]
    lines += ["## 按知识类别", ""]
    for cat, rows in report["by_category"].items():
        counts = report["subset"]["by_category"][cat]
        flag = "，**样本偏少**（题数少于 30）" if counts["small_sample"] else ""
        lines += [
            f"### {ZH_CATEGORY.get(cat, cat)}（{cat}）：{counts['questions']} 题，正例 {counts['positives']}，负例 {counts['negatives']}{flag}",
            "", "| 指标 | 数值 |", "|---|---|",
        ]
        lines += [f"| {r['name']} | {_fmt(r)} |" for r in rows if r["n"]] + [""]
    lines += _render_faithfulness(report)
    lines += _render_human(report)
    lines += _render_checks(report)
    lines += _render_attribution(report["attribution"], results, attributions)
    false_answers = [r for r in results if r.kind == "negative" and not r.refused()]
    if false_answers:
        lines += ["", "## 误答的负例（请人工逐条核对，拒答判定是字符串规则，可能误判）", ""]
        for r in false_answers:
            lines += [f"**{r.question_id}** {r.question}", "", f"> {(r.answer or '')[:300].replace(chr(10), ' ')}", ""]
    if not report["complete"]:
        lines += ["", "> 本次只运行了部分题目，数字不完整。"]
    return "\n".join(lines) + "\n"


def write_group(out_dir: Path, run: GroupRun) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(run.report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "results.jsonl").write_text(
        "\n".join(json.dumps(result_row(r, run.attributions[r.question_id]), ensure_ascii=False) for r in run.results) + "\n",
        encoding="utf-8",
    )
    (out_dir / "report.md").write_text(render_markdown(run.report, run.results, run.attributions), encoding="utf-8")


# ---------------------------------------------------------------- 题库校验与子集


def check_questions(rows_all: list[dict], indexes: Sequence[tuple[str, IndexBuild]]) -> None:
    """每个用到的索引都要通过题库校验（需求 13.13）。任何一个不通过，整次运行拒绝，不产生数字。"""
    problems: list[str] = []
    for label, index in indexes:
        problems += [f"[{label}] {error}" for error in validate(rows_all, document_chunks(index))]
    if problems:
        shown = "\n".join(f"  - {p}" for p in problems[:20])
        more = f"\n  …另有 {len(problems) - 20} 条" if len(problems) > 20 else ""
        raise RunError(f"评测集校验未通过（{len(problems)} 条），拒绝运行，不产生任何数字：\n{shown}{more}")


def select_rows(rows_all: list[dict], split: str, limit: int | None) -> tuple[list[dict], list[dict]]:
    split_rows = [r for r in rows_all if r["split"] == split]
    if not split_rows:
        raise RunError(f"评测集中没有 {split} 子集的题目")
    return split_rows, (split_rows[:limit] if limit else split_rows)


def new_run_id(split: str, *, batch: bool, tag: str | None = None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{split}" + ("-experiments" if batch else "") + (f"-{tag}" if tag else "")


# ---------------------------------------------------------------- 两种模式


def run_single(
    *,
    split: str,
    base: AppConfig,
    questions_path: Path,
    index_dir: Path,
    report_root: Path,
    corpus_dir: Path,
    gateway_factory: Callable[[], Any] | None,
    iterations: int,
    min_relevance: float,
    limit: int | None,
    run_tag: str | None = None,
    demo_check_path: Path | None = None,
) -> Path:
    index = IndexBuild.load(index_dir)
    if index is None:
        raise RunError(f"没有找到索引 {display_path(index_dir)}，请先运行 python -m autmod.cli ingest")
    rows_all = load_questions(questions_path)
    check_questions(rows_all, [(index_dir.name, index)])
    split_rows, rows = select_rows(rows_all, split, limit)
    run_id = new_run_id(split, batch=False, tag=run_tag)
    overrides = {"retrieval": {"min_relevance": min_relevance}}
    plan = GroupPlan(
        None, base, overrides, changed_settings(overrides, base),
        min_relevance, index_dir, False, f"{index_dir.name}（已有，未重建）",
    )
    run_dir = report_root / run_id
    run = evaluate_group(
        plan, index, run_id=run_id, split=split, split_rows=split_rows, rows=rows, questions_path=questions_path,
        questions_total=len(rows_all), corpus_dir=corpus_dir, gateway_factory=gateway_factory, iterations=iterations,
        index_seconds=None, complete=limit is None, out_dir=run_dir,
    )
    if split == "test":
        # 演示验收只针对测试集（需求 14.6）。第 1 条引用演示检查的结果文件，第 4 条引用开发集默认组报告
        run.report["acceptance"] = acceptance_table(
            run.report, demo_check=parse_demo_check(demo_check_path), dev_report=load_json(DEV_DEFAULT_REPORT),
        )
    write_group(run_dir, run)
    return run_dir


def run_batch(
    *,
    experiments_path: Path,
    split: str,
    base: AppConfig,
    questions_path: Path,
    source_paths: Sequence[Path],
    index_root: Path,
    report_root: Path,
    corpus_dir: Path,
    gateway_factory: Callable[[], Any] | None,
    cache_path: Path | None,
    iterations: int,
    limit: int | None,
    run_tag: str | None = None,
) -> Path:
    experiments = load_experiments(experiments_path)
    check_baseline(experiments, base)
    plans = plan_indexes(experiments, base, index_root)

    rows_all = load_questions(questions_path)
    corpus = _Corpus(source_paths)
    indexes: dict[Path, IndexBuild] = {}
    index_seconds: dict[Path, float] = {}
    for plan in plans:
        if plan.index_dir in indexes:
            continue
        if plan.needs_build:
            print(f"构建索引 {plan.name} -> {display_path(plan.index_dir)}")
            documents, batch_report = corpus.get()
            started = time.perf_counter()
            build_index_version(
                plan.config, documents, batch_report,
                gateway_factory=gateway_for(plan.config, gateway_factory),
                output_dir=plan.index_dir, cache_path=cache_path,
            )
            index_seconds[plan.index_dir] = time.perf_counter() - started
        index = IndexBuild.load(plan.index_dir)
        if index is None:
            raise RunError(f"索引 {display_path(plan.index_dir)} 构建后无法读取")
        indexes[plan.index_dir] = index

    # 所有索引都通过校验后才开始评测，避免后面的组失败时前面的数字已经写出
    check_questions(rows_all, [(display_path(path), index) for path, index in indexes.items()])
    split_rows, rows = select_rows(rows_all, split, limit)
    run_id = new_run_id(split, batch=True, tag=run_tag)
    run_dir = report_root / run_id

    runs: list[tuple[GroupPlan, GroupRun]] = []
    for plan in plans:
        index = indexes[plan.index_dir]
        run = evaluate_group(
            plan, index, run_id=run_id, split=split, split_rows=split_rows, rows=rows, questions_path=questions_path,
            questions_total=len(rows_all), corpus_dir=corpus_dir, gateway_factory=gateway_factory, iterations=iterations,
            index_seconds=index_seconds.get(plan.index_dir) if plan.needs_build else None, complete=limit is None,
            out_dir=run_dir / (plan.name or ""),
        )
        write_group(run_dir / (plan.name or ""), run)
        runs.append((plan, run))

    comparison_runs = [
        ComparisonRun(
            name=plan.name or "",
            results=run.results,
            settings=describe_changes(plan.changes),
            index=f"{display_path(plan.index_dir)}；构建版本 {indexes[plan.index_dir].build_id}；{plan.index_source}",
            report=display_path(run_dir / (plan.name or "")),
        )
        for plan, run in runs
    ]
    sample = subset_summary(runs[0][1].results)["overall"]
    header = [
        f"- 子集：**{split}**，共 {len(split_rows)} 题，本次运行 {len(rows)} 题（正例 {sample['positives']}，负例 {sample['negatives']}）。"
        if limit is None else f"- 子集：**{split}**，本次只运行前 {len(rows)} 题，数字不完整。",
        f"- 题库：{display_path(questions_path)}；运行编号：{run_id}",
        "- 测试集结果只用于报告最终数字，之后不得据此调整参数（需求 13.9）。" if split == "test" else "",
    ]
    comparison = render_comparison(comparison_runs, baseline=BASELINE, iterations=iterations, header=header)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "comparison.md").write_text(comparison, encoding="utf-8")
    return run_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--experiments", type=Path, default=None, help="批量实验文件，例如 config/experiments.yaml")
    parser.add_argument("--limit", type=int, default=None, help="只运行前几题，用于检查脚本；报告会标注不完整")
    parser.add_argument("--iterations", type=int, default=None, help="置信区间重采样次数，默认取 eval.bootstrap_iterations（不少于 1000）")
    parser.add_argument(
        "--report-root", type=Path, default=None,
        help="报告输出目录，默认 artifacts/eval_reports。开发集参数扫描用 artifacts/eval_reports/dev_sweep。",
    )
    parser.add_argument(
        "--min-relevance", type=float, default=None,
        help="单组模式的最低相关度阈值，默认 0（不拒答）。批量模式请在实验文件的 retrieval.min_relevance 中设置。",
    )
    parser.add_argument(
        "--run-tag", default=None,
        help="报告目录名的后缀，例如 final 得到 <run_id>-test-final。只允许字母、数字、下划线和横杠。",
    )
    parser.add_argument(
        "--demo-check-result", type=Path, default=None,
        help="scripts/check_demo_questions.py 的输出文件，用于演示验收第 1 条（仅测试集运行使用）。",
    )
    args = parser.parse_args()

    if args.experiments is not None and args.min_relevance is not None:
        print("拒绝运行：--min-relevance 只用于单组模式。批量模式请在实验文件的 retrieval.min_relevance 中设置。")
        return 1
    if args.run_tag is not None and not NAME_RE.fullmatch(args.run_tag):
        print(f"拒绝运行：--run-tag 只能用字母、数字、下划线和横杠，实际为 {args.run_tag!r}")
        return 1
    min_relevance = ENGINE_DEFAULTS["min_relevance"] if args.min_relevance is None else args.min_relevance
    if not 0.0 <= min_relevance <= 1.0:
        print(f"拒绝运行：--min-relevance 应在 0 到 1 之间，实际为 {min_relevance}")
        return 1

    load_env_file()
    try:
        base = load_config()
        iterations = bootstrap_iterations_for(base.pipeline.eval) if args.iterations is None else args.iterations
        index_root = PROJECT_ROOT / base.pipeline.output.index_build_dir
        report_root = REPORT_ROOT
        if args.report_root is not None:
            report_root = args.report_root if args.report_root.is_absolute() else PROJECT_ROOT / args.report_root
        if args.experiments is not None:
            experiments_path = args.experiments if args.experiments.is_absolute() else PROJECT_ROOT / args.experiments
            run_dir = run_batch(
                experiments_path=experiments_path, split=args.split, base=base, questions_path=QUESTIONS,
                source_paths=[CORPUS_RAW / entry.file_path for entry in load_manifest().entries],
                index_root=index_root, report_root=report_root, corpus_dir=CORPUS_RAW, gateway_factory=None,
                cache_path=PROJECT_ROOT / base.pipeline.output.embed_cache, iterations=iterations, limit=args.limit,
                run_tag=args.run_tag,
            )
        else:
            demo_check = None
            if args.demo_check_result is not None:
                demo_check = args.demo_check_result if args.demo_check_result.is_absolute() else PROJECT_ROOT / args.demo_check_result
            run_dir = run_single(
                split=args.split, base=base, questions_path=QUESTIONS, index_dir=index_root / LATEST,
                report_root=report_root, corpus_dir=CORPUS_RAW, gateway_factory=None, iterations=iterations,
                min_relevance=min_relevance, limit=args.limit, run_tag=args.run_tag, demo_check_path=demo_check,
            )
    except (RunError, ValueError) as exc:
        print(f"拒绝运行：{exc}")
        return 1
    print(f"\n报告：{display_path(run_dir)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
