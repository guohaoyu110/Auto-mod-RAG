"""CLI 入口点（任务 5.4，需求 11.1）。

支持命令：
- ingest：离线入库流程（解析、清洗、切块、向量化）
- serve：启动 FastAPI 服务
- eval：运行评测
"""

import asyncio
import os
import sys
from pathlib import Path

from autmod.config import load_config, config_hash
from autmod.envfile import load_env_file

# 加载 .env（环境里已有的变量不会被覆盖）
load_env_file()

from autmod.ingest.batch_report import parse_batch
from autmod.ingest.chunk_pipeline import build_chunks
from autmod.ingest.index_build import EmbeddingCache, build_index
from autmod.ingest.batch_report import BatchReport
from autmod.models.gateway import OllamaConfig, OpenAICompatConfig, create_ollama_gateway, create_openai_gateway


def main() -> None:
    """CLI 入口函数。"""
    if len(sys.argv) < 2:
        print("用法: autmod <command> [args]")
        print("命令: ingest, serve, eval")
        sys.exit(1)

    command = sys.argv[1]

    if command == "ingest":
        asyncio.run(ingest_command())
    elif command == "serve":
        print("serve 命令暂未实现")
    elif command == "eval":
        print("eval 命令暂未实现")
    else:
        print(f"未知命令: {command}")
        sys.exit(1)


async def ingest_command() -> None:
    """离线入库命令。"""
    # 加载配置
    config = load_config()

    # 加载类别规则
    from autmod.category import load_category_rules
    category_rules = load_category_rules("config/category_rules.yaml")

    # 创建模型网关
    if config.models.backend == "ollama":
        gateway = create_ollama_gateway(config.models.ollama)
    elif config.models.backend == "openai":
        gateway = create_openai_gateway(config.models.openai)
    else:
        print("错误: 未配置模型")
        sys.exit(1)

    # 读取语料清单
    from autmod.corpus_manifest import load_manifest
    manifest = load_manifest()
    print(f"语料清单版本: {manifest.version}")
    print(f"文档数量: {len(manifest.entries)}")

    # 解析文档
    from autmod.ingest.batch_report import parse_batch
    from pathlib import Path
    raw_dir = Path("corpus/raw")
    documents, batch_report = parse_batch([str(raw_dir / entry.file_path) for entry in manifest.entries])
    print(f"解析完成: {batch_report.count('ok')} 成功, {batch_report.count('failed')} 失败, {batch_report.count('duplicate')} 重复")

    # 切块
    from autmod.ingest.chunk_pipeline import build_chunks
    chunks = build_chunks(
        [doc.segments for doc in documents],
        chunking=config.pipeline.chunking,
        category_rules=category_rules,
    )
    print(f"切块完成: {len(chunks)} 个知识块")

    # 补全元数据：SKU、年款、配置、价格口径、安装口径、生效日期（任务 20.1）
    from autmod.ingest.enrich import enrich_chunks
    from autmod.ingest.sku_prefix import KnownSkuRecognizer
    from autmod.store.catalog import VehicleAliasTable

    sku_recognizer = KnownSkuRecognizer.from_file(config.pipeline.metadata.sku_prefixes_file)
    alias_table = VehicleAliasTable(":memory:")
    alias_table.load_file(config.pipeline.metadata.vehicle_alias_file)
    chunks = enrich_chunks(
        chunks,
        sku_recognizer=sku_recognizer,
        vehicle_check=lambda sentence: bool(alias_table.find_vehicle_aliases(sentence)),
    )
    alias_table.close()
    print(
        "元数据覆盖: "
        f"SKU {sum(1 for c in chunks if c.sku_codes)}、年款 {sum(1 for c in chunks if c.model_years)}、"
        f"配置 {sum(1 for c in chunks if c.configurations)}、"
        f"价格口径已说明 {sum(1 for c in chunks if c.price_scope != 'unspecified')}、"
        f"有生效日期 {sum(1 for c in chunks if c.effective_date)} / {len(chunks)}"
    )

    # 没有产出任何知识块的文档（例如纯图片扫描件）要在入库时就看得见
    produced = {c.source_name for c in chunks}
    empty_docs = [e.file_path for e in manifest.entries if not any(name.startswith(e.source_name) for name in produced)]
    if empty_docs:
        print(f"警告: {len(empty_docs)} 份文档没有产出任何知识块（无可提取文字）:")
        for name in empty_docs:
            print(f"  - {name}")

    # 创建缓存
    cache_path = Path(config.pipeline.output.embed_cache)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache = EmbeddingCache(cache_path)

    try:
        # 向量化并构建索引
        output_dir = Path(config.pipeline.output.index_build_dir) / "latest"
        output_dir.mkdir(parents=True, exist_ok=True)

        # 任务 4.5：传递切块参数
        chunking_config = {
            "target_chars": config.pipeline.chunking.target_chars,
            "overlap_chars": config.pipeline.chunking.overlap_chars,
            "max_chars": config.pipeline.chunking.max_chars,
            "table_rows_per_chunk": config.pipeline.chunking.table_rows_per_chunk,
        }

        index_build = await build_index(
            chunks=chunks,
            gateway=gateway,
            config_hash=config_hash(config),
            output_dir=str(output_dir),
            cache=cache,
            chunking_config=chunking_config,
            corpus_manifest_version=manifest.version,  # 新增：传入语料清单版本
            batch_report=batch_report.to_dict(),  # 新增：传入批次报告
        )

        print(f"索引构建完成: {len(index_build.chunks)} 个知识块")

    finally:
        cache.close()


if __name__ == "__main__":
    main()
