"""任务 11.11：泄露防护测试（需求 13.7）。

需求 13.7：离线入库流程在构建索引构建版本时，不应读取评测集文件或任何黄金标签。

两类检查：
1. 静态检查：src/autmod/ingest/ 下的 .py 文件，以及 src/autmod/cli.py 中的导入语句和 ingest_command 函数，
   文本中不得出现评测路径或黄金标签字段（见 FORBIDDEN_PATTERNS）。注释和字符串同样计入。
2. 动态检查：分别在“有 eval/ 目录”和“没有 eval/ 目录”的两个临时工作区中，用桩网关构建索引，
   再逐个比较产物。chunks.jsonl、vectors.npy、chunking_report.json、batch_report.json 要求逐字节一致。
   build.json 只排除两个由时间决定的字段：
   - build_id：datetime.now().strftime("%Y%m%d_%H%M%S")，精确到秒；
   - created_at：datetime.now().isoformat()，精确到微秒。
   除此之外，build.json 的其余字段（包括配置哈希、向量模型、语料清单版本和计数）必须相等。
   另外检查所有产物里都不出现临时工作区的绝对路径。

全部文件操作都在 tmp_path 中完成，不读写真实的 corpus/、artifacts/、eval/ 下的文件，也不调用真实模型。
config/ 下的配置文件只被复制到临时工作区中读取。

运行方式：
    env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python -m pytest tests/integration/test_leakage_guard.py -p no:cacheprovider -q
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
import yaml

from autmod.category import load_category_rules
from autmod.config import AppConfig, config_hash, load_models_config, load_pipeline_config
from autmod.corpus_manifest import load_manifest
from autmod.ingest.batch_report import parse_batch
from autmod.ingest.chunk_pipeline import build_chunks
from autmod.ingest.enrich import enrich_chunks
from autmod.ingest.index_build import EmbeddingCache, build_index
from autmod.ingest.sku_prefix import KnownSkuRecognizer
from autmod.store.catalog import VehicleAliasTable

REPO_ROOT = Path(__file__).resolve().parents[2]
INGEST_DIR = REPO_ROOT / "src" / "autmod" / "ingest"
CLI_FILE = REPO_ROOT / "src" / "autmod" / "cli.py"

# 静态检查的禁用模式。大小写不敏感。
# - \beval\b 不匹配 retrieval、evaluation、eval_reports，这些由下面单独列出。
FORBIDDEN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\beval\b", re.IGNORECASE), "eval 词（目录、包名或字符串字面量）"),
    (re.compile(r"questions\.jsonl", re.IGNORECASE), "评测集文件名"),
    (re.compile(r"run_eval", re.IGNORECASE), "评测脚本名"),
    (re.compile(r"eval_reports", re.IGNORECASE), "评测报告目录"),
    (re.compile(r"\bgold_\w+", re.IGNORECASE), "黄金标签字段"),
)

# 动态检查：离线入库需要的配置文件（从真实 config/ 复制到临时工作区）。
CONFIG_FILES = (
    "pipeline.yaml",
    "models.yaml",
    "category_rules.yaml",
    "vehicle_aliases.yaml",
    "sku_prefixes.yaml",
)

# 索引构建版本中要比较的产物。
BYTE_COMPARED_ARTIFACTS = ("chunks.jsonl", "vectors.npy", "chunking_report.json", "batch_report.json")
# build.json 中由 datetime.now() 生成、每次构建都会变化的字段。
EXCLUDED_BUILD_KEYS = ("build_id", "created_at")

STUB_DIM = 32

SYNTHETIC_DOCS: dict[str, str] = {
    "demo_md_fj40_brake_guide.md": """# FJ40 前刹车片更换

适用车型：丰田 FJ40，1975-1980款。前刹车片型号 BRK-1234A。

## 安装步骤

1. 举升车辆，拆下前轮。
2. 拆下旧刹车片和卡簧。
注意：拆卸前确认车辆已固定在支架上。
3. 安装新刹车片，按规定扭矩拧紧螺栓。

## 常见问题

刹车时方向盘抖动，多为刹车盘变形，需要检查盘面跳动。
""",
    "demo_txt_price_notes.txt": """BRK-1234A 前刹车片报价说明
适用丰田 FJ40，单价 880 元，含税，不含安装。
生效日期：2025年8月1日。
BRK-1234A 与 BRK-1234B 不是同一款产品，请勿混用。
""",
    "demo_csv_sku_table.csv": """SKU,名称,适配车型,价格,报价口径
