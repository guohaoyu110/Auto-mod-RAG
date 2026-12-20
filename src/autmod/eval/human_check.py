"""人工抽检：导出陈述供人工判定，读取人工结果并计算与 LLM judge 的一致率（任务 11.7，需求 13.15）。

三步流程，每一步都可以单独调用：

1. ``judged_statements``：把 LLM judge 对一道题的判定整理成待抽检陈述。只收录 judge 调用模型判定过的陈述。
   无引用、引用不在证据集中的陈述由规则直接判为不支持，不是 judge 的判断，因此不进入抽样。
2. ``export_human_check_csv``：用固定种子随机抽取不少于 50 条陈述，写成 UTF-8（带 BOM）的 CSV，便于 Excel 打开。
   人工判定列留空，不写入任何估计值。陈述不足 50 条时全部导出，返回值中的 ``note`` 说明样本数不足。
3. ``check_faithfulness``：读取人工填好的 CSV，忽略空白行，只接受“支持”或“不支持”，计算与 LLM judge 的一致率，
   再与配置项 ``eval.judge_agreement_floor`` 比较。

忠实度状态（``FaithfulnessGate.status``）：

- 待人工判定：抽检表还没有填写，或只填了一部分。此时不给出一致率。
- 忠实度待复核：一致率低于 ``eval.judge_agreement_floor``。
- 一致率达标：一致率不低于 ``eval.judge_agreement_floor``。
"""

from __future__ import annotations

import csv
import io
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from autmod.config import DEFAULT_CONFIG_DIR, PIPELINE_FILE, ConfigError, load_pipeline_config
from autmod.eval.faithfulness import SUPPORTED, FaithfulnessResult

DEFAULT_SAMPLE_SIZE = 50
"""每份报告最少抽检的陈述条数（需求 13.15）。"""

DEFAULT_SEED = 20260101
"""抽样随机种子。同一份陈述列表用同一个种子导出的样本完全相同。"""

UNSUPPORTED = "不支持"
PENDING_HUMAN = "待人工判定"
NEEDS_REVIEW = "忠实度待复核"
AGREEMENT_OK = "一致率达标"

COL_QUESTION = "题目编号"
COL_STATEMENT = "陈述原文"
COL_CITATIONS = "引用编号"
COL_CHUNK_TEXT = "引用的知识块全文"
COL_LLM = "LLM judge 判定"
COL_HUMAN = "人工判定（支持/不支持）"
COL_NOTE = "备注"
COLUMNS = (COL_QUESTION, COL_STATEMENT, COL_CITATIONS, COL_CHUNK_TEXT, COL_LLM, COL_HUMAN, COL_NOTE)

_VALID_LABELS = (SUPPORTED, UNSUPPORTED)


class HumanCheckError(ValueError):
    """抽检表的结构或取值不合法。消息中的行号与 Excel 行号一致，表头为第 1 行。"""


@dataclass(frozen=True)
class JudgedStatement:
    """LLM judge 判定过的一条陈述，连同它引用的知识块全文。"""

    question_id: str
    statement: str
    citations: tuple[int, ...]
    cited_texts: dict[int, str]
    llm_supported: bool


def judged_statements(
    question_id: str, result: FaithfulnessResult, evidence: Mapping[int, str]
) -> list[JudgedStatement]:
    """收录 judge 调用模型判定过的陈述。

    evidence 是证据编号到知识块全文的映射，应与传给 judge_answer 的映射相同。
    """
    out: list[JudgedStatement] = []
    for verdict in result.verdicts:
        if verdict.label:  # 有标签的陈述是规则直接判定的，没有经过模型
            continue
        out.append(
            JudgedStatement(
                question_id=question_id,
                statement=verdict.text,
                citations=verdict.cited,
                cited_texts={n: evidence[n] for n in verdict.cited if n in evidence},
                llm_supported=verdict.supported,
            )
        )
    return out


@dataclass(frozen=True)
class ExportSummary:
    path: Path
    pool_size: int  # 可抽检陈述总数
    sample_size: int  # 实际导出的条数
    min_sample: int  # 要求的最少条数
    seed: int

    @property
    def short(self) -> bool:
        """可抽检陈述少于 min_sample 条。此时全部陈述已导出，报告中应如实写明。"""
        return self.pool_size < self.min_sample

    @property
    def note(self) -> str:
        """写入评测报告的抽样说明。"""
        if self.short:
            return (
                f"人工抽检样本数不足：可抽检陈述共 {self.pool_size} 条，少于要求的 {self.min_sample} 条，"
                f"已全部导出 {self.sample_size} 条。"
            )
        return (
            f"人工抽检：从可抽检陈述 {self.pool_size} 条中，按固定随机种子 {self.seed} "
            f"抽取 {self.sample_size} 条。"
        )


def export_human_check_csv(
    statements: Sequence[JudgedStatement],
    path: Path,
    *,
    min_sample: int = DEFAULT_SAMPLE_SIZE,
    seed: int = DEFAULT_SEED,
) -> ExportSummary:
    """随机抽取陈述并写入人工判定表（需求 13.15）。

    陈述不少于 min_sample 条时抽取 min_sample 条；否则全部导出。抽样结果保持原陈述列表中的顺序。
    """
    pool = list(statements)
    if len(pool) >= min_sample:
        picked = sorted(random.Random(seed).sample(range(len(pool)), min_sample))
    else:
        picked = list(range(len(pool)))

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        for i in picked:
            s = pool[i]
            writer.writerow(
                [
                    s.question_id,
                    s.statement,
                    ", ".join(f"C{n}" for n in s.citations),
                    _format_cited_texts(s.cited_texts),
                    SUPPORTED if s.llm_supported else UNSUPPORTED,
                    "",  # 人工判定，留给人工填写
                    "",  # 备注
                ]
            )
    return ExportSummary(
        path=path,
        pool_size=len(pool),
        sample_size=len(picked),
        min_sample=min_sample,
        seed=seed,
    )


