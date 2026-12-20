"""正式评测运行路径的烟雾测试（任务 13.3）：单组、测试集、带后缀的报告目录。

用桩网关和两道题的临时题库跑通 run_single，检查报告中有忠实度、人工抽检表和六条演示验收。
不调用真实模型，不读取真实测试集，所有输出写到 tmp_path。测试前后真实 artifacts/ 下的评测目录不变。
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from autmod.config import load_config
from autmod.eval.human_check import PENDING_HUMAN
from autmod.ingest.batch_report import parse_batch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CORPUS_RAW = PROJECT_ROOT / "corpus" / "raw"
DOC = CORPUS_RAW / "demo_090_md_brk1234a_install_guide.md"
GOLD_QUOTE = "松开前轮螺母，用千斤顶顶起车辆并放置支架。"  # 原文第 13 行，与批量烟雾测试相同
DIM = 16


def _load_run_eval():
    spec = importlib.util.spec_from_file_location("run_eval_final_smoke", PROJECT_ROOT / "scripts" / "run_eval.py")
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


def _questions(path: Path) -> Path:
    rows = [
        {
            "id": "t001", "question": "BRK-1234A 前刹车片安装的第一步是什么？", "category": "installation",
            "split": "test", "kind": "positive", "corpus_kind": "synthetic",
            "gold_evidence": {
                "doc_id": "demo_090", "location": "安装步骤第1步", "quoted_text": GOLD_QUOTE,
                "annotator": "测试", "reviewer": "测试",
            },
            "key_facts": ["松开前轮螺母"],
        },
        {
            "id": "t002", "question": "今天晚饭吃什么？", "category": "unclassified", "split": "test",
            "kind": "negative", "corpus_kind": "public", "negative_type": "irrelevant",
        },
    ]
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


def _real_artifacts_state() -> dict:
    """真实 artifacts 下与评测有关的目录内容。测试前后必须相同。"""
    index_root = PROJECT_ROOT / "artifacts" / "index_builds"
    reports = PROJECT_ROOT / "artifacts" / "eval_reports"
    return {
        "index_builds": sorted(p.name for p in index_root.iterdir()),
        "latest_build_json": (index_root / "latest" / "build.json").read_bytes(),
        "eval_reports": sorted(p.name for p in reports.iterdir()),
    }


def test_single_group_test_split_writes_final_report_with_acceptance_and_human_check(tmp_path):
    base = load_config()
    stub = lambda: StubGateway(base.models.embedding_model)  # noqa: E731
    real_before = _real_artifacts_state()

    documents, batch_report = parse_batch([DOC])
    index_dir = tmp_path / "index_builds" / "latest"
    run_eval.build_index_version(base, documents, batch_report, gateway_factory=stub, output_dir=index_dir, cache_path=None)

    demo = tmp_path / "demo.txt"
    demo.write_text("检查 2 个 Demo 问题，每个运行 3 次\n[通过] demo_1  问题\n[通过] demo_2  问题\n全部 2 个问题通过。\n", encoding="utf-8")

    run_dir = run_eval.run_single(
        split="test", base=base, questions_path=_questions(tmp_path / "q.jsonl"), index_dir=index_dir,
        report_root=tmp_path / "reports", corpus_dir=CORPUS_RAW, gateway_factory=stub, iterations=1000,
        min_relevance=0.0, limit=None, run_tag="final", demo_check_path=demo,
    )

    assert run_dir.name.endswith("-test-final")
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["split"] == "test" and report["complete"] is True

    assert report["human_check"]["status"] == PENDING_HUMAN
    assert report["human_check"]["judged_rows"] == 0
    assert (run_dir / "human_check.csv").is_file()

    faith = report["faithfulness"]
    assert faith["definition"]
    assert faith["judged_questions"] + sum(faith["excluded"].values()) == 2

    items = report["acceptance"]
    assert [item["id"] for item in items] == [1, 2, 3, 4, 5, 6]
    # 演示检查只有 2 题（登记的是 10 题），第 1 条不能判为达标
    assert items[0]["status"] == "待定"
    # 人工一致率未判定时，第 6 条的标注条件成立
    assert items[5]["status"] == "达标"

    md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "## 演示验收（任务 13.3）" in md and "## LLM judge 忠实度（需求 13.14）" in md and "## 人工抽检（需求 13.15）" in md
    assert _real_artifacts_state() == real_before, "测试不应写入真实的 artifacts/ 目录"
