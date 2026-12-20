"""问答 HTTP 接口（任务 10，需求 9.1、9.4、9.5、10.4、11.4）。

- ``POST /v1/ask``：调用与 Streamlit 界面相同的问答引擎（``build_engine``），返回 JSON。SSE 流式输出暂缓。
  追踪记录写入 ``artifacts/traces/<trace_id>.json``；保存失败不影响回答，响应里 ``trace_saved`` 为 false。
- ``GET /v1/health``：后端名称、索引构建版本、索引是否已加载、向量模型，以及配置的向量模型与索引是否一致。

启动时加载活动的索引构建版本；目录不存在时启动失败并在日志里写出缺失的路径（需求 11.4）。
配置的向量模型与索引记录的不一致时，健康检查报告 ``embedding_mismatch``，并拒绝回答（需求 10.4）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from autmod.config import PROJECT_ROOT, AppConfig, load_config
from autmod.envfile import load_env_file
from autmod.ingest.index_build import IndexBuild
from autmod.query.rag import QAEngine, QAResult, build_engine, evidence_facts

logger = logging.getLogger(__name__)

MIN_QUESTION_CHARS = 1
MAX_QUESTION_CHARS = 500

# 每次问答的追踪记录（QAResult.trace()）保存在这里，文件名为 <trace_id>.json
TRACE_DIR = PROJECT_ROOT / "artifacts" / "traces"
# 环境变量名符合这些后缀的值视为密钥，写入追踪文件前替换掉
_SECRET_NAME = re.compile(r"(API_KEY|_KEY|TOKEN|SECRET|PASSWORD)$")


@dataclass
class _State:
    config: AppConfig | None = None
    index: IndexBuild | None = None
    engine: QAEngine | None = None
    index_dir: Path | None = None
    chunks_by_id: dict[str, Any] = field(default_factory=dict)  # 知识块编号到知识块，用于出处的位置字段

    @property
    def embedding_mismatch(self) -> bool:
        if self.config is None or self.index is None:
            return False
        return self.index.embedding_model != self.config.models.embedding_model


_state = _State()


def _absolute_path(raw: str) -> Path:
    """相对路径按项目根目录解析（与 scripts/ 下的脚本一致），启动目录不影响结果。"""
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def load_state(config_dir: str | None = None, index_dir: str | None = None) -> _State:
    """加载配置、索引和问答引擎。

    活动的索引构建版本是 pipeline.yaml 的 output.index_build_dir 下的 latest 目录（cli ingest 每次覆盖写入它）。
    INDEX_BUILD_DIR（来自 .env 或部署环境）可以指向另一个目录。目录不存在时抛出 RuntimeError，消息里是完整路径。
    """
    load_env_file()
    config = load_config(config_dir)
    raw = index_dir or os.environ.get("INDEX_BUILD_DIR") or str(Path(config.pipeline.output.index_build_dir) / "latest")
    directory = _absolute_path(raw)
    if not directory.is_dir():
        raise RuntimeError(f"索引构建版本目录不存在：{directory}")
    index = IndexBuild.load(directory)
    if index is None:
        raise RuntimeError(f"无法加载索引构建版本：{directory}")
    state = _State(
        config=config,
        index=index,
        index_dir=directory,
        chunks_by_id={item.chunk.chunk_id: item.chunk for item in index.chunks},
    )
    # 向量模型不一致时仍然启动（健康检查要能报告），但不装配引擎，也就不会回答
    if not state.embedding_mismatch:
        state.engine = build_engine(index, config)
    return state


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _state
    try:
        _state = load_state()
    except RuntimeError:
        logger.exception("启动失败")
        raise
    if _state.embedding_mismatch:
        logger.error(
            "向量模型不一致：索引使用 %s，配置为 %s。拒绝回答，请重建索引或改回配置。",
            _state.index.embedding_model,  # type: ignore[union-attr]
            _state.config.models.embedding_model,  # type: ignore[union-attr]
        )
    yield


app = FastAPI(
    title="Auto-Mod Knowledge QA API",
    description="汽车改装件知识问答",
    version="0.2.0",
    lifespan=lifespan,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@app.get("/v1/health")
async def health_check() -> dict[str, Any]:
    return {
        "backend": _state.config.models.backend if _state.config else None,
        "index_build_id": _state.index.build_id if _state.index else None,
        "index_loaded": _state.index is not None,
        "embedding_model": _state.index.embedding_model if _state.index else None,
        "configured_embedding_model": _state.config.models.embedding_model if _state.config else None,
        "embedding_mismatch": _state.embedding_mismatch,
        "timestamp": _now(),
    }


def _location(chunk: Any) -> str:
    """知识块的位置（页码、工作表行等）。索引里没有时写“未说明”。"""
    locations = getattr(chunk, "locations", None) if chunk is not None else None
    return "、".join(locations) if locations else "未说明"


def _sources(result: QAResult, chunks_by_id: dict[str, Any]) -> list[dict[str, Any]]:
    """出处列表，与界面的“引用来源”相同：前 3 条，加上答案里引用到的其他证据。

    生效日期与提示词里给模型看的“资料属性”来自同一个函数，所以答案和出处列表一致。
    """
    sources = []
    for e in result.citations_to_show(top_n=3):
        sources.append(
            {
                "id": f"C{e.cid}",
                "chunk_id": e.chunk_id,
                "source_name": e.source_name,
                "location": _location(chunks_by_id.get(e.chunk_id)),
                "effective_date": evidence_facts(e.text)["生效日期"],
                "excerpt": e.text,
            }
        )
    return sources


def _response(result: QAResult, chunks_by_id: dict[str, Any], *, trace_saved: bool) -> dict[str, Any]:
    return {
        "answer": result.answer,
        "status": result.status,
        "error": result.error,
        "options": result.options,
        "deleted_citations": [f"C{n}" for n in result.deleted_citations],
        "sources": _sources(result, chunks_by_id),
        "trace_id": result.trace_id,
        "trace_saved": trace_saved,
    }


def _scrub_secrets(text: str) -> str:
    """把环境变量里的密钥值替换为 ***，避免异常信息里带出密钥。只处理长度 8 以上的值，避免误替换短词。"""
    for name, value in os.environ.items():
        if _SECRET_NAME.search(name) and len(value) >= 8:
            text = text.replace(value, "***")
    return text


def _save_trace(result: QAResult, trace_dir: Path | None = None) -> bool:
    """把 QAResult.trace() 写入 <trace_dir>/<trace_id>.json。

    记录含问题、改写后的问题、过滤条件、候选知识块编号、状态、耗时和错误信息（错误信息中的密钥已替换），
    不含答案文字、证据原文或提示词。写入失败只记日志并返回 False，不影响已经生成的答案。
    """
    directory = trace_dir or TRACE_DIR
    try:
        directory.mkdir(parents=True, exist_ok=True)
        text = json.dumps(result.trace(), ensure_ascii=False, indent=2, default=str)
        (directory / f"{result.trace_id}.json").write_text(_scrub_secrets(text), encoding="utf-8")
        return True
    except (OSError, TypeError, ValueError) as exc:
        logger.warning("追踪记录保存失败（trace_id=%s）：%s", result.trace_id, exc)
        return False


@app.post("/v1/ask")
async def ask_question(request: Request) -> dict[str, Any]:
    # 先校验输入，再检查服务状态：无效请求不应触发任何模型调用（需求 9.5）
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="请求体不是合法的 JSON")
    question = data.get("question", "") if isinstance(data, dict) else ""
    if not isinstance(question, str) or not (MIN_QUESTION_CHARS <= len(question.strip()) and len(question) <= MAX_QUESTION_CHARS):
        raise HTTPException(status_code=422, detail=f"问题长度必须在 {MIN_QUESTION_CHARS} 到 {MAX_QUESTION_CHARS} 个字符之间")

    if _state.index is None:
        raise HTTPException(status_code=503, detail="索引未加载")
    if _state.embedding_mismatch:
        raise HTTPException(
            status_code=503,
            detail=f"向量模型不一致：索引使用 {_state.index.embedding_model}，配置为 {_state.config.models.embedding_model}。",  # type: ignore[union-attr]
        )
    if _state.engine is None:
        raise HTTPException(status_code=503, detail="问答引擎未就绪")

    # 引擎是同步入口（内部 asyncio.run），放到线程里，避免嵌套事件循环
    result = await asyncio.to_thread(_state.engine.ask, question)
    trace_saved = await asyncio.to_thread(_save_trace, result)
    return _response(result, _state.chunks_by_id, trace_saved=trace_saved)


@app.exception_handler(500)
async def internal_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"error": "服务内部错误", "message": str(exc), "timestamp": _now()})


def main() -> None:
    uvicorn.run(
        "autmod.api.app:app",
        host=os.environ.get("API_HOST", "0.0.0.0"),
        port=int(os.environ.get("API_PORT", 8000)),
        reload=False,
    )


if __name__ == "__main__":
    main()
