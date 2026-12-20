"""车型别名表与最长匹配的单元测试（任务 3.2，需求 3.2）。"""
from __future__ import annotations

from pathlib import Path

import pytest

from autmod.store.catalog import (
    AliasConflictError,
    VehicleAliasTable,
    alias_match_key,
    load_vehicle_alias_file,
)

DEFENDER = "Land Rover Defender 90"


@pytest.fixture
def table() -> VehicleAliasTable:
    with VehicleAliasTable(":memory:") as alias_table:
        alias_table.add_alias(DEFENDER, "Defender 90", source="demo")
        alias_table.add_alias(DEFENDER, "Defender90")
        alias_table.add_alias(DEFENDER, "D90")
        alias_table.add_alias(DEFENDER, "卫士90")
        alias_table.add_alias(DEFENDER, "卫士 90")
        yield alias_table


def test_match_key_ignores_case_spaces_and_hyphens() -> None:
    assert alias_match_key("Defender 90") == "defender90"
    assert alias_match_key("defender-90") == "defender90"
    assert alias_match_key("DEFENDER－９０") == "defender90"
    assert alias_match_key(" - ") == ""


def test_ignores_case(table: VehicleAliasTable) -> None:
    hits = table.find_vehicle_aliases("想问 d90 的胎压")
    assert [(h.canonical_model, h.matched_text) for h in hits] == [(DEFENDER, "d90")]


def test_ignores_spaces(table: VehicleAliasTable) -> None:
    hits = table.find_vehicle_aliases("Defender  90 适配吗")
    assert [h.matched_text for h in hits] == ["Defender  90"]
    assert hits[0].canonical_model == DEFENDER


def test_ignores_hyphens(table: VehicleAliasTable) -> None:
    hits = table.find_vehicle_aliases("defender-90")
    assert [(h.canonical_model, h.matched_text) for h in hits] == [(DEFENDER, "defender-90")]


def test_fullwidth_text_matches_halfwidth_alias(table: VehicleAliasTable) -> None:
    hits = table.find_vehicle_aliases("Ｄ９０ 卫士９０")
    assert [(h.canonical_model, h.matched_text) for h in hits] == [
        (DEFENDER, "Ｄ９０"),
        (DEFENDER, "卫士９０"),
    ]


def test_fullwidth_alias_is_stored_as_halfwidth_key() -> None:
    with VehicleAliasTable(":memory:") as alias_table:
        alias_table.add_alias(DEFENDER, "Ｄｅｆｅｎｄｅｒ　９０")
        hits = alias_table.find_vehicle_aliases("defender90")
    assert [h.canonical_model for h in hits] == [DEFENDER]


def test_hit_reports_original_word_and_span(table: VehicleAliasTable) -> None:
    text = "车主问 D-90 的价格"
    (hit,) = table.find_vehicle_aliases(text)
    assert hit.matched_text == "D-90"
    assert hit.canonical_model == DEFENDER
    assert text[hit.start : hit.end] == "D-90"


@pytest.mark.parametrize(
    "text",
    [
        "ad90",  # 前面紧邻字母
        "d905",  # 后面紧邻数字
        "1d90",  # 前面紧邻数字
        "d90x",  # 后面紧邻字母
        "ad-90",  # 连字符被忽略后仍是字母紧邻
        "d-905",  # 连字符被忽略后仍是数字紧邻
        "卫士90x",  # 中文开头的别名，后面紧邻字母
        "D90D90",  # 两次命中互相紧邻，都不合格
        "ａD９０",  # 前面紧邻全角字母，转半角后为 ASCII 字母
        "D９０５",  # 后面紧邻全角数字，转半角后为 ASCII 数字
    ],
)
def test_hit_adjacent_to_ascii_letter_or_digit_is_rejected(table: VehicleAliasTable, text: str) -> None:
    assert table.find_vehicle_aliases(text) == []


@pytest.mark.parametrize(
    ("text", "matched"),
    [
        ("我的D90车", "D90"),  # 前后都是中文
        ("D90卫士", "D90"),  # 后面是中文
        ("卫士90的胎压", "卫士90"),  # 别名本身是中文，后面是中文
        ("(D90)", "D90"),  # 前后是标点
        ("D90，适配吗", "D90"),  # 后面是全角标点
        ("D90 5", "D90"),  # 后面隔一个空格才是数字，不算紧邻
    ],
)
def test_hit_next_to_chinese_or_punctuation_is_accepted(
    table: VehicleAliasTable, text: str, matched: str
) -> None:
    hits = table.find_vehicle_aliases(text)
    assert [h.matched_text for h in hits] == [matched]
    assert hits[0].canonical_model == DEFENDER


