"""问答引擎、环境变量加载与 Demo 问题的离线测试。不调用任何网络接口。"""

from __future__ import annotations

import ast
import asyncio
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

from autmod.config import RetrievalConfig
from autmod.envfile import load_env_file
from autmod.query.rag import (
    _ANSWER_SYSTEM,
    _REWRITE_SYSTEM,
    APPLICABILITY_NOTE,
    Evidence,
    HybridRetriever,
    QAEngine,
    check_applicability,
    fitment_scope,
    tokenize,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _no_global_sku_recognizer(monkeypatch):
    """build_engine（集成测试会调用）会设置 rag 模块的全局 SKU 识别器且不还原。
    本文件的分词用例按“没有识别器”的行为书写，所以每个用例开始前先清空，结束后由 monkeypatch 还原原值。"""
    from autmod.query import rag

    monkeypatch.setattr(rag, "_SKU_RECOGNIZER", None)


# ---------------------------------------------------------------- envfile
def test_load_env_file_sets_new_variables_and_returns_only_names(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(
        "# 注释\nAAA_KEY=secret-1\nexport BBB_KEY='quoted value'\n\nCCC_KEY=\"x=y\"\nbad line\n",
        encoding="utf-8",
    )
    for name in ("AAA_KEY", "BBB_KEY", "CCC_KEY"):
        monkeypatch.delenv(name, raising=False)

    loaded = load_env_file(env)

    assert sorted(loaded) == ["AAA_KEY", "BBB_KEY", "CCC_KEY"]
    import os

    assert os.environ["AAA_KEY"] == "secret-1"
    assert os.environ["BBB_KEY"] == "quoted value"
    assert os.environ["CCC_KEY"] == "x=y"  # 值里的等号保留


def test_load_env_file_does_not_override_existing_unless_asked(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("DEMO_VAR=from-file\n", encoding="utf-8")
    monkeypatch.setenv("DEMO_VAR", "from-shell")

    assert load_env_file(env) == []
    import os

    assert os.environ["DEMO_VAR"] == "from-shell"
    assert load_env_file(env, override=True) == ["DEMO_VAR"]
    assert os.environ["DEMO_VAR"] == "from-file"


def test_load_env_file_missing_file_is_not_an_error(tmp_path):
    assert load_env_file(tmp_path / "nope.env") == []


# ---------------------------------------------------------------- tokenizer
def test_tokenize_keeps_part_numbers_whole_and_drops_stopwords():
    tokens = tokenize("零件号 080-60A 多少钱？")
    assert "080-60a" in tokens  # 整体保留，用于精确匹配
    assert "多少" not in tokens
    assert all(len(t) > 1 for t in tokens)


def test_tokenize_lowercases_english():
    assert "banjo" in tokenize("Banjo bolt")


# ---------------------------------------------------------------- retrieval
@dataclass
class _Chunk:
    chunk_id: str
    source_name: str
    heading_path: tuple[str, ...]
    text: str


@dataclass
class _Item:
    chunk: _Chunk
    vector: np.ndarray


def _item(i: int, text: str, vec: list[float], source: str = "doc.txt") -> _Item:
    return _Item(_Chunk(f"c#{i:04d}", source, (), text), np.array(vec, dtype=np.float32))


CFG = RetrievalConfig(top_k=3, min_filtered=0, m_evidence=3, lexical_top_k=3, rrf_k=60, fusion_top_n=5)


def test_hybrid_retriever_rrf_prefers_chunk_found_by_both_signals():
    items = [
        _item(0, "banjo bolt crimp washer install caliper", [1.0, 0.0]),  # 向量 + 关键词都命中
        _item(1, "unrelated shipping policy text", [0.9, 0.1]),  # 只有向量接近
        _item(2, "banjo fitting torque", [0.0, 1.0]),  # 只有关键词接近
    ]
    retriever = HybridRetriever(items, CFG)

    result = retriever.search(np.array([1.0, 0.0]), tokenize("banjo bolt washer"))

    assert result.evidence[0].chunk_id == "c#0000"
    assert [e.cid for e in result.evidence] == [1, 2, 3]  # 编号从 1 连续
    assert result.evidence[0].fused_score > result.evidence[-1].fused_score


def test_hybrid_retriever_works_without_query_tokens():
    items = [_item(0, "alpha", [1.0, 0.0]), _item(1, "beta", [0.0, 1.0])]
    result = HybridRetriever(items, CFG).search(np.array([0.0, 1.0]), [])
    assert result.evidence[0].chunk_id == "c#0001"
    assert result.lexical_candidates == 0


def test_hybrid_retriever_rejects_empty_or_unvectorized_index():
    with pytest.raises(ValueError):
        HybridRetriever([], CFG)
    with pytest.raises(ValueError):
        HybridRetriever([_Item(_Chunk("c", "d", (), "t"), None)], CFG)  # type: ignore[arg-type]


# ---------------------------------------------------------------- engine
class _FakeGateway:
    """可配置的假网关：记录调用，按需失败或报告缺密钥。"""

    def __init__(self, *, missing: list[str] | None = None, chat_error: Exception | None = None):
        self._missing = missing or []
        self._chat_error = chat_error
        self.chat_calls = 0
        self.closed = False

    def missing_credentials(self) -> list[str]:
        return self._missing

    async def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]

    async def chat(self, messages, **_):
        self.chat_calls += 1
        if self._chat_error:
            raise self._chat_error
        return "结论 [C1]。另有无效引用 [C9]。"

    async def aclose(self):
        self.closed = True


def _engine(gateway: _FakeGateway) -> QAEngine:
    items = [_item(0, "banjo bolt crimp washer", [1.0, 0.0]), _item(1, "other", [0.0, 1.0])]
    return QAEngine(HybridRetriever(items, CFG), lambda: gateway)


def test_engine_reports_missing_keys_without_calling_models():
    gw = _FakeGateway(missing=["对话模型缺少 API 密钥：环境变量 DEEPSEEK_API_KEY 未设置或为空。"])
    result = _engine(gw).ask("banjo?")

    assert result.status == "retrieval_failed"
    assert "DEEPSEEK_API_KEY" in (result.error or "")
    assert gw.chat_calls == 0
    assert gw.closed  # 即使提前返回也要关闭客户端


def test_engine_marks_generation_failure_and_keeps_evidence():
    gw = _FakeGateway(chat_error=ConnectionError("boom"))
    result = _engine(gw).ask("banjo bolt?")

    assert result.status == "generation_failed"
    assert result.answer is None
    assert "boom" in (result.error or "")
    assert result.evidence  # 检索到的证据仍然保留，页面可以展示
    assert result.rewrite_error  # 改写同样失败，需要记录
    assert gw.closed


def test_engine_deletes_invalid_citations_and_marks_partially_verified():
    """需求 8.3：答案里的引用编号不在证据集中时，删除该编号，并把状态设为“部分可核实”。"""
    result = _engine(_FakeGateway()).ask("banjo bolt?")

    assert result.status == "partially_verified"
    assert result.cited == [1]
    assert result.deleted_citations == [9]
    assert "[C9]" not in (result.answer or "")  # 无效编号已从文字里删除
    assert "[C1]" in (result.answer or "")  # 有效编号保留


def test_citations_to_show_includes_top_n_and_cited_extras():
    result = _engine(_FakeGateway()).ask("banjo bolt?")
    shown = [e.cid for e in result.citations_to_show(top_n=1)]
    assert shown == [1]


# ---------------------------------------------------------------- demo questions
def _demo_questions() -> list[dict]:
    tree = ast.parse((PROJECT_ROOT / "src/autmod/ui/app.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "DEMO_QUESTIONS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("app.py 里没有 DEMO_QUESTIONS")


def test_demo_questions_are_well_formed_and_cover_every_category():
    questions = _demo_questions()
    ids = [q["id"] for q in questions]
    assert len(ids) == len(set(ids)), "id 不能重复"
    assert len({q["question"] for q in questions}) == len(questions), "问题不能重复"

    categories = {q["category"] for q in questions}
    # 与界面下拉框的类别一一对应：选任何一个类别都至少有一个问题
    assert categories == {"vehicle_compatibility", "sku_query", "pricing", "installation", "troubleshooting"}
    for q in questions:
        assert q["source"].startswith("fj_"), f"{q['id']} 缺少 source"


def test_demo_questions_only_reference_documents_that_have_indexed_chunks():
    chunks_file = PROJECT_ROOT / "artifacts/index_builds/latest/chunks.jsonl"
    if not chunks_file.exists():
        pytest.skip("本地没有构建索引")
    import json

    sources = {json.loads(line)["source_name"] for line in chunks_file.read_text(encoding="utf-8").splitlines() if line}
    for q in _demo_questions():
        assert any(name.startswith(q["source"]) for name in sources), f"{q['id']} 引用的 {q['source']} 没有任何入库内容"


def test_demo_questions_do_not_use_known_unanswerable_terms():
    text = " ".join(q["question"] for q in _demo_questions())
    for banned in ("BRK-1234A", "BRK1234A", "D90"):
        assert banned not in text, f"{banned} 不在语料中，不能作为 Demo 问题"


# ---------------------------------------------------------------- 页面上建议用户提的问题
def _app_tree() -> ast.Module:
    return ast.parse((PROJECT_ROOT / "src/autmod/ui/app.py").read_text(encoding="utf-8"))


def _demo_line_range(tree: ast.Module) -> range:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "DEMO_QUESTIONS" for t in node.targets):
            return range(node.lineno, node.end_lineno + 1)
    raise AssertionError("app.py 里没有 DEMO_QUESTIONS")


def test_app_has_no_hardcoded_questions_outside_demo_questions():
    """页面里建议用户提的问题只能来自 DEMO_QUESTIONS。

    历史上示例按钮和输入框提示各自写死了几个问题，其中没有一个能在知识库里找到答案，
    也不受 check_demo_questions.py 检查。这里禁止页面里再出现 DEMO_QUESTIONS 之外的问句。
    """
    tree = _app_tree()
    allowed = _demo_line_range(tree)
    offenders = [
        (node.lineno, node.value[:60])
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.lineno not in allowed
        and "？" in node.value
    ]
    assert not offenders, f"页面里有未经验证的问句：{offenders}"


def test_example_questions_are_a_subset_of_demo_questions_and_cover_all_categories():
    tree = _app_tree()
    ids = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "EXAMPLE_QUESTION_IDS" for t in node.targets):
            ids = ast.literal_eval(node.value)
    assert ids, "app.py 里没有 EXAMPLE_QUESTION_IDS"

    by_id = {q["id"]: q for q in _demo_questions()}
    assert set(ids) <= set(by_id), f"示例里有不在 DEMO_QUESTIONS 中的 id：{set(ids) - set(by_id)}"
    assert len(ids) == len(set(ids)), "示例 id 不能重复"
    assert {by_id[i]["category"] for i in ids} == {q["category"] for q in by_id.values()}, "示例应覆盖每个类别"


# ---------------------------------------------------------------- Demo 检查脚本的判断逻辑
def _gate():
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_demo_questions", PROJECT_ROOT / "scripts/check_demo_questions.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


@pytest.mark.parametrize(
    "answer,expected",
    [
        ("知识库中没有找到 FJ40 轮毂尺寸的信息。", True),
        ("**结论：** 知识库中没有找到 JT 套件的完整零件清单。", True),
        ("### 结论\n知识库中没有找到相关内容", True),
        ("- 知识库中没有找到相关内容", True),
        # 好答案只是在后面说明局部缺口，不能被当成“没找到”
        ("080-06A 售价 $60.99 [C1]。补充：知识库中没有找到二手件价格。", False),
        ("适用于 FJ40/55，1970–1975 年 [C1]。\n\n另外知识库中没有找到扭矩值。", False),
        ("**结论：** 080-60A 是车轮螺栓 [C1]。", False),
    ],
)
def test_gate_not_found_detection(answer, expected):
    assert _gate().is_not_found(answer) is expected


# ---------------------------------------------------------------- 检索器行为快照（改动检索器前记录）
def _snapshot_items():
    """固定的合成数据：8 个块，向量由固定种子生成，文字里放了几组关键词。"""
    rng = np.random.default_rng(20260101)
    texts = [
        "banjo bolt crimp washer install caliper",
        "unrelated shipping policy text",
        "banjo fitting torque specification",
        "front disc brake conversion kit parts list",
        "wheel stud OEM 36mm price",
        "rear axle repair manual reprint",
        "steering damper installation guide",
        "carburetor rebuild stumble hesitate",
    ]
    return [_item(i, t, list(rng.normal(size=6))) for i, t in enumerate(texts)]


_SNAPSHOT_CFG = RetrievalConfig(top_k=5, min_filtered=0, m_evidence=5, lexical_top_k=5, rrf_k=60, fusion_top_n=10)


SNAPSHOT_ORDER = ["c#0000", "c#0002", "c#0006", "c#0001", "c#0003"]
SNAPSHOT_SCORES = [0.032787, 0.032258, 0.015873, 0.015625, 0.015385]


def test_retriever_default_behavior_is_unchanged_by_optional_arguments():
    """快照：不传可选参数时，检索结果的顺序与融合分必须保持不变。

    这条测试在给检索器加过滤、SKU 纳入之前记录。以后改检索器，这条失败就说明旧行为被破坏了。
    """
    items = _snapshot_items()
    retriever = HybridRetriever(items, _SNAPSHOT_CFG)
    query_vec = np.array(items[0].vector, dtype=np.float32) + 0.05
    result = retriever.search(query_vec, tokenize("banjo bolt washer"))

    assert [e.chunk_id for e in result.evidence] == SNAPSHOT_ORDER
    assert [round(e.fused_score, 6) for e in result.evidence] == SNAPSHOT_SCORES


def _forced_items():
    texts = [f"chunk number {i} about brakes" for i in range(12)]
    rng = np.random.default_rng(7)
    return [_item(i, t, list(rng.normal(size=6))) for i, t in enumerate(texts)]


_FORCE_CFG = RetrievalConfig(top_k=10, min_filtered=0, m_evidence=4, lexical_top_k=10, rrf_k=60, fusion_top_n=10)


def test_forced_sku_chunks_come_first_but_never_fill_the_whole_evidence_set():
    items = _forced_items()
    retriever = HybridRetriever(items, _FORCE_CFG)
    result = retriever.search(np.array(items[0].vector, dtype=np.float32), tokenize("brakes"), forced=list(range(5, 12)))
    ids = [e.chunk_id for e in result.evidence]
    assert len(ids) == 4
    assert ids[:2] == ["c#0005", "c#0006"]  # 名额的一半（4 个名额取 2 个）
    assert any(i not in {f"c#{n:04d}" for n in range(5, 12)} for i in ids), "语义检索的结果被 SKU 块全部挤掉了"


def test_allowed_mask_excludes_chunks_before_ranking():
    items = _forced_items()
    allowed = np.zeros(len(items), dtype=bool)
    allowed[[3, 4, 5]] = True
    result = HybridRetriever(items, _FORCE_CFG).search(np.array(items[0].vector, dtype=np.float32), tokenize("brakes"), allowed=allowed)
    assert {e.chunk_id for e in result.evidence} <= {"c#0003", "c#0004", "c#0005"}
    assert len(result.evidence) == 3  # 掩码之外的块不会补位


def test_trimmed_texts_replace_the_evidence_text():
    items = _forced_items()
    result = HybridRetriever(items, _FORCE_CFG).search(
        np.array(items[0].vector, dtype=np.float32), tokenize("brakes"), texts={0: "裁剪后的文字"}
    )
    top = next(e for e in result.evidence if e.chunk_id == "c#0000")
    assert top.text == "裁剪后的文字"


# ---------------------------------------------------------------- SKU 整词（需求 7.10）
@pytest.fixture
def sku_tokens():
    from autmod.ingest.sku_prefix import KnownSkuRecognizer
    from autmod.query import rag

    rag.set_sku_recognizer(KnownSkuRecognizer.from_file(PROJECT_ROOT / "config/sku_prefixes.yaml"))
    yield
    rag.set_sku_recognizer(None)  # 不影响其他测试


def test_sku_variants_produce_the_same_whole_token(sku_tokens):
    """BRK-1234A、brk 1234a、BRK1234A 只得到一个词项，不再拆成 brk、1234a（需求 7.10）。"""
    for text in ("BRK-1234A 多少钱？", "brk 1234a 多少钱？", "BRK1234A 多少钱？"):
        assert tokenize(text) == ["sku:brk1234a"], text


def test_real_part_numbers_get_whole_tokens_too(sku_tokens):
    assert "sku:08060a" in tokenize("零件号 080-60A")
    assert "sku:08060a" in tokenize("080-60a")  # 大小写不敏感
    # B 类供应商编号必须带横杠（080-60A）：识别规则见 ingest/sku_prefix.py，空格写法 "080 60a" 不是合法编号
    assert not any(t.startswith("sku:") for t in tokenize("080 60a"))


def test_sku_token_matches_across_spellings_in_bm25(sku_tokens):
    """文档里写 BRK-1234C（横杠），问题里写 brk 1234c（空格），BM25 要能命中。"""
    items = [
        _item(0, "BRK-1234C 后刹车片套装 价格 980", [1.0, 0.0, 0.0]),
        _item(1, "BRK-1234A 前刹车片套装 价格 1280", [0.0, 1.0, 0.0]),
        _item(2, "完全无关的内容", [0.0, 0.0, 1.0]),
    ]
    retriever = HybridRetriever(items, CFG)
    result = retriever.search(np.array([0.0, 0.0, 1.0]), tokenize("brk 1234c"))
    top_by_bm25 = max(result.evidence, key=lambda e: e.bm25_score)
    assert top_by_bm25.chunk_id == "c#0000"


def test_chunk_without_the_code_gets_no_keyword_score_from_its_prefix(sku_tokens):
    """不含该编码的块不因 brk 得分：它有 brk 字样，但没有编码（需求 7.10）。"""
    items = [
        _item(0, "BRK 系列刹车片 目录 价格 980", [1.0, 0.0, 0.0]),
        _item(1, "BRK-1234A 前刹车片套装 价格 1280", [0.0, 1.0, 0.0]),
        _item(2, "完全无关的内容", [0.0, 0.0, 1.0]),
    ]
    result = HybridRetriever(items, CFG).search(np.array([0.0, 0.0, 1.0]), tokenize("brk1234a 多少钱？"))
    scores = {e.chunk_id: e.bm25_score for e in result.evidence}
    assert scores["c#0000"] == 0.0
    assert scores["c#0001"] > 0
    assert result.lexical_candidates == 1


def test_sku_in_file_name_does_not_score_chunks_that_lack_the_code(sku_tokens):
    """文件名里的编码不计入：同一文件里不含该编码的块不得分（demo_090_md_brk1234a 的情况）。"""
    name = "demo_090_md_brk1234a_install_guide.md"
    items = [
        _item(0, "安装步骤：拆下旧刹车片，清洁卡钳支架。", [1.0, 0.0], source=name),
        _item(1, "零件表 BRK-1234A 前刹车片 价格 1280", [0.0, 1.0], source=name),
        _item(2, "完全无关的内容", [0.5, 0.5], source="other.md"),  # 第三个文档，让 BM25 的 IDF 为正
    ]
    result = HybridRetriever(items, CFG).search(np.array([1.0, 0.0]), tokenize("BRK-1234A 多少钱？"))
    scores = {e.chunk_id: e.bm25_score for e in result.evidence}
    assert scores["c#0000"] == 0.0
    assert scores["c#0001"] > 0


def test_no_recognizer_means_no_sku_tokens():
    assert not any(t.startswith("sku:") for t in tokenize("BRK-1234A"))


# ---------------------------------------------------------------- 阈值判断（需求 7.8）
THRESHOLD_CFG = RetrievalConfig(top_k=3, min_filtered=0, m_evidence=2, lexical_top_k=3, rrf_k=60, fusion_top_n=5)


class _RecordingGateway:
    """桩网关：查询向量固定；改写返回固定关键词，答案生成返回固定引用。记下每次对话调用的系统提示词。"""

    def __init__(self, query_vec: list[float], answer: str = "结论 [C1]。") -> None:
        self._query_vec = query_vec
        self._answer = answer
        self.chat_systems: list[str] = []

    async def embed(self, texts):
        return [list(self._query_vec) for _ in texts]

    async def chat(self, messages, **_):
        system = messages[0].content
        self.chat_systems.append(system)
        return "banjo bolt washer" if system == _REWRITE_SYSTEM else self._answer

    def answer_calls(self) -> int:
        return sum(1 for s in self.chat_systems if s == _ANSWER_SYSTEM)


def _unit(cos: float) -> list[float]:
    """与查询向量 [1, 0] 的余弦相似度为 cos 的二维单位向量。"""
    return [cos, (1.0 - cos * cos) ** 0.5]


def _single_hit_items(cos: float) -> list[_Item]:
    """第一个块与问题关键词一致且向量相似度为 cos；其余两个块向量远、也不含问题词。"""
    return [
        _item(0, "banjo bolt crimp washer", _unit(cos)),
        _item(1, "torque chart for hubs", _unit(-0.5)),
        _item(2, "shipping policy", _unit(-0.9)),
    ]


def test_threshold_refuses_and_skips_answer_generator_when_best_match_is_weak():
    gw = _RecordingGateway(query_vec=[1.0, 0.0])
    engine = QAEngine(HybridRetriever(_single_hit_items(0.3), THRESHOLD_CFG), lambda: gw, min_relevance=0.5)

    result = engine.ask("banjo bolt?")

    assert result.status == "no_reliable_answer"
    assert gw.answer_calls() == 0
    assert gw.chat_systems == [_REWRITE_SYSTEM]  # 除改写外没有任何对话调用
    assert result.cited == []
    relevance = result.trace()["relevance"]
    assert relevance["refused"] is True
    assert relevance["min_relevance"] == 0.5
    assert relevance["top_vector_score"] == pytest.approx(0.3, abs=1e-3)


def test_threshold_lets_strong_match_reach_the_answer_generator():
    gw = _RecordingGateway(query_vec=[1.0, 0.0])
    engine = QAEngine(HybridRetriever(_single_hit_items(0.8), THRESHOLD_CFG), lambda: gw, min_relevance=0.5)

    result = engine.ask("banjo bolt?")

    assert result.status == "ok"
    assert gw.answer_calls() == 1
    assert result.cited == [1]
    assert result.trace()["relevance"]["refused"] is False


@pytest.mark.parametrize("cos", [0.01, -0.2])
def test_default_threshold_zero_never_refuses_on_relevance(cos):
    """默认阈值为 0：即使最高相似度接近 0 或为负，也不因阈值拒答，行为与阈值关闭时一致。"""
    gw = _RecordingGateway(query_vec=[1.0, 0.0])
    engine = QAEngine(HybridRetriever(_single_hit_items(cos), THRESHOLD_CFG), lambda: gw)

    result = engine.ask("banjo bolt?")

    assert result.status == "ok"
    assert gw.answer_calls() == 1
    relevance = result.trace()["relevance"]
    assert relevance["min_relevance"] == 0.0
    assert relevance["refused"] is False


def test_threshold_uses_best_candidate_even_if_rrf_cut_it_from_evidence():
    """最相似的块因关键词分低而没进入证据集时，阈值仍按候选池的最高相似度判断，不因此拒答。"""
    items = [
        _item(0, "shipping policy", [1.0, 0.0]),  # 向量最相似，但不含问题里的词
        _item(1, "banjo bolt washer", [0.0, 1.0]),  # 只有关键词命中
        _item(2, "torque chart for hubs", [-1.0, 0.0]),
    ]
    cfg = RetrievalConfig(top_k=3, min_filtered=0, m_evidence=1, lexical_top_k=3, rrf_k=60, fusion_top_n=5)
    gw = _RecordingGateway(query_vec=[1.0, 0.0])
    engine = QAEngine(HybridRetriever(items, cfg), lambda: gw, min_relevance=0.5)

    result = engine.ask("banjo bolt?")

    assert [e.chunk_id for e in result.evidence] == ["c#0001"]
    assert result.trace()["relevance"]["top_vector_score"] == pytest.approx(1.0, abs=1e-3)
    assert result.status == "ok"
    assert gw.answer_calls() == 1


# ---------------------------------------------------------------- 适用说明（需求 8.8）
FITMENT_2017 = "车型: Land Rover Defender 90；年款: 2017款起；配置: 2.2T 柴油；适配结论: 不可直接安装；说明: 卡钳规格不同"
FITMENT_NO_YEAR = "车型: Land Rover Defender 90；年款: 未说明；配置: 未说明；适配结论: 可直接安装；说明: 原厂规格"


def _fitment_text(*rows: str) -> str:
    return "表头：车型；年款；配置；适配结论；说明\n" + "\n".join(rows)


def _evidence(text: str) -> list[Evidence]:
    return [
        Evidence(
            cid=1,
            chunk_id="c#0000",
            source_name="fitment.xlsx",
            heading_path=(),
            text=text,
            vector_score=0.9,
            bm25_score=0.0,
            fused_score=0.1,
        )
    ]


def test_fitment_scope_reads_years_and_configs_from_verdict_rows():
    has_fitment, years, configs = fitment_scope(_fitment_text(FITMENT_2017))
    assert has_fitment is True
    assert years == ["2017款起"]
    assert configs == ["2.2T"]


def test_fitment_scope_ignores_text_without_verdict_column():
    assert fitment_scope("年款: 2017款起\n配置: 2.2T") == (False, [], [])
    assert fitment_scope("表头：车型；年款；价格\n车型: Defender；年款: 2017款起；价格: 980") == (False, [], [])


def test_fitment_scope_only_counts_the_fitment_conclusion_column():
    """只认“适配结论”列；其他表格的“结论”列不算适配结论。"""
    assert fitment_scope("表头：车型；年款；结论\n车型: 测试车；年款: 2017款起；结论: 可装") == (False, [], [])


@pytest.mark.parametrize("answer", ["可直接安装 [C1]。", "不可直接安装 [C1]，卡钳规格不同。"])
def test_applicability_triggers_when_answer_has_no_year_config_or_unspecified(answer):
    check = check_applicability(answer, _evidence(_fitment_text(FITMENT_2017)))
    assert check.triggered is True
    assert check.missing == ("年款", "配置")
    assert check.trace()["evidence_years"] == ["2017款起"]


@pytest.mark.parametrize(
    "answer",
    [
        "2017款起不可直接安装 [C1]。",  # 四位年款
        "19-22款不可直接安装 [C1]。",  # 两位年款写法
        "2.2T 柴油不可直接安装 [C1]。",  # 排量
        "只适用于四驱车型 [C1]。",  # 驱动形式
        "年款原文未说明，可直接安装 [C1]。",  # 已写“未说明”
    ],
)
def test_applicability_does_not_trigger_when_answer_already_states_year_config_or_unspecified(answer):
    assert check_applicability(answer, _evidence(_fitment_text(FITMENT_2017))).triggered is False


def test_applicability_records_partial_omission_without_appending():
    check = check_applicability("2.2T 柴油可直接安装 [C1]。", _evidence(_fitment_text(FITMENT_2017)))
    assert check.triggered is False
    assert check.missing == ("年款",)


def test_applicability_skips_fitment_rows_without_year_or_config():
    check = check_applicability("可直接安装 [C1]。", _evidence(_fitment_text(FITMENT_NO_YEAR)))
    assert check.triggered is False
    assert check.reason == "适配结论行没有年款或配置"


def test_applicability_skips_evidence_without_fitment_rows():
    prose = _evidence("该件价格 980 元，含税。")
    check = check_applicability("价格 980 元 [C1]。", prose)
    assert check.triggered is False
    assert check.reason == "证据中没有适配结论行"


def test_applicability_skips_not_found_answer():
    check = check_applicability("知识库中没有找到该车型的适配结论。", _evidence(_fitment_text(FITMENT_2017)))
    assert check.triggered is False
    assert check.reason == "答案为未找到，不附加说明"


def _fitment_engine(answer: str) -> QAEngine:
    items = [_item(0, _fitment_text(FITMENT_2017), [1.0, 0.0]), _item(1, "无关的运费说明", [0.0, 1.0])]
    gw = _RecordingGateway(query_vec=[1.0, 0.0], answer=answer)
    return QAEngine(HybridRetriever(items, THRESHOLD_CFG), lambda: gw)


def test_engine_appends_note_and_records_trace_when_answer_omits_year_and_config():
    result = _fitment_engine("不可直接安装 [C1]。").ask("Defender 90 能不能装？")
    assert result.status == "ok"
    assert result.answer == f"不可直接安装 [C1]。\n\n{APPLICABILITY_NOTE}"
    assert result.cited == [1]  # 追加的说明不含引用，引用集合不变
    applicability = result.trace()["applicability"]
    assert applicability["triggered"] is True
    assert applicability["fitment_cids"] == [1]
    assert applicability["evidence_years"] == ["2017款起"]


def test_engine_leaves_answer_unchanged_when_year_is_stated():
    result = _fitment_engine("2017款起不可直接安装 [C1]。").ask("Defender 90 能不能装？")
    assert result.answer == "2017款起不可直接安装 [C1]。"
    assert result.trace()["applicability"]["triggered"] is False
