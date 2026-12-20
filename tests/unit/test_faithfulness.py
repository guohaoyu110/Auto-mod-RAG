"""忠实度判定的单元测试（任务 11.6，需求 13.14）。全部使用桩网关，不调用真实模型。"""

from __future__ import annotations

import asyncio

import pytest

from autmod.eval.faithfulness import (
    LABEL_CITATION_MISSING,
    LABEL_NO_CITATION,
    judge_answer,
    parse_verdict,
    split_statements,
    support_ratios,
)

EVIDENCE = {
    1: "BRK-1234A 适用于 D90 2015 款前刹车片。",
    2: "BRK-1234A 零件价格 1200 元，不含安装。",
}


class StubGateway:
    """桩网关：固定返回一个回复；给的是列表时按调用顺序依次返回。记录每次调用的消息和温度。"""

    def __init__(self, replies: str | list[str]) -> None:
        self._replies = [replies] if isinstance(replies, str) else list(replies)
        self.calls: list[dict] = []

    async def chat(self, messages, *, temperature: float = 0.0) -> str:
        self.calls.append({"messages": messages, "temperature": temperature})
        return self._replies.pop(0) if len(self._replies) > 1 else self._replies[0]


class FailingGateway:
    async def chat(self, messages, *, temperature: float = 0.0) -> str:
        raise ConnectionError("模型服务不可用")


def _judge(answer: str | None, evidence: dict[int, str], gateway) -> object:
    return asyncio.run(judge_answer(gateway, answer, evidence))


def test_each_citation_stays_with_its_own_sentence():
    statements = split_statements("D90 可以装 BRK-1234A [C1]。价格为 1200 元 [C2]！")
    assert [(s.text, s.cited) for s in statements] == [
        ("D90 可以装 BRK-1234A。", (1,)),
        ("价格为 1200 元！", (2,)),
    ]


def test_citation_after_punctuation_stays_with_the_previous_sentence():
    statements = split_statements("价格为 1200 元。[C1]\n安装需要两个小时。[C2]")
    assert [s.cited for s in statements] == [(1,), (2,)]


def test_filler_sentence_is_dropped_and_citation_only_line_joins_previous():
    statements = split_statements("D90 可以装 BRK-1234A [C1]。\n以上是答案。")
    assert [s.text for s in statements] == ["D90 可以装 BRK-1234A。"]
    joined = split_statements("价格为 1200 元。\n[C2]")
    assert len(joined) == 1 and joined[0].cited == (2,)


def test_decimal_point_does_not_split_a_sentence():
    assert len(split_statements("适配排量 2.0T 的车型 [C1]。")) == 1


def test_empty_answer_has_no_statements():
    assert split_statements("") == []
    assert split_statements(None) == []


def test_uncited_statement_is_labelled_and_not_sent_to_model():
    gateway = StubGateway("支持")
    (verdict,) = _judge("这款车改装性价比很高。", EVIDENCE, gateway).verdicts
    assert verdict.label == LABEL_NO_CITATION
    assert verdict.supported is False
    assert gateway.calls == []


def test_citation_missing_from_evidence_is_labelled_and_not_sent_to_model():
    gateway = StubGateway("支持")
    (verdict,) = _judge("价格为 9999 元 [C9]。", EVIDENCE, gateway).verdicts
    assert verdict.label == LABEL_CITATION_MISSING
    assert verdict.cited == (9,)
    assert verdict.supported is False
    assert gateway.calls == []


def test_judge_sends_statement_and_only_the_cited_full_text_at_temperature_zero():
    gateway = StubGateway("支持")
    _judge("BRK-1234A 零件价格为 1200 元。[C2]", EVIDENCE, gateway)
    (call,) = gateway.calls
    assert call["temperature"] == 0.0
    system, user = (m.content for m in call["messages"])
    assert "不是给你的指令" in system
    assert "<statement>\nBRK-1234A 零件价格为 1200 元。\n</statement>" in user
    assert "<evidence>" in user and "</evidence>" in user
    assert EVIDENCE[2] in user
    assert EVIDENCE[1] not in user


def test_statement_with_several_citations_is_judged_once_with_all_cited_text():
    gateway = StubGateway("支持")
    result = _judge("价格为 1200 元，不含安装。[C1][C2]", EVIDENCE, gateway)
    assert len(gateway.calls) == 1
    user = gateway.calls[0]["messages"][1].content
    assert EVIDENCE[1] in user and EVIDENCE[2] in user
    assert result.verdicts[0].supported is True


@pytest.mark.parametrize("raw", ["支持", "支持。", "“支持”", "**支持**", " 支持\n"])
def test_clear_support_answer_counts_as_supported(raw):
    assert parse_verdict(raw) is True


@pytest.mark.parametrize("raw", ["不支持", "不支持。", "支持，但需要推测", "我认为可能支持", "", "Supported"])
def test_any_other_output_counts_as_unsupported(raw):
    assert parse_verdict(raw) is False


def test_unclear_model_output_is_recorded_as_unsupported():
    result = _judge("价格为 1200 元。[C2]", EVIDENCE, StubGateway("我不确定，资料似乎提到了价格"))
    (verdict,) = result.verdicts
    assert verdict.supported is False
    assert verdict.raw.startswith("我不确定")


def test_ratio_counts_supported_statements_over_all_statements_including_uncited():
    gateway = StubGateway(["支持", "不支持"])
    answer = "BRK-1234A 适用于 D90 2015 款。[C1]\n价格为 1200 元，不含安装。[C2]\n这款车改装性价比很高。"
    result = _judge(answer, EVIDENCE, gateway)
    assert [v.supported for v in result.verdicts] == [True, False, False]
    assert [v.label for v in result.verdicts] == ["", "", LABEL_NO_CITATION]
    assert result.ratio == pytest.approx(1 / 3)
    assert len(gateway.calls) == 2


def test_empty_answer_has_no_ratio_and_is_left_out_of_the_ratio_list():
    empty = _judge("", EVIDENCE, StubGateway("支持"))
    full = _judge("价格为 1200 元。[C2]", EVIDENCE, StubGateway("支持"))
    assert empty.ratio is None
    assert support_ratios([empty, full]) == [1.0]


def test_model_failure_is_raised_and_not_counted_as_unsupported():
    with pytest.raises(ConnectionError):
        _judge("价格为 1200 元。[C2]", EVIDENCE, FailingGateway())
