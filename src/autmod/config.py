"""配置加载与配置哈希。

读取 config/pipeline.yaml 与 config/models.yaml，返回不可变的结构化对象。

密钥处理：models.yaml 中的接口密钥只能写成环境变量占位符（如 ${OPENAI_API_KEY}）。
加载时只保留占位符文本，不展开、不写日志。需要密钥时调用
resolve_env_placeholder 从环境变量读取；变量缺失时返回 None，由调用方决定如何报错。

配置哈希只覆盖与索引构建有关的字段（见 index_config_payload），不含密钥、
服务地址和评测运行参数。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config"
PIPELINE_FILE = "pipeline.yaml"
MODELS_FILE = "models.yaml"

# 可选字段的默认值。pipeline.yaml 中已写明这些值，缺失时使用同样的默认值。
DEFAULT_LEXICAL_TOP_K = 20
DEFAULT_RRF_K = 60
DEFAULT_FUSION_TOP_N = 30
DEFAULT_BOOTSTRAP_ITERATIONS = 1000
MIN_BOOTSTRAP_ITERATIONS = 1000  # 需求 13.17：重采样次数不少于 1000

_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_REQUIRED = object()


class ConfigError(ValueError):
    """配置文件缺失、字段缺失、类型或取值不合法。

    消息中给出文件名和字段路径。消息不包含配置中的字段值，因此密钥不会出现在错误信息里。
    """


@dataclass(frozen=True)
class ChunkingConfig:
    target_chars: int
    overlap_chars: int
    max_chars: int
    table_rows_per_chunk: int


@dataclass(frozen=True)
class RetrievalConfig:
    top_k: int
    min_filtered: int
    m_evidence: int
    lexical_top_k: int
    rrf_k: int
    fusion_top_n: int


@dataclass(frozen=True)
class RerankingConfig:
    enabled: bool
    min_relevance_score: float


@dataclass(frozen=True)
class EvalConfig:
    bootstrap_iterations: int
    # None 表示未配置。用户填写前，依赖该值的评测步骤必须报错。
    judge_agreement_floor: float | None
    max_false_answer_rate: float | None

    def require_judge_agreement_floor(self) -> float:
        if self.judge_agreement_floor is None:
            raise ConfigError(
                "eval.judge_agreement_floor 未配置。请在 config/pipeline.yaml 中填写忠实度人工一致率下限（0 到 1）后再运行评测。"
            )
        return self.judge_agreement_floor

    def require_max_false_answer_rate(self) -> float:
        if self.max_false_answer_rate is None:
            raise ConfigError(
                "eval.max_false_answer_rate 未配置。请在 config/pipeline.yaml 中填写开发集负例误答率目标（0 到 1）后再调参。"
            )
        return self.max_false_answer_rate


@dataclass(frozen=True)
class MetadataConfig:
    vehicle_alias_file: str
    category_rules_file: str
    sku_prefixes_file: str


@dataclass(frozen=True)
class OutputConfig:
    index_build_dir: str
    embed_cache: str


@dataclass(frozen=True)
class PipelineConfig:
    chunking: ChunkingConfig
    retrieval: RetrievalConfig
    reranking: RerankingConfig
    eval: EvalConfig
    metadata: MetadataConfig
    output: OutputConfig


@dataclass(frozen=True)
class OllamaConfig:
    host: str
    chat_model: str
    embedding_model: str
    embedding_dim: int


@dataclass(frozen=True)
class OpenAICompatConfig:
    base_url: str
    # 占位符文本，例如 "${OPENAI_API_KEY}"。对象中不保存展开后的密钥。
    api_key_ref: str
    chat_model: str
    embedding_model: str
    # 对话模型可以和向量模型用不同的服务商。两项都不写时，对话沿用上面的 base_url 和 api_key_ref。
    chat_base_url: str | None = None
    chat_api_key_ref: str | None = None

    def resolve_api_key(self, environ: Mapping[str, str] | None = None) -> str | None:
        return resolve_env_placeholder(self.api_key_ref, environ)

    def resolve_chat_api_key(self, environ: Mapping[str, str] | None = None) -> str | None:
        return resolve_env_placeholder(self.chat_api_key_ref or self.api_key_ref, environ)


@dataclass(frozen=True)
class LocalModelsConfig:
    reranker_dir: str
    embedding_cache_dir: str


@dataclass(frozen=True)
class ModelsConfig:
    backend: Literal["ollama", "openai"]
    ollama: OllamaConfig
    openai: OpenAICompatConfig
    local_models: LocalModelsConfig

    @property
    def embedding_model(self) -> str:
        """当前后端使用的向量模型名称。"""
        if self.backend == "ollama":
            return self.ollama.embedding_model
        return self.openai.embedding_model

    @property
    def embedding_dim(self) -> int | None:
        """当前后端的向量维度。OpenAI 兼容接口的配置中没有维度，返回 None。"""
        if self.backend == "ollama":
            return self.ollama.embedding_dim
        return None


@dataclass(frozen=True)
class AppConfig:
    pipeline: PipelineConfig
    models: ModelsConfig
    corpus_manifest_version: str


class _Section:
    """对一个 YAML 映射做带字段路径的读取。"""

    def __init__(self, raw: Any, file: str, path: str) -> None:
        if not isinstance(raw, Mapping):
            raise ConfigError(f"配置文件 {file} 字段 {path or '(根)'} 应为映射，实际为 {_type_name(raw)}")
        self._raw = raw
        self._file = file
        self._path = path

    def _where(self, key: str) -> str:
        return f"{self._path}.{key}" if self._path else key

    def _fail(self, key: str, problem: str) -> ConfigError:
        return ConfigError(f"配置文件 {self._file} 字段 {self._where(key)} {problem}")

    def _missing(self, key: str) -> ConfigError:
        return ConfigError(f"配置文件 {self._file} 缺少必需字段 {self._where(key)}")

    def get_section(self, key: str) -> _Section:
        if key not in self._raw:
            raise self._missing(key)
        return _Section(self._raw[key], self._file, self._where(key))

    def get_str(self, key: str) -> str:
        if key not in self._raw:
            raise self._missing(key)
        value = self._raw[key]
        if not isinstance(value, str) or not value.strip():
            raise self._fail(key, f"应为非空字符串，实际为 {_type_name(value)}")
        return value

    def get_optional_str(self, key: str) -> str | None:
        """读取可选字符串。字段缺失或为 null 返回 None；存在但不是非空字符串则报错。"""
        if key not in self._raw or self._raw[key] is None:
            return None
        return self.get_str(key)

    def get_int(self, key: str, *, default: Any = _REQUIRED, minimum: int | None = None) -> int:
        if key not in self._raw:
            if default is _REQUIRED:
                raise self._missing(key)
            return default
        value = self._raw[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise self._fail(key, f"应为整数，实际为 {_type_name(value)}")
        if minimum is not None and value < minimum:
            raise self._fail(key, f"不能小于 {minimum}，实际为 {value}")
        return value

    def get_float(self, key: str, *, minimum: float | None = None, maximum: float | None = None) -> float:
        """读取必填小数。字段为 null 时报错。"""
        value = self._float_or_none(key, minimum=minimum, maximum=maximum)
        if value is None:
            raise self._fail(key, "不能为空")
        return value

    def get_optional_float(
        self, key: str, *, minimum: float | None = None, maximum: float | None = None
    ) -> float | None:
        """读取可空小数。字段必须存在；写 null 表示未配置，返回 None。"""
        return self._float_or_none(key, minimum=minimum, maximum=maximum)

    def _float_or_none(self, key: str, *, minimum: float | None, maximum: float | None) -> float | None:
        if key not in self._raw:
            raise self._missing(key)
        value = self._raw[key]
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise self._fail(key, f"应为数值，实际为 {_type_name(value)}")
        if minimum is not None and value < minimum:
            raise self._fail(key, f"不能小于 {minimum}，实际为 {value}")
        if maximum is not None and value > maximum:
            raise self._fail(key, f"不能大于 {maximum}，实际为 {value}")
        return float(value)

    def get_bool(self, key: str) -> bool:
        if key not in self._raw:
            raise self._missing(key)
        value = self._raw[key]
        if not isinstance(value, bool):
            raise self._fail(key, f"应为布尔值，实际为 {_type_name(value)}")
        return value


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    return type(value).__name__


def _read_yaml(path: Path) -> Mapping[str, Any]:
    if not path.is_file():
        raise ConfigError(f"配置文件不存在：{path}")
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        # 只报告位置和问题描述，不回显文件内容，避免密钥经错误信息泄露。
        mark = getattr(exc, "problem_mark", None)
        where = f"第 {mark.line + 1} 行" if mark is not None else "位置未知"
        problem = getattr(exc, "problem", None) or "语法错误"
        raise ConfigError(f"配置文件 {path.name} 解析失败（{where}）：{problem}") from None
    if not isinstance(data, Mapping):
        raise ConfigError(f"配置文件 {path.name} 顶层应为映射，实际为 {_type_name(data)}")
    return data


def _parse_pipeline(data: Mapping[str, Any], file: str) -> PipelineConfig:
    root = _Section(data, file, "")

    ch = root.get_section("chunking")
    chunking = ChunkingConfig(
        target_chars=ch.get_int("target_chars", minimum=1),
        overlap_chars=ch.get_int("overlap_chars", minimum=0),
        max_chars=ch.get_int("max_chars", minimum=1),
        table_rows_per_chunk=ch.get_int("table_rows_per_chunk", minimum=1),
    )
    if not (chunking.overlap_chars < chunking.target_chars <= chunking.max_chars):
        raise ConfigError(
            f"配置文件 {file} 中 chunking 需满足 overlap_chars < target_chars <= max_chars，"
            f"实际为 overlap_chars={chunking.overlap_chars}, target_chars={chunking.target_chars}, "
            f"max_chars={chunking.max_chars}"
        )

    rt = root.get_section("retrieval")
    retrieval = RetrievalConfig(
        top_k=rt.get_int("top_k", minimum=1),
        min_filtered=rt.get_int("min_filtered", minimum=0),
        m_evidence=rt.get_int("m_evidence", minimum=1),
        lexical_top_k=rt.get_int("lexical_top_k", default=DEFAULT_LEXICAL_TOP_K, minimum=1),
        rrf_k=rt.get_int("rrf_k", default=DEFAULT_RRF_K, minimum=1),
        fusion_top_n=rt.get_int("fusion_top_n", default=DEFAULT_FUSION_TOP_N, minimum=1),
    )

    rr = root.get_section("reranking")
    reranking = RerankingConfig(
        enabled=rr.get_bool("enabled"),
        min_relevance_score=rr.get_float("min_relevance_score"),
    )

    ev = root.get_section("eval")
    eval_cfg = EvalConfig(
        bootstrap_iterations=ev.get_int(
            "bootstrap_iterations",
            default=DEFAULT_BOOTSTRAP_ITERATIONS,
            minimum=MIN_BOOTSTRAP_ITERATIONS,
        ),
        judge_agreement_floor=ev.get_optional_float("judge_agreement_floor", minimum=0.0, maximum=1.0),
        max_false_answer_rate=ev.get_optional_float("max_false_answer_rate", minimum=0.0, maximum=1.0),
    )

    md = root.get_section("metadata")
    metadata = MetadataConfig(
        vehicle_alias_file=md.get_str("vehicle_alias_file"),
        category_rules_file=md.get_str("category_rules_file"),
        sku_prefixes_file=md.get_str("sku_prefixes_file"),
    )

    out = root.get_section("output")
    output = OutputConfig(
        index_build_dir=out.get_str("index_build_dir"),
        embed_cache=out.get_str("embed_cache"),
    )

    return PipelineConfig(
        chunking=chunking,
        retrieval=retrieval,
        reranking=reranking,
        eval=eval_cfg,
        metadata=metadata,
        output=output,
    )


def _parse_models(data: Mapping[str, Any], file: str) -> ModelsConfig:
    root = _Section(data, file, "")

    backend = root.get_str("backend")
    if backend not in ("ollama", "openai"):
        raise ConfigError(
            f"配置文件 {file} 字段 backend 只能是 \"ollama\" 或 \"openai\"，实际为 {backend!r}"
        )

    ol = root.get_section("ollama")
    ollama = OllamaConfig(
        host=ol.get_str("host"),
        chat_model=ol.get_str("chat_model"),
        embedding_model=ol.get_str("embedding_model"),
        embedding_dim=ol.get_int("embedding_dim", minimum=1),
    )

    oa = root.get_section("openai")
    api_key_ref = oa.get_str("api_key")
    if _PLACEHOLDER_RE.fullmatch(api_key_ref) is None:
        # 错误信息不回显该值，因为它可能是误写进配置的真实密钥。
        raise ConfigError(
            f"配置文件 {file} 字段 openai.api_key 必须是环境变量占位符（如 ${{OPENAI_API_KEY}}），"
            "不能把密钥直接写入配置文件"
        )
    
    # 展开环境变量
    base_url_raw = oa.get_str("base_url")
    chat_model_raw = oa.get_str("chat_model")
    embedding_model_raw = oa.get_str("embedding_model")
    
    # 从环境变量读取实际值（如果配置的是占位符）
    base_url = _resolve_env_value(base_url_raw)
    chat_model = _resolve_env_value(chat_model_raw)
    embedding_model = _resolve_env_value(embedding_model_raw)
    
    # 对话专用的服务地址和密钥（可选）。密钥同样只能写成占位符。
    chat_base_url_raw = oa.get_optional_str("chat_base_url")
    chat_base_url = (_resolve_env_value(chat_base_url_raw) or chat_base_url_raw) if chat_base_url_raw else None
    chat_api_key_ref = oa.get_optional_str("chat_api_key")
    if chat_api_key_ref is not None and _PLACEHOLDER_RE.fullmatch(chat_api_key_ref) is None:
        raise ConfigError(
            f"配置文件 {file} 字段 openai.chat_api_key 必须是环境变量占位符（如 ${{DEEPSEEK_API_KEY}}），"
            "不能把密钥直接写入配置文件"
        )

    openai = OpenAICompatConfig(
        base_url=base_url or base_url_raw,
        api_key_ref=api_key_ref,  # 保持为占位符
        chat_model=chat_model or chat_model_raw,
        embedding_model=embedding_model or embedding_model_raw,
        chat_base_url=chat_base_url,
        chat_api_key_ref=chat_api_key_ref,
    )

    lm = root.get_section("local_models")
    local_models = LocalModelsConfig(
        reranker_dir=lm.get_str("reranker_dir"),
        embedding_cache_dir=lm.get_str("embedding_cache_dir"),
    )

    return ModelsConfig(
        backend=cast(Literal["ollama", "openai"], backend),
        ollama=ollama,
        openai=openai,
        local_models=local_models,
    )


def load_pipeline_config(path: Path | str) -> PipelineConfig:
    p = Path(path)
    return _parse_pipeline(_read_yaml(p), p.name)


def load_models_config(path: Path | str) -> ModelsConfig:
    p = Path(path)
    return _parse_models(_read_yaml(p), p.name)


def load_config(config_dir: Path | str | None = None) -> AppConfig:
    """读取 config_dir 下的 pipeline.yaml 与 models.yaml。未指定时使用项目根目录下的 config/。"""
    base = DEFAULT_CONFIG_DIR if config_dir is None else Path(config_dir)
    # 加载语料清单以获取版本号
    from autmod.corpus_manifest import load_manifest
    manifest = load_manifest()
    return AppConfig(
        pipeline=load_pipeline_config(base / PIPELINE_FILE),
        models=load_models_config(base / MODELS_FILE),
        corpus_manifest_version=manifest.version,
    )


def _resolve_env_value(ref: str) -> str | None:
    """把 ${VAR} 形式的占位符展开为环境变量的值。
    
    与 resolve_env_placeholder 类似，但用于非密钥字段。
    变量缺失或为空时返回 None。
    """
    m = _PLACEHOLDER_RE.fullmatch(ref)
    if m is None:
        return None  # 不是占位符，原样返回
    env = os.environ
    value = env.get(m.group(1))
    return value if value else None


def resolve_env_placeholder(ref: str, environ: Mapping[str, str] | None = None) -> str | None:
    """把 ${VAR} 形式的占位符展开为环境变量的值。

    变量缺失或为空时返回 None。返回值是密钥，调用方不得把它写入日志或哈希输入。
    """
    m = _PLACEHOLDER_RE.fullmatch(ref)
    if m is None:
        raise ConfigError("值不是 ${VAR} 形式的环境变量占位符")
    env = os.environ if environ is None else environ
    value = env.get(m.group(1))
    return value if value else None


def index_config_payload(config: AppConfig) -> dict[str, Any]:
    """返回参与配置哈希的字段。

    包含：分块参数、检索参数、向量模型的后端、名称与维度。
    不包含：密钥与占位符、服务地址（host、base_url）、对话模型、本地模型路径、eval 参数、
    元数据文件路径和输出路径。
    """
    p = config.pipeline
    m = config.models
    return {
        "chunking": {
            "target_chars": p.chunking.target_chars,
            "overlap_chars": p.chunking.overlap_chars,
            "max_chars": p.chunking.max_chars,
            "table_rows_per_chunk": p.chunking.table_rows_per_chunk,
        },
        "retrieval": {
            "top_k": p.retrieval.top_k,
            "min_filtered": p.retrieval.min_filtered,
            "m_evidence": p.retrieval.m_evidence,
            "lexical_top_k": p.retrieval.lexical_top_k,
            "rrf_k": p.retrieval.rrf_k,
            "fusion_top_n": p.retrieval.fusion_top_n,
        },
        "embedding": {
            "backend": m.backend,
            "model": m.embedding_model,
            "dim": m.embedding_dim,
        },
    }


def config_hash(config: AppConfig) -> str:
    """对 index_config_payload 做规范化 JSON 序列化（键排序、无空白）后计算 SHA-256，返回 64 位十六进制字符串。"""
    payload = json.dumps(
        index_config_payload(config),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
