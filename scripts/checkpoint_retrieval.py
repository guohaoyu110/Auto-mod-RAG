"""检索检查点（任务 7.8，需求 7.1、7.4、7.9、7.10、7.11、7.12）。

用固定的 10 个问题检查在线检索的候选构建。问题覆盖车型（含口语写法）、SKU（精确命中、大小写与横杠差异、
未命中、只给前缀且多候选）、年款过滤、未指明年款的追问，以及通用问题。每题记录候选来源、过滤与回退，
以及 RRF 融合后的前 10 名。

运行范围：
- 问题理解、候选过滤、检索、RRF 融合使用 build_engine 装配的组件，与在线问答流程是同一套代码。
- 查询向量调用真实的向量模型，只对需要检索的题目调用。SKU 未命中、多候选和需要追问的题目在问答流程里
  直接返回，不进入检索，也不调用模型。
- 不运行问题改写（对话模型生成英文关键词）。它的输出每次可能不同，会让检查点不可重复。因此关键词路只用
  别名替换后的原问题。不运行答案生成器。
- 为了记录每一路的候选来源，脚本读取引擎的内部组件（理解器、候选过滤器、检索器），并用检索器的向量矩阵与
  BM25 索引独立重算各路排名和 RRF 分数，再与检索器的输出逐项比对。

只记录结果，不修改任何检索参数或代码。检查失败时原样保留，调参由任务 13.2 在开发集上完成。

用法（在项目根目录运行）：
  env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python scripts/checkpoint_retrieval.py
退出码：全部检查通过为 0，否则为 1。输出 artifacts/checkpoints/retrieval_<YYYYMMDD>.json 与同名 .md。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from autmod.config import config_hash, load_config  # noqa: E402
from autmod.envfile import load_env_file  # noqa: E402
from autmod.ingest.enrich import row_facts, table_rows  # noqa: E402
from autmod.ingest.index_build import IndexBuild  # noqa: E402
from autmod.query.processor import QuestionProcessor  # noqa: E402
from autmod.query.rag import QAEngine, build_engine, build_gateway, tokenize  # noqa: E402

OUTPUT_DIR = PROJECT_ROOT / "artifacts" / "checkpoints"
TOP_N = 10
VEHICLE_PATH = "适配路"  # 有车型过滤时的向量路
GENERIC_PATH = "通用路"  # 没有车型时的向量路（同一条向量路，只是没有车型过滤）

# 固定的检查点。期望值在运行前写定，运行后不根据结果修改。
CHECKPOINTS: list[dict[str, Any]] = [
    {
        "id": "CP01",
        "question": "卫士90能不能装刹车片？",
        "covers": "车型口语写法（卫士90）；没有指明年款，应追问",
        "intent": "needs_clarification",
        "vehicle": "Land Rover Defender 90",
        "year_options": ["2012-2016款", "2017款起"],
    },
    {
        "id": "CP02",
        "question": "2015 款 D90 能不能装 BRK-1234A？",
        "covers": "指明年款 2015；SKU 精确命中；年款过滤",
        "intent": "answer",
        "vehicle": "Land Rover Defender 90",
        "sku": "BRK1234A",
        "years": [2015],
    },
    {
        "id": "CP03",
        "question": "2020款 D90 能不能装 BRK-1234A？",
        "covers": "指明年款 2020；SKU 精确命中；年款过滤",
        "intent": "answer",
        "vehicle": "Land Rover Defender 90",
        "sku": "BRK1234A",
        "years": [2020],
    },
    {
        "id": "CP04",
        "question": "BRK-1234A 多少钱？",
        "covers": "SKU 精确命中（标准写法）",
        "intent": "answer",
        "sku": "BRK1234A",
        "sku_only": True,
    },
    {
        "id": "CP05",
        "question": "brk1234a 多少钱？",
        "covers": "SKU 大小写与横杠差异",
        "intent": "answer",
        "sku": "BRK1234A",
        "sku_only": True,
        "same_sku_candidates_as": "CP04",
    },
    {
        "id": "CP06",
        "question": "BRK-9999 多少钱？",
        "covers": "SKU 未命中",
        "intent": "sku_not_found",
    },
    {
        "id": "CP07",
        "question": "BRK-1234 多少钱？",
        "covers": "只给前缀，目录中有多个候选",
        "intent": "sku_ambiguous",
        "options": ["BRK1234A", "BRK1234B", "BRK1234C"],
    },
    {
        "id": "CP08",
        "question": "我的 FJ40 想换前碟刹，要注意啥？",
        "covers": "车型口语写法（FJ40），没有 SKU、没有年款；车型过滤",
        "intent": "answer",
        "vehicle": "丰田 FJ40",
        "expect_source": "fj_004",
    },
    {
        "id": "CP09",
        "question": "改装件装完之后，螺栓扭矩要不要复查？",
        "covers": "通用问题：没有车型、年款、SKU",
        "intent": "answer",
        "no_vehicle": True,
    },
    {
        "id": "CP10",
        "question": "Defender 90 2.4T 能不能装 BRK-1234A？",
        "covers": "英文车型别名；指明配置 2.4T；配置过滤；SKU",
        "intent": "answer",
        "vehicle": "Land Rover Defender 90",
        "sku": "BRK1234A",
        "configs": ["2.4T"],
    },
]

NOTES = [
    "问题改写未运行：对话模型不参与本检查，关键词路只使用别名替换后的原问题。问答流程中的改写会让结果在重复提问时变化。",
    "适配路与通用路不是两次独立排序：车型过滤作用于同一条向量排序。记录中的“适配路”表示该题有车型过滤，“通用路”表示没有车型。",
    "类别过滤默认关闭（src/autmod/query/candidates.py），所以本次运行中回退标记不会触发。回退逻辑没有在这里测试。",
    "检查 7.10 只用于“问题只有一个 SKU、没有车型、年款、配置”的题目（CP04、CP05）。其他题目的关键词路会因为车型等其他词得分为正，7.10 的字面要求不适用于这些题目。",
    "RRF 排名前 10 名指 SKU 纳入之后的最终证据排序（与检索器输出一致）。SKU 纳入的块最多占一半名额，与检索器规则一致。",
]


@dataclass
class Context:
    chunks: list[Any]
    cid_index: dict[str, int]  # chunk_id 到知识块下标
    vcheck: Any  # 判断一句话是否含车型别名，与索引构建时一致
    rcfg: Any  # config.pipeline.retrieval


# ---------------------------------------------------------------- 年款、配置的独立判断
def _in_range(year: int, rng: dict[str, Any]) -> bool:
    start, end = rng.get("start"), rng.get("end")
    return (start is None or year >= start) and (end is None or year <= end)


def meta_ok(model_years: Any, configurations: Any, years: list[int], configs: list[str]) -> bool:
    """块级元数据是否满足年款与配置条件。字段为空表示未说明，按通过处理（需求 7.11、7.12）。"""
    if years and model_years and not any(_in_range(y, r) for r in model_years for y in years):
        return False
    if configs and configurations and not any(c in configurations for c in configs):
        return False
    return True


def row_ok(row: str, years: list[int], configs: list[str], vcheck: Any) -> bool:
    facts = row_facts(row, segment_type="table_row", sku_recognizer=None, vehicle_check=vcheck)
    return meta_ok(facts.model_years, facts.configurations, years, configs)


def unit_ok(chunk: Any, text: str, years: list[int], configs: list[str], vcheck: Any, *, every_row: bool = True) -> bool:
    """知识块文字是否满足条件。表格块逐行判断：every_row=True 要求每一行都适用（证据里的行），
    every_row=False 只要求有一行适用（候选纳入的判断）。"""
    if not years and not configs:
        return True
    if "表头：" in text:
        rows = table_rows(text)
        if not rows:
            return False
        combine = all if every_row else any
        return combine(row_ok(r, years, configs, vcheck) for r in rows)
    return meta_ok(chunk.model_years, chunk.configurations, years, configs)


# ---------------------------------------------------------------- 按检索器的定义重算各路
def replay(retriever: Any, rcfg: Any, query_vec: np.ndarray, tokens: list[str], allowed: np.ndarray) -> dict[str, Any]:
    """按 HybridRetriever.search 的定义重算向量路、关键词路的排名与 RRF 分数。

    只用来记录候选来源，并与检索器的输出比对。不改变检索结果。
    """
    norm = float(np.linalg.norm(query_vec))
    q = query_vec / (norm if norm else 1.0)
    vec = retriever._matrix @ q
    if tokens:
        bm = np.asarray(retriever._bm25.get_scores(tokens), dtype=np.float32)
    else:
        bm = np.zeros(len(vec), dtype=np.float32)
    vec_ranked = [int(i) for i in np.argsort(-np.where(allowed, vec, -np.inf))[: rcfg.top_k] if allowed[i]]
    lex_ranked = [
        int(i) for i in np.argsort(-np.where(allowed, bm, -np.inf))[: rcfg.lexical_top_k] if allowed[i] and bm[i] > 0
    ]
    fused: dict[int, float] = {}
    for ranked in (vec_ranked, lex_ranked):
        for rank, idx in enumerate(ranked, start=1):
            fused[idx] = fused.get(idx, 0.0) + 1.0 / (rcfg.rrf_k + rank)
    return {
        "bm": bm,
        "vec_rank": {idx: rank for rank, idx in enumerate(vec_ranked, start=1)},
        "lex_rank": {idx: rank for rank, idx in enumerate(lex_ranked, start=1)},
        "fused": fused,
    }


def expected_order(fused: dict[int, float], forced: list[int], limit: int, fusion_top_n: int) -> list[int]:
    """按 RRF 定义重算最终排序：融合分从高到低取前 min(limit, fusion_top_n) 个，SKU 纳入的块排在最前、最多占一半。"""
    ordered = sorted(fused, key=lambda i: fused[i], reverse=True)[: min(limit, fusion_top_n)]
    if forced:
        quota = max(1, (limit + 1) // 2)
        keep = forced[:quota]
        rest = [i for i in ordered if i not in keep]
        ordered = (keep + rest)[:limit]
    return ordered


def summarize(u: Any) -> dict[str, Any]:
    return {
        "search_question": u.search_question,
        "intent": u.intent,
        "vehicles": list(u.vehicles),
        "skus": [{"raw": m.raw, "normalized": m.normalized, "candidates": list(m.candidates)} for m in u.skus],
        "years": list(u.years_in_question),
        "configs": list(u.configs_in_question),
        "category": u.category,
        "clarification": None
        if u.clarification is None
        else {
            "missing": list(u.clarification.missing),
            "year_options": list(u.clarification.year_options),
            "config_options": list(u.clarification.config_options),
        },
        "notes": list(u.notes),
    }


# ---------------------------------------------------------------- 单题检查
async def run_question(cp: dict[str, Any], engine: QAEngine, gateway: Any, ctx: Context) -> dict[str, Any]:
    u = engine._understander.understand(cp["question"])
    record: dict[str, Any] = {
        "id": cp["id"],
        "question": cp["question"],
        "covers": cp["covers"],
        "expected_intent": cp["intent"],
        "understanding": summarize(u),
        "embed_called": False,
        "checks": [],
    }
    checks: list[dict[str, Any]] = record["checks"]

    def check(name: str, ok: bool, detail: str = "", ids: list[str] | None = None) -> None:
        checks.append({"name": name, "passed": bool(ok), "detail": detail, "failing_chunk_ids": list(ids or [])})

    check("意图", u.intent == cp["intent"], f"实际 {u.intent}，期望 {cp['intent']}")
    if cp.get("vehicle"):
        check("车型识别（别名替换）", u.vehicles == [cp["vehicle"]], f"实际 {u.vehicles}，期望 [{cp['vehicle']}]")

    # 追问、SKU 未命中和多候选：问答流程在检索之前直接返回，这里核对它确实会这样做。
    short = QAEngine._short_circuit(u)
    if u.intent != "answer":
        check("问答流程在检索前返回", short is not None and short[0] == u.intent, f"短路状态 {short[0] if short else '无'}")
        if u.intent == "needs_clarification" and u.clarification is not None:
            c = u.clarification
            check("追问缺少年款", "年款" in c.missing, f"缺失项 {list(c.missing)}")
            if "year_options" in cp:
                check(
                    "追问列出的年款选项",
                    set(c.year_options) == set(cp["year_options"]),
                    f"实际 {list(c.year_options)}，期望 {cp['year_options']}",
                )
        if u.intent == "sku_ambiguous":
            mention = next(m for m in u.skus if len(m.candidates) > 1)
            check(
                "候选 SKU 列表",
                set(mention.candidates) == set(cp["options"]),
                f"实际 {list(mention.candidates)}，期望 {cp['options']}",
            )
        if u.intent == "sku_not_found":
            check("SKU 在目录中未命中", all(not m.candidates for m in u.skus), f"{[m.normalized for m in u.skus]}")
        return record

    years = list(cp.get("years", []))
    configs = list(cp.get("configs", []))
    if cp.get("no_vehicle"):
        check("无车型", u.vehicles == [], f"实际 {u.vehicles}")
    if years:
        check("年款识别", u.years_in_question == years, f"实际 {u.years_in_question}，期望 {years}")
    if configs:
        check("配置识别", u.configs_in_question == configs, f"实际 {u.configs_in_question}，期望 {configs}")
    if "sku" in cp:
        ok = [m.normalized for m in u.skus] == [cp["sku"]] and len(u.skus[0].candidates) == 1
        check("SKU 标准化与目录命中", ok, f"实际 {[(m.raw, m.normalized) for m in u.skus]}")

    # 检索：与问答流程 _aask 中的步骤相同，只是不运行问题改写和答案生成。
    sel = engine._filter.candidates(u, engine._sku_chunks)
    tokens = tokenize(u.search_question)
    try:
        vectors = await gateway.embed([u.search_question])
    except Exception as exc:  # 记录原因，不中断其他题目
        check("查询向量化", False, f"{type(exc).__name__}: {exc}")
        return record
    record["embed_called"] = True
    query_vec = np.asarray(vectors[0], dtype=np.float32)
    search = engine._retriever.search(
        query_vec, tokens, limit=TOP_N, allowed=sel.mask, forced=sel.forced, texts=sel.texts
    )
    rp = replay(engine._retriever, ctx.rcfg, query_vec, tokens, sel.mask)

    chunks = ctx.chunks
    vcheck = ctx.vcheck
    texts = sel.texts
    evidence_idx = [ctx.cid_index[e.chunk_id] for e in search.evidence]
    forced = list(dict.fromkeys(sel.forced))
    forced_set = set(forced)
    eligible = [int(i) for i in np.flatnonzero(sel.mask)]
    path_label = VEHICLE_PATH if u.vehicles else GENERIC_PATH

    def ids(indexes: Any) -> list[str]:
        return [chunks[i].chunk_id for i in sorted(indexes)]

    # 7.3 回退标记
    check(
        "回退标记（7.3）",
        sel.trace.get("fallback") is None,
        f"类别过滤：{sel.trace.get('category_filter')}；回退：{sel.trace.get('fallback') or '未触发'}",
    )

    # 7.9 融合分数与排序
    fused_ok = all(abs(e.fused_score - rp["fused"].get(i, 0.0)) < 1e-9 for e, i in zip(search.evidence, evidence_idx))
    order_ok = evidence_idx == expected_order(rp["fused"], forced, TOP_N, ctx.rcfg.fusion_top_n)
    check("RRF 融合分数与排序（7.9）", fused_ok and order_ok, f"分数与 RRF 定义一致：{fused_ok}；排序一致：{order_ok}")
    check(
        "前 10 名无重复且数量为 10",
        len(set(evidence_idx)) == len(evidence_idx) == TOP_N,
        f"{len(evidence_idx)} 条",
    )

    # 7.4 SKU 纳入：目录中含该编码、且通过年款与配置条件的块都应进入候选
    if "sku" in cp:
        expected_sku = {
            i
            for i, c in enumerate(chunks)
            if cp["sku"] in c.sku_codes and unit_ok(c, c.text, years, configs, vcheck, every_row=False)
        }
        extra, missing = forced_set - expected_sku, expected_sku - forced_set
        check(
            "SKU 纳入的候选（7.4）",
            not extra and not missing,
            f"纳入 {len(forced_set)} 个，应纳入 {len(expected_sku)} 个；多出 {len(extra)}，缺少 {len(missing)}",
            ids(extra | missing),
        )
        if 0 < len(expected_sku) <= (TOP_N + 1) // 2:
            absent = expected_sku - set(evidence_idx)
            check(
                "SKU 候选在前 10 名中（7.4）",
                not absent,
                f"候选 {len(expected_sku)} 个（不超过半数名额），前 10 名缺少 {len(absent)} 个",
                ids(absent),
            )

    # 7.11 / 7.12 年款与配置过滤：候选池和证据集都要满足
    def violations(y: list[int], c: list[str]) -> set[int]:
        bad = {i for i in eligible if not unit_ok(chunks[i], texts.get(i, chunks[i].text), y, c, vcheck)}
        bad |= {
            i
            for e, i in zip(search.evidence, evidence_idx)
            if not unit_ok(chunks[i], e.text, y, c, vcheck)
        }
        return bad

    if years:
        bad = violations(years, [])
        check(
            "年款过滤（7.11）",
            not bad,
            f"问题年款 {years}；候选池与证据集中不适用的块 {len(bad)} 个",
            ids(bad),
        )
    if configs:
        bad = violations([], configs)
        check(
            "配置过滤（7.12）",
            not bad,
            f"问题配置 {configs}；候选池与证据集中不适用的块 {len(bad)} 个",
            ids(bad),
        )

    # 7.2 车型过滤（SKU 纳入的块不受车型过滤，只检查向量路）
    if u.vehicles:
        wanted = set(u.vehicles)

        def wrong_vehicle(i: int) -> bool:
            names = engine._filter.vehicles_of(i)
            return bool(names) and not (names & wanted)

        bad = {i for i in eligible if wrong_vehicle(i)} | {
            i for i in evidence_idx if i not in forced_set and wrong_vehicle(i)
        }
        check("车型过滤（7.2）", not bad, f"车型 {sorted(wanted)}；不相关车型的块 {len(bad)} 个", ids(bad))

    # 7.5 适配路与 SKU 路各至少一个（两路都有结果时）
    if u.vehicles and forced and rp["vec_rank"]:
        vec_in_ev = any(i in rp["vec_rank"] for i in evidence_idx)
        sku_in_ev = any(i in forced_set for i in evidence_idx)
        check("适配路与 SKU 路各至少一个（7.5）", vec_in_ev and sku_in_ev, f"向量路入选：{vec_in_ev}；SKU 路入选：{sku_in_ev}")

    # 7.10 SKU 作为单个词项匹配：只有 SKU 一个内容词的问题，得分为正的块都应含该编码
    if cp.get("sku_only"):
        positives = [int(i) for i in np.flatnonzero(rp["bm"] > 0)]
        bad = {i for i in positives if cp["sku"] not in chunks[i].sku_codes}
        check(
            "关键词路 SKU 单词项匹配（7.10）",
            not bad,
            f"关键词路得分为正的块 {len(positives)} 个，其中不含 {cp['sku']} 的 {len(bad)} 个",
            ids(bad),
        )

    if cp.get("expect_source"):
        prefix = cp["expect_source"]
        hits = [e.source_name for e in search.evidence if e.source_name.startswith(prefix)]
        check(f"口语问题召回对应资料（{prefix}）", bool(hits), f"前 10 名中来自 {prefix} 的块 {len(hits)} 个")

    if cp.get("no_vehicle"):
        check("无车型时不做车型过滤", not sel.trace.get("filters"), f"过滤条件 {sel.trace.get('filters')}")

    # 记录：候选来源、过滤与回退、前 10 名
    record["sku_path_chunk_ids"] = [chunks[i].chunk_id for i in forced]
    record["candidate_sources"] = {
        "vector_label": path_label,
        "vector_path_size": len(rp["vec_rank"]),
        "lexical_path_size": len(rp["lex_rank"]),
        "sku_path_size": len(forced),
        "eligible_pool": len(eligible),
    }
    record["trace"] = {
        "filters": list(sel.trace.get("filters") or []),
        "category_filter": sel.trace.get("category_filter"),
        "fallback": sel.trace.get("fallback"),
    }
    record["top_n"] = []
    for rank, (e, i) in enumerate(zip(search.evidence, evidence_idx), start=1):
        chunk = chunks[i]
        paths = []
        if i in rp["vec_rank"]:
            paths.append(path_label)
        if i in forced_set:
            paths.append("SKU路")
        if i in rp["lex_rank"]:
            paths.append("关键词路")
        record["top_n"].append(
            {
                "rank": rank,
                "chunk_id": e.chunk_id,
                "source_name": e.source_name,
                "locations": list(chunk.locations),
                "paths": paths,
                "vector_rank": rp["vec_rank"].get(i),
                "lexical_rank": rp["lex_rank"].get(i),
                "vector_score": round(e.vector_score, 4),
                "bm25_score": round(e.bm25_score, 4),
                "fused_score": round(e.fused_score, 6),
                "model_years": [dict(r) for r in chunk.model_years],
                "configurations": list(chunk.configurations),
                "trimmed_to_matching_rows": i in texts,
            }
        )
    return record


async def run_all(engine: QAEngine, gateway: Any, ctx: Context) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        for cp in CHECKPOINTS:
            records.append(await run_question(cp, engine, gateway, ctx))
    finally:
        close = getattr(gateway, "aclose", None)
        if callable(close):
            await close()

    by_id = {r["id"]: r for r in records}
    for cp in CHECKPOINTS:
        ref = cp.get("same_sku_candidates_as")
        if not ref:
            continue
        mine = set(by_id[cp["id"]]["sku_path_chunk_ids"])
        theirs = set(by_id[ref]["sku_path_chunk_ids"])
        by_id[cp["id"]]["checks"].append(
            {
                "name": f"同一 SKU 不同写法的候选一致（与 {ref} 比较）",
                "passed": bool(mine) and mine == theirs,
                "detail": f"本题 {len(mine)} 个，{ref} {len(theirs)} 个",
                "failing_chunk_ids": sorted(mine ^ theirs),
            }
        )
    return records


# ---------------------------------------------------------------- 输出
def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "# 检索检查点（任务 7.8）",
        "",
        f"- 运行时间：{report['run_at']}",
        f"- 索引构建版本：{report['index_build_id']}（{report['index_chunks']} 个知识块）",
        f"- 向量模型：{report['embedding_model']}；配置哈希：{report['pipeline_config_hash'][:12]}",
        "- 未调用：对话模型（问题改写未运行）、答案生成器",
        f"- 查询向量调用：{s['embed_calls']} 次（只对需要检索的题目）",
        "",
        "## 结果",
        "",
        f"- 通过 {s['passed']} / {s['total']} 个检查点，失败 {s['failed']} 个"
        + (f"：{', '.join(s['failed_ids'])}" if s["failed_ids"] else ""),
        f"- 逐项检查：{s['checks_passed']} / {s['checks_total']} 项通过",
        "",
        "| 编号 | 问题 | 意图 | 候选来源（向量路 / 关键词路 / SKU 路） | 过滤条件 | 回退 | 结果 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in report["questions"]:
        src = r.get("candidate_sources")
        source = (
            f"{src['vector_label']} {src['vector_path_size']} / 关键词 {src['lexical_path_size']} / SKU {src['sku_path_size']}"
            if src
            else "未检索"
        )
        trace = r.get("trace", {})
        filters = "；".join(trace.get("filters", [])) or "无"
        fallback = trace.get("fallback") or "未触发" if trace else "—"
        failed = [c["name"] for c in r["checks"] if not c["passed"]]
        result = "通过" if not failed else "未通过：" + "、".join(failed)
        lines.append(f"| {r['id']} | {r['question']} | {r['understanding']['intent']} | {source} | {filters} | {fallback} | {result} |")

    lines += ["", "## 失败项详情", ""]
    if not s["failed_ids"] and not s["checks_failed"]:
        lines.append("无。")
    for r in report["questions"]:
        for c in r["checks"]:
            if c["passed"]:
                continue
            ids_text = ""
            if c["failing_chunk_ids"]:
                shown = c["failing_chunk_ids"][:10]
                more = f" 等 {len(c['failing_chunk_ids'])} 个" if len(c["failing_chunk_ids"]) > 10 else ""
                ids_text = f"；块：{', '.join(shown)}{more}"
            lines.append(f"- {r['id']} · {c['name']}：{c['detail']}{ids_text}")

    lines += ["", "## 各题 RRF 融合后前 10 名", ""]
    for r in report["questions"]:
        if not r.get("top_n"):
            continue
        lines += [
            f"### {r['id']} {r['question']}",
            "",
            "| 名次 | chunk_id | 来源文件 | 候选来源 | 向量名次 | 关键词名次 | RRF 分 |",
            "|---|---|---|---|---|---|---|",
        ]
        for t in r["top_n"]:
            lines.append(
                f"| {t['rank']} | {t['chunk_id']} | {t['source_name']} | {'、'.join(t['paths'])} | "
                f"{t['vector_rank'] or '—'} | {t['lexical_rank'] or '—'} | {t['fused_score']} |"
            )
        lines.append("")

    lines += ["## 说明与局限", ""] + [f"- {n}" for n in report["notes"]] + [""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args()

    load_env_file()
    config = load_config()
    index = IndexBuild.load(PROJECT_ROOT / config.pipeline.output.index_build_dir / "latest")
    if index is None:
        print("没有找到索引 artifacts/index_builds/latest，请先运行 cli ingest")
        return 1

    engine = build_engine(index, config)
    gateway = build_gateway(config.models)
    missing = gateway.missing_credentials() if callable(getattr(gateway, "missing_credentials", None)) else []
    if missing:
        print("缺少环境变量，未运行检查：")
        for message in missing:
            print(f"  - {message}")
        return 1

    processor = QuestionProcessor(config.pipeline.metadata.vehicle_alias_file)
    chunks = [item.chunk for item in index.chunks]
    ctx = Context(
        chunks=chunks,
        cid_index={c.chunk_id: i for i, c in enumerate(chunks)},
        vcheck=lambda sentence: bool(processor.alias_table.find_vehicle_aliases(sentence)),
        rcfg=config.pipeline.retrieval,
    )

    print(f"检查 {len(CHECKPOINTS)} 个检索检查点（索引 {index.build_id}）\n")
    records = asyncio.run(run_all(engine, gateway, ctx))

    for r in records:
        failed = [c for c in r["checks"] if not c["passed"]]
        print(f"[{'通过' if not failed else '未通过'}] {r['id']}  {r['question']}")
        for c in failed:
            print(f"        - {c['name']}：{c['detail']}")

    all_checks = [c for r in records for c in r["checks"]]
    failed_ids = [r["id"] for r in records if any(not c["passed"] for c in r["checks"])]
    passed_ids = [r["id"] for r in records if r["id"] not in failed_ids]
    report: dict[str, Any] = {
        "checkpoint": "7.8 检索检查点",
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "index_build_id": index.build_id,
        "index_chunks": len(chunks),
        "pipeline_config_hash": config_hash(config),
        "embedding_model": index.embedding_model,
        "summary": {
            "total": len(records),
            "passed": len(passed_ids),
            "failed": len(failed_ids),
            "passed_ids": passed_ids,
            "failed_ids": failed_ids,
            "checks_total": len(all_checks),
            "checks_passed": sum(1 for c in all_checks if c["passed"]),
            "checks_failed": sum(1 for c in all_checks if not c["passed"]),
            "embed_calls": sum(1 for r in records if r["embed_called"]),
        },
        "questions": records,
        "notes": NOTES,
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    json_path = OUTPUT_DIR / f"retrieval_{stamp}.json"
    md_path = OUTPUT_DIR / f"retrieval_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")

    print()
    print(f"通过 {len(passed_ids)} / {len(records)} 个检查点；失败：{', '.join(failed_ids) or '无'}")
    print(f"结果已写入 {json_path.relative_to(PROJECT_ROOT)} 与 {md_path.relative_to(PROJECT_ROOT)}")
    return 0 if not failed_ids else 1


if __name__ == "__main__":
    raise SystemExit(main())
