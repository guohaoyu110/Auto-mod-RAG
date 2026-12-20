"""评测结果页的显示测试（任务 13.7、13.9，需求 13.5、14.4）。

用 Streamlit AppTest 运行真实的 src/autmod/ui/app.py，切换到“评测结果”页并检查页面上的显示项：
- 最终报告：只读取 artifacts/eval_reports/20261220-035249-test-final/report.json，
  数字与报告文件一致；页面不出现没有数据的内容（无样本、n=0、报告不存在、退化区间）。
- 报告选择框：只列出结构完整的当前口径报告，不接受自由输入。
- 合成报告：写在 tmp_path 中，覆盖换了数字的当前口径报告、缺少忠实度的报告、没有数据的类别、
  退化区间，以及旧格式报告和没有 report.json 的子目录（它们不应出现在选择框里）。
测试不写入项目目录中的任何文件。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
APP_PATH = PROJECT_ROOT / "src" / "autmod" / "ui" / "app.py"
EVAL_DIR = PROJECT_ROOT / "artifacts" / "eval_reports"
FINAL_RUN = "20261220-035249-test-final"
NO_HUMAN = "没有做人工抽检（尚无人工判定）"
NO_FAITHFULNESS = "本报告没有运行忠实度判定"
# 页面上不应出现的文字：没有样本、样本数为 0、报告不存在、退化的置信区间
BANNED_TEXTS = ("无样本", "n=0", "报告文件不存在", "0.0% 至 0.0%", "100.0% 至 100.0%")
# 不应出现在选择框里的名字：没有 report.json 的子目录、旧格式报告
NOT_LISTED = (
    "review_20261220",
    "verification_20261220",
    "dev_sweep",
    "demo_check",
    "20261219-164739-dev",
    "20261219-165116-test",
)

sys.path.insert(0, str(PROJECT_ROOT / "src"))


def _open_eval_page(report_dir: str) -> AppTest:
    """运行应用，切换到“评测结果”页，选择指定的报告目录名，返回运行后的 AppTest。"""
    at = AppTest.from_file(str(APP_PATH), default_timeout=180)
    at.run()
    at.sidebar.selectbox[0].set_value("评测结果").run()
    _report_select(at).set_value(report_dir).run()
    return at


def _open_eval_page_only() -> AppTest:
    """只切换到“评测结果”页，不选择报告，用来看选择框的默认状态。"""
    at = AppTest.from_file(str(APP_PATH), default_timeout=180)
    at.run()
    at.sidebar.selectbox[0].set_value("评测结果").run()
    return at


def _report_select(at: AppTest) -> Any:
    return next(s for s in at.selectbox if s.label == "选择评测报告")


def _metrics(at: AppTest) -> dict[str, tuple[str, str]]:
    """页面上的 st.metric：标签 -> (数值, 说明)。"""
    return {m.proto.label: (m.value, m.proto.help) for m in at.metric}


def _texts(elements: Any) -> list[str]:
    return [str(e.value) for e in elements]


def _table_lines(at: AppTest) -> list[str]:
    """页面上所有 Markdown 文字按行展开，表格的每一行就是列表中的一项。"""
    return [line for text in _texts(at.markdown) for line in text.splitlines()]


def _page_text(at: AppTest) -> str:
    """页面上的文字：标题、正文、说明、提示、指标卡片、表格和 JSON。"""
    parts: list[str] = []
    for group in (at.title, at.subheader, at.markdown, at.caption, at.info, at.warning, at.error, at.json):
        parts.extend(_texts(group))
    for m in at.metric:
        parts.extend([m.proto.label, str(m.value), m.proto.help])
    return "\n".join(parts)


def _final_report() -> dict[str, Any]:
    return json.loads((EVAL_DIR / FINAL_RUN / "report.json").read_text(encoding="utf-8"))


def _write_report(root: Path, name: str, report: dict[str, Any]) -> None:
    folder = root / "artifacts" / "eval_reports" / name
    folder.mkdir(parents=True)
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


def _metric(key: str, name: str, n: int, value: float, low: float, high: float) -> dict[str, Any]:
    return {
        "key": key,
        "name": name,
        "n": n,
        "value": value,
        "ci_low": low,
        "ci_high": high,
        "small_sample": True,
    }


def _empty_metric(key: str, name: str) -> dict[str, Any]:
    """没有样本的指标：数值为 null，样本数为 0。"""
    return {"key": key, "name": name, "n": 0, "value": None, "ci_low": None, "ci_high": None, "small_sample": True}


def _current_report(run_id: str, *, with_faithfulness: bool) -> dict[str, Any]:
    """与当前口径结构相同的合成报告，数字与最终报告不同。
    其中“未分类”类别没有任何样本，“引用有效率”的区间是退化的（上下界都是 100%）。"""
    report: dict[str, Any] = {
        "run_id": run_id,
        "split": "dev",
        "complete": True,
        "overall": [
            _metric("hit@1", "Hit@1", 10, 0.4, 0.2, 0.6),
            _metric("hit@5", "Hit@5", 10, 0.7, 0.5, 0.9),
            _metric("mrr", "MRR", 10, 0.55, 0.4, 0.7),
            _metric("refusal_rate", "拒答率（负例）", 4, 0.75, 0.5, 1.0),
            _metric("citation_valid", "引用有效率", 10, 1.0, 1.0, 1.0),
        ],
        "by_category": {
            "pricing": [
                _metric("hit@5", "Hit@5", 10, 0.7, 0.5, 0.9),
                _metric("refusal_rate", "拒答率（负例）", 4, 0.75, 0.5, 1.0),
            ],
            "unclassified": [
                _empty_metric("hit@5", "Hit@5"),
                _empty_metric("mrr", "MRR"),
                _empty_metric("fact_coverage", "关键事实覆盖率"),
            ],
        },
        "subset": {
            "split": "dev",
            "split_total": 15,
            "overall": {"questions": 15, "positives": 10, "negatives": 4, "small_sample": True},
            "by_category": {
                "pricing": {"questions": 14, "positives": 10, "negatives": 4, "small_sample": True},
                "unclassified": {"questions": 1, "positives": 0, "negatives": 1, "small_sample": True},
            },
        },
        "attribution": {
            "failed_total": 3,
            "categories": [
                {"category": "检索未召回", "count": 2, "ids": ["q1", "q2"], "secondary_ids": []},
                {"category": "拒答错误", "count": 0, "ids": [], "secondary_ids": ["q3"]},
            ],
        },
        "environment": {
            "index_build_id": "synthetic_build",
            "started_at": "2026-01-01T00:00:00+00:00",
            "chat_model": "chat-x",
            "embedding_model": "embedding-x",
            "embedding_dim": 8,
            "min_relevance": 0.0,
        },
    }
    if with_faithfulness:
        report["faithfulness"] = {
            "metric": _metric("faithfulness", "忠实度（逐题平均）", 8, 0.63, 0.5, 0.75),
            "statements": {"total": 40, "supported": 25, "unsupported": 15, "no_citation": 5},
            "excluded": {"拒答型答案，不计入忠实度": 2},
            "by_category": {
                "pricing": _metric("faithfulness", "忠实度（逐题平均）", 8, 0.63, 0.5, 0.75),
            },
        }
    return report


def _old_report() -> dict[str, Any]:
    """旧格式报告：归因是按类别名的字典，没有 subset。"""
    return {
        "run_id": "20990103-test",
        "split": "test",
        "complete": True,
        "overall": [_metric("hit@5", "Hit@5", 20, 0.9, 0.75, 1.0)],
        "attribution": {"检索未召回": 2},
        "environment": {"index_build_id": "old_build"},
    }


def test_final_report_numbers_match_report_file(monkeypatch):
    """最终报告的数字与 report.json 一致，也与项目报告第 10.2、10.6 节一致。只读取报告。"""
    monkeypatch.chdir(PROJECT_ROOT)
    at = _open_eval_page(FINAL_RUN)
    report = _final_report()

    assert not at.exception
    assert not at.error
    metrics = _metrics(at)
    overall = {m["key"]: m for m in report["overall"]}
    faith = report["faithfulness"]
    assert metrics["总问题数"][0] == str(report["subset"]["overall"]["questions"]) == "29"
    assert metrics["Hit@5"][0] == f"{overall['hit@5']['value'] * 100:.1f}%" == "90.0%"
    assert metrics["MRR"][0] == f"{overall['mrr']['value'] * 100:.1f}%" == "68.1%"
    assert metrics["拒答率（负例）"] == ("100.0%", "n=9，样本偏少")
    assert metrics["忠实度"][0] == f"{faith['metric']['value'] * 100:.1f}%" == "79.8%"
    assert "71.1% 至 88.1%" in metrics["忠实度"][1]
    assert metrics["陈述数"][0] == str(faith["statements"]["total"]) == "91"
    assert metrics["支持数"][0] == str(faith["statements"]["supported"]) == "72"
    assert NO_HUMAN in _texts(at.info)


def test_final_report_page_has_no_empty_displays(monkeypatch):
    """最终报告页面不出现没有数据的文字，未分类行只留有值的单元格。"""
    monkeypatch.chdir(PROJECT_ROOT)
    at = _open_eval_page(FINAL_RUN)

    text = _page_text(at)
    for banned in BANNED_TEXTS:
        assert banned not in text
    markdown = _table_lines(at)
    assert "| 未分类（样本偏少） | 0 / 1 |  |  |  |  | 100.0%（n=1） |" in markdown
    assert "| 拒答率（负例） | 100.0% |  | 9 | 样本偏少 |" in markdown
    assert "| 引用有效率 | 100.0% |  | 29 | 样本偏少 |" in markdown


def test_report_selector_lists_only_complete_reports(monkeypatch):
    """选择框只含结构完整、可以读取的新格式报告；不接受自由输入，不列出不完整的目录。"""
    monkeypatch.chdir(PROJECT_ROOT)
    at = _open_eval_page(FINAL_RUN)
    select = _report_select(at)

    assert FINAL_RUN in select.options
    assert not any(name in select.options for name in NOT_LISTED)
    for name in select.options:
        report = json.loads((EVAL_DIR / name / "report.json").read_text(encoding="utf-8"))
        assert isinstance(report["overall"], list)
        assert isinstance(report["subset"]["overall"], dict)
        assert isinstance(report["attribution"]["categories"], list)
    assert select.proto.accept_new_options is False
    with pytest.raises(ValueError):
        select.set_value("review_20261220").run()


def test_selector_skips_incomplete_old_and_nested_folders(tmp_path, monkeypatch):
    """合成目录：只列出完整的当前口径报告；缺少 report.json 的目录、嵌套报告和旧格式报告都不列出。"""
    _write_report(tmp_path, "20990101-dev", _current_report("20990101-dev", with_faithfulness=True))
    _write_report(tmp_path, "20990103-test", _old_report())
    (tmp_path / "artifacts" / "eval_reports" / "review_20261220").mkdir(parents=True)
    nested = tmp_path / "artifacts" / "eval_reports" / "dev_sweep" / "run_a"
    nested.mkdir(parents=True)
    (nested / "report.json").write_text(
        json.dumps(_current_report("run_a", with_faithfulness=True), ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setenv("EVAL_REPORTS_DIR", str(tmp_path / "artifacts" / "eval_reports"))
    at = _open_eval_page_only()

    assert not at.exception
    assert _report_select(at).options == ["20990101-dev"]
    text = _page_text(at)
    assert "报告文件不存在" not in text
    assert "旧格式" not in text
    assert _metrics(at)["Hit@5"][0] == "70.0%"


def test_no_complete_report_shows_one_warning(tmp_path, monkeypatch):
    """目录里没有完整报告时只显示一条提示，不显示选择框和指标。"""
    _write_report(tmp_path, "20990103-test", _old_report())
    monkeypatch.setenv("EVAL_REPORTS_DIR", str(tmp_path / "artifacts" / "eval_reports"))
    at = _open_eval_page_only()

    assert not at.exception
    assert any("没有可显示的完整评测报告" in text for text in _texts(at.warning))
    assert not any(s.label == "选择评测报告" for s in at.selectbox)
    assert len(at.metric) == 0


def test_synthetic_current_report_shows_its_own_numbers(tmp_path, monkeypatch):
    """数字不同的当前口径报告：页面显示报告里的数字，不显示固定值或 0。"""
    _write_report(tmp_path, "20990101-dev", _current_report("20990101-dev", with_faithfulness=True))
    monkeypatch.setenv("EVAL_REPORTS_DIR", str(tmp_path / "artifacts" / "eval_reports"))
    at = _open_eval_page("20990101-dev")

    assert not at.exception
    metrics = _metrics(at)
    assert metrics["总问题数"][0] == "15"
    assert metrics["Hit@5"][0] == "70.0%"
    assert metrics["MRR"][0] == "55.0%"
    assert metrics["拒答率（负例）"][0] == "75.0%"
    assert metrics["忠实度"][0] == "63.0%"
    assert "50.0% 至 75.0%" in metrics["忠实度"][1]
    assert metrics["陈述数"][0] == "40"
    assert metrics["支持数"][0] == "25"
    assert NO_HUMAN in _texts(at.info)
    assert any("报价规则（样本偏少）" in text for text in _texts(at.markdown))
    assert any("检索未召回：2 题（q1、q2）" in text for text in _texts(at.markdown))


def test_category_without_values_is_hidden_and_empty_cells_are_blank(tmp_path, monkeypatch):
    """某类别没有任何指标值时整行不显示；有部分值的行只显示有值的单元格，空单元格不写文字。"""
    _write_report(tmp_path, "20990101-dev", _current_report("20990101-dev", with_faithfulness=True))
    monkeypatch.setenv("EVAL_REPORTS_DIR", str(tmp_path / "artifacts" / "eval_reports"))
    at = _open_eval_page("20990101-dev")

    markdown = _table_lines(at)
    assert not any(row.startswith("| 未分类") for row in markdown)
    assert "| 报价规则（样本偏少） | 10 / 4 | 70.0%（n=10） |  |  | 63.0%（n=8） | 75.0%（n=4） |" in markdown
    text = _page_text(at)
    for banned in BANNED_TEXTS:
        assert banned not in text


def test_degenerate_interval_is_not_shown(tmp_path, monkeypatch):
    """上下界相同的置信区间不显示，只显示数值和样本量。"""
    _write_report(tmp_path, "20990101-dev", _current_report("20990101-dev", with_faithfulness=True))
    monkeypatch.setenv("EVAL_REPORTS_DIR", str(tmp_path / "artifacts" / "eval_reports"))
    at = _open_eval_page("20990101-dev")

    markdown = _table_lines(at)
    assert "| 引用有效率 | 100.0% |  | 10 | 样本偏少 |" in markdown
    assert "100.0% 至 100.0%" not in _page_text(at)


def test_report_without_faithfulness_shows_no_zero(tmp_path, monkeypatch):
    """没有运行忠实度判定的当前口径报告：忠实度与陈述数不显示，也不显示 0。"""
    _write_report(tmp_path, "20990102-dev", _current_report("20990102-dev", with_faithfulness=False))
    monkeypatch.setenv("EVAL_REPORTS_DIR", str(tmp_path / "artifacts" / "eval_reports"))
    at = _open_eval_page("20990102-dev")

    assert not at.exception
    assert any(NO_FAITHFULNESS in text for text in _texts(at.info))
    metrics = _metrics(at)
    assert "忠实度" not in metrics
    assert "陈述数" not in metrics
    assert metrics["Hit@5"][0] == "70.0%"
