"""切块的固定顺序入口（设计文档"离线入库流程"第 4、5 步）。
build_chunks 接收每份文档经过清洗（clean.remove_repeated_lines）之后、标准化之前的片段，内部固定执行：
1. join_cross_page_paragraphs：续接合并跨页段落。必须在清洗之后，否则页眉会被当作段首（见 parse_pdf）。
   PDF 的标题识别在解析阶段完成（parse_pdf 输出 heading 片段并写入 heading_path），这里不再重新识别。
2. split_atomic_units：原子切分，先按章节（4.1），再识别编号步骤、附着警告（4.2）。
4. 标准化：在第 3 步内逐片段完成。chunk._piece 对每个片段的文字与表头调用 normalize_text，
   所以输出的单位已经是标准化后的文字。这一步不能放在第 3 步之前，见下文。
5. group_table_rows：表格行分组（4.3）。
6. chunk_units：正文切块、标记超长（4.4、4.5）。
7. annotate_categories：按标题路径加知识块文字写入知识类别（需求 3.1）。
为什么标准化不能在原子切分之前：normalize_text 会把换行合并为空格（见 normalize.py）。编号行与警告行靠行首
判断，合并换行后，同一片段中的多个步骤挤成一行，只有行首的编号被识别，后面的步骤和警告混入同一个块，警告也不再
位于它所针对的步骤之前。错误顺序的对照测试见 tests/integration/test_chunk_pipeline_entry.py。
调用方负责解析与清洗（parse_source、remove_repeated_lines），并把每份文档的清洗结果作为一个序列传入。
每个序列只能包含同一个 doc_id 的片段，不同文档的 doc_id 也不能重复（否则 chunk_id 会冲突）。
空序列跳过。输出按文档顺序排列，文档内部的顺序与切块顺序一致。
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence

from autmod.category import CategoryRules
from autmod.config import ChunkingConfig
from autmod.ingest.chunk import (
    KnowledgeChunk,
    annotate_categories,
    chunk_units,
    group_table_rows,
    split_atomic_units,
)
from autmod.ingest.parse_pdf import join_cross_page_paragraphs
from autmod.ingest.segment import Segment
from autmod.ingest.sku_prefix import KnownSkuRecognizer


def build_chunks(
    documents: Iterable[Sequence[Segment]],
    *,
    chunking: ChunkingConfig,
    category_rules: CategoryRules,
    sku_recognizer: KnownSkuRecognizer | None = None,
) -> list[KnowledgeChunk]:
    """把清洗后的文档片段切为知识块（固定顺序见模块说明）。

    参数：
        documents: 每份文档的清洗结果，每个元素是一份文档的片段序列（remove_repeated_lines 的输出）。
            片段的文字不能已经标准化，否则编号步骤与警告会丢失（见模块说明）。
        chunking: 切块参数，即 pipeline.yaml 中的 chunking 配置。
        category_rules: 知识类别规则，即 category_rules.yaml 读取的结果。
        sku_recognizer: SKU 识别器，可选。用于从知识块文字中提取 SKU 原始写法和标准化编码。

    返回：
        知识块列表。chunk_id 为 f"{doc_id}#{seq:04d}"，oversize 与 knowledge_category 已写入。

    异常：
        ValueError: 某个序列中混有多个 doc_id，或两个序列使用了相同的 doc_id。
    """
    seen_doc_ids: set[str] = set()
    chunks: list[KnowledgeChunk] = []
    for segments in documents:
        items = list(segments)
        if not items:
            continue
        doc_ids = {segment.doc_id for segment in items}
        if len(doc_ids) > 1:
            raise ValueError(f"每个文档序列只能包含一个 doc_id，实际收到 {len(doc_ids)} 个")
        (doc_id,) = doc_ids
        if doc_id in seen_doc_ids:
            raise ValueError(f"doc_id {doc_id!r} 在多个文档序列中重复出现，chunk_id 会冲突")
        seen_doc_ids.add(doc_id)

        joined = join_cross_page_paragraphs(items)
        atomic = split_atomic_units(joined)
        grouped = group_table_rows(atomic, rows_per_chunk=chunking.table_rows_per_chunk)
        pieces = chunk_units(
            grouped,
            target_chars=chunking.target_chars,
            overlap_chars=chunking.overlap_chars,
            max_chars=chunking.max_chars,
        )
        chunks.extend(annotate_categories(pieces, category_rules, sku_recognizer))
    return chunks
