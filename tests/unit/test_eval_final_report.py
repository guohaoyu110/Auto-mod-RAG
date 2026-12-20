"""测试集正式评测的报告字段（任务 13.3）：忠实度汇总、人工抽检导出、演示验收与附加说明剔除。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from autmod.eval.evaluate import (
    JUDGE_JUDGED,
    JUDGE_NO_ANSWER,
    JUDGE_NO_STATEMENT,
    JUDGE_REFUSAL,
    QuestionResult,
    faithfulness_summary,
)
from autmod.eval.faithfulness import LABEL_NO_CITATION
from autmod.eval.human_check import AGREEMENT_OK, PENDING_HUMAN, JudgedStatement, export_human_check_csv
from autmod.query.rag import APPLICABILITY_NOTE

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_run_eval():
    spec = importlib.util.spec_from_file_location("run_eval_final_under_test", PROJECT_ROOT / "scripts" / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


run_eval = _load_run_eval()


def _judged(i: int, category: str, ratio: float | None, *, supported: int = 0, total: int = 0) -> QuestionResult:
    result = QuestionResult(
        question_id=f"p{i}", question=f"问题 {i}", category=category, kind="positive", split="test",
        corpus_kind="synthetic", status="ok", answer="答案 [C1]", evidence_texts=["x"], evidence_sources=["a.md"],
    )
    result.judge_state = JUDGE_JUDGED if ratio is not None else JUDGE_NO_STATEMENT
    result.faithfulness = ratio
    result.statement_total = total
    result.statement_supported = supported
    return result


def _excluded(i: int, state: str) -> QuestionResult:
    result = QuestionResult(
        question_id=f"n{i}", question=f"问题 {i}", category="pricing", kind="negative", split="test",
        corpus_kind="public", status="no_reliable_answer", answer="知识库中没有找到足够相关的资料。",
        evidence_texts=[], evidence_sources=[],
    )
    result.judge_state = state
    return result


def test_strip_system_note_removes_only_the_appended_note():
    answer = "安装前先拆下卡钳 [C1]。" + "\n\n" + APPLICABILITY_NOTE
    assert run_eval.strip_system_note(answer) == ("安装前先拆下卡钳 [C1]。", 1)
    # 模型自己写的同样句子不在末尾追加位置时不剔除
    assert run_eval.strip_system_note(APPLICABILITY_NOTE + "\n\n后文 [C1]") == (APPLICABILITY_NOTE + "\n\n后文 [C1]", 0)


def test_faithfulness_summary_is_a_per_question_mean_and_excludes_non_judged_questions():
    results = [
        _judged(1, "installation", 1.0, supported=2, total=2),
        _judged(2, "installation", 0.5, supported=1, total=2),
        _judged(3, "pricing", 0.0, supported=0, total=3),
        _judged(4, "pricing", None),
        _excluded(5, JUDGE_REFUSAL),
        _excluded(6, JUDGE_NO_ANSWER),
    ]
    summary = faithfulness_summary(results, iterations=1000)

    assert summary["judged_questions"] == 3
    assert summary["metric"]["n"] == 3
    # 逐题平均：(1.0 + 0.5 + 0.0) / 3，不是按陈述加权的 3/7
    assert summary["metric"]["value"] == pytest.approx(0.5, abs=1e-4)
    assert summary["excluded"] == {JUDGE_REFUSAL: 1, JUDGE_NO_ANSWER: 1, JUDGE_NO_STATEMENT: 1}
    assert summary["statements"]["total"] == 7 and summary["statements"]["supported"] == 3
    assert summary["by_category"]["installation"]["n"] == 2 and summary["by_category"]["pricing"]["n"] == 1


def test_faithfulness_summary_counts_unsupported_no_citation_statements_separately():
    result = _judged(1, "troubleshooting", 0.0, supported=0, total=2)
    result.statement_no_citation = 2
    summary = faithfulness_summary([result], iterations=1000)
    assert summary["statements"]["no_citation"] == 2
    assert summary["statements"]["unsupported"] == 2
    assert summary["statements"]["llm_judged"] == 0
    assert LABEL_NO_CITATION == "无引用"


def test_faithfulness_status_is_pending_until_human_agreement_is_reached():
    assert run_eval.faithfulness_status(None, PENDING_HUMAN) == "待定"
    assert run_eval.faithfulness_status(0.85, AGREEMENT_OK) == "未达标"
    assert run_eval.faithfulness_status(0.95, PENDING_HUMAN) == "待定"
    assert run_eval.faithfulness_status(0.95, AGREEMENT_OK) == "达标"


def test_export_human_pool_writes_blank_human_column_and_pending_status(tmp_path):
    pool = [
        JudgedStatement("p1", "前刹车片用 17mm 套筒。", (1,), {1: "17mm 套筒"}, True),
        JudgedStatement("p2", "价格为 1280 元。", (2,), {2: "价格 1280"}, False),
    ]
    out = run_eval.export_human_pool(pool, tmp_path)
    assert out["pool_size"] == 2 and out["sample_size"] == 2
    assert out["status"] == PENDING_HUMAN and out["judged_rows"] == 0 and out["agreement_rate"] is None
    text = (tmp_path / "human_check.csv").read_text(encoding="utf-8-sig")
    assert "17mm 套筒" in text and "支持" in text and "不支持" in text


def test_export_human_check_csv_samples_fifty_when_pool_is_larger(tmp_path):
    pool = [JudgedStatement(f"p{i}", f"陈述 {i}", (1,), {1: "原文"}, True) for i in range(80)]
    summary = export_human_check_csv(pool, tmp_path / "h.csv")
    assert summary.sample_size == 50 and not summary.short


def test_parse_demo_check_reads_pass_counts_and_runs(tmp_path):
    path = tmp_path / "demo.txt"
    path.write_text(
        "检查 2 个 Demo 问题，每个运行 3 次\n\n[通过] demo_1  问题一\n[通过] demo_2  问题二\n全部 2 个问题通过。\n",
        encoding="utf-8",
    )
    parsed = run_eval.parse_demo_check(path)
    assert parsed["passed"] == 2 and parsed["failed"] == 0 and parsed["runs"] == 3
    assert run_eval.parse_demo_check(tmp_path / "missing.txt") is None


def _report(**overrides) -> dict:
    rows = {
        "hit@5": {"key": "hit@5", "n": 20, "value": 0.95},
        "fact_coverage": {"key": "fact_coverage", "n": 20, "value": 0.72},
        "citation_valid": {"key": "citation_valid", "n": 29, "value": 1.0},
    }
    rows.update(overrides.pop("rows", {}))
    report = {
        "run_id": "run-x",
        "overall": list(rows.values()),
        "deterministic_checks": {"price_matches_catalog": {"checked": 9, "failed": [], "unlinked": 3}},
        "human_check": {"status": PENDING_HUMAN},
        "faithfulness": {"metric": {"n": 20, "value": 0.93}},
        "subset": {"by_category": {"pricing": {"small_sample": True}}},
    }
    report.update(overrides)
    return report


def test_acceptance_table_states_pending_when_human_check_is_missing_and_all_else_passes():
    demo = {"passed": 10, "failed": 0, "runs": 3, "file": "demo.txt"}
    dev = {"overall": [{"key": "false_answer_rate", "n": 6, "value": 0.0}]}
    items = run_eval.acceptance_table(_report(), demo_check=demo, dev_report=dev)
    status = {item["id"]: item["status"] for item in items}
    assert status == {1: "达标", 2: "达标", 3: "达标", 4: "达标", 5: "待定", 6: "达标"}
    assert "Hit@5 95.0%" in items[4]["actual"] and "人工一致率：待人工判定" in items[4]["actual"]


def test_acceptance_table_marks_failures_without_adjusting():
    demo = {"passed": 9, "failed": 1, "runs": 3, "file": "demo.txt"}
    dev = {"overall": [{"key": "false_answer_rate", "n": 6, "value": 0.2}]}
    report = _report(
        rows={"hit@5": {"key": "hit@5", "n": 20, "value": 0.70}},
        deterministic_checks={"price_matches_catalog": {"checked": 9, "failed": [{"id": "p015", "items": ["x"]}], "unlinked": 0}},
    )
    items = run_eval.acceptance_table(report, demo_check=demo, dev_report=dev)
    status = {item["id"]: item["status"] for item in items}
    assert status[1] == "未达标"
    assert status[3] == "待定"
    assert status[4] == "未达标"
    assert status[5] == "未达标"


def test_acceptance_table_without_demo_result_file_is_pending():
    items = run_eval.acceptance_table(_report(), demo_check=None, dev_report=None)
    assert items[0]["status"] == "待定" and items[3]["status"] == "待定"
