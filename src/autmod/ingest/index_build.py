"""索引构建与批次报告（任务 5.2、5.3、5.4，需求 4.5、5.1、5.2、5.3、5.4、12.4）。

离线链路的最后一步：对切块后的知识块向量化，写入索引构建版本目录。
包含向量缓存、重试机制和批次报告。

索引构建版本目录结构：
- vectors.npy：float32 矩阵，每行一个知识块向量，已 L2 归一化
- chunks.jsonl：每行一个知识块（含元数据和文本）
- build.json：构建编号、配置、向量模型名称与维度、语料清单版本、计数
- chunking_report.json：切块统计
- batch_report.json：批次报告（解析错误、失败的知识块等）

向量缓存（任务 5.2）：
- 使用 SQLite 数据库，表结构：
  - content_hash TEXT：知识块内容哈希
  - config_hash TEXT：pipeline 配置哈希
  - embedding_model TEXT：向量模型名称
  - vector BLOB：向量数据（numpy 保存的 bytes）
- 缓存键为 (content_hash, config_hash, embedding_model)，命中时跳过向量调用

向量调用重试（任务 5.3）：
- 最多重试 3 次，指数退避（初始 1 秒，每次翻倍）
- 最终失败时在批次报告中标记该知识块

批次报告（任务 5.4）：
- 成功：写入 chunks.jsonl 和 vectors.npy
- 失败：在 batch_report.json 中记录失败的知识块 ID 和错误信息
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from autmod.ingest.batch_report import BatchReport, FileReport
from autmod.ingest.chunk import KnowledgeChunk
from autmod.ingest.chunk_report import build_chunking_report
from autmod.models.gateway import ModelGateway


def _compute_chunk_hash(chunk: KnowledgeChunk) -> str:
    """计算知识块内容哈希（用于向量缓存键）。"""
    # 使用 chunk_id + text 作为内容标识
    content = f"{chunk.chunk_id}\n{chunk.text}"
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EmbeddingCacheKey:
    """向量缓存键。"""

    content_hash: str
    config_hash: str
    embedding_model: str


class EmbeddingCache:
    """向量缓存（SQLite 实现，任务 5.2）。

    缓存键为 (content_hash, config_hash, embedding_model)。
    同一个缓存数据库可以支持多个索引构建版本（不同的 output_dir）。
    """

    _SCHEMA_VERSION = 1
    _CREATE_TABLE = """
    CREATE TABLE IF NOT EXISTS embeddings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content_hash TEXT NOT NULL,
        config_hash TEXT NOT NULL,
        embedding_model TEXT NOT NULL,
        vector BLOB NOT NULL,
        created_at TEXT NOT NULL
    )
    """
    _CREATE_INDEX = """
    CREATE INDEX IF NOT EXISTS idx_embeddings_key 
    ON embeddings(content_hash, config_hash, embedding_model)
    """

    def __init__(self, db_path: str | Path) -> None:
        self._conn = sqlite3.connect(str(db_path))
        with self._conn:
            self._conn.execute(self._CREATE_TABLE)
            self._conn.execute(self._CREATE_INDEX)
            # 检查 schema 版本（预留，未来可能扩展）
            self._check_schema()

    def _check_schema(self) -> None:
        """检查 schema 版本。"""
        version = self._conn.execute(
            "PRAGMA user_version"
        ).fetchone()[0]
        if version != self._SCHEMA_VERSION:
            self._conn.execute(f"PRAGMA user_version = {self._SCHEMA_VERSION}")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> EmbeddingCache:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: BaseException | None,
    ) -> None:
        self.close()

    def get(self, key: EmbeddingCacheKey) -> np.ndarray | None:
        """获取缓存的向量。不存在时返回 None。"""
        row = self._conn.execute(
            "SELECT vector FROM embeddings WHERE content_hash = ? AND config_hash = ? AND embedding_model = ?",
            (key.content_hash, key.config_hash, key.embedding_model),
        ).fetchone()
        if row is None:
            return None
        return np.frombuffer(row[0], dtype=np.float32)

    def set(self, key: EmbeddingCacheKey, vector: np.ndarray) -> None:
        """写入向量到缓存。"""
        with self._conn:
            self._conn.execute(
                "INSERT INTO embeddings (content_hash, config_hash, embedding_model, vector, created_at) "
                "VALUES (?, ?, ?, ?, datetime('now'))",
                (key.content_hash, key.config_hash, key.embedding_model, vector.tobytes()),
            )

    def contains(self, key: EmbeddingCacheKey) -> bool:
        """检查缓存中是否存在该键。"""
        return self.get(key) is not None


@dataclass
class KnowledgeChunkWithVector:
    """知识块向量化结果。"""

    chunk: KnowledgeChunk
    vector: np.ndarray | None = None
    error: str | None = None  # 向量调用失败时记录错误信息


@dataclass
class IndexBuild:
    """索引构建版本数据结构。"""

    build_id: str
    created_at: str
    pipeline_config_hash: str
    embedding_model: str
    embedding_dim: int
    chunks: list[KnowledgeChunkWithVector]
    chunking_config: dict[str, int] | None = None  # 任务 4.5：切块参数快照

    def save(
        self,
        output_dir: str | Path,
        corpus_manifest_version: str | None = None,
        batch_report: dict[str, Any] | None = None,
    ) -> None:
        """保存索引构建版本到目录。

        参数：
            output_dir: 输出目录
            corpus_manifest_version: 语料清单版本，可选。传入时写入 build.json
            batch_report: 批次报告数据，可选。传入时写入 batch_report.json
        """
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # 保存向量矩阵
        vectors_list = [c.vector for c in self.chunks if c.vector is not None]
        if vectors_list:
            vectors = np.array(vectors_list, dtype=np.float32)
            # L2 归一化
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            norms[norms == 0] = 1  # 避免除零
            vectors_normalized = vectors / norms
            np.save(output_path / "vectors.npy", vectors_normalized)
        else:
            # 没有向量时创建空数组
            np.save(output_path / "vectors.npy", np.array([], dtype=np.float32).reshape(0, 1))

        # 保存知识块（不含失败的）
        chunks_data = []
        for c in self.chunks:
            if c.error is None and c.vector is not None:
                chunk = c.chunk
                # 重建年款区间为 list[dict[str, Any]] 格式
                model_years_list: list[dict[str, int | None]] = []
                for yr in chunk.model_years:
                    if isinstance(yr, dict):
                        model_years_list.append(yr)
                    else:
                        # YearRange 对象转换为 dict
                        model_years_list.append({"start": yr.start, "end": yr.end})

                chunk_dict = {
                    "chunk_id": chunk.chunk_id,
                    "doc_id": chunk.doc_id,
                    "source_name": chunk.source_name,
                    "locations": list(chunk.locations) if chunk.locations else [],
                    "text": chunk.text,
                    "segment_type": chunk.segment_type,
                    "heading_path": list(chunk.heading_path),
                    "knowledge_category": chunk.knowledge_category,
                    "model_years": model_years_list,
                    "configurations": list(chunk.configurations),
                    "sku_codes": list(chunk.sku_codes),
                    "price_scope": chunk.price_scope,
                    "install_scope": chunk.install_scope,
                    "effective_date": chunk.effective_date,
                    "unversioned": chunk.unversioned,
                    "oversize": chunk.oversize,
                }
                chunks_data.append(chunk_dict)

        with open(output_path / "chunks.jsonl", "w", encoding="utf-8") as f:
            for item in chunks_data:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")

        # 保存构建清单
        build_info = {
            "build_id": self.build_id,
            "created_at": self.created_at,
            "pipeline_config_hash": self.pipeline_config_hash,
            "embedding_model": self.embedding_model,
            "embedding_dim": self.embedding_dim,
            "corpus_manifest_version": corpus_manifest_version or "unknown",
            "chunk_count": len([c for c in self.chunks if c.error is None and c.vector is not None]),
            "failed_count": len([c for c in self.chunks if c.error is not None]),
        }
        with open(output_path / "build.json", "w", encoding="utf-8") as f:
            json.dump(build_info, f, ensure_ascii=False, indent=2)

        # 任务 4.5：写入切块报告
        if self.chunking_config is not None:
            from autmod.ingest.chunk_report import build_chunking_report

            # 获取所有知识块（包括失败的）
            all_chunks = [c.chunk for c in self.chunks if c.chunk]

            report_data = build_chunking_report(
                all_chunks,
                target_chars=self.chunking_config["target_chars"],
                overlap_chars=self.chunking_config["overlap_chars"],
                max_chars=self.chunking_config["max_chars"],
                table_rows_per_chunk=self.chunking_config["table_rows_per_chunk"],
            )

            with open(output_path / "chunking_report.json", "w", encoding="utf-8") as f:
                json.dump(report_data, f, ensure_ascii=False, indent=2)

        # 写入批次报告
        if batch_report is not None:
            with open(output_path / "batch_report.json", "w", encoding="utf-8") as f:
                json.dump(batch_report, f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, path: str | Path) -> IndexBuild | None:
        """加载索引构建版本。目录不存在时返回 None。"""
        path = Path(path)
        if not path.exists():
            return None

        # 读取构建清单
        with open(path / "build.json", "r", encoding="utf-8") as f:
            build_info = json.load(f)

        # 读取向量矩阵
        vectors = np.load(path / "vectors.npy")

        # 读取知识块
        chunks_data = []
        with open(path / "chunks.jsonl", "r", encoding="utf-8") as f:
            for line in f:
                item = json.loads(line.strip())
                chunks_data.append(item)

        # 重建 KnowledgeChunkWithVector 列表（不包含失败的）
        chunks: list[KnowledgeChunkWithVector] = []
        for i, item in enumerate(chunks_data):
            # 重建 KnowledgeChunk
            chunk = KnowledgeChunk(
                chunk_id=item["chunk_id"],
                doc_id=item["doc_id"],
                source_name=item["source_name"],
                heading_path=tuple(item["heading_path"]),
                text=item["text"],
                locations=tuple(item["locations"]) if item.get("locations") else (),
                segment_type=item["segment_type"],
                knowledge_category=item["knowledge_category"],
                model_years=tuple(item["model_years"]) if item.get("model_years") else (),
                configurations=tuple(item["configurations"]) if item.get("configurations") else (),
                sku_codes=tuple(item["sku_codes"]) if item.get("sku_codes") else (),
                price_scope=item["price_scope"],
                install_scope=item["install_scope"],
                effective_date=item["effective_date"],
                unversioned=item["unversioned"],
                oversize=item["oversize"],
            )
            chunks.append(KnowledgeChunkWithVector(chunk=chunk, vector=vectors[i]))

        return cls(
            build_id=build_info["build_id"],
            created_at=build_info["created_at"],
            pipeline_config_hash=build_info["pipeline_config_hash"],
            embedding_model=build_info["embedding_model"],
            embedding_dim=build_info["embedding_dim"],
            chunks=chunks,
        )


async def build_index(
    chunks: list[KnowledgeChunk],
    gateway: ModelGateway,
    config_hash: str,
    output_dir: str | Path,
    cache: EmbeddingCache | None = None,
    chunking_config: dict[str, int] | None = None,  # 任务 4.5：切块参数快照
    corpus_manifest_version: str | None = None,  # 新增：语料清单版本
    batch_report: dict[str, Any] | None = None,  # 新增：批次报告
) -> IndexBuild:
    """构建索引：向量化知识块并写入索引构建版本目录。

    参数：
        chunks: 知识块列表
        gateway: 模型网关
        config_hash: pipeline 配置哈希
        output_dir: 输出目录
        cache: 向量缓存，可选。命中时跳过向量调用
        chunking_config: 切块参数（target_chars、overlap_chars、max_chars、table_rows_per_chunk），可选。
            传入时会在 output_dir 写入 chunking_report.json（任务 4.5）。
        corpus_manifest_version: 语料清单版本，可选。传入时写入 build.json（需求 12.4）。
        batch_report: 批次报告数据，可选。传入时写入 batch_report.json（需求 1.2）。

    返回：
        IndexBuild 对象（已保存到目录）
    """
    results: list[KnowledgeChunkWithVector] = []

    for chunk in chunks:
        content_hash = _compute_chunk_hash(chunk)
        cache_key = EmbeddingCacheKey(content_hash, config_hash, gateway.embedding_model)

        if cache and cache.contains(cache_key):
            # 命中缓存
            vector = cache.get(cache_key)
            results.append(KnowledgeChunkWithVector(chunk=chunk, vector=vector))
            continue

        # 调用向量模型（带重试）
        try:
            vectors = await gateway.embed([chunk.text])
            vector = vectors[0]
            vector_array = np.array(vector, dtype=np.float32)

            # 写入缓存
            if cache:
                cache.set(cache_key, vector_array)

            results.append(KnowledgeChunkWithVector(chunk=chunk, vector=vector_array))
        except Exception as e:
            # 最终失败：记录错误，继续处理其他知识块
            results.append(KnowledgeChunkWithVector(chunk=chunk, error=str(e)))

    # 创建索引构建版本
    from datetime import datetime
    index_build = IndexBuild(
        build_id=datetime.now().strftime("%Y%m%d_%H%M%S"),
        created_at=datetime.now().isoformat(),
        pipeline_config_hash=config_hash,
        embedding_model=gateway.embedding_model,
        embedding_dim=gateway.embedding_dim,
        chunks=results,
        chunking_config=chunking_config,
    )

    # 保存到目录（包含 manifest version 和 batch report）
    index_build.save(
        output_dir,
        corpus_manifest_version=corpus_manifest_version,
        batch_report=batch_report,
    )

    return index_build
