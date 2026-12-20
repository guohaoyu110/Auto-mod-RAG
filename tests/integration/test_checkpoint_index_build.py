"""任务 5.5 检查点：用桩网关构建样例语料的索引版本。

流程：读取 corpus/manifest.yaml 中的若干样例文档，走完整的切块流程，
用桩网关（stub gateway）进行向量调用，写入一个临时索引构建版本目录。

检查：
- 所有输出文件存在（vectors.npy, chunks.jsonl, build.json, chunking_report.json, batch_report.json）
- 计数一致（chunks.jsonl 行数 = vectors.npy 行数 = build.json 中的 chunk_count）
- 年款与配置字段可以被读取（chunks.jsonl 中包含 model_years 和 configurations 字段）

运行方式：
    PYTHONPATH=src .venv/bin/python -m pytest tests/integration/test_checkpoint_index_build.py -p no:cacheprovider -q
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from autmod.config import load_config, config_hash
from autmod.ingest.chunk_pipeline import build_chunks
from autmod.ingest.clean import remove_repeated_lines
from autmod.ingest.index_build import IndexBuild, KnowledgeChunkWithVector, build_index
from autmod.ingest.parse_source import parse_source
from autmod.models.gateway import ModelGateway


REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_DIR = REPO_ROOT / "corpus"
MANIFEST_PATH = CORPUS_DIR / "manifest.yaml"
CONFIG_PATH = REPO_ROOT / "config"


class MockGateway(ModelGateway):
    """桩网关：不调用真实模型，返回固定向量。"""

    def __init__(self, embedding_dim: int = 8) -> None:
        self._embedding_dim = embedding_dim
        self.embedding_model = "mock-bge-m3"
        self.name = "mock:mock-bge-m3"

    @property
    def embedding_dim(self) -> int:
        return self._embedding_dim

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """返回固定维度的单位向量（为简化测试，不追求语义正确性）。"""
        # Return unit vectors with 1.0 in first dimension, 0 elsewhere
        vectors = []
        for _ in texts:
            vec = [0.0] * self._embedding_dim
            vec[0] = 1.0
            vectors.append(vec)
        return vectors


@pytest.fixture(scope="module")
def sample_entries() -> list[dict[str, Any]]:
    """从语料清单中取前 3 份文档作为样例（避免测试太慢）。"""
    data = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    return list(data["documents"])[:3]


@pytest.fixture
def pipeline_config() -> dict:
    """加载 pipeline.yaml 配置。"""
    config = load_config(CONFIG_PATH)
    return {
        "target_chars": config.pipeline.chunking.target_chars,
        "overlap_chars": config.pipeline.chunking.overlap_chars,
        "max_chars": config.pipeline.chunking.max_chars,
        "table_rows_per_chunk": config.pipeline.chunking.table_rows_per_chunk,
    }


def _cleaned_segments_for_doc(path: Path, doc_id: str) -> list[dict]:
    """解析并清洗一份文档，返回清洗后的片段列表（用于 build_chunks 的输入格式）。"""
    parsed = parse_source(path, doc_id=doc_id)
    kept, _ = remove_repeated_lines(list(parsed.segments))
    return kept


def _build_chunks_for_docs(entries: list[dict[str, Any]]) -> list[KnowledgeChunk]:
    """为多份文档构建知识块。"""
    from autmod.category import load_category_rules

    config = load_config(CONFIG_PATH)
    rules = load_category_rules(CONFIG_PATH / "category_rules.yaml")

    all_segments: list[list[dict]] = []
    for entry in entries:
        path = CORPUS_DIR / "raw" / entry["file_path"]
        doc_id = Path(entry["file_path"]).stem
        segments = _cleaned_segments_for_doc(path, doc_id)
        all_segments.append(segments)

    chunks = build_chunks(all_segments, chunking=config.pipeline.chunking, category_rules=rules)
    return chunks  # type: ignore


def test_index_build_outputs_exist(tmp_path: Path, sample_entries: list[dict[str, Any]], pipeline_config: dict) -> None:
    """测试索引构建版本目录包含所有必需的输出文件。"""
    chunks = _build_chunks_for_docs(sample_entries)
    gateway = MockGateway(embedding_dim=8)
    config = load_config(CONFIG_PATH)
    output_dir = tmp_path / "index_build"

    async def run_build() -> IndexBuild:
        return await build_index(
            chunks,
            gateway,
            config_hash=config_hash(config),
            output_dir=str(output_dir),
            chunking_config=pipeline_config,
            corpus_manifest_version=yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")).get("manifest_version"),
            batch_report={},  # Empty batch report to trigger file write
        )

    asyncio.run(run_build())

    assert (output_dir / "vectors.npy").exists(), "vectors.npy 不存在"
    assert (output_dir / "chunks.jsonl").exists(), "chunks.jsonl 不存在"
    assert (output_dir / "build.json").exists(), "build.json 不存在"
    assert (output_dir / "chunking_report.json").exists(), "chunking_report.json 不存在"
    assert (output_dir / "batch_report.json").exists(), "batch_report.json 不存在"


def test_index_build_counts_consistency(tmp_path: Path, sample_entries: list[dict[str, Any]], pipeline_config: dict) -> None:
    """测试输出文件中的计数一致：chunks.jsonl 行数 = vectors.npy 行数 = build.json 中的 chunk_count。"""
    chunks = _build_chunks_for_docs(sample_entries)
    gateway = MockGateway(embedding_dim=8)
    config = load_config(CONFIG_PATH)
    output_dir = tmp_path / "index_build"

    async def run_build() -> IndexBuild:
        return await build_index(
            chunks,
            gateway,
            config_hash=config_hash(config),
            output_dir=str(output_dir),
            chunking_config=pipeline_config,
            corpus_manifest_version=yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")).get("manifest_version"),
            batch_report={},
        )

    asyncio.run(run_build())

    chunks_lines = sum(1 for _ in open(output_dir / "chunks.jsonl", "r", encoding="utf-8"))
    vectors = np.load(output_dir / "vectors.npy")
    with open(output_dir / "build.json", "r", encoding="utf-8") as f:
        build_info = json.load(f)
    chunk_count = build_info["chunk_count"]

    assert chunks_lines == vectors.shape[0], f"chunks.jsonl 行数 ({chunks_lines}) ≠ vectors.npy 行数 ({vectors.shape[0]})"
    assert chunks_lines == chunk_count, f"chunks.jsonl 行数 ({chunks_lines}) ≠ build.json chunk_count ({chunk_count})"


def test_index_build_model_years_and_configurations_readable(tmp_path: Path, sample_entries: list[dict[str, Any]], pipeline_config: dict) -> None:
    """测试 chunks.jsonl 中的 model_years 和 configurations 字段可以被读取。"""
    chunks = _build_chunks_for_docs(sample_entries)
    gateway = MockGateway(embedding_dim=8)
    config = load_config(CONFIG_PATH)
    output_dir = tmp_path / "index_build"

    async def run_build() -> IndexBuild:
        return await build_index(
            chunks,
            gateway,
            config_hash=config_hash(config),
            output_dir=str(output_dir),
            chunking_config=pipeline_config,
            corpus_manifest_version=yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")).get("manifest_version"),
            batch_report={},
        )

    asyncio.run(run_build())

    with open(output_dir / "chunks.jsonl", "r", encoding="utf-8") as f:
        chunks_data = [json.loads(line) for line in f if line.strip()]

    for item in chunks_data:
        assert "model_years" in item, f"chunk {item['chunk_id']} 缺少 model_years 字段"
        assert "configurations" in item, f"chunk {item['chunk_id']} 缺少 configurations 字段"
        assert isinstance(item["model_years"], list), f"chunk {item['chunk_id']} 的 model_years 不是列表"
        assert isinstance(item["configurations"], list), f"chunk {item['chunk_id']} 的 configurations 不是列表"


def test_index_build_full_workflow(tmp_path: Path, sample_entries: list[dict[str, Any]], pipeline_config: dict) -> None:
    """端到端测试：从样例语料构建索引版本，验证所有检查点。"""
    chunks = _build_chunks_for_docs(sample_entries)
    gateway = MockGateway(embedding_dim=8)
    config = load_config(CONFIG_PATH)
    output_dir = tmp_path / "index_build"

    async def run_build() -> IndexBuild:
        return await build_index(
            chunks,
            gateway,
            config_hash=config_hash(config),
            output_dir=str(output_dir),
            chunking_config=pipeline_config,
            corpus_manifest_version=yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")).get("manifest_version"),
            batch_report={},
        )

    asyncio.run(run_build())

    # 文件存在性
    assert (output_dir / "vectors.npy").exists()
    assert (output_dir / "chunks.jsonl").exists()
    assert (output_dir / "build.json").exists()
    assert (output_dir / "chunking_report.json").exists()
    assert (output_dir / "batch_report.json").exists()

    # 计数一致性
    chunks_lines = sum(1 for _ in open(output_dir / "chunks.jsonl", "r", encoding="utf-8"))
    vectors = np.load(output_dir / "vectors.npy")
    with open(output_dir / "build.json", "r", encoding="utf-8") as f:
        build_info = json.load(f)
    assert chunks_lines == vectors.shape[0] == build_info["chunk_count"], "计数不一致"

    # 字段可读性
    with open(output_dir / "chunks.jsonl", "r", encoding="utf-8") as f:
        chunks_data = [json.loads(line) for line in f if line.strip()]
    for item in chunks_data:
        assert "model_years" in item
        assert "configurations" in item
        assert "chunk_id" in item
        assert "text" in item
        assert "knowledge_category" in item
        assert "sku_codes" in item

    # 向量归一化
    norms = np.linalg.norm(vectors, axis=1)
    assert np.allclose(norms, 1.0), "向量未归一化"

    # 向量维度
    assert vectors.shape[1] == 8, f"向量维度不是 8：{vectors.shape[1]}"