def _format_cited_texts(texts: Mapping[int, str]) -> str:
    return "\n\n".join(f"[C{n}]\n{text}" for n, text in texts.items())


@dataclass(frozen=True)
class CheckRow:
    row: int  # 表格行号，表头为第 1 行
    llm_supported: bool
    human_supported: bool | None  # None 表示尚未填写人工判定


def read_human_check_csv(path: Path) -> list[CheckRow]:
    """读取填好的人工判定表。空白行忽略；人工判定只接受“支持”或“不支持”，其他取值报错并列出行号（需求 13.15）。"""
    text = _decode(path.read_bytes(), path.name)
    records = list(csv.reader(io.StringIO(text, newline="")))
    if not records:
        raise HumanCheckError(f"{path.name} 为空，缺少表头")
    header = [cell.strip() for cell in records[0]]
    for name in (COL_LLM, COL_HUMAN):
        if name not in header:
            raise HumanCheckError(f"{path.name} 缺少列“{name}”")
    llm_col = header.index(COL_LLM)
    human_col = header.index(COL_HUMAN)

    rows: list[CheckRow] = []
    bad_human: list[str] = []
    bad_llm: list[str] = []
    for row_no, record in enumerate(records[1:], start=2):
        cells = [cell.strip() for cell in record]
        if not any(cells):
            continue
        llm_value = _cell(cells, llm_col)
        if llm_value not in _VALID_LABELS:
            bad_llm.append(f"第 {row_no} 行（“{llm_value}”）")
            continue
        human_value = _cell(cells, human_col)
        if human_value == "":
            human: bool | None = None
        elif human_value in _VALID_LABELS:
            human = human_value == SUPPORTED
        else:
            bad_human.append(f"第 {row_no} 行（“{human_value}”）")
            continue
        rows.append(CheckRow(row=row_no, llm_supported=llm_value == SUPPORTED, human_supported=human))

    if bad_human:
        raise HumanCheckError(
            "人工判定只接受“支持”或“不支持”，以下行的取值不合法：" + "、".join(bad_human)
        )
    if bad_llm:
        raise HumanCheckError(
            "LLM judge 判定列的取值不合法，文件可能被改动，不能用于计算一致率：" + "、".join(bad_llm)
        )
    return rows


def _cell(cells: list[str], index: int) -> str:
    return cells[index] if index < len(cells) else ""


def _decode(data: bytes, name: str) -> str:
    """先按 UTF-8（去掉 BOM）解码，失败后按 GB18030 解码。中文 Windows 版 Excel 另存 CSV 时常用 GB18030。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise HumanCheckError(f"{name} 无法按 UTF-8 或 GB18030 解码，请另存为 UTF-8 编码的 CSV")


@dataclass(frozen=True)
class Agreement:
    total: int  # 抽检表中的非空行数
    judged: int  # 已填写人工判定的行数
    agree: int  # 人工判定与 LLM judge 相同的行数

    @property
    def complete(self) -> bool:
        return self.total > 0 and self.judged == self.total

    @property
    def rate(self) -> float | None:
        """一致率。只有全部抽检行都已人工判定时才有值，部分填写时返回 None，不做估计。"""
        return self.agree / self.total if self.complete else None


def agreement(rows: Sequence[CheckRow]) -> Agreement:
    judged = [r for r in rows if r.human_supported is not None]
    return Agreement(
        total=len(rows),
        judged=len(judged),
        agree=sum(1 for r in judged if r.human_supported == r.llm_supported),
    )


@dataclass(frozen=True)
class FaithfulnessGate:
    status: str
    agreement: Agreement
    floor: float | None

    @property
    def rate(self) -> float | None:
        return self.agreement.rate


def faithfulness_gate(result: Agreement, floor: float | None) -> FaithfulnessGate:
    """根据一致率与下限给出忠实度状态（需求 13.15）。

    未全部判定时返回“待人工判定”，不需要下限。全部判定后才需要 floor；未配置时报错。
    """
    if not result.complete:
        return FaithfulnessGate(status=PENDING_HUMAN, agreement=result, floor=floor)
    if floor is None:
        raise ConfigError(
            "eval.judge_agreement_floor 未配置，无法判定一致率是否达标。请在 config/pipeline.yaml 中填写（0 到 1）后再运行。"
        )
    rate = result.agree / result.total
    status = NEEDS_REVIEW if rate < floor else AGREEMENT_OK
    return FaithfulnessGate(status=status, agreement=result, floor=floor)


def check_faithfulness(csv_path: Path, pipeline_path: Path | None = None) -> FaithfulnessGate:
    """读取人工判定表并返回忠实度状态。

    只有全部陈述都已人工判定时才读取 eval.judge_agreement_floor。未完成时不读取配置。
    pipeline_path 默认为项目 config/pipeline.yaml。
    """
    result = agreement(read_human_check_csv(csv_path))
    floor = None
    if result.complete:
        pipeline = load_pipeline_config(pipeline_path or DEFAULT_CONFIG_DIR / PIPELINE_FILE)
        floor = pipeline.eval.judge_agreement_floor
    return faithfulness_gate(result, floor)
