"""批量评测的烟雾测试（任务 11.9，步骤 5）。

用桩网关和只含 2 道题的临时题库，跑通 run_batch：基准组复用 latest，切块参数不同的组构建到 exp_<组名>，
只改检索参数的组共用 latest，最后写出每组报告和 comparison.md。

不调用真实模型，不对真实 dev 或 test 切分运行。索引与报告都写到 tmp_path；测试前后检查 artifacts/ 下的真实目录没有变化。
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from autmod.config import load_config
from autmod.ingest.batch_report import parse_batch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CORPUS_RAW = PROJECT_ROOT / "corpus" / "raw"
DOC = CORPUS_RAW / "demo_090_md_brk1234a_install_guide.md"
GOLD_QUOTE = "松开前轮螺母，用千斤顶顶起车辆并放置支架。"  # 原文第 13 行，见 DOC
DIM = 16


def _load_run_eval():
    spec = importlib.util.spec_from_file_location("run_eval_smoke", PROJECT_ROOT / "scripts" / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass 需要按模块名查找类型注解
    spec.loader.exec_module(module)
    return module


run_eval = _load_run_eval()


def _fake_vector(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return [b / 255.0 + 0.01 for b in digest[:DIM]]


class StubGateway:
    """桩网关：向量由文字的哈希确定，回答固定。不访问网络。"""

    def __init__(self, model: str) -> None:
        self.embedding_model = model
        self.embedding_dim = DIM

    async def chat(self, messages, *, temperature: float = 0.0) -> str:
        return "前刹车片安装第一步是松开前轮螺母 [C1]。"

    async def embed(self, texts):
        return [_fake_vector(t) for t in texts]


@pytest.fixture(autouse=True)
def _project_cwd(monkeypatch):
    # 问答引擎按相对路径读取 config/ 下的文件，需要在项目根目录运行
    monkeypatch.chdir(PROJECT_ROOT)


def _write_questions(path: Path) -> Path:
    rows = [
        {
            "id": "s001", "question": "BRK-1234A 前刹车片安装的第一步是什么？", "category": "installation",
            "split": "dev", "kind": "positive", "corpus_kind": "synthetic",
            "gold_evidence": {
                "doc_id": "demo_090", "location": "安装步骤第1步", "quoted_text": GOLD_QUOTE,
                "annotator": "测试", "reviewer": "测试",
            },
            "key_facts": ["松开前轮螺母"],
        },
        {
            "id": "s002", "question": "今天晚饭吃什么？", "category": "unclassified", "split": "dev",
            "kind": "negative", "corpus_kind": "public", "negative_type": "irrelevant",
        },
    ]
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


def _experiments_yaml(base) -> str:
    c, r = base.pipeline.chunking, base.pipeline.retrieval
    return f"""experiments:
  default:
    chunking:
      target_chars: {c.target_chars}
      overlap_chars: {c.overlap_chars}
      max_chars: {c.max_chars}
      table_rows_per_chunk: {c.table_rows_per_chunk}
    retrieval:
      top_k: {r.top_k}
      min_filtered: {r.min_filtered}
      m_evidence: {r.m_evidence}
      lexical_top_k: {r.lexical_top_k}
      rrf_k: {r.rrf_k}
      fusion_top_n: {r.fusion_top_n}
      min_relevance: 0.0
  target_chars_300:
    chunking:
      target_chars: 300
  rrf_k_20:
    retrieval:
      rrf_k: 20
"""


def _real_artifacts_state() -> dict:
    """真实 artifacts 下与评测有关的目录内容。测试前后必须相同。"""
    index_root = PROJECT_ROOT / "artifacts" / "index_builds"
    reports = PROJECT_ROOT / "artifacts" / "eval_reports"
    return {
        "index_builds": sorted(p.name for p in index_root.iterdir()),
        "latest_build_json": (index_root / "latest" / "build.json").read_bytes(),
        "eval_reports": sorted(p.name for p in reports.iterdir()),
    }


def test_batch_mode_runs_end_to_end_with_stub_gateway(tmp_path):
    base = load_config()
    stub = lambda: StubGateway(base.models.embedding_model)  # noqa: E731 - 每次调用返回新的桩网关
    real_before = _real_artifacts_state()

    # 基准组使用的活动索引。在 tmp_path 中用同一套入库步骤构建，不碰真实 latest
    documents, batch_report = parse_batch([DOC])
    index_root = tmp_path / "index_builds"
    latest = index_root / "latest"
    run_eval.build_index_version(
        base, documents, batch_report, gateway_factory=stub, output_dir=latest, cache_path=None
    )

    experiments = tmp_path / "experiments.yaml"
    experiments.write_text(_experiments_yaml(base), encoding="utf-8")
    run_dir = run_eval.run_batch(
        experiments_path=experiments, split="dev", base=base, questions_path=_write_questions(tmp_path / "q.jsonl"),
        source_paths=[DOC], index_root=index_root, report_root=tmp_path / "reports", corpus_dir=CORPUS_RAW,
        gateway_factory=stub, cache_path=None, iterations=1000, limit=None,
    )

    comparison = (run_dir / "comparison.md").read_text(encoding="utf-8")
    assert "与基准组 default 的配对差值" in comparison
    for name in ("default", "target_chars_300", "rrf_k_20"):
        assert name in comparison
        for file in ("report.json", "report.md", "results.jsonl"):
            assert (run_dir / name / file).is_file(), f"{name}/{file}"
    assert len((run_dir / "default" / "results.jsonl").read_text(encoding="utf-8").splitlines()) == 2

    def report(name: str) -> dict:
        return json.loads((run_dir / name / "report.json").read_text(encoding="utf-8"))

    base_report = report("default")
    assert base_report["environment"]["index_built_in_this_run"] is False
    assert base_report["environment"]["index_source"].startswith("latest")
    assert base_report["environment"]["index_dir"] == str(latest)
    assert base_report["subset"]["overall"]["positives"] == 1
    assert base_report["subset"]["overall"]["negatives"] == 1
    assert base_report["config"]["changed_vs_pipeline"] == {}

    chunked = report("target_chars_300")
    assert chunked["environment"]["index_built_in_this_run"] is True
    assert chunked["environment"]["index_dir"].endswith("exp_target_chars_300")
    assert chunked["config"]["changed_vs_pipeline"]["chunking"]["target_chars"] == [450, 300]
    assert (index_root / "exp_target_chars_300" / "build.json").is_file()

    shared = report("rrf_k_20")
    assert shared["environment"]["index_built_in_this_run"] is False
    assert shared["environment"]["index_dir"] == str(latest)

    assert "样本偏少" in (run_dir / "default" / "report.md").read_text(encoding="utf-8")
    assert _real_artifacts_state() == real_before, "批量模式不应写入真实的 artifacts/ 目录"