@pytest.mark.parametrize("dash", ["\u2013", "\u2010", "\u2212"])
def test_unicode_hyphen_is_not_ignored(table: VehicleAliasTable, dash: str) -> None:
    assert alias_match_key(f"D{dash}90") == f"d{dash}90"
    assert table.find_vehicle_aliases(f"D{dash}90") == []


def test_fullwidth_hyphen_is_still_ignored(table: VehicleAliasTable) -> None:
    assert alias_match_key("D－90") == "d90"
    hits = table.find_vehicle_aliases("D－90")
    assert [(h.canonical_model, h.matched_text) for h in hits] == [(DEFENDER, "D－90")]


def test_longest_match_wins() -> None:
    with VehicleAliasTable(":memory:") as alias_table:
        alias_table.add_alias("Ford Mustang", "野马")
        alias_table.add_alias("Ford Mustang GT", "野马GT")
        hits = alias_table.find_vehicle_aliases("野马 GT 套件")
    assert [(h.canonical_model, h.matched_text) for h in hits] == [("Ford Mustang GT", "野马 GT")]


def test_longest_match_does_not_split_a_longer_model_name() -> None:
    with VehicleAliasTable(":memory:") as alias_table:
        alias_table.add_alias("Model A", "Defender 11")
        alias_table.add_alias("Model B", "Defender 110")
        hits = alias_table.find_vehicle_aliases("Defender 110 轮胎")
    assert [h.canonical_model for h in hits] == ["Model B"]


def test_multiple_hits_keep_order(table: VehicleAliasTable) -> None:
    hits = table.find_vehicle_aliases("D90 和 卫士90 都是同一台车")
    assert [h.matched_text for h in hits] == ["D90", "卫士90"]
    assert all(h.canonical_model == DEFENDER for h in hits)


def test_unknown_model_returns_empty_list(table: VehicleAliasTable) -> None:
    assert table.find_vehicle_aliases("Defender 110 的胎压") == []
    assert table.find_vehicle_aliases("未知车型的套件") == []
    assert table.find_vehicle_aliases("") == []


def test_empty_table_returns_empty_list() -> None:
    with VehicleAliasTable(":memory:") as alias_table:
        assert alias_table.find_vehicle_aliases("D90") == []


def test_conflicting_alias_is_rejected(table: VehicleAliasTable) -> None:
    with pytest.raises(AliasConflictError, match="已指向"):
        table.add_alias("Land Rover Defender 110", "d-90")
    hits = table.find_vehicle_aliases("D90")
    assert [h.canonical_model for h in hits] == [DEFENDER]


def test_same_alias_same_canonical_is_accepted_once(table: VehicleAliasTable) -> None:
    table.add_alias(DEFENDER, "defender 90")
    count = table._conn.execute("SELECT COUNT(*) FROM vehicle_alias WHERE match_key = 'defender90'")
    assert count.fetchone()[0] == 1


def test_blank_alias_or_canonical_is_rejected() -> None:
    with VehicleAliasTable(":memory:") as alias_table:
        with pytest.raises(ValueError):
            alias_table.add_alias(DEFENDER, " - ")
        with pytest.raises(ValueError):
            alias_table.add_alias("  ", "D90")


def test_alias_persists_in_sqlite_file(tmp_path: Path) -> None:
    db_path = tmp_path / "aliases.sqlite"
    with VehicleAliasTable(db_path) as first:
        first.add_alias(DEFENDER, "D90", source="fj_026")
    with VehicleAliasTable(db_path) as reopened:
        hits = reopened.find_vehicle_aliases("d90")
    assert [h.canonical_model for h in hits] == [DEFENDER]


# ---- 别名文件加载（任务 3.7 决定 4）----

REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_ALIAS_FILE = REPO_ROOT / "config" / "vehicle_aliases.yaml"