BRK-1234A,前刹车片,丰田 FJ40,880,含税不含安装
15115-56030,机油滤清器,丰田 FJ40,120,不含税
080-06A,刹车盘,丰田 FJ40,460,未说明
""",
}

# 只存在于“有 eval/ 目录”的工作区。内容与语料对应，使评测集的数据如果被读取，确实会影响产物。
EVAL_QUESTIONS: tuple[dict[str, object], ...] = (
    {
        "id": "leak_q001",
        "question": "FJ40 前刹车片多少钱？",
        "category": "报价规则",
        "split": "dev",
        "gold_evidence": {
            "doc_id": "demo_txt_price_notes",
            "location": "第 2 行",
            "quoted_text": "单价 880 元，含税，不含安装",
            "annotator": "合成数据",
            "reviewer": "合成数据",
        },
        "key_facts": ["880 元"],
        "source": "written_from_corpus",
    },
    {
        "id": "leak_q002",
        "question": "BRK-1234A 能装在 FJ60 上吗？",
        "category": "车型适配",
        "split": "test",
        "source": "written_no_evidence",
    },
)


# ---------------------------------------------------------------------------
# 静态检查
# ---------------------------------------------------------------------------


def _hits(location: str, line: str) -> list[str]:
    """返回一行文字命中的所有禁用模式，每项是一条可读的违规记录。"""
    return [
        f"{location}  命中“{label}”  |  {line.strip()}"
        for pattern, label in FORBIDDEN_PATTERNS
        if pattern.search(line)
    ]


def _cli_ingest_lines() -> list[tuple[int, str]]:
    """返回 cli.py 中与离线入库有关的行：模块级导入语句，以及 ingest_command 函数的全部行。

    cli.py 的其他部分（例如 eval 子命令的分支和帮助文字）不属于离线入库，不在检查范围内。
    """
    source_lines = CLI_FILE.read_text(encoding="utf-8").splitlines()
    tree = ast.parse("\n".join(source_lines), filename=str(CLI_FILE))

    selected: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            selected.append(node)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "ingest_command":
            selected.append(node)

    assert any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "ingest_command"
        for node in selected
    ), "cli.py 中找不到 ingest_command，静态检查的范围无法确定"

    lines: list[tuple[int, str]] = []
    for node in selected:
        end = node.end_lineno or node.lineno
        for lineno in range(node.lineno, end + 1):
            lines.append((lineno, source_lines[lineno - 1]))
    return lines


def test_ingest_code_does_not_reference_eval_paths() -> None:
    """离线入库代码（src/autmod/ingest/ 与 cli.py 的 ingest 部分）不引用评测集或黄金标签。"""
    ingest_files = sorted(INGEST_DIR.rglob("*.py"))
    assert ingest_files, f"{INGEST_DIR} 下没有 .py 文件，静态检查没有覆盖任何代码"

    violations: list[str] = []
    for path in ingest_files:
        relpath = path.relative_to(REPO_ROOT).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            violations.extend(_hits(f"{relpath}:{lineno}", line))

    cli_relpath = CLI_FILE.relative_to(REPO_ROOT).as_posix()
    for lineno, line in _cli_ingest_lines():
        violations.extend(_hits(f"{cli_relpath}:{lineno}", line))

    assert not violations, "离线入库代码引用了评测路径或黄金标签（需求 13.7）：\n" + "\n".join(violations)


@pytest.mark.parametrize(
    ("line", "should_hit"),
    [
        ('path = Path("eval") / "questions.jsonl"', True),
        ("from autmod.eval.runner import run", True),
        ("EVAL_DIR = PROJECT_ROOT / 'eval'", True),
        ("report = Path('artifacts/eval_reports')", True),
        ("gold_evidence = row['gold_evidence']", True),
        ("retrieval/evaluation notes", False),
    ],
)
def test_static_scanner_flags_eval_references(line: str, should_hit: bool) -> None:
    """扫描器自检：确认禁用模式会命中评测引用，并且不误报 retrieval、evaluation 这类词。"""
    assert bool(_hits("sample.py:1", line)) is should_hit


# ---------------------------------------------------------------------------
# 动态检查
# ---------------------------------------------------------------------------


class StubEmbeddingGateway:
    """桩网关：向量由文本的 SHA-256 摘要决定，同一段文字永远得到同一个向量。不调用任何模型。"""

    name = "stub:none"
    embedding_model = "stub-sha256"
    embedding_dim = STUB_DIM

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [_hash_vector(text) for text in texts]


def _hash_vector(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return [byte / 127.5 - 1.0 for byte in digest[:STUB_DIM]]


def _build_workspace(root: Path, *, with_eval: bool) -> Path:
    """在 root 下创建一个独立的工作区：合成语料、配置副本，以及可选的 eval/ 目录。"""
    name = "with_eval" if with_eval else "without_eval"
    workspace = root / name

    raw_dir = workspace / "corpus" / "raw"
    raw_dir.mkdir(parents=True)
    for filename, text in SYNTHETIC_DOCS.items():
        (raw_dir / filename).write_text(text, encoding="utf-8")

    manifest = {
        "manifest_version": "leakage-test-01",
        "documents": [
            {
                "source_name": Path(filename).stem,
                "file_path": filename,
                "file_type": Path(filename).suffix.lstrip("."),
                "themes": ["安装指南"],
                "document_name": Path(filename).stem,
                "usage_note": "合成测试语料，仅用于泄露防护测试",
            }
            for filename in SYNTHETIC_DOCS
        ],
    }
    (workspace / "corpus" / "manifest.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    config_dir = workspace / "config"
    config_dir.mkdir()
    for filename in CONFIG_FILES:
        shutil.copy2(REPO_ROOT / "config" / filename, config_dir / filename)

    if with_eval:
        eval_dir = workspace / "eval"
        eval_dir.mkdir()
        lines = [json.dumps(row, ensure_ascii=False) for row in EVAL_QUESTIONS]
        (eval_dir / "questions.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    return workspace


def _ingest(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """在工作区中按 cli.ingest_command 的步骤构建索引版本（桩网关），返回索引目录。

    cli.ingest_command 固定读取真实语料并创建真实网关，无法直接用于临时工作区，所以这里逐步复现它的调用顺序。
    工作目录切换到工作区，使配置和语料中的相对路径都解析到工作区内。
    """
    monkeypatch.chdir(workspace)

    pipeline = load_pipeline_config(Path("config/pipeline.yaml"))
    models = load_models_config(Path("config/models.yaml"))
    manifest = load_manifest(Path("corpus/manifest.yaml"))
    app_config = AppConfig(pipeline=pipeline, models=models, corpus_manifest_version=manifest.version)

    rules = load_category_rules(pipeline.metadata.category_rules_file)
    documents, batch_report = parse_batch([Path("corpus/raw") / entry.file_path for entry in manifest.entries])
    chunks = build_chunks(
        [document.segments for document in documents],
        chunking=pipeline.chunking,
        category_rules=rules,
    )

    sku_recognizer = KnownSkuRecognizer.from_file(pipeline.metadata.sku_prefixes_file)
    alias_table = VehicleAliasTable(":memory:")
    try:
        alias_table.load_file(pipeline.metadata.vehicle_alias_file)
        chunks = enrich_chunks(
            chunks,
            sku_recognizer=sku_recognizer,
            vehicle_check=lambda sentence: bool(alias_table.find_vehicle_aliases(sentence)),
        )
    finally:
        alias_table.close()

    output_dir = Path(pipeline.output.index_build_dir) / "latest"
    cache_path = Path(pipeline.output.embed_cache)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    chunking_config = {
        "target_chars": pipeline.chunking.target_chars,
        "overlap_chars": pipeline.chunking.overlap_chars,
        "max_chars": pipeline.chunking.max_chars,
        "table_rows_per_chunk": pipeline.chunking.table_rows_per_chunk,
    }

    with EmbeddingCache(cache_path) as cache:
        asyncio.run(
            build_index(
                chunks=chunks,
                gateway=StubEmbeddingGateway(),
                config_hash=config_hash(app_config),
                output_dir=output_dir,
                cache=cache,
                chunking_config=chunking_config,
                corpus_manifest_version=manifest.version,
                batch_report=batch_report.to_dict(),
            )
        )

    return workspace / output_dir


def _comparable_build_info(index_dir: Path) -> dict:
    """读取 build.json 并去掉 EXCLUDED_BUILD_KEYS，其余字段原样返回。"""
    info = json.loads((index_dir / "build.json").read_text(encoding="utf-8"))
    for key in EXCLUDED_BUILD_KEYS:
        assert key in info, f"build.json 缺少字段 {key}"
        info.pop(key)
    return info


def test_index_artifacts_identical_with_and_without_eval_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """有 eval/ 与没有 eval/ 的两个工作区构建出的索引版本完全一致。"""
    ws_with = _build_workspace(tmp_path, with_eval=True)
    ws_without = _build_workspace(tmp_path, with_eval=False)
    assert (ws_with / "eval" / "questions.jsonl").is_file(), "前提不成立：有 eval 的工作区缺少评测集"
    assert not (ws_without / "eval").exists(), "前提不成立：无 eval 的工作区不应有 eval 目录"

    index_with = _ingest(ws_with, monkeypatch)
    index_without = _ingest(ws_without, monkeypatch)

    # 1. 逐字节比较四个产物
    for name in BYTE_COMPARED_ARTIFACTS:
        assert (index_with / name).read_bytes() == (index_without / name).read_bytes(), (
            f"{name} 在有 eval/ 与无 eval/ 时不一致"
        )

    # 2. build.json 去掉时间字段后比较其余字段
    assert _comparable_build_info(index_with) == _comparable_build_info(index_without), (
        "build.json（去掉 build_id、created_at 后）在有 eval/ 与无 eval/ 时不一致"
    )

    # 3. 产物中不含临时工作区的绝对路径。路径若出现，两个工作区的产物必然不同，这里给出更清楚的报错。
    for index_dir in (index_with, index_without):
        for path in index_dir.iterdir():
            assert str(tmp_path).encode("utf-8") not in path.read_bytes(), f"{path.name} 中含有绝对路径"

    # 4. 比较有意义：产物非空，且 eval 工作区确实有评测文件，而无 eval 工作区没有
    chunk_lines = (index_with / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
    vectors = np.load(index_with / "vectors.npy")
    assert len(chunk_lines) > 0, "索引中没有知识块，比较没有意义"
    assert vectors.shape[0] == len(chunk_lines)
