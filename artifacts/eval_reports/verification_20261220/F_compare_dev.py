"""F 步：开发集复跑与 13.2 默认组的比较（只读，不调用模型）。

比较对象：
- 13.2 默认组：artifacts/eval_reports/dev_sweep/20261220-032005-dev-experiments/default/
- 本次复跑：artifacts/eval_reports/verification_20261220/dev_rerun/<run_id>/

逐题比较状态、命中排名、拒答与引用有效性；逐项比较总体指标。
13.2 默认组的报告没有忠实度字段（当时尚未接入 LLM judge），所以忠实度只在本次复跑中给出，不做比较。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from autmod.eval.evaluate import normalize  # noqa: E402

BASE_DIR = ROOT / "artifacts" / "eval_reports" / "dev_sweep" / "20261220-032005-dev-experiments" / "default"
NEW_ROOT = ROOT / "artifacts" / "eval_reports" / "verification_20261220" / "dev_rerun"
OUT = Path(__file__).resolve().parent


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


new_dirs = sorted(p for p in NEW_ROOT.iterdir() if p.is_dir())
assert len(new_dirs) == 1, f"复跑目录应只有一个，实际 {new_dirs}"
new_dir = new_dirs[0]

base_report = json.loads((BASE_DIR / "report.json").read_text(encoding="utf-8"))
new_report = json.loads((new_dir / "report.json").read_text(encoding="utf-8"))
base_rows = {r["question_id"]: r for r in read_jsonl(BASE_DIR / "results.jsonl")}
new_rows = {r["question_id"]: r for r in read_jsonl(new_dir / "results.jsonl")}

lines: list[str] = []
lines.append(f"13.2 默认组：{BASE_DIR.relative_to(ROOT)}（索引 {base_report['environment']['index_build_id']}）")
lines.append(f"本次复跑：{new_dir.relative_to(ROOT)}（索引 {new_report['environment']['index_build_id']}）")
lines.append(f"配置哈希一致：{base_report['environment']['config_hash'] == new_report['environment']['config_hash']}")
lines.append("")

# ---- 总体指标
base_m = {m["key"]: m for m in base_report["overall"]}
new_m = {m["key"]: m for m in new_report["overall"]}
lines.append("总体指标（13.2 默认组 → 本次复跑）")
lines.append(f"{'指标':<22}{'13.2 默认组':<34}{'本次复跑':<34}差值")
for key in base_m:
    b, n = base_m[key], new_m[key]
    bv = "无题目" if b["value"] is None else f"{b['value']:.4f} [{b['ci_low']:.4f}, {b['ci_high']:.4f}] n={b['n']}"
    nv = "无题目" if n["value"] is None else f"{n['value']:.4f} [{n['ci_low']:.4f}, {n['ci_high']:.4f}] n={n['n']}"
    diff = "" if b["value"] is None or n["value"] is None else f"{n['value'] - b['value']:+.4f}"
    lines.append(f"{b['name']:<22}{bv:<34}{nv:<34}{diff}")
lines.append("")

# ---- 逐题
lines.append("逐题比较（13.2 默认组 → 本次复跑）")
lines.append(f"{'题号':<8}{'类型':<10}{'状态（前→后）':<38}{'命中排名（前→后）':<20}{'拒答（前→后）':<16}{'引用有效（前→后）'}")
changed: list[str] = []
for qid in base_rows:
    b, n = base_rows[qid], new_rows[qid]
    status = f"{b['status']} → {n['status']}"
    rank = f"{b['hit_rank']} → {n['hit_rank']}"
    refused = f"{b['refused']} → {n['refused']}"
    cit = f"{b['citations_valid']} → {n['citations_valid']}"
    lines.append(f"{qid:<8}{b['kind']:<10}{status:<38}{rank:<20}{refused:<16}{cit}")
    if (b["status"], b["hit_rank"], b["refused"], b["citations_valid"]) != (n["status"], n["hit_rank"], n["refused"], n["citations_valid"]):
        changed.append(qid)
lines.append("")
lines.append(f"逐题记录有差异的题目：{changed or '无'}（共 {len(base_rows)} 题）")
lines.append("")

# ---- 答案文字差异（只记录，不判断好坏）
same_answer = sum(
    1 for qid in base_rows if normalize(base_rows[qid]["answer"] or "") == normalize(new_rows[qid]["answer"] or "")
)
lines.append(f"答案文字完全相同（去空白、全角半角统一后）：{same_answer}/{len(base_rows)} 题")
lines.append("")

# ---- 本次复跑的忠实度与人工抽检（13.2 默认组没有这两项）
f = new_report["faithfulness"]
lines.append("本次复跑的忠实度（13.2 默认组无此项，不比较）")
lines.append(f"  忠实度：{f['metric']['value']:.4f} [{f['metric']['ci_low']:.4f}, {f['metric']['ci_high']:.4f}] n={f['metric']['n']}")
lines.append(f"  陈述：{f['statements']}")
lines.append(f"  排除：{f['excluded']}")
h = new_report["human_check"]
lines.append(f"  人工抽检：待抽检陈述 {h['pool_size']} 条，抽取 {h['sample_size']} 条，状态 {h['status']}")

text = "\n".join(lines) + "\n"
(OUT / "F_compare_dev.txt").write_text(text, encoding="utf-8")
print(text)
