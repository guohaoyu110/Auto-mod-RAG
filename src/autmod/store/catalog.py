"""车型别名表（SQLite 表 vehicle_alias）与最长匹配（任务 3.2，需求 3.2）。

规则：
- 匹配键由 alias_match_key 生成：先做全角转半角（复用 normalize_text），再忽略大小写，
  并去掉空格和 ASCII 连字符 "-"。例如 "Defender 90"、"defender-90"、"Ｄｅｆｅｎｄｅｒ９０" 的匹配键相同。
  Unicode 连字符（如 "–"、"‐"）不做特殊处理，会留在匹配键中。全角连字符 "－" 由 normalize_text 转为 "-"，同样被忽略。
- 一个匹配键只能指向一个标准车型名。写入时若已指向另一个标准名，抛出 AliasConflictError。
- find_vehicle_aliases 在文本中从左到右查找，每个位置优先取最长的匹配键，匹配段不重叠。
  命中的前后不能紧邻 ASCII 字母或数字（a-z、A-Z、0-9）；邻接字符先按 normalize_text 转为半角再判断，
  所以紧邻的全角字母数字同样不算边界。中文字符、空格、标点和连字符紧邻不影响命中。
  同一位置的较长候选若因边界不合格而不能命中，会尝试较短的候选。
  命中后返回标准车型名与文本中的原词（输入文本中的原始写法，例如 "d-90"）。
- 没有任何命中时返回空列表。调用方决定是否显示"未识别车型"，本模块不做猜测。
- 别名从 YAML 文件导入：load_vehicle_alias_file 检查格式，VehicleAliasTable.load_file 逐条写入并检查冲突。
  pipeline.yaml 的 metadata.vehicle_alias_file 指向 config/vehicle_aliases.yaml（演示数据）。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any

import yaml

from autmod.ingest.normalize import normalize_text

VEHICLE_ALIAS_SCHEMA_VERSION = 1

# 匹配时忽略的字符：空格和 ASCII 连字符。全角连字符 U+FF0D 已由 normalize_text 转为 "-"。
_IGNORED_IN_MATCH = frozenset(" -")

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS vehicle_alias (
    match_key TEXT PRIMARY KEY,
    alias_text TEXT NOT NULL,
    canonical_model TEXT NOT NULL,
    source TEXT
)
"""


class AliasConflictError(ValueError):
    """同一匹配键已指向另一个标准车型名时抛出。"""


@dataclass(frozen=True)
class AliasSeed:
    """车型别名文件中的一条记录：写法 alias 对应标准车型名 canonical_model。"""

    canonical_model: str
    alias: str


def _require_text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where} 必须是非空字符串，实际为 {value!r}")
    return value


def load_vehicle_alias_file(path: str | Path) -> tuple[AliasSeed, ...]:
    """读取车型别名 YAML 文件，返回按文件顺序排列的 (标准车型名, 别名) 记录。

    文件格式：顶层 schema_version 必须为 1；aliases 为列表，每项有 canonical（非空字符串）
    和 names（非空字符串列表）。格式不符时抛出 ValueError，消息中包含文件路径与条目序号。
    本函数只做格式检查，不检查写法冲突；冲突由 VehicleAliasTable.add_alias 在写入时检查。
    """
    source = Path(path)
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{source}: 顶层必须是映射，实际为 {type(data).__name__}")
    if data.get("schema_version") != VEHICLE_ALIAS_SCHEMA_VERSION:
        raise ValueError(
            f"{source}: schema_version 必须为 {VEHICLE_ALIAS_SCHEMA_VERSION}，"
            f"实际为 {data.get('schema_version')!r}"
        )
    entries = data.get("aliases")
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"{source}: aliases 必须是非空列表")

    seeds: list[AliasSeed] = []
    for index, entry in enumerate(entries, start=1):
        where = f"{source}: aliases 第 {index} 项"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} 必须是映射")
        canonical = _require_text(entry.get("canonical"), f"{where} 的 canonical")
        names = entry.get("names")
        if not isinstance(names, list) or not names:
            raise ValueError(f"{where} 的 names 必须是非空列表")
        for name in names:
            seeds.append(AliasSeed(canonical, _require_text(name, f"{where} 的 names 项")))
    return tuple(seeds)


@dataclass(frozen=True)
class AliasHit:
    """一次命中。canonical_model 为标准车型名，matched_text 为输入文本中的原词。"""

    canonical_model: str
    matched_text: str
    start: int
    end: int