def _write_yaml(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "aliases.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_repository_alias_file_is_referenced_by_pipeline_config() -> None:
    from autmod.config import load_config

    config = load_config(REPO_ROOT / "config")

    assert config.pipeline.metadata.vehicle_alias_file == "config/vehicle_aliases.yaml"
    assert (REPO_ROOT / config.pipeline.metadata.vehicle_alias_file).is_file()


def test_repository_alias_file_keeps_original_demo_seeds() -> None:
    pairs = {(s.canonical_model, s.alias) for s in load_vehicle_alias_file(REPO_ALIAS_FILE)}

    for pair in [
        ("Land Rover Defender 90", "Defender 90"),
        ("Land Rover Defender 90", "D90"),
        ("Land Rover Defender 90", "卫士90"),
        ("丰田 FJ40", "FJ40"),
        ("丰田 FJ60", "FJ60"),
        ("丰田 FJ62", "FJ62"),
        ("丰田 FJ Cruiser", "FJ Cruiser"),
    ]:
        assert pair in pairs


@pytest.mark.parametrize(
    ("text", "canonical", "matched"),
    [
        ("FJ45 后桥", "丰田 FJ45", "FJ45"),
        ("适用于 FJ 45", "丰田 FJ45", "FJ 45"),
        ("Vehicle Application：FJ45LV Wagon", "丰田 FJ45", "FJ45LV"),
        ("FJ55V_Light Van", "丰田 FJ55", "FJ55V"),
        ("FJ55 站式车", "丰田 FJ55", "FJ55"),
        ("FJ80 3F 发动机", "丰田 FJ80", "FJ80"),
        ("Land Cruiser 80 for sale", "丰田 FJ80", "Land Cruiser 80"),
        ("LC60 车身", "丰田 FJ60", "LC60"),
        ("Land Cruiser 60 Vehicle Application", "丰田 FJ60", "Land Cruiser 60"),
        ("FJ25(3900)", "丰田 FJ25", "FJ25"),
        ("FJ43 medium wheelbase", "丰田 FJ43", "FJ43"),
        ("Land Cruiser 40 / FJ 40", "丰田 FJ40", "Land Cruiser 40"),
        ("Land Cruiser 100 for sale", "丰田 Land Cruiser 100", "Land Cruiser 100"),
        ("Toyota Land Cruiser J60 (1980-1990)", "丰田 FJ60", "J60"),
        ("Toyota Land Cruiser (J80)", "丰田 FJ80", "J80"),
        ("the J40 Series was equipped", "丰田 FJ40", "J40"),
        ("O. FZJ80 (1993-97) 4 Speed", "丰田 FJ80", "FZJ80"),
        ("Fits 1/98-2007 UZJ100", "丰田 Land Cruiser 100", "UZJ100"),
    ],
)
def test_corpus_observed_model_names_are_recognized(text: str, canonical: str, matched: str) -> None:
    with VehicleAliasTable(":memory:") as table:
        table.load_file(REPO_ALIAS_FILE, source="config/vehicle_aliases.yaml")
        hits = table.find_vehicle_aliases(text)

    assert [(h.canonical_model, h.matched_text) for h in hits][0] == (canonical, matched)


@pytest.mark.parametrize(
    "text",
    [
        "Land Cruiser 配件",  # 泛指全系列，不能对应到某个型号
        "陆地巡洋舰",  # 泛指全系列
        "LAND CRUISER LLC 1000 Commerce Parkway",  # 地址中的 LLC 1000 不是车型
        "034-03-FJ19-S",  # 零件号，不是车型
    ],
)
def test_generic_or_non_model_text_is_not_recognized(text: str) -> None:
    with VehicleAliasTable(":memory:") as table:
        table.load_file(REPO_ALIAS_FILE, source="config/vehicle_aliases.yaml")

        assert table.find_vehicle_aliases(text) == []


@pytest.mark.parametrize(
    ("text", "canonical", "matched"),
    [
        ("FJ42 变速箱", "丰田 FJ42", "FJ42"),
        ("fj-42 排气管", "丰田 FJ42", "fj-42"),  # 大小写与连字符被忽略
        ("Fj 42 Wagon", "丰田 FJ42", "Fj 42"),  # 空格被忽略
        ("Toyota FJ Cruiser 保险杠", "丰田 FJ Cruiser", "Toyota FJ"),
        ("toyota-fj 保险杠", "丰田 FJ Cruiser", "toyota-fj"),  # 大小写与连字符被忽略
        ("TOYOTA  FJ 轮胎", "丰田 FJ Cruiser", "TOYOTA  FJ"),  # 大小写与空格被忽略
        ("Toyota FJ40 排气管", "丰田 FJ40", "FJ40"),  # 新增 Toyota FJ 不影响 FJ40 的命中
    ],
)
def test_newly_added_aliases_are_recognized(text: str, canonical: str, matched: str) -> None:
    with VehicleAliasTable(":memory:") as table:
        table.load_file(REPO_ALIAS_FILE, source="config/vehicle_aliases.yaml")
        hits = table.find_vehicle_aliases(text)

    assert [(h.canonical_model, h.matched_text) for h in hits] == [(canonical, matched)]


def test_fj42_does_not_match_other_codes_with_same_digits() -> None:
    with VehicleAliasTable(":memory:") as table:
        table.load_file(REPO_ALIAS_FILE, source="config/vehicle_aliases.yaml")

        assert table.find_vehicle_aliases("BJ42 发动机") == []


def test_repository_alias_file_is_marked_as_demo_data() -> None:
    header = "\n".join(REPO_ALIAS_FILE.read_text(encoding="utf-8").splitlines()[:3])

    assert "演示用数据" in header


def test_loaded_file_drives_alias_matching(tmp_path: Path) -> None:
    path = _write_yaml(
        tmp_path,
        "schema_version: 1\n"
        "aliases:\n"
        "  - canonical: 丰田 FJ40\n"
        "    names: [FJ40, 'FJ 40']\n",
    )
    with VehicleAliasTable(":memory:") as table:
        assert table.load_file(path) == 2
        hits = table.find_vehicle_aliases("fj-40 的排气管")

    assert [(h.canonical_model, h.matched_text) for h in hits] == [("丰田 FJ40", "fj-40")]


def test_load_file_into_repository_table_hits_corpus_style_words() -> None:
    with VehicleAliasTable(":memory:") as table:
        table.load_file(REPO_ALIAS_FILE, source="config/vehicle_aliases.yaml")
        hits = table.find_vehicle_aliases("FJ40 与 卫士 90 的区别")

    assert [h.canonical_model for h in hits] == ["丰田 FJ40", "Land Rover Defender 90"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("aliases:\n  - canonical: A\n    names: [x]\n", "schema_version"),
        ("schema_version: 2\naliases:\n  - canonical: A\n    names: [x]\n", "schema_version"),
        ("schema_version: 1\naliases: []\n", "aliases 必须是非空列表"),
        ("schema_version: 1\naliases:\n  - canonical: A\n    names: []\n", "names 必须是非空列表"),
        ("schema_version: 1\naliases:\n  - canonical: ''\n    names: [x]\n", "canonical"),
        ("schema_version: 1\naliases:\n  - canonical: A\n    names: [' - ']\n", "写入"),
        ("- 只是一个列表\n", "顶层必须是映射"),
    ],
)
def test_malformed_alias_file_is_rejected_with_path(tmp_path: Path, body: str, message: str) -> None:
    path = _write_yaml(tmp_path, body)

    with pytest.raises(ValueError, match=message):
        with VehicleAliasTable(":memory:") as table:
            table.load_file(path)


def test_conflict_inside_file_is_reported_with_file_name(tmp_path: Path) -> None:
    path = _write_yaml(
        tmp_path,
        "schema_version: 1\n"
        "aliases:\n"
        "  - canonical: Model A\n"
        "    names: [D90]\n"
        "  - canonical: Model B\n"
        "    names: [d-90]\n",
    )

    with VehicleAliasTable(":memory:") as table:
        with pytest.raises(AliasConflictError, match="aliases.yaml"):
            table.load_file(path)
        hits = table.find_vehicle_aliases("D90")

    assert [h.canonical_model for h in hits] == ["Model A"]


def test_alias_table_can_be_queried_from_another_thread():
    """问答接口把引擎放进线程池执行；别名表在主线程创建，在工作线程里查询不能报错。

    别名表加载完成后只读，所以允许跨线程使用是安全的。
    """
    import threading

    from autmod.store.catalog import VehicleAliasTable

    table = VehicleAliasTable(":memory:")
    table.add_alias("Land Rover Defender 90", "D90")
    results: list = []
    errors: list = []

    def worker() -> None:
        try:
            results.append([h.canonical_model for h in table.find_vehicle_aliases("D90 刹车片")])
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert not errors, errors
    assert results == [["Land Rover Defender 90"]]
