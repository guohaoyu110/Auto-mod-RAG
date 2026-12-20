"""开发集上每题的最高向量相似度（top_vector_score），用于选 min_relevance 的候选值（任务 13.2，规则 4）。

只读开发集（split == "dev"），不读测试集题目。同时计算演示问题（DEMO_QUESTIONS）的分数，用于检查阈值会不会让演示问题拒答。
只调用向量接口，不调用对话模型，也不做问题改写。
top_vector_score 只由问题向量与过滤掩码决定（融合池一定包含向量路的第一名），关键词不影响它，所以可以这样算。
步骤与 QAEngine._aask 中检索部分相同。分数保存为完整精度，不做舍入。

运行（在项目根目录）：
  env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python artifacts/eval_reports/dev_sweep/top_score_dist.py
输出：同目录下的 top_scores_dev.json。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from autmod.config import load_config  # noqa: E402
from autmod.envfile import load_env_file  # noqa: E402
from autmod.ingest.index_build import IndexBuild  # noqa: E402
from autmod.query.rag import build_engine, build_gateway, tokenize  # noqa: E402
from check_demo_questions import load_demo_questions  # noqa: E402
from validate_eval_questions import load_questions  # noqa: E402

OUT = Path(__file__).resolve().parent / "top_scores_dev.json"


def main() -> None:
    load_env_file()
    config = load_config()
    index = IndexBuild.load(PROJECT_ROOT / config.pipeline.output.index_build_dir / "latest")
    if index is None:
        raise SystemExit("没有找到 latest 索引")
    engine = build_engine(index, config, min_relevance=0.0)
    gateway = build_gateway(config.models)
    dev = [
        {"id": r["id"], "kind": r["kind"], "category": r["category"], "question": r["question"]}
        for r in load_questions(PROJECT_ROOT / "eval" / "questions.jsonl")
        if r["split"] == "dev"
    ]
    demo = [{"id": d["id"], "kind": "demo", "category": d["category"], "question": d["question"]} for d in load_demo_questions()]

    async def score(item: dict) -> dict:
        understanding = engine._understander.understand(item["question"])
        record = {"id": item["id"], "kind": item["kind"], "category": item["category"], "top_vector_score": None}
        if engine._short_circuit(understanding) is not None:
            record["short_circuit"] = True  # SKU 未找到、有多个候选或需要追问：不检索，没有相似度
            return record
        search_text = understanding.search_question
        vec = (await gateway.embed([search_text]))[0]
        selected = engine._filter.candidates(understanding, engine._sku_chunks)
        search = engine._retriever.search(
            np.asarray(vec, dtype=np.float32),
            tokenize(search_text),
            allowed=selected.mask,
            forced=selected.forced,
            texts=selected.texts,
        )
        record["short_circuit"] = False
        record["top_vector_score"] = float(search.top_vector_score)
        return record

    async def run() -> list[dict]:
        try:
            return [await score(item) for item in dev + demo]
        finally:
            close = getattr(gateway, "aclose", None)
            if callable(close):
                await close()

    results = asyncio.run(run())
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    for item in results:
        print(item)
    print(f"写入 {OUT.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
