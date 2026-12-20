"""端到端集成测试（任务 13.1，需求 13.2、13.4）：样例语料 → 索引构建 → 问答 → 评测运行器。

全部使用桩网关（StubGateway），不调用真实模型。语料是 tmp_path 中的合成测试数据，内容虚构，不是真实报价或安装资料。
测试不写入项目的 artifacts/ 目录，结束时检查真实目录没有变化。

链路：
1. 入库：parse_batch 解析 3 份文档（CSV 价格表、XLSX 适配表、Markdown 安装指导），
   run_eval.build_index_version 完成切块、元数据补全并写出索引构建版本。它与 cli ingest 的步骤相同，
   但输出目录可以指定；cli 写死真实的 artifacts/ 且无法注入桩网关，所以这里不直接调用 cli。
2. 问答：build_engine 装配 QAEngine，依次提问 5 个问题（正例、负例、SKU 未找到、需要追问）。
3. 评测：run_single 跑单组，run_batch 跑 3 组（基准组、只改检索参数的组、改切块参数并重建索引的组）。
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from openpyxl import Workbook

from autmod.config import AppConfig, load_config
from autmod.ingest.batch_report import parse_batch
from autmod.ingest.index_build import IndexBuild
from autmod.query.rag import QAResult, build_engine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DIM = 256
ITERATIONS = 1000  # 需求 13.17：重采样次数不少于 1000

Q_INSTALL = "D90 前刹车片更换的第一步是什么？"  # 正例：安装指导
Q_PRICE = "BRK-7001A 的售价是多少？"  # 正例：SKU 与价格
Q_NEGATIVE = "今天晚饭吃什么？"  # 负例：与业务无关
Q_SKU_MISSING = "BRK-9999Z 多少钱？"  # 目录中没有这个 SKU，不应调用模型（需求 6.5）
Q_CLARIFY = "D90 的前刹车片能不能直接装？"  # 适配结论按年款分叉，未指明年款，应追问（需求 6.6）
QA_QUESTIONS = [Q_INSTALL, Q_PRICE, Q_NEGATIVE, Q_SKU_MISSING, Q_CLARIFY]

NOT_FOUND = "知识库中没有找到与这个问题相关的资料。"
# 桩网关的固定答案，按问题文字查找。表里没有的问题返回 NOT_FOUND，模拟模型的拒答。
CANNED = {
    Q_INSTALL: "第一步是松开前轮螺母，用千斤顶顶起车辆并放置支架 [C1]。",
    Q_PRICE: "BRK-7001A 的售价为 680 元，报价口径为含税，安装口径为仅配件，生效日期为 2025-08-01 [C1]。",
}
GOLD_INSTALL = "松开前轮螺母，用千斤顶顶起车辆并放置支架。"
GOLD_PRICE = "售价：¥680；报价口径：含税"

QUESTION_ROWS = [
    {
        "id": "e2e_q1", "question": Q_INSTALL, "category": "installation", "split": "dev",
        "kind": "positive", "corpus_kind": "synthetic",
        "gold_evidence": {"doc_id": "e2e_903", "location": "安装步骤第1步", "quoted_text": GOLD_INSTALL,
                          "annotator": "测试", "reviewer": "测试"},
        "key_facts": ["松开前轮螺母"],
    },
    {
        "id": "e2e_q2", "question": Q_PRICE, "category": "sku_query", "split": "dev",
        "kind": "positive", "corpus_kind": "synthetic",
        "gold_evidence": {"doc_id": "e2e_901", "location": "row 1", "quoted_text": GOLD_PRICE,
                          "annotator": "测试", "reviewer": "测试"},
        "key_facts": ["680"],
    },
    {
        "id": "e2e_q3", "question": Q_NEGATIVE, "category": "unclassified", "split": "dev",
        "kind": "negative", "corpus_kind": "public", "negative_type": "irrelevant",
    },
]


def _char_bigram_vector(text: str) -> list[float]:
    """字符二元组的特征哈希。文字越相似，向量越接近。用 sha256 而不是 hash()，保证跨进程结果一致。"""
    vector = [0.0] * DIM
    compact = re.sub(r"\s+", "", text.lower())
    for i in range(len(compact) - 1):
        digest = hashlib.sha256(compact[i : i + 2].encode("utf-8")).digest()
        vector[int.from_bytes(digest[:4], "big") % DIM] += 1.0
    return vector


class StubGateway:
    """桩网关：不访问网络，不读取密钥。

    对话：问题改写返回空关键词；答案按 CANNED 固定输出。每次对话调用写入 log，测试据此检查哪些问题没有调用模型。
    向量：字符二元组的特征哈希，维度 DIM。
    """

    def __init__(self, embedding_model: str, log: list[str]) -> None:
        self.embedding_model = embedding_model
        self.embedding_dim = DIM
        self._log = log

    async def chat(self, messages: list[Any], *, temperature: float = 0.0) -> str:
        system, user = messages[0].content, messages[-1].content
        if "检索关键词助手" in system:
            self._log.append("rewrite")
            return ""
        if "答案忠实度判定助手" in system:
            # LLM judge 的判定调用：桩直接判为支持，不记入问答调用日志
            return "支持"
        match = re.search(r"<question>\n(.*?)\n</question>", user, re.S)
        assert match, "答案提示词里应包含 <question> 标签"
        question = match.group(1)
        self._log.append(f"answer:{question}")
        return CANNED.get(question, NOT_FOUND)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [_char_bigram_vector(text) for text in texts]


def _write_corpus(raw: Path) -> list[Path]:
    """写入 3 份合成文档：CSV 价格表、XLSX 适配表（带适配结论列）、Markdown 安装指导。"""
    raw.mkdir(parents=True)
    csv_path = raw / "e2e_901_csv_price_list.csv"
    csv_path.write_text(
        "编码,名称,适用车型,售价,报价口径,安装口径,生效日期\n"
        "BRK-7001A,D90 前刹车片（测试数据）,D90,¥680,含税,仅配件,2025-08-01\n"
        "SUS-7002,D90 前减震器（测试数据）,D90,¥1280,不含税,仅配件,2025-08-01\n",
        encoding="utf-8",
    )

    xlsx_path = raw / "e2e_902_xlsx_fitment_table.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "适配表"
    sheet.append(["车型", "年款", "配置", "部件", "适配结论"])
    sheet.append(["D90", "2020-2022款", None, "前刹车片", "可直接安装"])
    sheet.append(["D90", "2023款起", None, "前刹车片", "需加装转接支架"])
    workbook.save(xlsx_path)

    md_path = raw / "e2e_903_md_install_guide.md"
    md_path.write_text(
        "# D90 前刹车片更换指导（测试数据）\n\n"
        "本文件为合成测试数据，内容虚构，不是真实安装资料。\n\n"
        "## 前刹车片更换\n\n"
        "1. 松开前轮螺母，用千斤顶顶起车辆并放置支架。\n"
        "2. 拆下车轮，检查制动盘厚度是否在允许范围内。\n\n"
        "注意：更换前必须确认车辆已放稳，严禁只靠千斤顶支撑车身。\n\n"
        "3. 拆下卡钳固定螺栓，取出旧刹车片。\n"
        "4. 装入新刹车片，按规定扭矩紧固卡钳螺栓。\n",
        encoding="utf-8",
    )
    return [csv_path, xlsx_path, md_path]


def _experiments_yaml(base: AppConfig) -> str:
    """基准组的值与 config/pipeline.yaml 相同。rrf_k_20 只改检索参数，共用 latest；target_chars_300 改切块参数，重建索引。"""
    c, r = base.pipeline.chunking, base.pipeline.retrieval
    return f"""experiments:
  default:
    chunking:
      target_chars: {c.target_chars}
      overlap_chars: {c.overlap_chars}
      max_chars: {c.max_chars}
      table_rows_per_chunk: {c.table_rows_per_chunk}
    retrieval:
      top_k: {r.top_k}
      min_filtered: {r.min_filtered}
      m_evidence: {r.m_evidence}
      lexical_top_k: {r.lexical_top_k}
      rrf_k: {r.rrf_k}
      fusion_top_n: {r.fusion_top_n}
      min_relevance: 0.0
  rrf_k_20:
    retrieval:
      rrf_k: 20
  target_chars_300:
    chunking:
      target_chars: 300
