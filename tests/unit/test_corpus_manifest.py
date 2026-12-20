"""语料清单读取与验证测试（任务 11.1，需求 12.1、12.4）。"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import pytest

from autmod.corpus_manifest import (
    CorpusManifest,
    CorpusManifestEntry,
    CorpusManifestError,
    DEFAULT_CORPUS_DIR,
    DEFAULT_MANIFEST_FILE,
    VALID_FILE_TYPES,
    load_manifest,
)

# 样本清单数据
def _make_manifest_data(**kwargs: Any) -> dict[str, Any]:
    """创建样本清单数据。"""
    base = {
        "manifest_version": "test-001",
        "documents": [
            {
                "source_name": "test_001",
                "file_path": "test_file.pdf",
                "file_type": "pdf",
                "source_url": "https://example.com/test.pdf",
                "usage_note": "测试文件",
                "themes": ["主题1", "主题2"],
                "document_name": "测试文档",
            },
            {
                "source_name": "test_002",
                "file_path": "test_file2.csv",
                "file_type": "csv",
                "source_url": None,
                "usage_note": None,
                "themes": ["主题3"],
            },
        ],
    }
    base.update(kwargs)
    return base


def _write_manifest(tmp_path: Path, data: dict[str, Any]) -> Path:
    """将清单数据写入临时目录。"""
    manifest_path = tmp_path / "manifest.yaml"
    import yaml

    with open(manifest_path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True)
    return manifest_path


class TestCorpusManifestEntry:
    """CorpusManifestEntry 数据结构测试。"""

    def test_entry_creation(self) -> None:
        """测试条目创建。"""
        entry = CorpusManifestEntry(
            source_name="test_001",
            file_path="test.pdf",
            file_type="pdf",
            source_url="https://example.com",
            usage_note="测试",
            themes=("主题1", "主题2"),
            document_name="测试文档",
        )
        assert entry.source_name == "test_001"
        assert entry.file_path == "test.pdf"
        assert entry.file_type == "pdf"
        assert entry.source_url == "https://example.com"
        assert entry.usage_note == "测试"
        assert entry.themes == ("主题1", "主题2")
        assert entry.document_name == "测试文档"

    def test_entry_with_optional_fields_none(self) -> None:
        """测试可选字段为 None。"""
        entry = CorpusManifestEntry(
            source_name="test_002",
            file_path="test.csv",
            file_type="csv",
            source_url=None,
            usage_note=None,
            themes=("主题1",),
            document_name=None,
        )
        assert entry.source_url is None
        assert entry.usage_note is None
        assert entry.document_name is None

    def test_entry_themes_is_tuple(self) -> None:
        """测试 themes 字段是元组。"""
        entry = CorpusManifestEntry(
            source_name="test_003",
            file_path="test.txt",
            file_type="txt",
            source_url=None,
            usage_note=None,
            themes=("主题1", "主题2", "主题3"),
            document_name=None,
        )
        assert isinstance(entry.themes, tuple)
        assert len(entry.themes) == 3

    def test_entry_is_immutable(self) -> None:
        """测试条目是不可变的（frozen dataclass）。"""
        entry = CorpusManifestEntry(
            source_name="test_004",
            file_path="test.md",
            file_type="md",
            source_url=None,
            usage_note=None,
            themes=("主题1",),
            document_name=None,
        )
        with pytest.raises(AttributeError):
            entry.source_name = "new_name"


class TestCorpusManifest:
    """CorpusManifest 数据结构测试。"""

    def test_manifest_creation(self) -> None:
        """测试清单创建。"""
        entry1 = CorpusManifestEntry(
            source_name="test_001",
            file_path="test.pdf",
            file_type="pdf",
            source_url=None,
            usage_note=None,
            themes=("主题1",),
            document_name=None,
        )
        entry2 = CorpusManifestEntry(
            source_name="test_002",
            file_path="test.csv",
            file_type="csv",
            source_url=None,
            usage_note=None,
            themes=("主题2",),
            document_name=None,
        )
        manifest = CorpusManifest(
            version="test-001",
            entries=(entry1, entry2),
        )
        assert manifest.version == "test-001"
        assert len(manifest.entries) == 2
        assert manifest.entries[0].source_name == "test_001"
        assert manifest.entries[1].source_name == "test_002"

    def test_manifest_is_immutable(self) -> None:
        """测试清单是不可变的。"""
        entry = CorpusManifestEntry(
            source_name="test_001",
            file_path="test.pdf",
            file_type="pdf",
            source_url=None,
            usage_note=None,
            themes=("主题1",),
            document_name=None,
        )
        manifest = CorpusManifest(version="test-001", entries=(entry,))
        with pytest.raises(AttributeError):
            manifest.version = "new-version"


class TestLoadManifest:
    """load_manifest 函数测试。"""

    def test_load_manifest_success(self, tmp_path: Path) -> None:
        """测试正常读取。"""
        data = _make_manifest_data()
        manifest_path = _write_manifest(tmp_path, data)

        # 创建对应的源文件
        (tmp_path / "raw").mkdir()
        (tmp_path / "raw" / "test_file.pdf").write_text("test content", encoding="utf-8")
        (tmp_path / "raw" / "test_file2.csv").write_text("col1,col2", encoding="utf-8")

        manifest = load_manifest(manifest_path)

        assert manifest.version == "test-001"
        assert len(manifest.entries) == 2
        assert manifest.entries[0].source_name == "test_001"
        assert manifest.entries[0].file_path == "test_file.pdf"
        assert manifest.entries[0].file_type == "pdf"
        assert manifest.entries[0].source_url == "https://example.com/test.pdf"
        assert manifest.entries[0].usage_note == "测试文件"
        assert manifest.entries[0].themes == ("主题1", "主题2")
        assert manifest.entries[0].document_name == "测试文档"
        assert manifest.entries[1].source_url is None
        assert manifest.entries[1].usage_note is None
        assert manifest.entries[1].document_name is None

    def test_load_manifest_missing_version(self, tmp_path: Path) -> None:
        """测试缺少 manifest_version 字段。"""
        data = {"documents": []}
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "缺少必需字段: manifest_version" in str(exc_info.value)

    def test_load_manifest_missing_documents(self, tmp_path: Path) -> None:
        """测试缺少 documents 字段。"""
        data = {"manifest_version": "test-001"}
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "缺少必需字段: documents" in str(exc_info.value)

    def test_load_manifest_empty_version(self, tmp_path: Path) -> None:
        """测试 manifest_version 为空字符串。"""
        data = {"manifest_version": "", "documents": []}
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "manifest_version 必须是非空字符串" in str(exc_info.value)

    def test_load_manifest_invalid_documents_type(self, tmp_path: Path) -> None:
        """测试 documents 不是列表。"""
        data = {"manifest_version": "test-001", "documents": {"key": "value"}}
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "documents 必须是列表" in str(exc_info.value)

    def test_load_manifest_entry_missing_required_field(self, tmp_path: Path) -> None:
        """测试条目缺少必需字段。"""
        data = {
            "manifest_version": "test-001",
            "documents": [
                {
                    "source_name": "test_001",
                    # 缺少 file_path
                }
            ],
        }
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "缺少必需字段: file_path" in str(exc_info.value)

    def test_load_manifest_invalid_file_type(self, tmp_path: Path) -> None:
        """测试非法 file_type。"""
        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "invalid_type",
                    "themes": ["主题1"],
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "不在允许列表中" in str(exc_info.value)

    def test_load_manifest_duplicate_source_name(self, tmp_path: Path) -> None:
        """测试重复的 source_name。"""
        # 创建源文件先
        (tmp_path / "raw").mkdir(parents=True)
        (tmp_path / "raw" / "test_file.pdf").write_text("test", encoding="utf-8")
        (tmp_path / "raw" / "test_file2.csv").write_text("col1,col2", encoding="utf-8")

        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "pdf",
                    "themes": ["主题1"],
                },
                {
                    "source_name": "test_001",  # 重复
                    "file_path": "test_file2.csv",
                    "file_type": "csv",
                    "themes": ["主题2"],
                },
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "重复" in str(exc_info.value)

    def test_load_manifest_file_not_exists(self, tmp_path: Path) -> None:
        """测试文件不存在。"""
        data = _make_manifest_data()
        manifest_path = _write_manifest(tmp_path, data)

        # 不创建源文件

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "对应的文件不存在" in str(exc_info.value)

    def test_load_manifest_invalid_entry_type(self, tmp_path: Path) -> None:
        """测试条目不是映射类型。"""
        data = {"manifest_version": "test-001", "documents": ["not_a_dict"]}
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "必须是映射" in str(exc_info.value)

    def test_load_manifest_themes_not_list(self, tmp_path: Path) -> None:
        """测试 themes 不是列表。"""
        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "pdf",
                    "themes": "not_a_list",
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "themes 必须是非空列表" in str(exc_info.value)

    def test_load_manifest_themes_not_string_elements(self, tmp_path: Path) -> None:
        """测试 themes 元素不是字符串。"""
        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "pdf",
                    "themes": [1, 2, 3],
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "themes 中的元素必须是字符串" in str(exc_info.value)

    def test_load_manifest_themes_empty_list(self, tmp_path: Path) -> None:
        """测试 themes 是空列表。"""
        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "pdf",
                    "themes": [],
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "themes 必须是非空列表" in str(exc_info.value)

    def test_load_manifest_source_url_not_string(self, tmp_path: Path) -> None:
        """测试 source_url 不是字符串。"""
        # 创建源文件先
        (tmp_path / "raw").mkdir(parents=True)
        (tmp_path / "raw" / "test_file.pdf").write_text("test", encoding="utf-8")

        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "pdf",
                    "source_url": 123,
                    "themes": ["主题1"],
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "source_url 必须是字符串或 null" in str(exc_info.value)

    def test_load_manifest_usage_note_not_string(self, tmp_path: Path) -> None:
        """测试 usage_note 不是字符串。"""
        # 创建源文件先
        (tmp_path / "raw").mkdir(parents=True)
        (tmp_path / "raw" / "test_file.pdf").write_text("test", encoding="utf-8")

        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "pdf",
                    "usage_note": {"key": "value"},
                    "themes": ["主题1"],
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "usage_note 必须是字符串或 null" in str(exc_info.value)

    def test_load_manifest_document_name_not_string(self, tmp_path: Path) -> None:
        """测试 document_name 不是字符串。"""
        # 创建源文件先
        (tmp_path / "raw").mkdir(parents=True)
        (tmp_path / "raw" / "test_file.pdf").write_text("test", encoding="utf-8")

        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "pdf",
                    "document_name": ["item1", "item2"],
                    "themes": ["主题1"],
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        with pytest.raises(CorpusManifestError) as exc_info:
            load_manifest(manifest_path)

        assert "document_name 必须是字符串或 null" in str(exc_info.value)

    def test_load_manifest_all_valid_file_types(self, tmp_path: Path) -> None:
        """测试所有合法的 file_type。"""
        # 创建 raw 目录
        (tmp_path / "raw").mkdir(parents=True)

        documents = []
        file_types = ["pdf", "docx", "xlsx", "csv", "md", "txt", "html", "pptx"]
        for i, ft in enumerate(file_types):
            file_name = f"test_{i}.{ft}"
            (tmp_path / "raw" / file_name).write_text("test", encoding="utf-8")
            documents.append(
                {
                    "source_name": f"test_{i}",
                    "file_path": file_name,
                    "file_type": ft,
                    "themes": ["主题1"],
                }
            )

        data = {"manifest_version": "test-001", "documents": documents}
        manifest_path = _write_manifest(tmp_path, data)

        manifest = load_manifest(manifest_path)

        assert len(manifest.entries) == len(file_types)
        for entry, ft in zip(manifest.entries, file_types):
            assert entry.file_type == ft

    def test_load_manifest_file_type_case_insensitive(self, tmp_path: Path) -> None:
        """测试 file_type 大小写不敏感。"""
        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.PDF",
                    "file_type": "PDF",  # 大写
                    "themes": ["主题1"],
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        # 创建对应文件
        (tmp_path / "raw").mkdir()
        (tmp_path / "raw" / "test_file.PDF").write_text("test", encoding="utf-8")

        manifest = load_manifest(manifest_path)

        assert manifest.entries[0].file_type == "pdf"  # 应该被转换为小写

    def test_load_manifest_multiple_themes(self, tmp_path: Path) -> None:
        """测试多个主题。"""
        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "test_file.pdf",
                    "file_type": "pdf",
                    "source_url": None,
                    "usage_note": None,
                    "themes": ["主题1", "主题2", "主题3", "主题4"],
                    "document_name": None,
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        # 创建对应文件
        (tmp_path / "raw").mkdir()
        (tmp_path / "raw" / "test_file.pdf").write_text("test", encoding="utf-8")

        manifest = load_manifest(manifest_path)

        assert len(manifest.entries[0].themes) == 4
        assert manifest.entries[0].themes == ("主题1", "主题2", "主题3", "主题4")

    def test_load_manifest_file_with_whitespace_in_path(self, tmp_path: Path) -> None:
        """测试文件路径包含空格。"""
        data = _make_manifest_data(
            documents=[
                {
                    "source_name": "test_001",
                    "file_path": "path with spaces/test file.pdf",
                    "file_type": "pdf",
                    "themes": ["主题1"],
                }
            ]
        )
        manifest_path = _write_manifest(tmp_path, data)

        # 创建对应文件（包括目录）
        raw_dir = tmp_path / "raw" / "path with spaces"
        raw_dir.mkdir(parents=True)
        (raw_dir / "test file.pdf").write_text("test", encoding="utf-8")

        manifest = load_manifest(manifest_path)

        assert manifest.entries[0].file_path == "path with spaces/test file.pdf"


class TestValidFileTypes:
    """VALID_FILE_TYPES 常量测试。"""

    def test_all_expected_types_present(self) -> None:
        """测试所有预期的文件类型都存在。"""
        expected = {"pdf", "docx", "xlsx", "csv", "md", "txt", "html", "pptx"}
        assert VALID_FILE_TYPES == expected
