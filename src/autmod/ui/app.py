"""Streamlit application for Auto-Mod Knowledge QA system.

Provides pages for:
- Q&A Interface: Input question, display answer, trace evidence, view tracking record
- Corpus Browse: View ingested documents, document status, parsing result preview
- Index Status: Display index build version, model info, chunk count
- Config Management: Simple configuration interface for tuning retrieval parameters
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# Streamlit Community Cloud 只安装 requirements.txt，不执行 pip install -e，所以必须在导入 autmod 之前
# 把 src 加入导入路径。app.py 位于 src/autmod/ui/，src 是它所在目录的上两级（scripts/ 中也是这样做的）。
SRC_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = SRC_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import streamlit as st  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
from plotly.subplots import make_subplots  # noqa: E402

from autmod.config import AppConfig, load_config  # noqa: E402
from autmod.corpus_manifest import load_manifest  # noqa: E402
from autmod.ingest.index_build import IndexBuild  # noqa: E402
from autmod.envfile import load_env_file  # noqa: E402
from autmod.query.rag import QAEngine, QAResult, build_engine  # noqa: E402
from autmod.ui.deploy import (  # noqa: E402
    copy_secrets_to_env,
    missing_api_key_names,
    missing_key_message,
    resolve_repo_paths,
)

# 仓库内的数据路径都以仓库根为基准，不依赖启动时的工作目录。
INDEX_BUILD_DIR = REPO_ROOT / "artifacts" / "index_builds" / "latest"
# 环境变量 EVAL_REPORTS_DIR 只供测试指向合成报告目录；线上不设置，使用仓库里的报告。
EVAL_REPORTS_DIR = Path(os.environ.get("EVAL_REPORTS_DIR") or REPO_ROOT / "artifacts" / "eval_reports")

# Streamlit 不经过 cli.py，需要自己加载 .env（环境里已有的变量不会被覆盖）
load_env_file()
# Streamlit Community Cloud 的密钥写在 Secrets 里。这里写入环境变量，供 config/models.yaml 的 ${VAR} 占位符读取。
# 只写入缺失的变量，不打印值。本地没有 secrets.toml 时静默跳过。
copy_secrets_to_env(st.secrets)

# Page configuration
st.set_page_config(
    page_title="Auto-Mod Knowledge QA",
    page_icon="🚗",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Global state for caching
if "config" not in st.session_state:
    st.session_state.config = None
if "index_build" not in st.session_state:
    st.session_state.index_build = None
if "manifest" not in st.session_state:
    st.session_state.manifest = None


def load_data():
    """Load configuration, index build, and corpus manifest."""
    try:
        # Load config
        st.session_state.config = load_config()
        
        # Load manifest
        st.session_state.manifest = load_manifest()
        
        # Load index build
        index_dir = INDEX_BUILD_DIR
        if index_dir.exists():
            st.session_state.index_build = IndexBuild.load(index_dir)
        
        return True
    except Exception as e:
        st.error(f"Error loading data: {str(e)}")
        return False




def format_years(years: tuple[dict[str, Any], ...]) -> str:
    """Format year ranges for display."""
    if not years:
        return "未说明"
    result = []
    for yr in years:
        start = yr.get("start")
        end = yr.get("end")
        if start and end:
            result.append(f"{start}-{end}款")
        elif start:
            result.append(f"{start}年起")
        elif end:
            result.append(f"截止{end}")
    return "，".join(result) if result else "未说明"


def format_configurations(configs: tuple[str, ...]) -> str:
    """Format configurations for display."""
    if not configs:
        return "未说明"
    return "，".join(configs)


@st.cache_resource(show_spinner="正在建立检索（首次约需几秒）...")
def get_engine(build_id: str, _index_build: Any, _config: Any) -> QAEngine:
    """按索引构建版本缓存问答引擎。重新入库后 build_id 变化，会自动重建。"""
    return build_engine(_index_build, resolve_repo_paths(_config, REPO_ROOT))


def _api_keys_ready(config: AppConfig) -> bool:
    """接口密钥都已配置时返回 True。缺少时在页面上提示变量名，且不调用任何模型。"""
    missing = missing_api_key_names(config)
    if missing:
        st.error(missing_key_message(missing))
        return False
    return True


def ask_question(question: str) -> QAResult | None:
    """用当前索引回答问题。索引、配置或密钥不可用时在页面上提示并返回 None。"""
    index_build, config = st.session_state.index_build, st.session_state.config
    if index_build is None or config is None:
        st.error("索引或配置未加载，请点击侧边栏的“刷新数据”。")
        return None
    if not _api_keys_ready(config):
        return None
    try:
        engine = get_engine(index_build.build_id, index_build, config)
    except Exception as exc:
        st.error(f"检索初始化失败：{type(exc).__name__}: {exc}")
        return None
    return engine.ask(question)


def _render_evidence(e: Any) -> None:
    with st.container(border=True):
        st.markdown(f"**[C{e.cid}]** `{e.source_name}`")
        # 约 80% 的知识块没有章节信息，没有时不显示这一项，避免每张卡都出现“无章节信息”
        section = " > ".join(e.heading_path)
        parts = [f"章节：{section}"] if section else []
        parts += [
            f"向量相似度 {e.vector_score:.3f}",
            f"关键词得分 {e.bm25_score:.2f}",
            f"融合分 {e.fused_score:.4f}",
        ]
        st.caption("　|　".join(parts))
        st.text(e.text if len(e.text) <= 800 else e.text[:800] + "…")


def _ask_with_option(question: str, option: str) -> None:
    """追问按钮：把选项补在原问题后面，写回输入框并标记为待提交。"""
    full = f"{question} {option}"
    st.session_state.qa_question = full
    st.session_state.pending_question = full


def render_qa_result(result: QAResult) -> None:
    """先显示答案，再显示前 3 条引用。不在 expander 内部再开 expander，因为 Streamlit 不允许嵌套。"""
    st.markdown("### 答案")
    if result.status in ("needs_clarification", "sku_ambiguous"):
        # 追问和候选选择：不是错误。选项做成按钮，点击后把选项补进原问题再问一次
        st.info(result.answer or "")
        if result.options:
            cols = st.columns(min(len(result.options), 4))
            for i, option in enumerate(result.options):
                cols[i % len(cols)].button(
                    option,
                    key=f"opt_{result.trace_id}_{i}",
                    on_click=_ask_with_option,
                    args=(result.question, option),
                )
        st.caption(f"追踪 ID：{result.trace_id}")
        st.json(result.trace(), expanded=False)
        return
    if result.status in ("sku_not_found", "no_reliable_answer"):
        st.warning(result.answer or "")
        st.caption(f"追踪 ID：{result.trace_id}")
        st.json(result.trace(), expanded=False)
        return
    if result.status in ("ok", "partially_verified"):
        st.markdown(result.answer or "")
        if result.status == "partially_verified":
            st.warning(
                "部分引用无法核实：答案里有指向证据集之外的出处编号，已删除（"
                + "、".join(f"[C{n}]" for n in result.deleted_citations)
                + "）。请对照下方原文核对。"
            )
    elif result.status == "retrieval_failed":
        st.error(f"无法检索：{result.error}")
    else:
        st.error(f"模型没有生成答案：{result.error}")
        st.caption("下方是检索到的原始证据。它们没有经过模型整理，不是答案。")

    if result.evidence:
        st.markdown("### 引用来源（前 3 条）")
        for e in result.evidence[:3]:
            _render_evidence(e)
        extras = [e for e in result.evidence[3:] if e.cid in result.cited]
        if extras:
            st.markdown("##### 答案中引用的其他证据")
            for e in extras:
                _render_evidence(e)
    elif result.status in ("ok", "partially_verified"):
        st.info("没有检索到任何证据。")

    if result.rewrite_error:
        st.caption(f"提示：问题改写失败，已只用原问题做关键词检索（{result.rewrite_error}）")
    st.caption(f"追踪 ID：{result.trace_id}　|　用时 {result.elapsed_s:.1f} 秒")
    st.json(result.trace(), expanded=False)


# ---- 评测结果页（任务 13.7、13.9，需求 13.5、14.4）----
# 只读取当前口径的 report.json 字段，字段来源见 scripts/run_eval.py 的 build_report。
# 报告里没有的字段、没有样本的指标和单元格、退化的置信区间都不显示。
EVAL_CATEGORY_LABELS = {
    "vehicle_compatibility": "车型适配",
    "sku_query": "SKU 查询",
    "pricing": "报价规则",
    "installation": "安装指导",
    "troubleshooting": "故障排查",
    "unclassified": "未分类",
}
NO_HUMAN_CHECK_MESSAGE = "没有做人工抽检（尚无人工判定）"
NO_FAITHFULNESS_MESSAGE = "本报告没有运行忠实度判定（LLM judge），不显示忠实度。"
EVAL_SEP = "　|　"


def is_current_eval_report(report: Any) -> bool:
    """当前口径的报告有 subset（含 overall 摘要）、列表形式的 overall，以及列表形式的归因 categories。"""
    if not isinstance(report, dict):
        return False
    subset = report.get("subset")
    attribution = report.get("attribution")
    return (
        isinstance(report.get("overall"), list)
        and isinstance(subset, dict)
        and isinstance(subset.get("overall"), dict)
        and isinstance(attribution, dict)
        and isinstance(attribution.get("categories"), list)
    )


def list_eval_reports(eval_dir: Path) -> dict[str, dict[str, Any]]:
    """可供选择的报告，返回 {目录名: report}。只含有 report.json、能读取且结构是当前口径的目录。
    dev_sweep、verification_* 这类子目录，旧格式报告和读取失败的报告都不列入。"""
    reports: dict[str, dict[str, Any]] = {}
    if not eval_dir.is_dir():
        return reports
    for folder in sorted(eval_dir.iterdir()):
        path = folder / "report.json"
        if not folder.is_dir() or not path.is_file():
            continue
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if is_current_eval_report(report):
            reports[folder.name] = report
    return reports


def find_metric(metrics: Any, key: str) -> dict[str, Any] | None:
    """在指标列表中按 key 查找一项，找不到时返回 None。"""
    if not isinstance(metrics, list):
        return None
    return next((m for m in metrics if m.get("key") == key), None)


def _show(label: str, value: Any, suffix: str = "") -> str | None:
    """报告里有这一项时返回“标签 值”文字，没有时返回 None（拼接时跳过）。"""
    if value is None:
        return None
    return f"{label} {value}{suffix}" if label else f"{value}{suffix}"


def _join(items: list[str | None], sep: str = EVAL_SEP) -> str:
    """把有内容的片段用分隔符连起来，None 和空字符串跳过。"""
    return sep.join(item for item in items if item)


def has_data(metric: Any) -> bool:
    """指标有数值且样本数大于 0 才算有数据。"""
    return isinstance(metric, dict) and metric.get("value") is not None and bool(metric.get("n"))


def fmt_rate(value: float) -> str:
    """0 到 1 的比例显示为一位小数的百分数，与项目报告第 10 节一致。"""
    return f"{value * 100:.1f}%"


def has_interval(metric: dict[str, Any]) -> bool:
    """置信区间的上下界都有，且显示出来两端不相同才算有效。上下界相同（如 0.0% 至 0.0%）时不显示。"""
    low, high = metric.get("ci_low"), metric.get("ci_high")
    return low is not None and high is not None and fmt_rate(low) != fmt_rate(high)


def interval_text(metric: dict[str, Any]) -> str:
    """95% 置信区间，例如“71.1% 至 88.1%”。没有有效区间时返回空字符串。"""
    if not has_interval(metric):
        return ""
    return f"{fmt_rate(metric['ci_low'])} 至 {fmt_rate(metric['ci_high'])}"


def metric_help(metric: dict[str, Any]) -> str:
    """指标说明：有效的区间、样本量；样本少时加“样本偏少”标记。"""
    return _join(
        [
            f"95% 区间 {interval_text(metric)}" if has_interval(metric) else None,
            f"n={metric['n']}" if metric.get("n") is not None else None,
            "样本偏少" if metric.get("small_sample") else None,
        ],
        sep="，",
    )


def metric_card(column: Any, label: str, metric: dict[str, Any] | None) -> None:
    """显示一个指标卡片。没有数据的指标不显示。"""
    if has_data(metric):
        column.metric(label, fmt_rate(metric["value"]), help=metric_help(metric))


def plain_metric(column: Any, label: str, value: Any, help_text: str | None = None) -> None:
    """显示一个计数。报告里没有这一项时不显示。"""
    if value is not None:
        column.metric(label, value, help=help_text)


def cell_text(metric: Any) -> str:
    """表格单元格：数值加样本量，例如“100.0%（n=4）”。没有数据时留空。"""
    if not has_data(metric):
        return ""
    return f"{fmt_rate(metric['value'])}（n={metric['n']}）"


def render_overall_table(overall: list[dict[str, Any]]) -> None:
    """总体指标表。没有数据的行不显示；没有有效区间的单元格留空。"""
    lines = ["| 指标 | 数值 | 95% 区间 | n | 样本 |", "| --- | --- | --- | --- | --- |"]
    for m in overall:
        if not has_data(m):
            continue
        flag = "样本偏少" if m.get("small_sample") else ""
        lines.append(
            f"| {m.get('name', m.get('key'))} | {fmt_rate(m['value'])} | "
            f"{interval_text(m)} | {m['n']} | {flag} |"
        )
    st.markdown("\n".join(lines))


def render_faithfulness(report: dict[str, Any]) -> None:
    faith = report.get("faithfulness")
    if not isinstance(faith, dict):
        st.info(NO_FAITHFULNESS_MESSAGE)
        return
    metric = faith.get("metric")
    statements = faith.get("statements") or {}
    col1, col2, col3, col4 = st.columns(4)
    metric_card(col1, "忠实度", metric)
    plain_metric(col2, "陈述数", statements.get("total"))
    plain_metric(col3, "支持数", statements.get("supported"))
    plain_metric(
        col4,
        "不支持数",
        statements.get("unsupported"),
        _show("其中没有引用编号", statements.get("no_citation"), " 条"),
    )
    excluded = faith.get("excluded") or {}
    not_counted = "；".join(f"{name}（{count} 题）" for name, count in excluded.items() if count)
    caption = "忠实度按题逐题平均"
    if has_data(metric):
        caption += f"，已判定 {metric['n']} 题"
    caption += "。"
    if not_counted:
        caption += f"未计入：{not_counted}。"
    st.caption(caption)


def render_human_check(report: dict[str, Any]) -> None:
    human = report.get("human_check")
    if not isinstance(human, dict):
        st.info(NO_HUMAN_CHECK_MESSAGE)
        return
    file, total, pool, seed = (human.get(k) for k in ("file", "total_rows", "pool_size", "seed"))
    if None not in (file, total, pool, seed):
        st.caption(f"抽检表 {file}：{total} 条，从 {pool} 条可抽检陈述中按固定种子 {seed} 抽取。")
    if human.get("agreement_rate") is None:
        st.info(NO_HUMAN_CHECK_MESSAGE)
    else:
        st.metric(
            "人工一致率",
            fmt_rate(human["agreement_rate"]),
            help=_show("状态", human.get("status")),
        )


def category_rows(report: dict[str, Any]) -> list[str]:
    """按类别表的数据行。没有任何指标值的类别整行不显示；有部分值的行只填有值的单元格。"""
    by_category = report.get("by_category") or {}
    subset_cats = report["subset"].get("by_category") or {}
    faith_cats = (report.get("faithfulness") or {}).get("by_category") or {}
    order = list(EVAL_CATEGORY_LABELS)
    rows = []
    for cat in sorted(by_category, key=lambda c: order.index(c) if c in order else len(order)):
        info = subset_cats.get(cat) or {}
        metrics = by_category[cat] or []
        cells = [cell_text(find_metric(metrics, key)) for key in ("hit@5", "mrr", "fact_coverage")]
        cells.append(cell_text(faith_cats.get(cat)))
        cells.append(cell_text(find_metric(metrics, "refusal_rate")))
        if not any(cells):
            continue
        label = EVAL_CATEGORY_LABELS.get(cat, cat)
        if info.get("small_sample"):
            label += "（样本偏少）"
        positives, negatives = info.get("positives"), info.get("negatives")
        counts = f"{positives} / {negatives}" if None not in (positives, negatives) else ""
        rows.append("| " + " | ".join([label, counts, *cells]) + " |")
    return rows


def render_by_category(report: dict[str, Any]) -> None:
    rows = category_rows(report)
    if not rows:
        return
    st.subheader("📈 按类别指标")
    lines = [
        "| 类别 | 题数（正例 / 负例） | Hit@5 | MRR | 关键事实覆盖率 | 忠实度 | 拒答率（负例） |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        *rows,
    ]
    st.markdown("\n".join(lines))


def render_attribution(report: dict[str, Any]) -> None:
    attribution = report["attribution"]
    lines = []
    if attribution.get("failed_total") is not None:
        lines.append(f"未通过 {attribution['failed_total']} 题。")
    for item in attribution.get("categories", []):
        count = item.get("count") or 0
        ids = item.get("ids") or []
        secondary = item.get("secondary_ids") or []
        if (not count and not secondary) or item.get("category") is None:
            continue
        parts = []
        if count:
            parts.append(f"{count} 题" + (f"（{'、'.join(ids)}）" if ids else ""))
        if secondary:
            parts.append(f"次要类别 {len(secondary)} 题（{'、'.join(secondary)}）")
        lines.append(f"- {item['category']}：" + "；".join(parts))
    if not lines:
        return
    st.subheader("⚠️ 未通过题目的归因")
    for line in lines:
        st.markdown(line)


def render_eval_report(report: dict[str, Any]) -> None:
    """按当前口径显示一份报告。每个数字都来自报告字段。"""
    subset_overall = report["subset"].get("overall") or {}
    env = report.get("environment") or {}
    effective = (report.get("config") or {}).get("effective") or {}
    chunking = effective.get("chunking") or {}
    retrieval = effective.get("retrieval") or {}
    split = report.get("split")
    split_names = {"test": "测试集", "dev": "开发集"}
    st.caption(
        _join(
            [
                _show("运行编号", report.get("run_id")),
                split_names.get(split, split),
                _show("索引构建版本", env.get("index_build_id")),
                _show("运行时间", env.get("started_at")),
            ]
        )
    )
    dim = env.get("embedding_dim")
    chunk_text = _join(
        [
            _show("目标", chunking.get("target_chars"), " 字"),
            _show("重叠", chunking.get("overlap_chars"), " 字"),
            _show("表格每组", chunking.get("table_rows_per_chunk"), " 行"),
        ],
        sep="，",
    )
    st.caption(
        _join(
            [
                _show("对话模型", env.get("chat_model")),
                _show("向量模型", env.get("embedding_model"), f"（{dim} 维）" if dim is not None else ""),
                f"切块：{chunk_text}" if chunk_text else None,
                _show("rrf_k", retrieval.get("rrf_k")),
                _show("min_relevance", env.get("min_relevance")),
            ]
        )
    )

    overall = report["overall"]
    st.subheader("📊 评测摘要")
    col1, col2, col3, col4 = st.columns(4)
    plain_metric(
        col1,
        "总问题数",
        subset_overall.get("questions"),
        _join(
            [
                _show("正例", subset_overall.get("positives")),
                _show("负例", subset_overall.get("negatives")),
            ],
            sep="，",
        ),
    )
    metric_card(col2, "Hit@5", find_metric(overall, "hit@5"))
    metric_card(col3, "MRR", find_metric(overall, "mrr"))
    metric_card(col4, "拒答率（负例）", find_metric(overall, "refusal_rate"))

    st.subheader("📈 总体指标")
    render_overall_table(overall)

    st.subheader("📝 忠实度")
    render_faithfulness(report)

    st.subheader("👥 人工抽检")
    render_human_check(report)

    render_by_category(report)
    render_attribution(report)

    with st.expander("📄 详细报告信息"):
        st.json(report)


# Sidebar navigation
page = st.sidebar.selectbox(
    "选择页面",
    ["问答界面", "语料浏览", "索引状态", "配置管理", "Demo 模式", "评测结果"],
    index=0,
)

st.sidebar.markdown("---")
st.sidebar.info(
    "Auto-Mod Knowledge QA System v0.1.0\n"
    "A RAG-based knowledge Q&A system for automotive modification parts."
)

# Load data on first visit or manual refresh
if st.session_state.get("initialized") is None:
    load_data()
    st.session_state["initialized"] = True
if st.sidebar.button("🔄 刷新数据", use_container_width=True):
    get_engine.clear()
    load_data()
    st.rerun()

# Demo questions for sales demonstration
# 每个问题都对照语料原文核对过，并在真实系统上重复运行确认答案稳定、不是“没有找到”。
# 问法里尽量带文档里的原词（料号、banjo、knuckles 等），这样关键词检索能直接命中短段落。
# 修改或新增问题后，先运行 scripts/check_demo_questions.py 确认全部通过。
# source 是该问题应当引用到的文档前缀，供检查脚本核对。
DEMO_QUESTIONS = [
    {
        "id": "demo_1",
        "question": "JT Outfitters 前盘刹改装套件适用于哪些车型和年份？",
        "category": "vehicle_compatibility",
        "description": "车型适配：套件适用车型与年份",
        "source": "fj_004",
    },
    {
        "id": "demo_2",
        "question": "Dobinsons 后减震器适配哪些年款的 FJ40？多少钱？",
        "category": "vehicle_compatibility",
        "description": "车型适配：减震器年款与价格",
        "source": "fj_056",
    },
    {
        "id": "demo_3",
        "question": "零件号 080-60A 是什么零件？适配哪些年份，多少钱？",
        "category": "sku_query",
        "description": "SKU 查询：料号、年份、价格",
        "source": "fj_066",
    },
    {
        "id": "demo_4",
        "question": "080-06A 前桥轮毂法兰盘多少钱？适配哪些年份？",
        "category": "sku_query",
        "description": "SKU 查询：法兰盘价格与年份",
        "source": "fj_063",
    },
    {
        "id": "demo_5",
        "question": "080-06A 和 080-06B 两种轮毂法兰盘的价格和适配年份有什么区别？",
        "category": "pricing",
        "description": "报价规则：相近料号的价格与年份对比",
        "source": "fj_063",
    },
    {
        "id": "demo_6",
        "question": "168-09A、168-09B、168-09C 三种 FJ40 油箱分别适配哪些年份？",
        "category": "pricing",
        "description": "报价规则：同系列料号按年份区分",
        "source": "fj_065",
    },
    {
        "id": "demo_7",
        "question": "安装前盘刹卡钳时有哪些要点？刹车软管的 banjo 螺栓和压接垫圈怎么装？",
        "category": "installation",
        "description": "安装指导：卡钳与软管",
        "source": "fj_004",
    },
    {
        "id": "demo_8",
        "question": "JT 前盘刹套件装好后，液压系统和主缸有什么要求？",
        "category": "installation",
        "description": "安装指导：液压系统要求",
        "source": "fj_004",
    },
    {
        "id": "demo_9",
        "question": "FJ60 前桥 knuckles 漏出油泥是什么原因？修一次大概多少钱？",
        "category": "troubleshooting",
        "description": "故障排查：前桥漏脂与维修费用",
        "source": "fj_071",
    },
    {
        "id": "demo_10",
        "question": "FJ60 出现方向盘剧烈抖动（death wobble）应该怎么处理？",
        "category": "troubleshooting",
        "description": "故障排查：转向抖动处理",
        "source": "fj_071",
    },
]

# 问答页的“示例问题”和输入框提示只能取自 DEMO_QUESTIONS：这些问题都由
# scripts/check_demo_questions.py 验证过能得到有出处的答案。不要在页面里另写问题。
# 每个类别取一个。
EXAMPLE_QUESTION_IDS = ("demo_1", "demo_3", "demo_6", "demo_7", "demo_10")
EXAMPLE_QUESTIONS = [q for q in DEMO_QUESTIONS if q["id"] in EXAMPLE_QUESTION_IDS]
assert len(EXAMPLE_QUESTIONS) == len(EXAMPLE_QUESTION_IDS), "EXAMPLE_QUESTION_IDS 里有不在 DEMO_QUESTIONS 中的 id"

# Page 1: Q&A Interface
if page == "问答界面":
    st.title("💬 问答界面")
    st.markdown("输入您的问题，系统将基于知识库为您提供答案和证据来源。")
    
    if not st.session_state.index_build:
        st.warning("⚠️ 索引未加载，请先构建索引或检查索引目录。")
        st.stop()
    
    # Question input
    def _use_example(q: str) -> None:
        st.session_state.qa_question = q

    with st.form("qa_form", border=False):
        col1, col2 = st.columns([4, 1])
        with col1:
            question = st.text_input(
                "输入您的问题",
                key="qa_question",
                placeholder=f"例如：{EXAMPLE_QUESTIONS[0]['question']}",
                label_visibility="collapsed",
            )
        with col2:
            search_btn = st.form_submit_button("🚀 查询", use_container_width=True)

    pending = st.session_state.pop("pending_question", None)
    if pending:
        with st.spinner("正在检索并生成答案..."):
            st.session_state.last_result = ask_question(pending)
    elif search_btn:
        if not question.strip():
            st.warning("请输入问题")
        else:
            with st.spinner("正在检索并生成答案..."):
                st.session_state.last_result = ask_question(question)

    if st.session_state.get("last_result") is not None:
        render_qa_result(st.session_state.last_result)

    # Example questions：点击后填入输入框，再按“查询”
    st.markdown("### 💡 示例问题")
    for i, item in enumerate(EXAMPLE_QUESTIONS):
        st.button(
            f"例子 {i+1}: {item['question']}",
            key=f"example_{i}",
            use_container_width=True,
            on_click=_use_example,
            args=(item["question"],),
        )

# Page 2: Corpus Browse
elif page == "语料浏览":
    st.title("📚 语料浏览")
    st.markdown("查看已入库的文档、文档状态和解析结果预览。")
    
    if not st.session_state.manifest:
        st.warning("⚠️ 语料清单未加载。")
        st.stop()
    
    # Document statistics
    total_docs = len(st.session_state.manifest.entries)
    st.subheader("📊 统计信息")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("文档总数", total_docs)
    
    # File type distribution
    file_types = {}
    for entry in st.session_state.manifest.entries:
        ft = entry.file_type
        file_types[ft] = file_types.get(ft, 0) + 1
    
    col2.metric("文件类型数量", len(file_types))
    col3.metric("最新版本", st.session_state.manifest.version)
    
    # Themes distribution
    themes = {}
    for entry in st.session_state.manifest.entries:
        for theme in entry.themes:
            themes[theme] = themes.get(theme, 0) + 1
    col4.metric("主题数量", len(themes))
    
    # File type pie chart
    fig = make_subplots(rows=1, cols=2, specs=[[{"type": "domain"}, {"type": "domain"}]])
    fig.add_trace(
        go.Pie(
            labels=list(file_types.keys()),
            values=list(file_types.values()),
            name="文件类型",
            hole=0.3,
        ),
        1,
        1,
    )
    fig.add_trace(
        go.Pie(
            labels=list(themes.keys())[:5],  # Top 5 themes
            values=list(themes.values())[:5],
            name="主题（前5）",
            hole=0.3,
        ),
        1,
        2,
    )
    fig.update_layout(height=400, title_text="语料分布")
    st.plotly_chart(fig, use_container_width=True)
    
    # Document table
    st.subheader("📄 文档列表")
    doc_options = [
        f"{entry.source_name} ({entry.file_type}) - {entry.document_name or '无标题'}"
        for entry in st.session_state.manifest.entries
    ]
    selected_doc = st.selectbox(
        "选择文档",
        doc_options,
        index=0,
    )
    
    if selected_doc:
        # Find selected entry
        idx = doc_options.index(selected_doc)
        entry = st.session_state.manifest.entries[idx]
        
        # Document details
        st.markdown("### 📋 文档详情")
        col1, col2 = st.columns(2)
        with col1:
            st.write(f"**Source Name:** {entry.source_name}")
            st.write(f"**文件类型:** {entry.file_type}")
            st.write(f"**文件路径:** {entry.file_path}")
        with col2:
            st.write(f"**文档名称:** {entry.document_name or '未提供'}")
            st.write(f"**主题:** {', '.join(entry.themes)}")
            st.write(f"**来源URL:** {entry.source_url or '未提供'}")
        
        # Parsing result preview
        st.markdown("### 🔍 解析结果预览")
        st.info(
            "实际解析结果存储在 `artifacts/index_builds/latest/chunks.jsonl` 中。"
        )
        
        # Show sample chunk if available
        if st.session_state.index_build:
            chunks_path = INDEX_BUILD_DIR / "chunks.jsonl"
            if chunks_path.exists():
                st.markdown("#### 示例知识块")
                sample_chunks = []
                with open(chunks_path, "r", encoding="utf-8") as f:
                    for i, line in enumerate(f):
                        if i >= 3:  # Show first 3 chunks
                            break
                        chunk = json.loads(line.strip())
                        sample_chunks.append(chunk)
                
                for i, chunk in enumerate(sample_chunks):
                    with st.expander(f"知识块 {i+1} ({chunk.get('chunk_id', 'N/A')})"):
                        st.write(f"**文档:** {chunk.get('source_name', 'N/A')}")
                        st.write(f"**分类:** {chunk.get('knowledge_category', 'N/A')}")
                        st.write(f"**年款:** {format_years(tuple(chunk.get('model_years', [])))}")
                        st.write(f"**配置:** {format_configurations(tuple(chunk.get('configurations', [])))}")
                        st.write(f"**文本:** {chunk.get('text', '')[:200]}...")

# Page 3: Index Status
elif page == "索引状态":
    st.title("📊 索引状态")
    st.markdown("查看索引构建版本、模型信息和知识块计数。")
    
    if not st.session_state.index_build:
        st.warning("⚠️ 索引未加载。")
        if st.button("🔍 加载索引", use_container_width=True):
            load_data()
            st.rerun()
        st.stop()
    
    # Index build info
    st.subheader("🔧 索引构建信息")
    col1, col2 = st.columns(2)
    with col1:
        st.write(f"**构建ID:** {st.session_state.index_build.build_id}")
        st.write(f"**创建时间:** {st.session_state.index_build.created_at}")
    with col2:
        st.write(f"**配置哈希:** {st.session_state.index_build.pipeline_config_hash}")
        st.write(f"**语料版本:** {st.session_state.manifest.version if st.session_state.manifest else 'N/A'}")
    
    # Model info
    st.subheader("🤖 模型信息")
    col1, col2 = st.columns(2)
    with col1:
        st.write(f"**向量模型:** {st.session_state.index_build.embedding_model}")
        st.write(f"**向量维度:** {st.session_state.index_build.embedding_dim}")
    with col2:
        if st.session_state.config:
            st.write(f"**配置后端:** {st.session_state.config.models.backend}")
            st.write(f"**配置模型:** {st.session_state.config.models.embedding_model}")
    
    # Chunk statistics
    st.subheader("🔢 知识块统计")
    total_chunks = len(st.session_state.index_build.chunks)
    successful_chunks = len([c for c in st.session_state.index_build.chunks if c.vector is not None])
    failed_chunks = total_chunks - successful_chunks
    
    col1, col2, col3 = st.columns(3)
    col1.metric("总知识块数", total_chunks)
    col2.metric("成功向量化", successful_chunks)
    col3.metric("失败数量", failed_chunks)
    
    # Status chart
    fig = go.Figure(data=[go.Pie(labels=["成功", "失败"], values=[successful_chunks, failed_chunks])])
    fig.update_traces(hole=0.4)
    fig.update_layout(height=300, title_text="知识块状态分布")
    st.plotly_chart(fig, use_container_width=True)
    
    # Index build details
    st.subheader("📄 详细信息")
    build_info = {
        "构建ID": st.session_state.index_build.build_id,
        "创建时间": st.session_state.index_build.created_at,
        "配置哈希": st.session_state.index_build.pipeline_config_hash,
        "向量模型": st.session_state.index_build.embedding_model,
        "向量维度": st.session_state.index_build.embedding_dim,
        "知识块总数": total_chunks,
        "成功向量化": successful_chunks,
        "失败数量": failed_chunks,
    }
    st.json(build_info)

# Page 4: Config Management
elif page == "配置管理":
    st.title("⚙️ 配置管理")
    st.markdown("查看和调整检索参数配置。")
    
    if not st.session_state.config:
        st.warning("⚠️ 配置未加载。")
        st.stop()
    
    config = st.session_state.config
    
    # Config reload button
    if st.button("🔄 重新加载配置", use_container_width=True):
        load_data()
        st.rerun()
    
    # Display current config
    st.subheader("📋 当前配置")
    
    # Chunking config
    with st.expander("📄 分块参数", expanded=True):
        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("目标字符数", config.pipeline.chunking.target_chars)
        with col2:
            st.metric("重叠字符数", config.pipeline.chunking.overlap_chars)
        with col3:
            st.metric("最大字符数", config.pipeline.chunking.max_chars)
        st.write(f"**表格行数/块**: {config.pipeline.chunking.table_rows_per_chunk}")
        st.caption("说明：目标字符数是每个知识块的理想长度；重叠字符数保证句子不被切开；最大字符数是硬上限。调整这些参数会影响知识块的粒度。")
    
    # Retrieval config
    with st.expander("🔍 检索参数", expanded=True):
        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("Top-K", config.pipeline.retrieval.top_k)
        with col2:
            st.metric("最小过滤数", config.pipeline.retrieval.min_filtered)
        with col3:
            st.metric("证据数量", config.pipeline.retrieval.m_evidence)
        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("关键词Top-K", config.pipeline.retrieval.lexical_top_k)
        with col2:
            st.metric("RRF K值", config.pipeline.retrieval.rrf_k)
        with col3:
            st.metric("融合Top-N", config.pipeline.retrieval.fusion_top_n)
        st.caption("说明：Top-K 控制向量检索候选数量；最小过滤数是过滤后的保底阈值；证据数量是最终生成答案时使用的知识块数量。")
    
    # Reranking config
    with st.expander("🔄 重排参数", expanded=True):
        col1, col2 = st.columns(2)
        with col1:
            st.metric("启用重排", "是" if config.pipeline.reranking.enabled else "否")
        with col2:
            st.metric("最小相关度", config.pipeline.reranking.min_relevance_score)
        st.caption(
            "说明：演示版没有实现 CrossEncoder 重排，证据按向量加关键词的 RRF 融合顺序取前几条。"
            "“最小相关度”目前没有被使用，阈值要在评测开发集上确定后才会启用。"
        )
    
    # Eval config
    with st.expander("📈 评测参数", expanded=True):
        col1, col2 = st.columns(2)
        with col1:
            st.metric("重采样次数", config.pipeline.eval.bootstrap_iterations)
        with col2:
            judge_floor = config.pipeline.eval.judge_agreement_floor
            st.metric(" judge_agreement_floor", f"{judge_floor:.2%}" if judge_floor else "未配置")
        col1, col2 = st.columns(2)
        with col1:
            max_false = config.pipeline.eval.max_false_answer_rate
            st.metric("max_false_answer_rate", f"{max_false:.2%}" if max_false else "未配置")
        st.caption("说明：重采样次数用于计算置信区间；judge_agreement_floor 和 max_false_answer_rate 用于评测质量控制，需要手动在配置文件中设置。")
    
    # Metadata config
    with st.expander("🏷️ 元数据配置", expanded=True):
        st.write(f"**车型别名文件**: {config.pipeline.metadata.vehicle_alias_file}")
        st.write(f"**分类规则文件**: {config.pipeline.metadata.category_rules_file}")
        st.write(f"**SKU前缀文件**: {config.pipeline.metadata.sku_prefixes_file}")
        st.caption("说明：这些文件位于 config/ 目录下，定义了车型别名映射、知识类别规则和 SKU 前缀。")
    
    # Model config
    with st.expander("🤖 模型配置", expanded=True):
        st.write(f"**后端**: {config.models.backend}")
        if config.models.backend == "ollama":
            st.write(f"**Ollama Host**: {config.models.ollama.host}")
            st.write(f"**对话模型**: {config.models.ollama.chat_model}")
            st.write(f"**向量模型**: {config.models.ollama.embedding_model}")
            st.write(f"**向量维度**: {config.models.ollama.embedding_dim}")
        else:
            st.write(f"**OpenAI Base URL**: {config.models.openai.base_url}")
            st.write(f"**对话模型**: {config.models.openai.chat_model}")
            st.write(f"**向量模型**: {config.models.openai.embedding_model}")
        st.write(f"**重排目录**: {config.models.local_models.reranker_dir}")
        st.write(f"**向量缓存目录**: {config.models.local_models.embedding_cache_dir}")
        st.caption("说明：后端可以选择 'ollama' 或 'openai'。本地模型路径用于离线部署，无需修改。")
    
    # Config file locations
    st.subheader("📝 配置文件")
    st.info(
        "配置文件位于 `config/` 目录下：\n"
        "- `pipeline.yaml`: 分块、检索、重排、评测参数\n"
        "- `models.yaml`: 模型后端、对话模型、向量模型等\n"
        "- `vehicle_aliases.yaml`: 车型别名映射\n"
        "- `category_rules.yaml`: 知识类别规则\n"
        "- `sku_prefixes.yaml`: SKU 前缀定义\n"
        "\n**修改配置后需要点击上方的「重新加载配置」按钮以应用更改。**"
    )
    
    # Config hash
    st.subheader("🔐 配置哈希")
    if st.session_state.config:
        from autmod.config import config_hash
        ch = config_hash(st.session_state.config)
        st.text_input("配置哈希", value=ch, disabled=True)
        st.caption("说明：配置哈希用于标识索引构建时使用的配置。相同配置产生相同哈希，确保向量缓存复用。")

elif page == "Demo 模式":
    st.title("🚗 Demo 模式 - 销售演示")
    st.markdown("点击下方按钮，系统会对预设问题逐个执行真实的检索和回答，并显示答案与引用来源。")

    if not st.session_state.index_build:
        st.warning("⚠️ 索引未加载，请先构建索引，或点击侧边栏的“刷新数据”。")
        st.stop()

    # Demo configuration
    st.subheader("📋 演示设置")
    col1, col2 = st.columns(2)
    with col1:
        demo_category = st.selectbox(
            "演示类别",
            ["全部类别", "车型适配", "SKU 查询", "报价规则", "安装指导", "故障排查"],
            index=0
        )
    with col2:
        num_questions = st.number_input(
            "演示问题数",
            min_value=1,
            max_value=len(DEMO_QUESTIONS),
            value=len(DEMO_QUESTIONS),
            step=1
        )

    category_map = {
        "车型适配": "vehicle_compatibility",
        "SKU 查询": "sku_query",
        "报价规则": "pricing",
        "安装指导": "installation",
        "故障排查": "troubleshooting",
    }

    # Run demo button
    if st.button("🚀 开始演示", use_container_width=True, type="primary") and _api_keys_ready(st.session_state.config):
        selected = [
            q for q in DEMO_QUESTIONS
            if demo_category == "全部类别" or q["category"] == category_map.get(demo_category)
        ][: int(num_questions)]

        if not selected:
            st.warning("所选类别下没有预设问题。")
        else:
            results = []
            progress_bar = st.progress(0)
            status_text = st.empty()
            for i, demo_q in enumerate(selected):
                status_text.text(f"正在运行演示 {i+1}/{len(selected)}: {demo_q['question']}")
                result = ask_question(demo_q["question"])
                if result is not None:
                    results.append(result)
                progress_bar.progress((i + 1) / len(selected))
            status_text.text("演示完成！")
            st.session_state.demo_results = results

    # Display demo results
    demo_results = st.session_state.get("demo_results") or []
    if demo_results:
        st.subheader("📊 演示结果")
        for i, result in enumerate(demo_results):
            with st.expander(f"问题 {i+1}: {result.question}", expanded=i == 0):
                render_qa_result(result)

        total = len(demo_results)
        answered = len([r for r in demo_results if r.status in ("ok", "partially_verified")])

        st.markdown("### 📈 演示摘要")
        col1, col2, col3 = st.columns(3)
        col1.metric("总问题数", total)
        col2.metric("成功生成答案", answered)
        col3.metric("成功率", f"{answered/total*100:.0f}%")

# Page 5: 评测结果
elif page == "评测结果":
    st.title("📈 评测结果")
    st.markdown("查看 RAG 系统的评测指标和性能表现。")

    reports = list_eval_reports(EVAL_REPORTS_DIR)
    if not reports:
        st.warning("⚠️ 没有可显示的完整评测报告。请先运行评测。")
        st.stop()

    # 只能从列表中选择。st.selectbox 默认不接受输入框里的自由文字。
    selected_report = st.selectbox("选择评测报告", list(reports), index=0)
    render_eval_report(reports[selected_report])
