"""人工抽检的单元测试（任务 11.7，需求 13.15）。使用合成陈述，不调用真实模型，不需要真人数据。"""

from __future__ import annotations

import asyncio
import csv
import re
from pathlib import Path

import pytest

from autmod.config import DEFAULT_CONFIG_DIR, PIPELINE_FILE, ConfigError
from autmod.eval.faithfulness import SUPPORTED, judge_answer
from autmod.eval.human_check import (
    AGREEMENT_OK,
    COL_CHUNK_TEXT,
    COL_CITATIONS,
    COL_HUMAN,
    COL_LLM,
    COL_NOTE,
    COL_QUESTION,
    COL_STATEMENT,
    COLUMNS,
    NEEDS_REVIEW,
    PENDING_HUMAN,
    CheckRow,
    HumanCheckError,
    JudgedStatement,
    agreement,
    check_faithfulness,
    export_human_check_csv,
    faithfulness_gate,
    judged_statements,
    read_human_check_csv,
)

UNSUPPORTED = "不支持"
_HEADER = ",".join(COLUMNS)
_FLIP = {SUPPORTED: UNSUPPORTED, UNSUPPORTED: SUPPORTED}


def _synthetic(n: int) -> list[JudgedStatement]:
    return [
        JudgedStatement(
            question_id=f"q{i:03d}",
            statement=f"合成陈述 {i} 的内容。",
            citations=(1,),
            cited_texts={1: f"合成知识块 {i} 的全文\n第二行"},
            llm_supported=i % 3 != 0,
        )
        for i in range(n)
    ]


def _read_rows(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.reader(fh))