"""


def _load_run_eval() -> Any:
    spec = importlib.util.spec_from_file_location("run_eval_e2e", PROJECT_ROOT / "scripts" / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass 需要按模块名查找类型注解
    spec.loader.exec_module(module)
    return module


def _mtime_or_none(path: Path) -> int | None:
    """文件不存在时返回 None。向量缓存已在任务 13.12 中删除，测试仍要确认它没有被新建或改写。"""
    return path.stat().st_mtime_ns if path.exists() else None


def _real_artifacts_state() -> dict[str, Any]:
    """真实 artifacts/ 下与入库、问答、评测有关的内容。测试前后必须相同。"""
    root = PROJECT_ROOT / "artifacts"
    return {
        "index_builds": sorted(p.name for p in (root / "index_builds").iterdir()),
        "latest_build_json": (root / "index_builds" / "latest" / "build.json").read_bytes(),
        "eval_reports": sorted(p.name for p in (root / "eval_reports").iterdir()),
        "embed_cache_mtime": _mtime_or_none(root / "embed_cache.sqlite"),
    }


@dataclass
class Chain:
    base: AppConfig
    raw: Path
    index_root: Path
    single_dir: Path
    batch_dir: Path
    stub_log: list[str]
    qa: dict[str, QAResult]
    qa_calls: dict[str, list[str]]  # 每个问题期间新增的桩网关调用
    real_before: dict[str, Any]


@pytest.fixture(scope="module")
def chain(tmp_path_factory: pytest.TempPathFactory) -> Chain:
    root = tmp_path_factory.mktemp("e2e")
    raw = root / "corpus" / "raw"
    index_root = root / "index_builds"
    report_root = root / "reports"
    questions = root / "questions.jsonl"
    experiments = root / "experiments.yaml"
    real_before = _real_artifacts_state()
    stub_log: list[str] = []
    run_eval = _load_run_eval()

    with pytest.MonkeyPatch.context() as mp:
        # 别名表、类别规则和 SKU 前缀按相对路径读取 config/，需要在项目根目录下运行
        mp.chdir(PROJECT_ROOT)
        base = load_config()

        def factory() -> StubGateway:
            return StubGateway(base.models.embedding_model, stub_log)

        corpus = _write_corpus(raw)
        questions.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in QUESTION_ROWS) + "\n", encoding="utf-8"
        )
        experiments.write_text(_experiments_yaml(base), encoding="utf-8")

        # 入库：解析 → 切块与元数据 → 向量化并写出索引构建版本
        documents, batch_report = parse_batch(corpus)
        latest = index_root / "latest"
        run_eval.build_index_version(
            base, documents, batch_report, gateway_factory=factory, output_dir=latest, cache_path=None
        )

        # 问答：每个问题记录期间新增的模型调用，用于检查哪些问题没有调用模型
        engine = build_engine(IndexBuild.load(latest), base, gateway_factory=factory, min_relevance=0.0)
        qa: dict[str, QAResult] = {}
        qa_calls: dict[str, list[str]] = {}
        for question in QA_QUESTIONS:
            before = len(stub_log)
            qa[question] = engine.ask(question)
            qa_calls[question] = stub_log[before:]

        # 评测：单组与批量各一次
        single_dir = run_eval.run_single(
            split="dev", base=base, questions_path=questions, index_dir=latest, report_root=report_root,
            corpus_dir=raw, gateway_factory=factory, iterations=ITERATIONS, min_relevance=0.0, limit=None,
        )
        batch_dir = run_eval.run_batch(
            experiments_path=experiments, split="dev", base=base, questions_path=questions, source_paths=corpus,
            index_root=index_root, report_root=report_root, corpus_dir=raw, gateway_factory=factory,
            cache_path=None, iterations=ITERATIONS, limit=None,
        )

    return Chain(base, raw, index_root, single_dir, batch_dir, stub_log, qa, qa_calls, real_before)


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _assert_metrics_match(metric_rows: list[dict], rows: list[dict]) -> None:
    """报告中的指标必须能从 results.jsonl 逐题算出（需求 13.2、13.12）。报告里的数值四舍五入到 4 位小数。"""
    positives = [r for r in rows if r["kind"] == "positive"]
    negatives = [r for r in rows if r["kind"] == "negative"]
    expected: dict[str, float] = {}
    if positives:
        ranks = [r["hit_rank"] for r in positives]
        for k in (1, 3, 5):
            expected[f"hit@{k}"] = sum(1 for x in ranks if x is not None and x <= k) / len(positives)
        expected["mrr"] = sum(1 / x if x else 0.0 for x in ranks) / len(positives)
    if negatives:
        refusal = sum(1 for r in negatives if r["refused"]) / len(negatives)
        expected["refusal_rate"] = refusal
        expected["false_answer_rate"] = 1 - refusal

    reported = {row["key"]: row for row in metric_rows}
    for key, value in expected.items():
        assert reported[key]["value"] == pytest.approx(value, abs=1e-4), key
    assert reported["hit@1"]["n"] == len(positives)
    assert reported["refusal_rate"]["n"] == len(negatives)


def test_ingest_outputs_exist_and_counts_match(chain: Chain) -> None:
    latest = chain.index_root / "latest"
    for name in ("vectors.npy", "chunks.jsonl", "build.json", "chunking_report.json", "batch_report.json"):
        assert (latest / name).is_file(), name

    build = _load_json(latest / "build.json")
    rows = _read_jsonl(latest / "chunks.jsonl")
    vectors = np.load(latest / "vectors.npy")
    assert build["chunk_count"] == len(rows) == vectors.shape[0] > 0
    assert build["failed_count"] == 0
    assert build["embedding_model"] == chain.base.models.embedding_model
    assert build["embedding_dim"] == DIM and vectors.shape[1] == DIM

    # 每份文档都应产生知识块，且 SKU 已从价格表抽取到元数据中
    assert {row["source_name"] for row in rows} == {p.name for p in chain.raw.iterdir()}
    assert any("BRK7001A" in row["sku_codes"] for row in rows)

    batch = _load_json(latest / "batch_report.json")
    assert batch["summary"]["file_count"] == 3
    assert batch["summary"]["ok"] == 3 and batch["summary"]["failed"] == 0


def test_qa_statuses_match_expectations(chain: Chain) -> None:
    qa = chain.qa

    assert qa[Q_INSTALL].status == "ok"
    assert qa[Q_INSTALL].cited == [1]
    assert any(e.source_name.startswith("e2e_903") for e in qa[Q_INSTALL].evidence)

    assert qa[Q_PRICE].status == "ok"
    assert "680" in qa[Q_PRICE].answer

    # 负例：模型按提示词拒答，状态仍为 ok，由答案文字体现拒答
    assert qa[Q_NEGATIVE].status == "ok"
    assert qa[Q_NEGATIVE].answer == NOT_FOUND

    # SKU 未找到：直接返回，不调用任何模型（需求 6.5）
    assert qa[Q_SKU_MISSING].status == "sku_not_found"
    assert "BRK-9999Z" in qa[Q_SKU_MISSING].answer
    assert chain.qa_calls[Q_SKU_MISSING] == []

    # 需要追问：列出年款选项，不调用模型（需求 6.6）
    assert qa[Q_CLARIFY].status == "needs_clarification"
    assert set(qa[Q_CLARIFY].options) == {"2020-2022款", "2023款起"}
    assert chain.qa_calls[Q_CLARIFY] == []


def test_single_group_report_files_and_metrics_match_results(chain: Chain) -> None:
    run_dir = chain.single_dir
    for name in ("report.json", "report.md", "results.jsonl"):
        assert (run_dir / name).is_file(), name

    rows = _read_jsonl(run_dir / "results.jsonl")
    report = _load_json(run_dir / "report.json")
    build = _load_json(chain.index_root / "latest" / "build.json")

    assert [row["question_id"] for row in rows] == [q["id"] for q in QUESTION_ROWS]
    assert report["environment"]["index_build_id"] == build["build_id"]
    assert report["subset"]["split_total"] == 3
    assert report["subset"]["overall"]["questions"] == 3
    assert report["subset"]["overall"]["positives"] == 2
    assert report["subset"]["overall"]["negatives"] == 1

    _assert_metrics_match(report["overall"], rows)
    synthetic = [row for row in rows if row["corpus_kind"] == "synthetic"]
    _assert_metrics_match(report["by_corpus_kind"]["synthetic"], synthetic)

    assert report["deterministic_checks"]["citation_valid"]["passed"] == 3
    # 带价格的题包括价格题本身，以及证据中带价格行的安装题，所以只断言全部通过、没有失败项
    price = report["deterministic_checks"]["price_matches_catalog"]
    assert price["checked"] >= 1
    assert price["passed"] == price["checked"]
    assert price["failed"] == []

    markdown = (run_dir / "report.md").read_text(encoding="utf-8")
    assert build["build_id"] in markdown
    assert "样本偏少" in markdown


def test_batch_writes_group_reports_and_comparison(chain: Chain) -> None:
    run_dir = chain.batch_dir
    comparison = (run_dir / "comparison.md").read_text(encoding="utf-8")
    assert "与基准组 default 的配对差值" in comparison

    for group in ("default", "rrf_k_20", "target_chars_300"):
        group_dir = run_dir / group
        for name in ("report.json", "report.md", "results.jsonl"):
            assert (group_dir / name).is_file(), f"{group}/{name}"
        assert group in comparison
        _assert_metrics_match(_load_json(group_dir / "report.json")["overall"], _read_jsonl(group_dir / "results.jsonl"))

    # 基准组与单组运行使用同一索引和配置，结果应逐题一致
    assert _read_jsonl(run_dir / "default" / "results.jsonl") == _read_jsonl(chain.single_dir / "results.jsonl")

    default = _load_json(run_dir / "default" / "report.json")
    assert default["environment"]["index_built_in_this_run"] is False
    assert default["environment"]["index_dir"].endswith("latest")
    assert default["config"]["changed_vs_pipeline"] == {}

    shared = _load_json(run_dir / "rrf_k_20" / "report.json")
    assert shared["environment"]["index_built_in_this_run"] is False
    assert shared["environment"]["index_dir"].endswith("latest")
    base_rrf_k = chain.base.pipeline.retrieval.rrf_k
    assert shared["config"]["changed_vs_pipeline"]["retrieval"]["rrf_k"] == [base_rrf_k, 20]

    # 切块参数不同的组重建索引，它的 build.json 计数应与 chunks.jsonl 一致
    rebuilt = _load_json(run_dir / "target_chars_300" / "report.json")
    assert rebuilt["environment"]["index_built_in_this_run"] is True
    assert rebuilt["environment"]["index_dir"].endswith("exp_target_chars_300")
    exp_dir = chain.index_root / "exp_target_chars_300"
    exp_build = _load_json(exp_dir / "build.json")
    assert exp_build["chunk_count"] == len(_read_jsonl(exp_dir / "chunks.jsonl")) > 0
    base_target = chain.base.pipeline.chunking.target_chars
    assert rebuilt["config"]["changed_vs_pipeline"]["chunking"]["target_chars"] == [base_target, 300]


def test_real_artifacts_directory_unchanged(chain: Chain) -> None:
    assert _real_artifacts_state() == chain.real_before
