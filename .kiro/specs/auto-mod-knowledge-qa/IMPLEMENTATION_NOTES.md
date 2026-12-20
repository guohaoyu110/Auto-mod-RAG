# 任务 5.3 实现说明：向量调用重试与索引构建

## 已实现的功能

### 1. 向量调用重试逻辑 (gateway.py)

重试逻辑已在 `src/autmod/models/gateway.py` 中实现：

- `OllamaGateway.embed()` 和 `OpenAICompatGateway.embed()` 都调用 `_call_with_retry()`
- 最多重试 3 次
- 指数退避：初始等待 1 秒，每次翻倍（1s, 2s）
- 最终失败时抛出异常

### 2. 向量缓存 (index_build.py)

创建了 `EmbeddingCache` 类：

```python
class EmbeddingCache:
    def __init__(self, db_path: str | Path)
    def get(key: EmbeddingCacheKey) -> np.ndarray | None
    def set(key: EmbeddingCacheKey, vector: np.ndarray) -> None
    def contains(key: EmbeddingCacheKey) -> bool
```

缓存键：`EmbeddingCacheKey(content_hash, config_hash, embedding_model)`

### 3. 索引构建 (index_build.py)

创建了 `build_index()` 函数：

```python
async def build_index(
    chunks: list[KnowledgeChunk],
    gateway: ModelGateway,
    config_hash: str,
    output_dir: str | Path,
    cache: EmbeddingCache | None = None,
) -> IndexBuild:
```

功能：
- 遍历知识块
- 检查缓存，命中则跳过向量调用
- 调用 `gateway.embed()`（带重试）
- 写入缓存
- 失败时记录错误，继续处理其他知识块
- 保存索引构建版本到目录

### 4. 索引构建版本结构

目录 `artifacts/index_builds/<build_id>/` 包含：

- `vectors.npy`：float32 矩阵，L2 归一化
- `chunks.jsonl`：知识块数据（不含失败的）
- `build.json`：清单（build_id, config_hash, chunk_count, failed_count）
- `chunking_report.json`：切块报告
- `batch_report.json`：批次报告

### 5. 批次报告集成

`IndexBuild.save()` 已记录：
- 成功知识块数量
- 失败知识块数量

## 集成说明

### 在 chunk_pipeline 中使用

```python
from autmod.ingest.index_build import EmbeddingCache, build_index

# 创建缓存
cache = EmbeddingCache("artifacts/embed_cache.sqlite")

# 构建索引
index_build = await build_index(
    chunks=chunks,
    gateway=gateway,
    config_hash=config.pipeline_hash,
    output_dir="artifacts/index_builds/latest",
    cache=cache,
)
```

### 处理失败的知识块

失败的知识块会：
1. 在 `IndexBuild.chunks` 中记录 `error` 字段
2. 不写入 `vectors.npy` 和 `chunks.jsonl`
3. `build.json` 中的 `failed_count` 计数

### 批次报告

批次报告（`batch_report.json`）需要在 `build_index()` 外部创建，因为：
- 解析失败在 `parse_batch()` 中处理
- 切块失败在 `build_chunks()` 中处理
- 向量调用失败在 `build_index()` 中处理

## 测试

已创建单元测试 `tests/unit/test_index_build.py`：
- `TestComputeChunkHash`：哈希计算
- `TestEmbeddingCache`：缓存操作
- `TestIndexBuild`：保存和加载
- `TestBuildIndex`：索引构建流程

## 需求覆盖

- [x] 任务 5.3：向量调用重试（最多 3 次，指数退避）
- [x] 任务 5.4：最终失败时在批次报告中标记知识块
- [x] 需求 5.3：向量缓存
- [x] 需求 5.4：索引构建版本写出