def _write_text(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8-sig")
    return path


def _fill_human(path: Path, labels: list[str]) -> None:
    """模拟人工填写：按顺序把 labels 写入数据行的人工判定列，空字符串表示留空。"""
    rows = _read_rows(path)
    col = rows[0].index(COL_HUMAN)
    for row, label in zip(rows[1:], labels, strict=True):
        row[col] = label
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows(rows)


def _labels_agreeing(path: Path, agree: int) -> list[str]:
    """前 agree 行与 LLM judge 相同，其余行相反。"""
    rows = _read_rows(path)
    llm_col = rows[0].index(COL_LLM)
    llm = [row[llm_col] for row in rows[1:]]
    return [label if i < agree else _FLIP[label] for i, label in enumerate(llm)]


def _pipeline_with_floor(directory: Path, value: str) -> Path:
    """复制项目真实的 pipeline.yaml，只替换 eval.judge_agreement_floor 的取值。"""
    text = (DEFAULT_CONFIG_DIR / PIPELINE_FILE).read_text(encoding="utf-8")
    replaced, count = re.subn(r"judge_agreement_floor:[^\n]*", f"judge_agreement_floor: {value}", text)
    assert count == 1
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / PIPELINE_FILE
    path.write_text(replaced, encoding="utf-8")
    return path


class _StubGateway:
    """桩网关：固定返回同一个回复，并记录调用次数。"""

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls = 0

    async def chat(self, messages, *, temperature: float = 0.0) -> str:
        self.calls += 1
        return self.reply


# ---- 陈述收集 ---------------------------------------------------------------


def test_only_statements_judged_by_the_model_are_collected():
    evidence = {1: "BRK-1234A 适用于 D90 2015 款。", 2: "价格 1200 元。"}
    answer = (
        "D90 可以装 BRK-1234A [C1]。\n"
        "价格为 1200 元 [C2]。\n"
        "这款车改装性价比很高。\n"
        "价格为 9999 元 [C9]。"
    )
    gateway = _StubGateway("支持")
    result = asyncio.run(judge_answer(gateway, answer, evidence))

    items = judged_statements("q001", result, evidence)

    assert [i.statement for i in items] == ["D90 可以装 BRK-1234A。", "价格为 1200 元。"]
    assert items[1].cited_texts == {2: evidence[2]}
    assert all(i.llm_supported for i in items)
    assert gateway.calls == 2  # 只有两条有效引用的陈述调用了模型


# ---- 抽样与导出 -----------------------------------------------------------


def test_export_draws_exactly_fifty_statements_from_a_larger_pool(tmp_path):
    summary = export_human_check_csv(_synthetic(120), tmp_path / "human_check.csv")

    rows = _read_rows(summary.path)
    assert rows[0] == list(COLUMNS)
    assert len(rows) - 1 == 50
    assert summary.sample_size == 50
    assert not summary.short


def test_export_is_utf8_with_bom_so_excel_reads_chinese(tmp_path):
    summary = export_human_check_csv(_synthetic(3), tmp_path / "human_check.csv")

    assert summary.path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_short_pool_exports_every_statement_and_the_note_says_so(tmp_path):
    summary = export_human_check_csv(_synthetic(12), tmp_path / "human_check.csv")

    assert summary.short
    assert summary.sample_size == 12
    assert len(_read_rows(summary.path)) - 1 == 12
    assert "样本数不足" in summary.note
    assert "12" in summary.note and "50" in summary.note


def test_empty_pool_writes_header_only(tmp_path):
    summary = export_human_check_csv([], tmp_path / "human_check.csv")

    assert summary.short and summary.sample_size == 0
    assert _read_rows(summary.path) == [list(COLUMNS)]


def test_same_seed_reproduces_the_sample_and_another_seed_changes_it(tmp_path):
    pool = _synthetic(120)
    first = export_human_check_csv(pool, tmp_path / "a.csv")
    again = export_human_check_csv(pool, tmp_path / "b.csv")
    other = export_human_check_csv(pool, tmp_path / "c.csv", seed=1)

    assert first.path.read_bytes() == again.path.read_bytes()
    assert first.path.read_bytes() != other.path.read_bytes()


def test_each_row_has_llm_label_cited_text_and_blank_human_and_note_columns(tmp_path):
    pool = [
        JudgedStatement(
            question_id="q001",
            statement="价格为 1200 元。",
            citations=(1, 2),
            cited_texts={1: "知识块一", 2: "知识块二\n第二行"},
            llm_supported=False,
        )
    ]
    summary = export_human_check_csv(pool, tmp_path / "human_check.csv")

    header, row = _read_rows(summary.path)
    record = dict(zip(header, row, strict=True))
    assert record[COL_QUESTION] == "q001"
    assert record[COL_STATEMENT] == "价格为 1200 元。"
    assert record[COL_CITATIONS] == "C1, C2"
    assert record[COL_CHUNK_TEXT] == "[C1]\n知识块一\n\n[C2]\n知识块二\n第二行"
    assert record[COL_LLM] == UNSUPPORTED
    assert record[COL_HUMAN] == ""
    assert record[COL_NOTE] == ""


# ---- 读取与一致率 -----------------------------------------------------------


def test_blank_rows_are_ignored_and_row_numbers_match_excel(tmp_path):
    path = _write_text(
        tmp_path / "filled.csv",
        "\n".join(
            [
                _HEADER,
                "q1,陈述一,C1,,支持, 支持 ,",
                ",,,,,,",
                "",
                "q2,陈述二,C1,,不支持,支持,",
                "q3,陈述三,C1,,支持,支持,",
            ]
        )
        + "\n",
    )

    rows = read_human_check_csv(path)

    assert [r.row for r in rows] == [2, 5, 6]
    assert [r.human_supported for r in rows] == [True, True, True]


def test_agreement_rate_is_computed_against_llm_judge(tmp_path):
    path = _write_text(
        tmp_path / "filled.csv",
        "\n".join(
            [
                _HEADER,
                "q1,陈述一,C1,,支持,支持,",
                "q2,陈述二,C1,,不支持,支持,",
                "q3,陈述三,C1,,支持,支持,",
            ]
        )
        + "\n",
    )

    result = agreement(read_human_check_csv(path))

    assert (result.total, result.judged, result.agree) == (3, 3, 2)
    assert result.rate == pytest.approx(2 / 3)


def test_invalid_human_values_are_reported_with_row_numbers(tmp_path):
    path = _write_text(
        tmp_path / "bad.csv",
        "\n".join(
            [
                _HEADER,
                "q1,陈述一,C1,,支持,是,",
                "q2,陈述二,C1,,支持,支持,",
                "q3,陈述三,C1,,不支持,部分支持,",
            ]
        )
        + "\n",
    )

    with pytest.raises(HumanCheckError) as excinfo:
        read_human_check_csv(path)

    message = str(excinfo.value)
    assert "第 2 行" in message and "第 4 行" in message
    assert "第 3 行" not in message


def test_missing_human_column_is_rejected(tmp_path):
    path = _write_text(tmp_path / "no_human.csv", "题目编号,陈述原文,LLM judge 判定\nq1,陈述,支持\n")

    with pytest.raises(HumanCheckError, match="人工判定"):
        read_human_check_csv(path)


def test_sheet_saved_by_excel_in_gb18030_is_read(tmp_path):
    path = tmp_path / "gbk.csv"
    path.write_bytes((_HEADER + "\nq1,这是一条陈述,C1,,支持,支持,\n").encode("gb18030"))

    assert [r.human_supported for r in read_human_check_csv(path)] == [True]


# ---- 门槛与状态 -------------------------------------------------------------


def test_rate_below_floor_is_marked_for_review():
    rows = [CheckRow(i, True, True) for i in range(2, 6)] + [CheckRow(6, True, False)]

    gate = faithfulness_gate(agreement(rows), floor=0.9)

    assert gate.status == NEEDS_REVIEW
    assert gate.rate == pytest.approx(0.8)


def test_rate_equal_to_floor_is_not_marked_for_review():
    rows = [CheckRow(i, True, True) for i in range(2, 6)] + [CheckRow(6, True, False)]

    assert faithfulness_gate(agreement(rows), floor=0.8).status == AGREEMENT_OK


def test_unfilled_sheet_is_pending_and_gives_no_estimate(tmp_path):
    summary = export_human_check_csv(_synthetic(60), tmp_path / "human_check.csv")

    gate = check_faithfulness(summary.path, pipeline_path=_pipeline_with_floor(tmp_path / "cfg", "null"))

    assert gate.status == PENDING_HUMAN
    assert gate.rate is None
    assert (gate.agreement.judged, gate.agreement.total) == (0, 50)


def test_partly_filled_sheet_is_still_pending_without_reading_the_floor(tmp_path):
    summary = export_human_check_csv(_synthetic(60), tmp_path / "human_check.csv")
    _fill_human(summary.path, [SUPPORTED] * 10 + [""] * 40)

    gate = check_faithfulness(summary.path, pipeline_path=tmp_path / "missing.yaml")

    assert gate.status == PENDING_HUMAN
    assert gate.rate is None
    assert (gate.agreement.judged, gate.agreement.total) == (10, 50)


def test_complete_sheet_reads_floor_from_config_file(tmp_path):
    summary = export_human_check_csv(_synthetic(50), tmp_path / "human_check.csv")
    _fill_human(summary.path, _labels_agreeing(summary.path, agree=40))  # 一致率 0.8

    strict = _pipeline_with_floor(tmp_path / "strict", "0.9")
    lenient = _pipeline_with_floor(tmp_path / "lenient", "0.7")

    assert check_faithfulness(summary.path, strict).status == NEEDS_REVIEW
    assert check_faithfulness(summary.path, lenient).status == AGREEMENT_OK


def test_complete_sheet_without_configured_floor_raises(tmp_path):
    summary = export_human_check_csv(_synthetic(50), tmp_path / "human_check.csv")
    _fill_human(summary.path, _labels_agreeing(summary.path, agree=50))

    with pytest.raises(ConfigError, match="eval.judge_agreement_floor"):
        check_faithfulness(summary.path, pipeline_path=_pipeline_with_floor(tmp_path / "cfg", "null"))
