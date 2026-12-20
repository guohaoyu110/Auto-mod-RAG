"""配置加载与配置哈希的单元测试（任务 1.2）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from autmod.config import (
    ConfigError,
    config_hash,
    index_config_payload,
    load_config,
    resolve_env_placeholder,
)

SECRET_SENTINEL = "sk-SENTINEL-DO-NOT-LEAK-12345"

PIPELINE_DATA: dict[str, Any] = {
    "chunking": {"target_chars": 450, "overlap_chars": 60, "max_chars": 900, "table_rows_per_chunk": 8},
    "retrieval": {
        "top_k": 20,
        "min_filtered": 3,
        "m_evidence": 5,
        "lexical_top_k": 20,
        "rrf_k": 60,
        "fusion_top_n": 30,
    },
    "reranking": {"enabled": True, "min_relevance_score": 0.5},
    "eval": {"bootstrap_iterations": 1000, "judge_agreement_floor": None, "max_false_answer_rate": None},
    "metadata": {
        "vehicle_alias_file": "config/vehicle_aliases.yaml",
        "category_rules_file": "config/category_rules.yaml",
        "sku_prefixes_file": "config/sku_prefixes.yaml",
    },
    "output": {"index_build_dir": "artifacts/index_builds", "embed_cache": "artifacts/embed_cache.sqlite"},
}

MODELS_DATA: dict[str, Any] = {
    "backend": "ollama",
    "ollama": {
        "host": "http://localhost:11434",
        "chat_model": "qwen2.5:7b-instruct",
        "embedding_model": "bge-m3:latest",
        "embedding_dim": 1024,
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "api_key": "${OPENAI_API_KEY}",
        "chat_model": "gpt-4",
        "embedding_model": "text-embedding-3-large",
    },
    "local_models": {
        "reranker_dir": "models/bge-reranker-v2-m3",
        "embedding_cache_dir": "models/bge-m3",
    },
}


def _write_config(
    base: Path,
    pipeline: dict[str, Any] | None = None,
    models: dict[str, Any] | None = None,
) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    (base / "pipeline.yaml").write_text(
        yaml.safe_dump(pipeline if pipeline is not None else copy.deepcopy(PIPELINE_DATA), sort_keys=False),
        encoding="utf-8",
    )
    (base / "models.yaml").write_text(
        yaml.safe_dump(models if models is not None else copy.deepcopy(MODELS_DATA), sort_keys=False),
        encoding="utf-8",
    )
    return base


def _pipeline(**edits: Any) -> dict[str, Any]:
    data = copy.deepcopy(PIPELINE_DATA)
    for path, value in edits.items():
        section, key = path.split("__")
        data[section][key] = value
    return data


def _models(**edits: Any) -> dict[str, Any]:
    data = copy.deepcopy(MODELS_DATA)
    for path, value in edits.items():
        if "__" not in path:
            data[path] = value
            continue
        section, key = path.split("__")
        data[section][key] = value
    return data


def _reverse_key_order(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _reverse_key_order(v) for k, v in reversed(list(value.items()))}
    return value


# ---------------------------------------------------------------------------
# 默认值与加载
# ---------------------------------------------------------------------------


def test_project_config_loads_with_documented_defaults() -> None:
    cfg = load_config()

    assert cfg.pipeline.retrieval.lexical_top_k == 20
    assert cfg.pipeline.retrieval.rrf_k == 60
    assert cfg.pipeline.retrieval.fusion_top_n == 30
    assert cfg.pipeline.eval.bootstrap_iterations == 1000
    # 忠实度人工一致率下限未设默认值，加载成功但为未配置状态
    assert cfg.pipeline.eval.judge_agreement_floor is None
    # 开发集负例误答率目标：原为未配置，任务 13.2 按登记规则设为演示验收标准 0.10（见 artifacts/eval_reports/dev_sweep/selection.md）
    assert cfg.pipeline.eval.max_false_answer_rate == 0.1


def test_optional_fields_fall_back_to_defaults_when_missing(tmp_path: Path) -> None:
    pipeline = _pipeline()
    del pipeline["retrieval"]["lexical_top_k"]
    del pipeline["retrieval"]["rrf_k"]
    del pipeline["retrieval"]["fusion_top_n"]
    pipeline["eval"].pop("bootstrap_iterations")
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    cfg = load_config(base)

    assert cfg.pipeline.retrieval.lexical_top_k == 20
    assert cfg.pipeline.retrieval.rrf_k == 60
    assert cfg.pipeline.retrieval.fusion_top_n == 30
    assert cfg.pipeline.eval.bootstrap_iterations == 1000


def test_threshold_values_are_loaded_when_set(tmp_path: Path) -> None:
    pipeline = _pipeline(eval__judge_agreement_floor=0.8, eval__max_false_answer_rate=0.1)
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    cfg = load_config(base)

    assert cfg.pipeline.eval.judge_agreement_floor == pytest.approx(0.8)
    assert cfg.pipeline.eval.max_false_answer_rate == pytest.approx(0.1)
    assert cfg.pipeline.eval.require_judge_agreement_floor() == pytest.approx(0.8)
    assert cfg.pipeline.eval.require_max_false_answer_rate() == pytest.approx(0.1)


def test_unset_thresholds_raise_when_eval_requires_them(tmp_path: Path) -> None:
    base = _write_config(tmp_path / "config")
    cfg = load_config(base)

    with pytest.raises(ConfigError, match="eval.judge_agreement_floor 未配置"):
        cfg.pipeline.eval.require_judge_agreement_floor()
    with pytest.raises(ConfigError, match="eval.max_false_answer_rate 未配置"):
        cfg.pipeline.eval.require_max_false_answer_rate()


# ---------------------------------------------------------------------------
# 缺失字段与类型错误
# ---------------------------------------------------------------------------


def test_missing_required_field_reports_file_and_path(tmp_path: Path) -> None:
    pipeline = _pipeline()
    del pipeline["chunking"]["target_chars"]
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    with pytest.raises(ConfigError) as excinfo:
        load_config(base)

    message = str(excinfo.value)
    assert "pipeline.yaml" in message
    assert "chunking.target_chars" in message


def test_missing_threshold_key_is_an_error_even_though_value_may_be_null(tmp_path: Path) -> None:
    pipeline = _pipeline()
    del pipeline["eval"]["judge_agreement_floor"]
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    with pytest.raises(ConfigError, match="eval.judge_agreement_floor"):
        load_config(base)


def test_missing_section_is_reported(tmp_path: Path) -> None:
    pipeline = _pipeline()
    del pipeline["reranking"]
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    with pytest.raises(ConfigError, match="缺少必需字段 reranking"):
        load_config(base)


@pytest.mark.parametrize("bad_value", ["450", 450.0, True, None])
def test_wrong_type_reports_field_path(tmp_path: Path, bad_value: Any) -> None:
    pipeline = _pipeline(chunking__target_chars=bad_value)
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    with pytest.raises(ConfigError, match="chunking.target_chars"):
        load_config(base)


def test_chunking_relation_is_checked(tmp_path: Path) -> None:
    pipeline = _pipeline(chunking__overlap_chars=450)  # 重叠不能不小于目标长度
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    with pytest.raises(ConfigError, match="overlap_chars < target_chars <= max_chars"):
        load_config(base)


def test_threshold_out_of_range_is_rejected(tmp_path: Path) -> None:
    pipeline = _pipeline(eval__max_false_answer_rate=1.5)
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    with pytest.raises(ConfigError, match="eval.max_false_answer_rate"):
        load_config(base)


def test_bootstrap_iterations_below_requirement_is_rejected(tmp_path: Path) -> None:
    pipeline = _pipeline(eval__bootstrap_iterations=999)
    base = _write_config(tmp_path / "config", pipeline=pipeline)

    with pytest.raises(ConfigError, match="eval.bootstrap_iterations"):
        load_config(base)


def test_unknown_backend_is_rejected(tmp_path: Path) -> None:
    base = _write_config(tmp_path / "config", models=_models(backend="azure"))

    with pytest.raises(ConfigError, match="backend"):
        load_config(base)


def test_missing_file_is_reported(tmp_path: Path) -> None:
    empty = tmp_path / "config"
    empty.mkdir()

    with pytest.raises(ConfigError, match="配置文件不存在"):
        load_config(empty)


def test_yaml_syntax_error_reports_line_without_echoing_content(tmp_path: Path) -> None:
    base = _write_config(tmp_path / "config")
    (base / "models.yaml").write_text(f"backend: [unclosed\napi_key: {SECRET_SENTINEL}\n", encoding="utf-8")

    with pytest.raises(ConfigError) as excinfo:
        load_config(base)

    assert "解析失败" in str(excinfo.value)
    assert SECRET_SENTINEL not in str(excinfo.value)


# ---------------------------------------------------------------------------
# 密钥占位符
# ---------------------------------------------------------------------------


def test_api_key_placeholder_is_kept_unexpanded_on_load(tmp_path: Path) -> None:
    base = _write_config(tmp_path / "config")

    cfg = load_config(base)

    assert cfg.models.openai.api_key_ref == "${OPENAI_API_KEY}"


def test_literal_api_key_in_config_is_rejected_without_echoing_it(tmp_path: Path) -> None:
    base = _write_config(tmp_path / "config", models=_models(openai__api_key=SECRET_SENTINEL))

    with pytest.raises(ConfigError) as excinfo:
        load_config(base)

    assert "openai.api_key" in str(excinfo.value)
    assert SECRET_SENTINEL not in str(excinfo.value)


def test_resolve_env_placeholder_reads_from_environment() -> None:
    assert resolve_env_placeholder("${OPENAI_API_KEY}", {"OPENAI_API_KEY": SECRET_SENTINEL}) == SECRET_SENTINEL


def test_resolve_env_placeholder_returns_none_when_missing_or_empty() -> None:
    assert resolve_env_placeholder("${OPENAI_API_KEY}", {}) is None
    assert resolve_env_placeholder("${OPENAI_API_KEY}", {"OPENAI_API_KEY": ""}) is None


def test_resolve_env_placeholder_rejects_non_placeholder_without_echoing() -> None:
    with pytest.raises(ConfigError) as excinfo:
        resolve_env_placeholder(SECRET_SENTINEL, {})

    assert SECRET_SENTINEL not in str(excinfo.value)


# ---------------------------------------------------------------------------
# 配置哈希
# ---------------------------------------------------------------------------


def test_config_hash_is_64_char_hex(tmp_path: Path) -> None:
    digest = config_hash(load_config(_write_config(tmp_path / "config")))

    assert len(digest) == 64
    int(digest, 16)  # 不是十六进制会抛出 ValueError


def test_config_hash_is_stable_across_key_order(tmp_path: Path) -> None:
    base_a = _write_config(tmp_path / "a")
    base_b = _write_config(
        tmp_path / "b",
        pipeline=_reverse_key_order(copy.deepcopy(PIPELINE_DATA)),
        models=_reverse_key_order(copy.deepcopy(MODELS_DATA)),
    )
    # 确认两份文件的键顺序确实不同，测试才有意义
    assert (base_a / "pipeline.yaml").read_text(encoding="utf-8") != (base_b / "pipeline.yaml").read_text(
        encoding="utf-8"
    )

    assert config_hash(load_config(base_a)) == config_hash(load_config(base_b))


def test_config_hash_is_deterministic_for_same_input(tmp_path: Path) -> None:
    base = _write_config(tmp_path / "config")

    assert config_hash(load_config(base)) == config_hash(load_config(base))


@pytest.mark.parametrize(
    "edits",
    [
        {"chunking__target_chars": 451},
        {"chunking__overlap_chars": 120},
        {"chunking__max_chars": 1000},
        {"chunking__table_rows_per_chunk": 16},
        {"retrieval__rrf_k": 30},
        {"retrieval__lexical_top_k": 50},
        {"retrieval__fusion_top_n": 40},
    ],
)
def test_config_hash_changes_when_index_relevant_pipeline_fields_change(
    tmp_path: Path, edits: dict[str, int]
) -> None:
    original = config_hash(load_config(_write_config(tmp_path / "orig")))
    changed = config_hash(load_config(_write_config(tmp_path / "changed", pipeline=_pipeline(**edits))))

    assert changed != original


def test_config_hash_changes_with_embedding_model(tmp_path: Path) -> None:
    original = config_hash(load_config(_write_config(tmp_path / "orig")))
    changed_model = config_hash(
        load_config(_write_config(tmp_path / "model", models=_models(ollama__embedding_model="nomic-embed-text")))
    )
    changed_dim = config_hash(
        load_config(_write_config(tmp_path / "dim", models=_models(ollama__embedding_dim=768)))
    )
    changed_backend = config_hash(load_config(_write_config(tmp_path / "backend", models=_models(backend="openai"))))

    assert len({original, changed_model, changed_dim, changed_backend}) == 4


@pytest.mark.parametrize(
    "pipeline_edits, models_edits",
    [
        ({"eval__bootstrap_iterations": 2000}, {}),
        ({"eval__judge_agreement_floor": 0.9}, {}),
        ({"eval__max_false_answer_rate": 0.05}, {}),
        ({}, {"openai__api_key": "${OTHER_KEY_NAME}"}),
        ({}, {"openai__base_url": "https://proxy.example.com/v1"}),
        ({}, {"ollama__host": "http://gpu-box:11434"}),
        ({}, {"ollama__chat_model": "qwen2.5:14b-instruct"}),
        ({}, {"openai__chat_model": "gpt-4o"}),
        ({}, {"local_models__reranker_dir": "/data/models/reranker"}),
    ],
)
def test_config_hash_ignores_secrets_eval_and_non_index_fields(
    tmp_path: Path, pipeline_edits: dict[str, Any], models_edits: dict[str, Any]
) -> None:
    original = config_hash(load_config(_write_config(tmp_path / "orig")))
    pipeline = _pipeline(**pipeline_edits)
    models = _models(**models_edits)
    changed = config_hash(load_config(_write_config(tmp_path / "changed", pipeline=pipeline, models=models)))

    assert changed == original


def test_secret_value_never_enters_hash_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = _write_config(tmp_path / "config")
    cfg = load_config(base)
    hash_without_env = config_hash(cfg)

    monkeypatch.setenv("OPENAI_API_KEY", SECRET_SENTINEL)
    hash_with_env = config_hash(cfg)
    payload_json = json.dumps(index_config_payload(cfg), sort_keys=True)

    assert hash_with_env == hash_without_env
    assert SECRET_SENTINEL not in payload_json
    assert "api_key" not in payload_json
    assert "OPENAI_API_KEY" not in payload_json


def test_hash_payload_contains_only_index_relevant_sections(tmp_path: Path) -> None:
    payload = index_config_payload(load_config(_write_config(tmp_path / "config")))

    assert set(payload) == {"chunking", "retrieval", "embedding"}
    assert payload["embedding"] == {"backend": "ollama", "model": "bge-m3:latest", "dim": 1024}
