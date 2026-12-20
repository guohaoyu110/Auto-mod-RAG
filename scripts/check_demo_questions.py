"""检查 Demo 页的每个预设问题都能得到有出处的肯定答案。

会真实调用 DeepSeek 和百炼（每个问题约 3 次模型调用），所以需要 .env 里有密钥，并且会产生少量费用。

通过标准（每个问题重复运行 N 次，全部满足才算通过）：
  1. 引擎状态为 ok，没有报错；
  2. 答案不是以“知识库中没有找到”开头；
  3. 答案里至少引用了一条证据；
  4. 被引用的证据里，至少有一条来自该问题声明的 source 文档。

用法：
  .venv/bin/python scripts/check_demo_questions.py            # 每题运行 3 次
  .venv/bin/python scripts/check_demo_questions.py --runs 1   # 快速检查
退出码：全部通过为 0，否则为 1。
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from autmod.config import load_config  # noqa: E402
from autmod.envfile import load_env_file  # noqa: E402
from autmod.ingest.index_build import IndexBuild  # noqa: E402
from autmod.query.rag import build_engine  # noqa: E402

APP_FILE = PROJECT_ROOT / "src" / "autmod" / "ui" / "app.py"
NOT_FOUND_PREFIX = "知识库中没有找到"


_LEADING_DECORATION = re.compile(r"^[\s*#>_`\-]*(?:结论|答案|回答|总结)?[:：]?[\s*#>_`\-]*")


def is_not_found(answer: str) -> bool:
    """答案以“知识库中没有找到”开头才算没找到。

    先去掉开头的 markdown 修饰和“结论：”这类标签，所以“**结论：** 知识库中没有找到…”会被识别；
    但“……补充：知识库中没有找到二手件价格”这种只在后面说明局部缺口的好答案不会被误判。
    """
    return _LEADING_DECORATION.sub("", answer.strip(), count=1).startswith(NOT_FOUND_PREFIX)


def load_demo_questions() -> list[dict]:
    """从 app.py 里读出 DEMO_QUESTIONS。用 ast 解析，不导入 streamlit 页面，避免执行界面代码。"""
    tree = ast.parse(APP_FILE.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "DEMO_QUESTIONS" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise SystemExit(f"在 {APP_FILE} 里没有找到 DEMO_QUESTIONS")


def evaluate(result, source_prefix: str) -> list[str]:
    """返回这次运行未通过的原因；空列表表示通过。"""
    problems: list[str] = []
    if result.status != "ok":
        # partially_verified 也不通过：答案里有被删除的引用编号，演示问题不应出现这种情况
        problems.append(f"状态为 {result.status}：{result.error or result.deleted_citations}")
        return problems
    answer = (result.answer or "").strip()
    if not answer:
        problems.append("答案为空")
    elif is_not_found(answer):
        problems.append("答案是“知识库中没有找到”")
    if not result.cited:
        problems.append("答案没有引用任何证据")
    else:
        cited_sources = {e.source_name for e in result.evidence if e.cid in result.cited}
        if not any(name.startswith(source_prefix) for name in cited_sources):
            problems.append(f"引用的文档里没有 {source_prefix}（实际引用：{sorted(cited_sources)}）")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=3, help="每个问题重复运行的次数，默认 3")
    args = parser.parse_args()

    load_env_file()
    config = load_config()
    index = IndexBuild.load(PROJECT_ROOT / config.pipeline.output.index_build_dir / "latest")
    if index is None:
        print("没有找到索引，请先运行 python -m autmod.cli ingest")
        return 1

    # 与界面使用同一个装配函数，保证检查的就是页面上跑的那条流程
    engine = build_engine(index, config)

    questions = load_demo_questions()
    failed: list[str] = []
    print(f"检查 {len(questions)} 个 Demo 问题，每个运行 {args.runs} 次\n")
    for q in questions:
        reasons: list[str] = []
        for attempt in range(1, args.runs + 1):
            problems = evaluate(engine.ask(q["question"]), q["source"])
            reasons += [f"第 {attempt} 次：{p}" for p in problems]
        mark = "通过" if not reasons else "未通过"
        print(f"[{mark}] {q['id']}  {q['question']}")
        for r in reasons:
            print(f"        - {r}")
        if reasons:
            failed.append(q["id"])

    print()
    if failed:
        print(f"未通过 {len(failed)} 个：{', '.join(failed)}。请换掉这些问题，或先修复检索。")
        return 1
    print(f"全部 {len(questions)} 个问题通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
