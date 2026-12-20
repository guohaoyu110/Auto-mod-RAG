"""索引构建测试（任务 5.2、5.3、5.4）。

测试向量缓存、重试机制和批次报告。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
import pytest

from autmod.ingest.chunk import KnowledgeChunk
from autmod.ingest.index_build import (
    EmbeddingCache,
    EmbeddingCacheKey,
    IndexBuild,
    KnowledgeChunkWithVector,
    build_index,
    _compute_chunk_hash,
)


class TestComputeChunkHash:
    """测试 _compute_chunk_hash 函数。"""

    def test_same_content_same_hash(self) -> None:
        """相同内容应产生相同哈希。"""
        chunk1 = KnowledgeChunk(chunk_id="doc1#0001", text="测试文本")
        chunk2 = KnowledgeChunk(chunk_id="doc1#0001", text="测试文本")
        assert _compute_chunk_hash(chunk1) == _compute_chunk_hash(chunk2)

    def test_different_content_different_hash(self) -> None:
        """不同内容应产生不同哈希。"""
        chunk1 = KnowledgeChunk(chunk_id="doc1#0001", text="测试文本1")
        chunk2 = KnowledgeChunk(chunk_id="doc1#0001", text="测试文本2")
        assert _compute_chunk_hash(chunk1) != _compute_chunk_hash(chunk2)

    def test_different_chunk_id_different_hash(self) -> None:
        """相同文本但不同 chunk_id 应产生不同哈希。"""
        chunk1 = KnowledgeChunk(chunk_id="doc1#0001", text="测试文本")
        chunk2 = KnowledgeChunk(chunk_id="doc1#0002", text="测试文本")
        assert _compute_chunk_hash(chunk1) != _compute_chunk_hash(chunk2)


class TestEmbeddingCache:
    """测试 EmbeddingCache。"""

    def test_cache_set_and_get(self) -> None:
        """测试设置和获取向量。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "cache.sqlite"
            cache = EmbeddingCache(cache_path)

            key = EmbeddingCacheKey("hash123", "config456", "bge-m3")
            vector = np.array([0.1, 0.2, 0.3], dtype=np.float32)

            cache.set(key, vector)
            retrieved = cache.get(key)

            assert retrieved is not None
            np.testing.assert_array_almost_equal(retrieved, vector)

            cache.close()

    def test_cache_miss(self) -> None:
        """测试缓存未命中。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "cache.sqlite"
            cache = EmbeddingCache(cache_path)

            key = EmbeddingCacheKey("nonexistent", "config456", "bge-m3")
            result = cache.get(key)

            assert result is None

            cache.close()

    def test_cache_contains(self) -> None:
        """测试 contains 方法。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "cache.sqlite"
            cache = EmbeddingCache(cache_path)

            key = EmbeddingCacheKey("hash123", "config456", "bge-m3")
            vector = np.array([0.1, 0.2, 0.3], dtype=np.float32)

            assert not cache.contains(key)

            cache.set(key, vector)
            assert cache.contains(key)

            cache.close()

    def test_multiple_entries(self) -> None:
        """测试多个缓存条目。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "cache.sqlite"
            cache = EmbeddingCache(cache_path)

            for i in range(5):
                key = EmbeddingCacheKey(f"hash{i}", "config456", "bge-m3")
                vector = np.array([float(i), float(i + 1), float(i + 2)], dtype=np.float32)
                cache.set(key, vector)

            for i in range(5):
                key = EmbeddingCacheKey(f"hash{i}", "config456", "bge-m3")
                retrieved = cache.get(key)
                assert retrieved is not None
                expected = np.array([float(i), float(i + 1), float(i + 2)], dtype=np.float32)
                np.testing.assert_array_almost_equal(retrieved, expected)

            cache.close()


class TestIndexBuild:
    """测试 IndexBuild。"""

    def test_save_and_load(self) -> None:
        """测试保存和加载索引构建版本。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir) / "index_build"
            chunks = [
                KnowledgeChunk(
                    chunk_id="doc1#0001",
                    doc_id="doc1",
                    source_name="test.pdf",
                    text="测试知识块1",
                ),
                KnowledgeChunk(
                    chunk_id="doc1#0002",
                    doc_id="doc1",
                    source_name="test.pdf",
                    text="测试知识块2",
                ),
            ]
            index_build = IndexBuild(
                build_id="test_001",
                created_at="2024-01-01T00:00:00",
                pipeline_config_hash="config_hash_123",
                embedding_model="bge-m3",
                embedding_dim=1024,
                chunks=[
                    KnowledgeChunkWithVector(chunk=chunk, vector=np.array([0.1, 0.2, 0.3], dtype=np.float32))
                    for chunk in chunks
                ],
            )
            index_build.save(output_dir)

            # 验证文件存在
            assert (output_dir / "vectors.npy").exists()
            assert (output_dir / "chunks.jsonl").exists()
            assert (output_dir / "build.json").exists()

            # 验证 build.json 内容
            import json
            with open(output_dir / "build.json") as f:
                build_info = json.load(f)
            assert build_info["build_id"] == "test_001"
            assert build_info["chunk_count"] == 2
            assert build_info["failed_count"] == 0

            # 加载
            loaded = IndexBuild.load(output_dir)
            assert loaded is not None
            assert loaded.build_id == "test_001"
            assert len(loaded.chunks) == 2

    def test_save_with_failed_chunks(self) -> None:
        """测试包含失败知识块的保存。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir) / "index_build"
            chunks = [
                KnowledgeChunk(
                    chunk_id="doc1#0001",
                    doc_id="doc1",
                    source_name="test.pdf",
                    text="成功向量",
                ),
                KnowledgeChunk(
                    chunk_id="doc1#0002",
                    doc_id="doc1",
                    source_name="test.pdf",
                    text="失败知识块",
                ),
            ]
            index_build = IndexBuild(
                build_id="test_002",
                created_at="2024-01-01T00:00:00",
                pipeline_config_hash="config_hash_123",
                embedding_model="bge-m3",
                embedding_dim=1024,
                chunks=[
                    KnowledgeChunkWithVector(chunk=chunks[0], vector=np.array([0.1, 0.2, 0.3], dtype=np.float32)),
                    KnowledgeChunkWithVector(chunk=chunks[1], error="Network error"),
                ],
            )
            index_build.save(output_dir)

            # 验证 build.json 中失败计数
            import json
            with open(output_dir / "build.json") as f:
                build_info = json.load(f)
            assert build_info["chunk_count"] == 1
            assert build_info["failed_count"] == 1


class TestBuildIndex:
    """测试 build_index 函数。"""

    def test_build_index_with_cache(self) -> None:
        """测试带缓存的索引构建：第一次调用向量模型，第二次命中缓存跳过调用。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "embed_cache.sqlite"
            chunks = [
                KnowledgeChunk(
                    chunk_id="doc1#0001",
                    doc_id="doc1",
                    source_name="test.pdf",
                    text="测试向量化",
                ),
            ]

            # 记录 embed 调用次数
            embed_call_count = 0

            # 使用桩网关测试
            class StubGateway:
                embedding_model = "bge-m3"
                embedding_dim = 3  # 使用小维度方便测试

                async def embed(self, texts: list[str]) -> list[list[float]]:
                    nonlocal embed_call_count
                    embed_call_count += 1
                    return [[0.1, 0.2, 0.3] for _ in texts]

            # 第一次调用（应调用 embed）
            async def first_call():
                nonlocal embed_call_count
                embed_call_count = 0
                output_dir = Path(tmpdir) / "index_build1"
                cache = EmbeddingCache(cache_path)
                try:
                    gateway = StubGateway()
                    index_build = await build_index(chunks, gateway, "config_hash", str(output_dir), cache)
                    return index_build, embed_call_count
                finally:
                    cache.close()

            # 第二次调用（应命中缓存，跳过 embed）
            async def second_call():
                nonlocal embed_call_count
                embed_call_count = 0
                output_dir = Path(tmpdir) / "index_build2"
                cache = EmbeddingCache(cache_path)  # 复用同一缓存文件
                try:
                    gateway = StubGateway()
                    index_build = await build_index(chunks, gateway, "config_hash", str(output_dir), cache)
                    return index_build, embed_call_count
                finally:
                    cache.close()

            # 运行测试
            import asyncio

            async def run_all():
                result1 = await first_call()
                result2 = await second_call()
                return result1, result2

            result1, result2 = asyncio.run(run_all())

            # 验证第一次调用向量模型被调用
            index_build1, count1 = result1
            assert count1 == 1, "第一次调用应调用 embed 一次"
            assert len(index_build1.chunks) == 1
            assert index_build1.chunks[0].vector is not None

            # 验证第二次调用向量模型被跳过（命中缓存）
            index_build2, count2 = result2
            assert count2 == 0, "第二次调用应命中缓存，跳过 embed"
            assert len(index_build2.chunks) == 1
            assert index_build2.chunks[0].vector is not None

            # 验证两次结果向量相同
            np.testing.assert_array_almost_equal(
                index_build1.chunks[0].vector, index_build2.chunks[0].vector
            )

    def test_build_index_without_cache(self) -> None:
        """测试不带缓存的索引构建：每次都会调用向量模型。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            chunks = [
                KnowledgeChunk(
                    chunk_id="doc1#0001",
                    doc_id="doc1",
                    source_name="test.pdf",
                    text="测试向量化",
                ),
            ]

            # 记录 embed 调用次数
            embed_call_count = 0

            # 使用桩网关测试
            class StubGateway:
                embedding_model = "bge-m3"
                embedding_dim = 3  # 使用小维度方便测试

                async def embed(self, texts: list[str]) -> list[list[float]]:
                    nonlocal embed_call_count
                    embed_call_count += 1
                    return [[0.1, 0.2, 0.3] for _ in texts]

            async def run_call():
                nonlocal embed_call_count
                embed_call_count = 0
                output_dir = Path(tmpdir) / "index_build"
                gateway = StubGateway()
                index_build = await build_index(chunks, gateway, "config_hash", str(output_dir), cache=None)
                return index_build, embed_call_count

            import asyncio

            index_build, count = asyncio.run(run_call())

            # 验证向量模型被调用一次
            assert count == 1, "不带缓存时应调用 embed 一次"
            assert len(index_build.chunks) == 1
            assert index_build.chunks[0].vector is not None
            assert len(index_build.chunks[0].vector) == 3
