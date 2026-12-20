"""语料清单读取与验证。

读取 corpus/manifest.yaml，验证必需字段、文件类型、唯一性和文件存在性。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CORPUS_DIR = PROJECT_ROOT / "corpus"
DEFAULT_MANIFEST_FILE = DEFAULT_CORPUS_DIR / "manifest.yaml"

VALID_FILE_TYPES = {
    "pdf",
    "docx",
    "xlsx",
    "csv",
    "md",
    "txt",
    "html",
    "pptx",
}


@dataclass(frozen=True)
class CorpusManifestEntry:
    """语料清单条目。

    Args:
        source_name: 唯一标识
        file_path: 相对于 corpus/raw 的路径
        file_type: 文件类型（pdf、docx、xlsx、csv、md、txt、html、pptx）
        source_url: 可选，原始来源 URL
        usage_note: 可选，使用说明
        themes: 主题列表
        document_name: 可选，文档标题
    """

    source_name: str
    file_path: str
    file_type: str
    source_url: str | None
    usage_note: str | None
    themes: tuple[str, ...]
    document_name: str | None


@dataclass(frozen=True)
class CorpusManifest:
    """语料清单。

    Args:
        version: 清单版本号
        entries: 条目列表
    """

    version: str
    entries: tuple[CorpusManifestEntry, ...]


class CorpusManifestError(ValueError):
    """语料清单验证错误。

    消息中给出文件名和字段路径。
    """


def load_manifest(manifest_path: Path | None = None) -> CorpusManifest:
    """读取语料清单文件。

    Args:
        manifest_path: 清单文件路径，默认为 corpus/manifest.yaml

    Returns:
        CorpusManifest 对象

    Raises:
        CorpusManifestError: 文件不存在、YAML 格式错误、验证失败
    """
    if manifest_path is None:
        manifest_path = DEFAULT_MANIFEST_FILE

    if not manifest_path.exists():
        raise CorpusManifestError(f"语料清单文件不存在: {manifest_path}")

    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise CorpusManifestError(f"语料清单 YAML 解析失败: {e}")
    except OSError as e:
        raise CorpusManifestError(f"语料清单文件读取失败: {e}")

    if not isinstance(data, dict):
        raise CorpusManifestError("语料清单格式错误：顶层必须是映射（dictionary）")

    # 验证必需字段
    if "manifest_version" not in data:
        raise CorpusManifestError("语料清单缺少必需字段: manifest_version")

    if "documents" not in data:
        raise CorpusManifestError("语料清单缺少必需字段: documents")

    if not isinstance(data["documents"], list):
        raise CorpusManifestError("语料清单字段 documents 必须是列表")

    version = data["manifest_version"]
    if not isinstance(version, str) or not version:
        raise CorpusManifestError("语料清单字段 manifest_version 必须是非空字符串")

    # 解析条目
    entries = []
    seen_source_names: set[str] = set()

    for i, doc in enumerate(data["documents"]):
        if not isinstance(doc, dict):
            raise CorpusManifestError(
                f"语料清单 documents[{i}] 必须是映射（dictionary）"
            )

        entry = _parse_entry(doc, i, manifest_path, seen_source_names)
        entries.append(entry)

    return CorpusManifest(version=version, entries=tuple(entries))


def _parse_entry(
    doc: dict[str, Any],
    index: int,
    manifest_path: Path,
    seen_source_names: set[str],
) -> CorpusManifestEntry:
    """解析单个条目。

    Args:
        doc: 条目字典
        index: 条目索引（用于错误报告）
        manifest_path: 清单文件路径
        seen_source_names: 已见的 source_name 集合（用于检测重复）

    Returns:
        CorpusManifestEntry 对象

    Raises:
        CorpusManifestError: 验证失败
    """
    # 验证必需字段
    required_fields = ["source_name", "file_path", "file_type", "themes"]
    for field in required_fields:
        if field not in doc:
            raise CorpusManifestError(
                f"语料清单 documents[{index}] 缺少必需字段: {field}"
            )

    source_name = doc["source_name"]
    file_path = doc["file_path"]
    file_type = doc["file_type"]
    themes = doc["themes"]

    # 验证 source_name 类型
    if not isinstance(source_name, str) or not source_name:
        raise CorpusManifestError(
            f"语料清单 documents[{index}].source_name 必须是非空字符串"
        )

    # 检查唯一性
    if source_name in seen_source_names:
        raise CorpusManifestError(
            f"语料清单 documents[{index}].source_name 重复: {source_name}"
        )
    seen_source_names.add(source_name)

    # 验证 file_path 类型
    if not isinstance(file_path, str) or not file_path:
        raise CorpusManifestError(
            f"语料清单 documents[{index}].file_path 必须是非空字符串"
        )

    # 验证 file_type
    if not isinstance(file_type, str) or not file_type:
        raise CorpusManifestError(
            f"语料清单 documents[{index}].file_type 必须是非空字符串"
        )

    file_type_lower = file_type.lower()
    if file_type_lower not in VALID_FILE_TYPES:
        raise CorpusManifestError(
            f"语料清单 documents[{index}].file_type '{file_type}' 不在允许列表中: {VALID_FILE_TYPES}"
        )

    # 验证 themes
    if not isinstance(themes, list) or not themes:
        raise CorpusManifestError(
            f"语料清单 documents[{index}].themes 必须是非空列表"
        )

    for theme in themes:
        if not isinstance(theme, str):
            raise CorpusManifestError(
                f"语料清单 documents[{index}].themes 中的元素必须是字符串"
            )

    # 验证 file_path 对应的文件存在
    raw_dir = manifest_path.parent / "raw"
    file_full_path = raw_dir / file_path
    if not file_full_path.exists():
        raise CorpusManifestError(
            f"语料清单 documents[{index}].file_path 对应的文件不存在: {file_full_path}"
        )

    # 可选字段
    source_url = doc.get("source_url")
    if source_url is not None and not isinstance(source_url, str):
        raise CorpusManifestError(
            f"语料清单 documents[{index}].source_url 必须是字符串或 null"
        )

    usage_note = doc.get("usage_note")
    if usage_note is not None and not isinstance(usage_note, str):
        raise CorpusManifestError(
            f"语料清单 documents[{index}].usage_note 必须是字符串或 null"
        )

    document_name = doc.get("document_name")
    if document_name is not None and not isinstance(document_name, str):
        raise CorpusManifestError(
            f"语料清单 documents[{index}].document_name 必须是字符串或 null"
        )

    return CorpusManifestEntry(
        source_name=source_name,
        file_path=file_path,
        file_type=file_type_lower,
        source_url=source_url,
        usage_note=usage_note,
        themes=tuple(themes),
        document_name=document_name,
    )