def _match_fragment(ch: str) -> str:
    """单个字符在匹配键中的写法：全角转半角、转小写，并去掉空白和连字符。"""
    converted = normalize_text(ch).casefold()
    return "".join(c for c in converted if c not in _IGNORED_IN_MATCH)


def alias_match_key(text: str) -> str:
    """返回写法的匹配键。匹配键为空（例如只含空格）时返回空字符串。"""
    return "".join(_match_fragment(ch) for ch in text)


def _is_ascii_alnum(ch: str) -> bool:
    """字符先按 normalize_text 转为半角，再判断是否为 ASCII 字母或数字。"""
    return any(c.isascii() and c.isalnum() for c in normalize_text(ch))


def _has_clean_boundary(text: str, start: int, end: int) -> bool:
    """text[start:end] 前后紧邻的字符都不是 ASCII 字母或数字时返回 True。"""
    if start > 0 and _is_ascii_alnum(text[start - 1]):
        return False
    if end < len(text) and _is_ascii_alnum(text[end]):
        return False
    return True


class VehicleAliasTable:
    """车型别名表。db_path 可以是文件路径，也可以是 ":memory:"。"""

    def __init__(self, db_path: str | Path) -> None:
        # check_same_thread=False：问答接口把引擎放进线程池执行，别名表在启动线程创建、在工作线程查询。
        # 别名表加载完成后只读（写入只发生在构造和 load_file 期间），sqlite3 默认的序列化模式允许并发读，所以安全。
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        with self._conn:
            self._conn.execute(_CREATE_TABLE)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> VehicleAliasTable:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def add_alias(self, canonical_model: str, alias: str, source: str | None = None) -> None:
        """写入一条别名。

        同一匹配键已指向同一标准名时不重复写入，视为成功。已指向另一个标准名时抛出
        AliasConflictError，表中内容保持不变。
        """
        canonical = normalize_text(canonical_model)
        if not canonical:
            raise ValueError("标准车型名不能为空")
        key = alias_match_key(alias)
        if not key:
            raise ValueError(f"别名 {alias!r} 去掉空格和连字符后为空，不能写入")

        existing = self._conn.execute(
            "SELECT canonical_model FROM vehicle_alias WHERE match_key = ?", (key,)
        ).fetchone()
        if existing is not None:
            if existing[0] == canonical:
                return
            raise AliasConflictError(
                f"别名 {alias!r}（匹配键 {key!r}）已指向标准车型名 {existing[0]!r}，"
                f"不能再指向 {canonical!r}。请人工确认后再处理。"
            )

        with self._conn:
            self._conn.execute(
                "INSERT INTO vehicle_alias (match_key, alias_text, canonical_model, source) "
                "VALUES (?, ?, ?, ?)",
                (key, normalize_text(alias), canonical, source),
            )

    def load_file(self, path: str | Path, *, source: str | None = None) -> int:
        """把车型别名 YAML 文件写入本表，返回文件中的记录数。

        任一条写法冲突时抛出 AliasConflictError，消息中包含文件路径。冲突之前已写入的记录保留。
        source 为空时使用文件名作为来源。
        """
        seeds = load_vehicle_alias_file(path)
        origin = source or Path(path).name
        for seed in seeds:
            try:
                self.add_alias(seed.canonical_model, seed.alias, source=origin)
            except AliasConflictError as exc:
                raise AliasConflictError(f"{path}: {exc}") from exc
        return len(seeds)

    def find_vehicle_aliases(self, text: str) -> list[AliasHit]:
        """在文本中做带边界检查的最长匹配，返回按出现顺序排列的命中列表；未命中时返回空列表。

        命中的前后紧邻 ASCII 字母或数字时该候选不算命中。
        """
        table = dict(self._conn.execute("SELECT match_key, canonical_model FROM vehicle_alias"))
        if not table or not text:
            return []
        max_len = max(len(key) for key in table)

        # 把原文转成匹配用的字符串，并记录每个匹配字符来自原文的哪个下标。
        pieces: list[str] = []
        owners: list[int] = []
        for index, ch in enumerate(text):
            fragment = _match_fragment(ch)
            pieces.append(fragment)
            owners.extend([index] * len(fragment))
        folded = "".join(pieces)

        hits: list[AliasHit] = []
        pos = 0
        while pos < len(folded):
            for length in range(min(max_len, len(folded) - pos), 0, -1):
                canonical = table.get(folded[pos : pos + length])
                if canonical is None:
                    continue
                start = owners[pos]
                end = owners[pos + length - 1] + 1
                if not _has_clean_boundary(text, start, end):
                    continue
                hits.append(AliasHit(canonical, text[start:end], start, end))
                pos += length
                break
            else:
                pos += 1
        return hits
