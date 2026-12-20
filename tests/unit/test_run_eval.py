"""评测运行器（scripts/run_eval.py）的单元测试（任务 11.9，需求 13.4、13.5、13.6）。

不调用真实模型，也不构建真实索引。索引目录用 tmp_path 中的假元数据代替，真实的 artifacts/ 不会被写入。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

from autmod.config import load_config
from autmod.eval.evaluate import ComparisonRun, QuestionResult, attribute, render_comparison

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS = PROJECT_ROOT / "config" / "experiments.yaml"


def _load_run_eval():
    spec = importlib.util.spec_from_file_location("run_eval_under_test", PROJECT_ROOT / "scripts" / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass 需要按模块名查找类型注解
    spec.loader.exec_module(module)
    return module


run_eval = _load_run_eval()


@pytest.fixture(scope="module")
def base():
    return load_config()


def _write_index_meta(index_dir: Path, config, *, chunking: dict | None = None, embedding_model: str | None = None) -> None:
    """写入 build.json 与 chunking_report.json，只够 plan_indexes 读取，不含向量。"""
    index_dir.mkdir(parents=True, exist_ok=True)
    (index_dir / "chunking_report.json").write_text(
        json.dumps({"params": chunking if chunking is not None else asdict(config.pipeline.chunking)}), encoding="utf-8"
    )
    (index_dir / "build.json").write_text(
        json.dumps({
            "build_id": "test-build",
            "created_at": "2026-01-01T00:00:00",
            "pipeline_config_hash": "test-hash",
            "embedding_model": embedding_model or config.models.embedding_model,
            "embedding_dim": 16,
            "corpus_manifest_version": "test",
        }),
        encoding="utf-8",
    )


def _positive(i: int, category: str, *, hit: bool = True) -> QuestionResult:
    return QuestionResult(
        question_id=f"p{i}", question=f"问题 {i}", category=category, kind="positive", split="dev",
        corpus_kind="synthetic", status="ok", answer="答案 [C1]",
        evidence_texts=["前刹车片的原文引述"], evidence_sources=["demo_090_md_brk1234a_install_guide.md"],
        gold_quote="原文引述" if hit else "不存在的引述", gold_doc="demo_090",
    )


def _negative(i: int, category: str) -> QuestionResult:
    return QuestionResult(
        question_id=f"n{i}", question=f"无依据问题 {i}", category=category, kind="negative", split="dev",
        corpus_kind="public", status="no_reliable_answer", answer="知识库中没有找到足够相关的资料。",
        evidence_texts=[], evidence_sources=[],
    )


def test_experiments_file_keys_are_read_and_default_matches_pipeline(base):
    experiments = run_eval.load_experiments(EXPERIMENTS)
    run_eval.check_baseline(experiments, base)  # default 组与 pipeline.yaml 一致，不抛错
    for exp in experiments:
        if exp.name == "default":
            continue
        config = run_eval.apply_overrides(base, exp.overrides)
        for section, values in exp.overrides.items():
            for key, value in values.items():
                if (section, key) in run_eval.ENGINE_KEYS:
                    assert run_eval.engine_min_relevance(exp.overrides) == value
                else:
                    assert getattr(getattr(config.pipeline, section), key) == value, f"{exp.name}: {section}.{key}"


def test_old_experiment_keys_are_rejected():
    for bad in (
        {"retrieval": {"lexical_enabled": True}},
        {"retrieval": {"rerank_enabled": True}},
        {"chunking": {"min_chunk_length": 100}},
    ):
        with pytest.raises(ValueError):
            run_eval.check_overrides(bad)


def test_overrides_apply_on_top_of_defaults(base):
    overrides = {"chunking": {"target_chars": 300}, "retrieval": {"rrf_k": 20, "min_relevance": 0.3}}
    config = run_eval.apply_overrides(base, overrides)
    assert config.pipeline.chunking.target_chars == 300
    assert config.pipeline.chunking.overlap_chars == base.pipeline.chunking.overlap_chars
    assert config.pipeline.retrieval.rrf_k == 20
    assert config.pipeline.retrieval.lexical_top_k == base.pipeline.retrieval.lexical_top_k
    assert base.pipeline.chunking.target_chars == 450, "原配置不应被修改"
    assert run_eval.engine_min_relevance(overrides) == 0.3
    assert run_eval.engine_min_relevance({}) == 0.0


def test_invalid_overrides_are_rejected(base):
    with pytest.raises(ValueError):
        run_eval.apply_overrides(base, {"chunking": {"overlap_chars": 450}})  # 重叠不能不小于目标长度
    with pytest.raises(ValueError):
        run_eval.check_overrides({"retrieval": {"min_relevance": 1.5}})
    with pytest.raises(ValueError):
        run_eval.check_overrides({"chunking": {"target_chars": True}})


def test_index_plan_routes_groups_and_never_writes_latest(base, tmp_path):
    root = tmp_path / "index_builds"
    _write_index_meta(root / "latest", base)
    experiments = [
        run_eval.Experiment("default", {"chunking": {"target_chars": 450}}),
        run_eval.Experiment("rrf_k_20", {"retrieval": {"rrf_k": 20}}),
        run_eval.Experiment("target_chars_300", {"chunking": {"target_chars": 300}}),
        run_eval.Experiment("target_chars_300_rrf", {"chunking": {"target_chars": 300}, "retrieval": {"rrf_k": 20}}),
    ]
    plans = {p.name: p for p in run_eval.plan_indexes(experiments, base, root)}

    assert plans["default"].index_dir == root / "latest" and not plans["default"].needs_build
    assert plans["rrf_k_20"].index_dir == root / "latest" and not plans["rrf_k_20"].needs_build
    assert plans["target_chars_300"].index_dir == root / "exp_target_chars_300"
    assert plans["target_chars_300"].needs_build
    # 切块参数相同的两组共用一个目录，第二组不重建
    assert plans["target_chars_300_rrf"].index_dir == plans["target_chars_300"].index_dir
    assert not plans["target_chars_300_rrf"].needs_build
    assert all(not p.needs_build for p in plans.values() if p.index_dir == root / "latest")


def test_plan_rejects_mismatched_or_missing_indexes(base, tmp_path):
    root = tmp_path / "index_builds"
    _write_index_meta(root / "latest", base, chunking={**asdict(base.pipeline.chunking), "target_chars": 999})
    with pytest.raises(run_eval.RunError):
        run_eval.plan_indexes([run_eval.Experiment("default", {})], base, root)

    _write_index_meta(root / "latest", base)
    _write_index_meta(root / "exp_other", base)  # 切块参数为 450，实验组要求 300
    with pytest.raises(run_eval.RunError):
        run_eval.plan_indexes([run_eval.Experiment("other", {"chunking": {"target_chars": 300}})], base, root)

    with pytest.raises(run_eval.RunError):
        run_eval.plan_indexes([run_eval.Experiment("default", {})], base, tmp_path / "empty")


def test_check_baseline_rejects_drift(base):
    with pytest.raises(run_eval.RunError):
        run_eval.check_baseline([run_eval.Experiment("default", {"chunking": {"target_chars": 300}})], base)


def test_changed_settings_lists_only_differences(base):
    default = next(e for e in run_eval.load_experiments(EXPERIMENTS) if e.name == "default")
    assert run_eval.changed_settings(default.overrides, base) == {}
    changes = run_eval.changed_settings({"retrieval": {"min_relevance": 0.3}}, base)
    assert changes == {"retrieval": {"min_relevance": (0.0, 0.3)}}
    assert run_eval.describe_changes(changes) == "retrieval.min_relevance 0.0→0.3"


def test_report_has_required_fields_and_marks_small_categories(base, tmp_path):
    results = [_positive(i, "installation") for i in range(29)]  # 29 题：样本偏少
    results += [_positive(100 + i, "pricing") for i in range(25)] + [_negative(i, "pricing") for i in range(5)]  # 30 题
    plan = run_eval.GroupPlan(
        name="default", config=base, overrides={}, changes={}, min_relevance=0.0,
        index_dir=tmp_path / "latest", needs_build=False, index_source="latest（已有，未重建）",
    )
    index_meta = {
        "build_id": "b1", "created_at": "2026-01-01T00:00:00", "pipeline_config_hash": "h",
        "embedding_model": base.models.embedding_model, "embedding_dim": 1024, "corpus_manifest_version": "v",
    }
    attributions = {r.question_id: attribute(r, {}) for r in results}
    report = run_eval.build_report(
        run_id="run-1", plan=plan, split="dev", split_total=len(results), questions_total=len(results),
        questions_path=Path("eval/questions.jsonl"), results=results, attributions=attributions, gold_docs={},
        catalog_size=0, index_meta=index_meta, index_seconds=None, eval_seconds=1.0, started_at="2026-01-01T00:00:00",
        iterations=1000, complete=True,
    )

    env = report["environment"]
    for key in (
        "index_build_id", "index_source", "index_built_in_this_run", "embedding_model", "embedding_dim",
        "chat_model", "chat_model_version", "embedding_model_version", "min_relevance", "started_at",
        "finished_at", "duration_s", "git_revision",
    ):
        assert key in env, key
    assert env["index_build_id"] == "b1"
    assert report["subset"]["overall"]["positives"] == 54 and report["subset"]["overall"]["negatives"] == 5
    assert report["subset"]["by_category"]["installation"]["small_sample"] is True
    assert report["subset"]["by_category"]["pricing"]["small_sample"] is False
    effective = report["config"]["effective"]
    assert effective["chunking"]["target_chars"] == 450 and "rrf_k" in effective["retrieval"]
    assert "api_key" not in json.dumps(effective)

    out = tmp_path / "out"
    run_eval.write_group(out, run_eval.GroupRun(plan, results, attributions, report))
    assert json.loads((out / "report.json").read_text(encoding="utf-8"))["run_id"] == "run-1"
    assert "样本偏少" in (out / "report.md").read_text(encoding="utf-8")


def test_comparison_table_shows_paired_difference_against_baseline():
    hit = [_positive(i, "pricing") for i in range(12)]
    miss = [_positive(i, "pricing", hit=False) for i in range(12)]
    runs = [
        ComparisonRun(name="default", results=hit, settings="无", index="latest", report="default"),
        ComparisonRun(name="rrf_k_20", results=miss, settings="retrieval.rrf_k 60→20", index="latest", report="rrf_k_20"),
    ]
    text = render_comparison(runs, baseline="default", iterations=1000)
    assert "## 与基准组 default 的配对差值" in text
    assert "rrf_k_20 − default" in text
    assert "| Hit@1 |" in text and "default" in text
    with pytest.raises(ValueError):
        render_comparison(runs, baseline="missing", iterations=1000)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--split", "dev", "--experiments", str(EXPERIMENTS), "--min-relevance", "0.3"], "只用于单组模式"),
        (["--split", "dev", "--min-relevance", "1.5"], "应在 0 到 1 之间"),
    ],
)
def test_main_refuses_bad_min_relevance_before_any_run(monkeypatch, capsys, argv, message):
    # 两个分支都在加载配置和调用模型之前返回，所以这里不会产生任何模型调用
    monkeypatch.setattr(sys, "argv", ["run_eval.py", *argv])
    assert run_eval.main() == 1
    assert message in capsys.readouterr().out


def test_prewarm_fills_cache_with_single_text_requests_and_skips_failures(tmp_path):
    """预计算只发单段文本的请求，把结果写入与 build_index 相同的键；失败的一条不写入，且之后不再重复请求已缓存的条目。"""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    from autmod.ingest.index_build import EmbeddingCache, EmbeddingCacheKey, _compute_chunk_hash

    class StubGateway:
        embedding_model = "stub-embed"

        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        async def embed(self, texts):
            self.calls.append(list(texts))
            if texts == ["bad"]:
                raise ConnectionError("network")
            return [[float(len(t)), 1.0] for t in texts]

    chunks = [SimpleNamespace(chunk_id=f"c{i}", text=t) for i, t in enumerate(["aa", "bbb", "bad"])]
    cache = EmbeddingCache(tmp_path / "cache.sqlite")
    try:
        gateway = StubGateway()
        written = asyncio.run(run_eval.prewarm_embedding_cache(chunks, gateway=gateway, cache=cache, config_hash="cfg"))
        assert written == 2
        assert all(len(texts) == 1 for texts in gateway.calls)
        ok_key = EmbeddingCacheKey(_compute_chunk_hash(chunks[1]), "cfg", "stub-embed")
        np.testing.assert_array_equal(cache.get(ok_key), np.array([3.0, 1.0], dtype=np.float32))
        bad_key = EmbeddingCacheKey(_compute_chunk_hash(chunks[2]), "cfg", "stub-embed")
        assert cache.get(bad_key) is None

        again = StubGateway()
        assert asyncio.run(run_eval.prewarm_embedding_cache(chunks, gateway=again, cache=cache, config_hash="cfg")) == 0
        assert again.calls == [["bad"]]
    finally:
        cache.close()
