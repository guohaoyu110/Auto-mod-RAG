"""问答接口（任务 10）。用假引擎或临时索引加桩网关，不调用任何真实模型。追踪文件写到临时目录，不碰 artifacts/。"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from autmod.api import app as api
from autmod.config import PROJECT_ROOT, load_config
from autmod.ingest.chunk import KnowledgeChunk
from autmod.ingest.index_build import IndexBuild, KnowledgeChunkWithVector
from autmod.query import rag as rag_module
from autmod.query.rag import Evidence, QAResult, build_engine as real_build_engine

ANSWER_TEXT = "ANSWER-BODY-XYZ [C1]"
# 带“生效”标记的日期，evidence_facts 会识别为 2025-08-01
EVIDENCE_TEXT = "生效日期：2025年8月1日。EVIDENCE-BODY-XYZ BRK-1234A 价格 ¥1200 含税"


def _result(status="ok", answer=ANSWER_TEXT, options=None, error=None) -> QAResult:
    evidence = [
        Evidence(cid=1, chunk_id="c#1", source_name="doc.csv", heading_path=("章",), text=EVIDENCE_TEXT,
                 vector_score=0.5, bm25_score=1.0, fused_score=0.03),
    ]
    evidence += [
        Evidence(cid=i, chunk_id=f"c#{i}", source_name="doc.csv", heading_path=("章",), text=f"证据{i}",
                 vector_score=0.4, bm25_score=0.0, fused_score=0.02)
        for i in range(2, 5)
    ]
    return QAResult(
        question="q", status=status, answer=answer, error=error,
        evidence=evidence if status == "ok" else [], cited=[1],
        rewrite_keywords="", rewrite_error=None, trace_id="QA-test", created_at="now", elapsed_s=0.1,
        deleted_citations=[9] if status == "ok" else [], options=options or [],
    )


class _FakeEngine:
    def __init__(self, result: QAResult) -> None:
        self.result = result
        self.calls: list[str] = []

    def ask(self, question: str) -> QAResult:
        self.calls.append(question)
        return dataclasses.replace(self.result, question=question)


@pytest.fixture(autouse=True)
def _skip_dotenv(monkeypatch):
    """测试不加载项目根目录的 .env（里面是真实密钥），启动时也不读取它。"""
    monkeypatch.setattr(api, "load_env_file", lambda *a, **k: [])


CONFIG_EMBEDDING_MODEL = "bge-m3"  # 测试中替换真实配置里的向量模型名


class _StubGateway:
    """桩网关：不联网，只记录调用次数并返回固定内容。"""

    def __init__(self) -> None:
        self.embed_calls = 0
        self.chat_calls = 0

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.embed_calls += 1
        return [[1.0, 0.0, 0.0] for _ in texts]

    async def chat(self, messages, **_) -> str:
        self.chat_calls += 1
        return "前刹车片需先拆下车轮 [C1]"


def _write_index(directory: Path, embedding_model: str) -> None:
    """在临时目录写两个知识块的索引构建版本，使用 IndexBuild.save 的正式格式。"""
    chunks = [
        KnowledgeChunkWithVector(
            chunk=KnowledgeChunk(
                chunk_id="brake#0001",
                doc_id="doc_brake",
                source_name="brake_guide.md",
                heading_path=("刹车片更换",),
                text="前刹车片更换：先拆下车轮，再拆卡钳，最后更换刹车片。",
                locations=("第1段",),
                segment_type="prose",
                knowledge_category="安装指导",
            ),
            vector=np.array([1.0, 0.0, 0.0], dtype=np.float32),
        ),
        KnowledgeChunkWithVector(
            chunk=KnowledgeChunk(
                chunk_id="price#0001",
                doc_id="doc_price",
                source_name="price_list.md",
                text="减震器报价不含安装。",
                locations=("第2段",),
                segment_type="prose",
                knowledge_category="报价规则",
            ),
            vector=np.array([0.0, 1.0, 0.0], dtype=np.float32),
        ),
    ]
    IndexBuild(
        build_id="test-build",
        created_at="2026-01-01T00:00:00+00:00",
        pipeline_config_hash="0" * 64,
        embedding_model=embedding_model,
        embedding_dim=3,
        chunks=chunks,
    ).save(directory, corpus_manifest_version="test")


def _patch_real_engine(monkeypatch, tmp_path) -> _StubGateway:
    """让启动流程装配真实的 build_engine，但模型网关换成桩；配置中的向量模型名换成 CONFIG_EMBEDDING_MODEL。"""
    monkeypatch.chdir(PROJECT_ROOT)  # 元数据路径（别名表等）是相对路径
    # build_engine 会设置两个进程级全局的 SKU 识别器；先记下原值，测试结束后由 monkeypatch 还原，避免影响其他测试
    monkeypatch.setattr(rag_module, "_SKU_RECOGNIZER", rag_module._SKU_RECOGNIZER)
    monkeypatch.setattr(rag_module.QAEngine, "_price_recognizer", rag_module.QAEngine._price_recognizer)
    monkeypatch.setattr(api, "TRACE_DIR", tmp_path / "traces")
    stub = _StubGateway()
    monkeypatch.setattr(
        api, "build_engine", lambda index, config: real_build_engine(index, config, gateway_factory=lambda: stub)
    )
    real = load_config()
    models = dataclasses.replace(
        real.models,
        backend="openai",
        openai=dataclasses.replace(real.models.openai, embedding_model=CONFIG_EMBEDDING_MODEL),
    )
    config = dataclasses.replace(real, models=models)
    monkeypatch.setattr(api, "load_config", lambda *a, **k: config)
    return stub


@pytest.fixture
def index_app(monkeypatch, tmp_path):
    """用临时索引目录启动真实的 lifespan 与 build_engine，只替换网关（桩）和配置中的向量模型名。

    返回 start(index_model)：索引记录的向量模型为 index_model，配置的向量模型为 CONFIG_EMBEDDING_MODEL。
    start 返回 (TestClient, 桩网关)。
    """
    stub = _patch_real_engine(monkeypatch, tmp_path)

    with ExitStack() as stack:

        def start(index_model: str) -> tuple[TestClient, _StubGateway]:
            index_dir = tmp_path / f"index_{index_model}"
            _write_index(index_dir, index_model)
            monkeypatch.setenv("INDEX_BUILD_DIR", str(index_dir))
            return stack.enter_context(TestClient(api.app)), stub

        yield start


@pytest.fixture
def client(monkeypatch, tmp_path):
    """跳过真实的启动加载，直接装入假状态。C1 所在的知识块有两个位置。"""
    state = api._State(
        config=SimpleNamespace(models=SimpleNamespace(backend="openai", embedding_model="m1")),
        index=SimpleNamespace(build_id="b1", embedding_model="m1"),
        engine=_FakeEngine(_result()),
        chunks_by_id={"c#1": SimpleNamespace(chunk_id="c#1", locations=("p3", "p4"))},
    )
    monkeypatch.setattr(api, "load_state", lambda *a, **k: state)
    monkeypatch.setattr(api, "TRACE_DIR", tmp_path / "traces")
    with TestClient(api.app) as c:
        yield c, state


def test_health_reports_backend_index_embedding_model_and_consistency(client):
    c, _ = client
    body = c.get("/v1/health").json()
    assert body["backend"] == "openai"
    assert body["index_build_id"] == "b1"
    assert body["index_loaded"] is True
    assert body["embedding_model"] == "m1"
    assert body["embedding_mismatch"] is False


@pytest.mark.parametrize("payload", [{"question": ""}, {"question": "   "}, {"question": "我" * 501}, {}, {"question": 123}])
def test_invalid_questions_get_422_before_any_model_call_or_trace(client, tmp_path, payload):
    c, state = client
    assert c.post("/v1/ask", json=payload).status_code == 422
    assert state.engine.calls == []
    assert not (tmp_path / "traces").exists()


def test_non_json_body_is_400(client):
    c, state = client
    assert c.post("/v1/ask", content=b"not json").status_code == 400
    assert state.engine.calls == []


def test_ask_returns_answer_status_deleted_citations_sources_and_trace_id(client):
    c, state = client
    response = c.post("/v1/ask", json={"question": "080-06A 多少钱"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"answer", "status", "error", "options", "deleted_citations", "sources", "trace_id", "trace_saved"}
    assert body["answer"] == ANSWER_TEXT
    assert body["status"] == "ok"
    assert body["deleted_citations"] == ["C9"]
    assert body["trace_id"] == "QA-test"
    assert body["trace_saved"] is True
    assert [s["id"] for s in body["sources"]] == ["C1", "C2", "C3"]  # 前 3 条，与界面一致
    assert state.engine.calls == ["080-06A 多少钱"]


def test_each_source_has_document_location_effective_date_and_excerpt(client):
    c, _ = client
    sources = c.post("/v1/ask", json={"question": "q"}).json()["sources"]
    assert sources[0] == {
        "id": "C1",
        "chunk_id": "c#1",
        "source_name": "doc.csv",
        "location": "p3、p4",
        "effective_date": "2025-08-01",
        "excerpt": EVIDENCE_TEXT,
    }
    # 索引里没有位置、正文没有日期时写“未说明”，不留空
    assert sources[1]["location"] == "未说明"
    assert sources[1]["effective_date"] == "未说明"


def test_clarification_passes_through_with_options_and_no_sources(client):
    c, state = client
    state.engine.result = _result("needs_clarification", "请先确认年款", ["2012-2016款", "2017款起"])
    body = c.post("/v1/ask", json={"question": "D90 能装吗"}).json()
    assert body["status"] == "needs_clarification"
    assert body["options"] == ["2012-2016款", "2017款起"]
    assert body["sources"] == []
    assert body["trace_saved"] is True


def test_trace_is_saved_under_trace_id_with_question_status_and_candidate_ids(client, tmp_path):
    c, _ = client
    body = c.post("/v1/ask", json={"question": "080-06A 多少钱"}).json()
    path = tmp_path / "traces" / f"{body['trace_id']}.json"
    assert path.is_file()
    raw = path.read_text(encoding="utf-8")
    record = json.loads(raw)
    assert record["trace_id"] == "QA-test"
    assert record["question"] == "080-06A 多少钱"
    assert record["answer_status"] == "ok"
    assert record["candidate_chunk_ids"] == ["c#1", "c#2", "c#3", "c#4"]
    assert isinstance(record["elapsed_s"], float)
    # 追踪文件不含答案文字和证据原文，也不含提示词
    assert "ANSWER-BODY-XYZ" not in raw
    assert "EVIDENCE-BODY-XYZ" not in raw
    assert "<evidence>" not in raw


def test_api_keys_in_error_text_are_replaced_in_trace_file(client, tmp_path, monkeypatch):
    c, state = client
    key = "sk-test-SECRET-0123456789"
    monkeypatch.setenv("DEEPSEEK_API_KEY", key)
    state.engine.result = _result("generation_failed", answer=None, error=f"401 鉴权失败，密钥为 {key}")
    body = c.post("/v1/ask", json={"question": "q"}).json()
    assert body["trace_saved"] is True
    raw = (tmp_path / "traces" / "QA-test.json").read_text(encoding="utf-8")
    assert key not in raw
    assert "***" in raw


def test_trace_save_failure_is_reported_and_answer_is_still_returned(client, tmp_path, monkeypatch):
    c, _ = client
    blocked = tmp_path / "blocked"
    blocked.write_text("这是一个普通文件，不能作为目录", encoding="utf-8")
    monkeypatch.setattr(api, "TRACE_DIR", blocked)
    response = c.post("/v1/ask", json={"question": "q"})
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == ANSWER_TEXT
    assert body["trace_saved"] is False


def test_sse_accept_header_still_gets_plain_json(client):
    """流式输出暂缓：请求 text/event-stream 时仍返回 JSON，不报错。"""
    c, _ = client
    response = c.post("/v1/ask", json={"question": "q"}, headers={"Accept": "text/event-stream"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["answer"] == ANSWER_TEXT


def test_mismatched_embedding_model_is_reported_and_refuses_to_answer(client):
    c, state = client
    state.index.embedding_model = "other-model"
    assert c.get("/v1/health").json()["embedding_mismatch"] is True
    response = c.post("/v1/ask", json={"question": "080-06A 多少钱"})
    assert response.status_code == 503
    assert "other-model" in response.json()["detail"]
    assert state.engine.calls == []


def test_index_not_loaded_reports_index_loaded_false_and_refuses_questions(monkeypatch):
    config = SimpleNamespace(models=SimpleNamespace(backend="openai", embedding_model="m1"))
    monkeypatch.setattr(api, "load_state", lambda *a, **k: api._State(config=config, index=None))
    with TestClient(api.app) as c:
        health = c.get("/v1/health").json()
        assert health["index_loaded"] is False
        assert health["index_build_id"] is None
        assert health["embedding_mismatch"] is False
        response = c.post("/v1/ask", json={"question": "080-06A 多少钱"})
    assert response.status_code == 503
    assert "索引未加载" in response.json()["detail"]


def test_matching_index_and_config_embedding_models_pass_health_and_answer(index_app):
    client, stub = index_app(CONFIG_EMBEDDING_MODEL)
    health = client.get("/v1/health").json()
    assert health["index_loaded"] is True
    assert health["index_build_id"] == "test-build"
    assert health["embedding_model"] == CONFIG_EMBEDDING_MODEL
    assert health["embedding_mismatch"] is False

    response = client.post("/v1/ask", json={"question": "前刹车片怎么更换"})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert stub.embed_calls >= 1
    assert stub.chat_calls >= 1


def test_mismatched_index_embedding_model_is_reported_and_no_model_is_called(index_app):
    client, stub = index_app("text-embedding-v3")
    health = client.get("/v1/health").json()
    assert health["index_loaded"] is True
    assert health["embedding_model"] == "text-embedding-v3"
    assert health["embedding_mismatch"] is True

    response = client.post("/v1/ask", json={"question": "前刹车片怎么更换"})
    assert response.status_code == 503
    assert "text-embedding-v3" in response.json()["detail"]
    assert stub.embed_calls == 0
    assert stub.chat_calls == 0
    assert api._state.engine is None


def test_missing_index_directory_fails_startup_with_the_path(tmp_path, monkeypatch):
    missing = tmp_path / "does-not-exist"
    monkeypatch.setenv("INDEX_BUILD_DIR", str(missing))
    with pytest.raises(RuntimeError) as excinfo:
        with TestClient(api.app):
            pass
    assert str(missing) in str(excinfo.value)


def test_relative_index_directory_is_resolved_from_project_root_not_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("INDEX_BUILD_DIR", "artifacts/no-such-build/latest")
    with pytest.raises(RuntimeError) as excinfo:
        api.load_state()
    assert str(PROJECT_ROOT / "artifacts/no-such-build/latest") in str(excinfo.value)


def test_server_process_exits_nonzero_and_logs_missing_path(tmp_path):
    """真实启动路径：以 uvicorn 命令行启动（与 Dockerfile 的 CMD 相同），索引缺失时进程必须非零退出。"""
    missing = tmp_path / "no-index-here"
    env = {
        "HOME": os.environ.get("HOME", ""),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(PROJECT_ROOT / "src"),
        "INDEX_BUILD_DIR": str(missing),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "uvicorn", "autmod.api.app:app"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode != 0
    assert str(missing) in proc.stdout + proc.stderr


# ---------------------------------------------------------------------------
# 任务 10.5 检查点：httpx.ASGITransport 端到端检查。真实的 lifespan 与问答引擎，模型网关为桩。
# 同一路径上已有的用例（TestClient 与假引擎）不再重复断言取值，这里只补类型、桩网关调用次数和 500 字符边界。
# ---------------------------------------------------------------------------

CHECKPOINT_QUESTION = "前刹车片怎么更换"


def _run_over_asgi(monkeypatch, tmp_path, scenario):
    """在临时索引上启动应用，通过 httpx.ASGITransport 调用，返回 (scenario 的结果, 桩网关)。

    ASGITransport 不会触发 lifespan，所以这里手动进入 api.lifespan，与 uvicorn 启动时的加载流程相同。
    """
    stub = _patch_real_engine(monkeypatch, tmp_path)
    index_dir = tmp_path / "asgi_index"
    _write_index(index_dir, CONFIG_EMBEDDING_MODEL)
    monkeypatch.setenv("INDEX_BUILD_DIR", str(index_dir))

    async def main():
        async with api.lifespan(api.app):
            transport = httpx.ASGITransport(app=api.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await scenario(client)

    return asyncio.run(main()), stub


def test_checkpoint_health_and_ask_json_fields_and_types_over_asgi(monkeypatch, tmp_path):
    async def scenario(client):
        health = await client.get("/v1/health")
        ask = await client.post("/v1/ask", json={"question": CHECKPOINT_QUESTION})
        return health, ask

    (health, ask), stub = _run_over_asgi(monkeypatch, tmp_path, scenario)

    h = health.json()
    assert health.status_code == 200
    assert isinstance(h["backend"], str)
    assert isinstance(h["index_build_id"], str)
    assert isinstance(h["index_loaded"], bool) and h["index_loaded"] is True
    assert isinstance(h["embedding_model"], str)
    assert isinstance(h["embedding_mismatch"], bool) and h["embedding_mismatch"] is False

    body = ask.json()
    assert ask.status_code == 200
    assert set(body) == {"answer", "status", "error", "options", "deleted_citations", "sources", "trace_id", "trace_saved"}
    assert isinstance(body["answer"], str) and body["answer"]
    assert isinstance(body["status"], str) and body["status"] == "ok"
    assert body["error"] is None
    assert isinstance(body["options"], list) and body["options"] == []
    assert isinstance(body["deleted_citations"], list) and all(isinstance(x, str) for x in body["deleted_citations"])
    assert isinstance(body["trace_id"], str) and body["trace_id"]
    assert isinstance(body["trace_saved"], bool) and body["trace_saved"] is True
    assert isinstance(body["sources"], list) and body["sources"]
    for source in body["sources"]:
        assert set(source) == {"id", "chunk_id", "source_name", "location", "effective_date", "excerpt"}
        assert all(isinstance(value, str) for value in source.values())
    # 回答确实经过了桩网关（改写、向量化、生成），而不是绕过模型
    assert stub.embed_calls >= 1
    assert stub.chat_calls >= 1


@pytest.mark.parametrize("question", ["", "我" * 501], ids=["length_0", "length_501"])
def test_checkpoint_question_length_out_of_range_is_422_and_stub_gateway_is_never_called(monkeypatch, tmp_path, question):
    async def scenario(client):
        return await client.post("/v1/ask", json={"question": question})

    response, stub = _run_over_asgi(monkeypatch, tmp_path, scenario)
    assert response.status_code == 422
    assert stub.embed_calls == 0
    assert stub.chat_calls == 0


def test_checkpoint_question_of_exactly_500_characters_is_accepted(monkeypatch, tmp_path):
    async def scenario(client):
        return await client.post("/v1/ask", json={"question": "我" * 500})

    response, stub = _run_over_asgi(monkeypatch, tmp_path, scenario)
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert stub.chat_calls >= 1
