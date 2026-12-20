"""校验评测集 eval/questions.jsonl（任务 16.5，需求 13.10、13.11、13.13）。

检查项：
  1. 必填字段：id、question、category、split(dev/test)、kind(positive/negative)、corpus_kind(public/synthetic)；
  2. 正例必须有 gold_evidence，且 doc_id、location、quoted_text、annotator、reviewer 都不为空（需求 13.10）；
  3. 引述不超过 60 个字符（需求 13.13）；
  4. 引述必须逐字出现在该文档入库的某一个知识块里（标准化空白与全角后比较）。这是最重要的一项：
     引述不在语料里，命中率就没有意义；
  5. 负例必须有 negative_type，并且不能带 gold_evidence；
  6. id 不重复，同一个问题文字不重复；开发集和测试集互不重叠，并且各自都含负例（需求 13.8、13.11）。

用法：.venv/bin/python scripts/validate_eval_questions.py [路径，默认 eval/questions.jsonl]
退出码：全部通过为 0，否则为 1。
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from autmod.ingest.index_build import IndexBuild  # noqa: E402

CATEGORIES = {"vehicle_compatibility", "sku_query", "pricing", "installation", "troubleshooting", "unclassified"}
SPLITS = {"dev", "test"}
KINDS = {"positive", "negative"}
CORPUS_KINDS = {"public", "synthetic"}
NEGATIVE_TYPES = {"no_evidence", "irrelevant"}
MAX_QUOTE_CHARS = 60


def norm(text: str) -> str:
    """标准化：全角转半角、去掉全部空白、转小写。引述和块文字用同一个规则比较。"""
    out = []
    for ch in text:
        code = ord(ch)
        if code == 0x3000:
            continue
        if 0xFF01 <= code <= 0xFF5E:
            ch = chr(code - 0xFEE0)
        out.append(ch)
    return re.sub(r"\s+", "", "".join(out)).lower()


def load_questions(path: Path) -> list[dict]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path}:{number} 不是合法的 JSON：{exc}")
    return rows


def document_chunks(index: IndexBuild) -> dict[str, list[str]]:
    """文档编号（文件名前两段，例如 fj_066 或 demo_088）→ 该文档全部知识块的标准化文字。"""
    docs: dict[str, list[str]] = {}
    for item in index.chunks:
        parts = item.chunk.source_name.split("_")
        docs.setdefault("_".join(parts[:2]), []).append(norm(item.chunk.text))
    return docs


def validate(rows: list[dict], docs: dict[str, list[str]]) -> list[str]:
    errors: list[str] = []
    seen_ids: set[str] = set()
    seen_questions: set[str] = set()

    for row in rows:
        rid = row.get("id", "<无 id>")
        where = f"{rid}"

        for field in ("id", "question", "category", "split", "kind", "corpus_kind"):
            if not row.get(field):
                errors.append(f"{where}: 缺少字段 {field}")
        if rid in seen_ids:
            errors.append(f"{where}: id 重复")
        seen_ids.add(rid)
        question = row.get("question", "")
        if question in seen_questions:
            errors.append(f"{where}: 问题文字重复")
        seen_questions.add(question)

        if row.get("category") not in CATEGORIES:
            errors.append(f"{where}: 无效类别 {row.get('category')!r}")
        if row.get("split") not in SPLITS:
            errors.append(f"{where}: split 必须是 dev 或 test，实际 {row.get('split')!r}")
        if row.get("kind") not in KINDS:
            errors.append(f"{where}: kind 必须是 positive 或 negative，实际 {row.get('kind')!r}")
        if row.get("corpus_kind") not in CORPUS_KINDS:
            errors.append(f"{where}: corpus_kind 必须是 public 或 synthetic，实际 {row.get('corpus_kind')!r}")

        gold = row.get("gold_evidence")
        if row.get("kind") == "negative":
            if gold:
                errors.append(f"{where}: 负例不能带 gold_evidence")
            if row.get("negative_type") not in NEGATIVE_TYPES:
                errors.append(f"{where}: 负例需要 negative_type（no_evidence 或 irrelevant）")
            continue

        if not gold:
            errors.append(f"{where}: 正例缺少 gold_evidence")
            continue
        for field in ("doc_id", "location", "quoted_text", "annotator", "reviewer"):
            if not str(gold.get(field, "")).strip():
                errors.append(f"{where}: gold_evidence 缺少 {field}")
        if not row.get("key_facts"):
            errors.append(f"{where}: 正例缺少 key_facts")

        quote = str(gold.get("quoted_text", ""))
        if len(quote) > MAX_QUOTE_CHARS:
            errors.append(f"{where}: 引述 {len(quote)} 个字符，超过 {MAX_QUOTE_CHARS}")
        doc_chunks = docs.get(str(gold.get("doc_id", "")))
        if doc_chunks is None:
            errors.append(f"{where}: 文档 {gold.get('doc_id')} 没有任何入库的知识块（可能是无文字的扫描件）")
        elif quote and not any(norm(quote) in chunk for chunk in doc_chunks):
            errors.append(f"{where}: 引述在 {gold.get('doc_id')} 的任何知识块里都找不到：{quote[:40]!r}")

    # 开发集与测试集：各自都含负例
    for split in SPLITS:
        members = [r for r in rows if r.get("split") == split]
        if members and not any(r.get("kind") == "negative" for r in members):
            errors.append(f"{split} 集没有负例（需求 13.11）")
    return errors


def summarize(rows: list[dict]) -> str:
    by = lambda key: dict(sorted(Counter(r.get(key) for r in rows).items(), key=lambda kv: str(kv[0])))
    return (
        f"共 {len(rows)} 题 | kind={by('kind')} | split={by('split')} | corpus_kind={by('corpus_kind')}\n"
        f"类别={by('category')}"
    )


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "eval/questions.jsonl"
    rows = load_questions(path)
    index = IndexBuild.load(PROJECT_ROOT / "artifacts/index_builds/latest")
    if index is None:
        print("没有找到索引，先运行 python -m autmod.cli ingest")
        return 1
    errors = validate(rows, document_chunks(index))
    print(summarize(rows))
    if errors:
        print(f"\n{len(errors)} 个问题：")
        for e in errors:
            print("  -", e)
        return 1
    print("\n校验通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
