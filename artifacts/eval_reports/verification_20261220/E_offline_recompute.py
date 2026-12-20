"""E 步：离线重算测试集指标（任务 13.5，不调用任何模型）。

输入：
- artifacts/eval_reports/20261220-035249-test-final/results.jsonl（逐题结果）
- artifacts/eval_reports/20261220-035249-test-final/report.json（正式报告，作为比较基准）
- artifacts/index_builds/latest/chunks.jsonl（完整知识块文本；build_id 与报告记录的索引版本相同）

results.jsonl 把证据的知识块文本截断为前 200 个字符，命中判定需要知识块全文，所以这里按
（来源文件名，前 200 字符）在索引中找回全文。找不到或对应多份不同文本时直接报错，不猜测。

同时给出“直接用截断文本重算”的命中排名，用来说明截断会造成多大偏差。

用法（项目根目录）：
  env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python artifacts/eval_reports/verification_20261220/E_offline_recompute.py
退出码：全部指标一致为 0，有不一致为 1。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from autmod.eval.evaluate import (  # noqa: E402
    QuestionResult,
    compute_metrics,
    deterministic_checks,
    faithfulness_summary,
    group_by,
    metric_dict,
    subset_summary,
)

RUN = ROOT / "artifacts" / "eval_reports" / "20261220-035249-test-final"
INDEX = ROOT / "artifacts" / "index_builds" / "latest"
OUT = Path(__file__).resolve().parent
TRUNC = 200  # results.jsonl 中证据文本的截断长度（scripts/run_eval.py 的 result_row）


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def metric_rows(metrics: dict) -> list[dict]:
    """与 scripts/run_eval.py 的 metric_rows 相同的写法，保证比较的是同一种取整。"""
    return [
        {
            "key": key,
            "n": m.n,
            "value": None if m.n == 0 else round(m.value, 4),
            "ci_low": None if m.n == 0 else round(m.low, 4),
            "ci_high": None if m.n == 0 else round(m.high, 4),
        }
        for key, m in metrics.items()
    ]


rows = read_jsonl(RUN / "results.jsonl")
report = json.loads((RUN / "report.json").read_text(encoding="utf-8"))
build = json.loads((INDEX / "build.json").read_text(encoding="utf-8"))
chunks = read_jsonl(INDEX / "chunks.jsonl")
iterations = report["iterations"]

problems: list[str] = []
if build["build_id"] != report["environment"]["index_build_id"]:
    problems.append(
        f"索引版本不同：latest 为 {build['build_id']}，报告为 {report['environment']['index_build_id']}"
    )

texts_by_source: dict[str, set[str]] = {}
for chunk in chunks:
    texts_by_source.setdefault(chunk["source_name"], set()).add(chunk["text"])


def full_text(source: str, truncated: str) -> str:
    matches = {t for t in texts_by_source.get(source, set()) if t[:TRUNC] == truncated}
    if len(matches) != 1:
        raise RuntimeError(f"{source} 的证据文本在索引中匹配到 {len(matches)} 种文本，无法还原全文")
    return matches.pop()


def to_result(row: dict, *, full: bool) -> QuestionResult:
    evidence_chunk_texts = (
        [full_text(src, t) for src, t in zip(row["evidence_sources"], row["evidence_chunk_texts"])]
        if full
        else list(row["evidence_chunk_texts"])
    )
    return QuestionResult(
        question_id=row["question_id"],
        question=row["question"],
        category=row["category"],
        kind=row["kind"],
        split=row["split"],
        corpus_kind=row["corpus_kind"],
        status=row["status"],
        answer=row["answer"],
        evidence_texts=row["evidence_texts"],
        evidence_sources=row["evidence_sources"],
        deleted_citations=row["deleted_citations"],
        gold_quote=row["gold_quote"],
        gold_doc=row["gold_doc"],
        key_facts=row["key_facts"],
        error=row["error"],
        evidence_chunk_texts=evidence_chunk_texts,
        price_linked=row["price_linked"],
        price_unlinked=row["price_unlinked"],
        price_failures=row["price_failures"],
        judge_state=row["judge_state"],
        faithfulness=row["faithfulness"],
        statement_total=row["statement_total"],
        statement_supported=row["statement_supported"],
        statement_no_citation=row["statement_no_citation"],
        statement_citation_missing=row["statement_citation_missing"],
        appended_notes_removed=row["appended_notes_removed"],
    )


results = [to_result(row, full=True) for row in rows]
naive = [to_result(row, full=False) for row in rows]

# ---- 1. 逐题：命中排名、拒答、引用有效性是否与运行时记录一致
per_question: list[dict] = []
for row, r, n in zip(rows, results, naive):
    rec = {
        "id": row["question_id"],
        "kind": row["kind"],
        "stored_hit_rank": row["hit_rank"],
        "recomputed_hit_rank": r.hit_rank(),
        "recomputed_hit_rank_from_truncated_text": n.hit_rank(),
        "stored_refused": row["refused"],
        "recomputed_refused": r.refused(),
        "stored_citations_valid": row["citations_valid"],
        "recomputed_citations_valid": r.citations_valid(),
    }
    per_question.append(rec)
    for field, stored, recomputed in [
        ("hit_rank", rec["stored_hit_rank"], rec["recomputed_hit_rank"]),
        ("refused", rec["stored_refused"], rec["recomputed_refused"]),
        ("citations_valid", rec["stored_citations_valid"], rec["recomputed_citations_valid"]),
    ]:
        if stored != recomputed:
            problems.append(f"逐题 {rec['id']} {field}：记录 {stored}，重算 {recomputed}")
truncation_effect = [
    p["id"] for p in per_question if p["recomputed_hit_rank_from_truncated_text"] != p["recomputed_hit_rank"]
]

# ---- 2. 总体、按语料类型、按类别的指标
iter_n = iterations
recomputed_overall = metric_rows(compute_metrics(results, iterations=iter_n))
compare_sections: list[dict] = []


def compare_rows(label: str, recomputed: list[dict], reported: list[dict]) -> None:
    rep_by_key = {r["key"]: r for r in reported}
    keys_re = [r["key"] for r in recomputed]
    keys_rep = [r["key"] for r in reported]
    if keys_re != keys_rep:
        problems.append(f"{label}：指标项不同，重算 {keys_re}，报告 {keys_rep}")
    for item in recomputed:
        rep = rep_by_key.get(item["key"])
        if rep is None:
            continue
        diffs = {k: (item[k], rep[k]) for k in ("n", "value", "ci_low", "ci_high") if item[k] != rep[k]}
        compare_sections.append({"section": label, "key": item["key"], "recomputed": {k: item[k] for k in ("n", "value", "ci_low", "ci_high")}, "reported": {k: rep[k] for k in ("n", "value", "ci_low", "ci_high")}, "match": not diffs})
        if diffs:
            problems.append(f"{label} {item['key']} 不一致：{diffs}")


compare_rows("整体", recomputed_overall, report["overall"])
for kind, rep_rows in report["by_corpus_kind"].items():
    subset = [r for r in results if r.corpus_kind == kind]
    compare_rows(f"语料类型 {kind}", metric_rows(compute_metrics(subset, iterations=iter_n)), rep_rows)
for category, rep_rows in report["by_category"].items():
    subset = group_by(results, lambda r: r.category)[category]
    compare_rows(f"类别 {category}", metric_rows(compute_metrics(subset, iterations=iter_n)), rep_rows)

# ---- 3. 题数与确定性检查
sub = subset_summary(results)
subset_match = sub["overall"] == report["subset"]["overall"] and sub["by_category"] == report["subset"]["by_category"]
if not subset_match:
    problems.append("题数统计与报告不一致")
det = deterministic_checks(results)
det_match = det == report["deterministic_checks"]
if not det_match:
    problems.append("确定性检查与报告不一致")

# ---- 4. 忠实度：只复算聚合口径，逐题判定结果取自 results.jsonl，判定本身无法离线重算
faith = faithfulness_summary(results, iterations=iter_n)
faith_compare = {
    "metric": {"recomputed": faith["metric"], "reported": report["faithfulness"]["metric"]},
    "judged_questions": {"recomputed": faith["judged_questions"], "reported": report["faithfulness"]["judged_questions"]},
    "excluded": {"recomputed": faith["excluded"], "reported": report["faithfulness"]["excluded"]},
    "statements": {"recomputed": faith["statements"], "reported": report["faithfulness"]["statements"]},
    "by_category": {"recomputed": faith["by_category"], "reported": report["faithfulness"]["by_category"]},
}
for key, pair in faith_compare.items():
    if pair["recomputed"] != pair["reported"]:
        problems.append(f"忠实度聚合 {key} 与报告不一致")

summary = {
    "run_dir": str(RUN.relative_to(ROOT)),
    "index_build_id": build["build_id"],
    "iterations": iter_n,
    "questions": len(results),
    "compared_metric_rows": len(compare_sections),
    "all_match": not problems,
    "problems": problems,
    "truncation_affects_hit_rank_ids": truncation_effect,
    "subset_match": subset_match,
    "deterministic_checks_match": det_match,
    "per_question": per_question,
    "comparisons": compare_sections,
    "faithfulness_aggregation": {k: v["recomputed"] for k, v in faith_compare.items()},
}
(OUT / "E_offline_recompute.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

print(f"测试集正式运行：{summary['run_dir']}")
print(f"索引版本：{build['build_id']}；重采样次数：{iter_n}；题数：{len(results)}")
print(f"比较的指标行数：{len(compare_sections)}")
print()
print(f"{'区段':<22}{'指标':<24}{'重算':<42}{'报告':<42}结果")
for item in compare_sections:
    rc, rp = item["recomputed"], item["reported"]
    fmt = lambda d: f"n={d['n']} v={d['value']} [{d['ci_low']}, {d['ci_high']}]"  # noqa: E731
    print(f"{item['section']:<22}{item['key']:<24}{fmt(rc):<42}{fmt(rp):<42}{'一致' if item['match'] else '不一致'}")
print()
print(f"题数统计一致：{subset_match}；确定性检查一致：{det_match}")
print("忠实度聚合（逐题判定取自 results.jsonl，判定本身未重算）：")
print(f"  metric 重算 {faith['metric']} / 报告 {report['faithfulness']['metric']}")
print(f"  题数 {faith['judged_questions']}，排除 {faith['excluded']}，陈述 {faith['statements']}")
print(f"  按类别一致：{faith_compare['by_category']['recomputed'] == faith_compare['by_category']['reported']}")
print()
print("命中排名：记录值与全文重算逐题一致的题数 "
      f"{sum(1 for p in per_question if p['stored_hit_rank'] == p['recomputed_hit_rank'])}/{len(per_question)}")
if truncation_effect:
    print(f"若直接用截断后的 200 字符文本重算，以下题目的命中排名会变化：{truncation_effect}")
else:
    print("截断文本与全文的命中排名没有差异。")
print()
print("结论：" + ("全部一致" if not problems else f"{len(problems)} 处不一致"))
for p in problems:
    print(f"  - {p}")
sys.exit(0 if not problems else 1)
