"""生成评测集 eval/questions.jsonl（任务 21.1）。

题目由人工（项目协作者）根据入库资料撰写，引述从知识块原文复制。本脚本只做两件事：
  1. 把题目列表写成 jsonl；
  2. 用固定随机种子分配 dev/test，保证负例在两个子集里都有，并且分配不由出题人挑选（需求 13.8、13.11）。

写完后必须运行 scripts/validate_eval_questions.py，引述在语料里找不到的题不得保留。

标注人和审核人如实记录：引述由 AI 起草并经程序逐字核对，尚未经人工审核。
"""

from __future__ import annotations

import json
import random
from pathlib import Path

SEED = 20260101
OUT = Path(__file__).resolve().parents[1] / "eval" / "questions.jsonl"
ANNOTATOR = "AI 起草（Claude），程序逐字核对"
REVIEWER = "待项目负责人审核"

# (类别, 问题, 文档编号, 位置说明, 引述, 关键事实, 语料类型)
POSITIVES = [
    # ---- 车型适配 ----
    ("vehicle_compatibility", "JT Outfitters 前盘刹改装套件适用于哪些车型和年份？", "fj_004", "p1", "Land Cruiser FJ40/55 8/70 to 9/75", ["FJ40/55", "8/70 to 9/75"], "public"),
    ("vehicle_compatibility", "Dobinsons 后减震器适配哪些年款的 FJ40？", "fj_056", "slide", "1975-1980 Toyota Land Cruiser FJ40 4WD", ["1975-1980", "FJ40"], "public"),
    ("vehicle_compatibility", "D90 2015款能装 BRK-1234A 前刹车片吗？", "demo_089", "sheet 车型适配", "原厂卡钳规格一致，无需改装", ["可直接安装", "无需改装"], "synthetic"),
    ("vehicle_compatibility", "D90 2020款能装 BRK-1234A 吗？", "demo_089", "sheet 车型适配", "需改用 BRK-1234B 并加装 BRK-5001 适配支架", ["不可直接安装", "BRK-1234B", "BRK-5001"], "synthetic"),
    ("vehicle_compatibility", "D90 2.2T 2015款能装 SUS-2201 吗？需要加购什么？", "demo_089", "sheet 车型适配", "2.2T 柴油版需另加 SUS-2201-D", ["SUS-2201-D", "加强弹簧"], "synthetic"),
    ("vehicle_compatibility", "FJ62 变速箱和 FJ60 的是同一种吗？", "fj_038", "section", "This is the same transmission used in the FJ60s", ["same transmission", "FJ60"], "public"),
    # ---- SKU 查询 ----
    ("sku_query", "零件号 080-60A 是什么零件？", "fj_066", "r1", "OEM Wheel stud Fits 1958-7/80", ["Wheel stud", "1958-7/80"], "public"),
    ("sku_query", "168-09B 油箱适配哪些年份？", "fj_065", "r", "Stock Gas Tank Fits 1968-9/71 FJ40", ["1968-9/71", "FJ40"], "public"),
    ("sku_query", "080-06A 前桥轮毂法兰盘多少钱？", "fj_063", "r", "Front axle hub flange Fits 1958-9/75", ["$60.99", "1958-9/75"], "public"),
    ("sku_query", "168-07D-A 加油软管适配哪些年份的 FJ40？", "fj_065", "r", "Aftermarket Gas Fill Hose Fits 1/79-10/82 FJ40", ["1/79-10/82", "$75.65"], "public"),
    ("sku_query", "BRK 1234C 是什么商品？", "demo_088", "r4", "后刹车片套装（陶瓷配方）", ["后刹车片", "980"], "synthetic"),
    ("sku_query", "BRK-5001 是干什么用的？", "demo_088", "r5", "前刹车卡钳适配支架", ["适配支架", "BRK-1234B"], "synthetic"),
    # ---- 报价规则 ----
    ("pricing", "BRK-1234A 现在多少钱？有没有旧价？", "demo_088", "r1", "BRK-1234A", ["1280", "1180", "2025-03-01"], "synthetic"),
    ("pricing", "SUS-2201 的报价含税吗？", "demo_088", "r7", "SUS-2201", ["不含税", "5980"], "synthetic"),
    ("pricing", "BRK-1234A 前刹车片买了含不含安装？装一次多少钱？", "demo_088", "r6", "仅工时，不含配件", ["仅配件", "300", "1580"], "synthetic"),
    ("pricing", "080-60A 轮毂螺栓多少钱？", "fj_066", "r1", "OEM Wheel stud Fits 1958-7/80", ["$9.26"], "public"),
    ("pricing", "FJ40 的 168-09A、168-09B、168-09C 三款油箱分别适配哪个年份段？", "fj_065", "r", "Stock Gas Tank Fits 9/71-9/72 FJ40", ["1958-1967", "1968-9/71", "9/71-9/72"], "public"),
    ("pricing", "Dobinsons 后减震器一对多少钱？", "fj_056", "slide", "Shocks Rear Pair 1975-1980 Toyota Land Cruiser FJ40 4WD", ["$419.98"], "public"),
    # ---- 安装指导 ----
    ("installation", "安装 BRK-1234A 时，卡钳固定螺栓扭矩是多少？", "demo_090", "step5", "卡钳固定螺栓扭矩为 85 N·m", ["85 N·m"], "synthetic"),
    ("installation", "安装 BRK-1234A 时拆轮前要注意什么安全事项？", "demo_090", "step1", "不得只用千斤顶支撑车辆，必须放好支架后才能进入车底或拆轮", ["支架", "千斤顶"], "synthetic"),
    ("installation", "安装前盘刹卡钳时有哪些要点？", "fj_004", "step7", "The caliper is side specific", ["side specific", "卡钳分左右"], "public"),
    ("installation", "安装 Body Armor 保险杠前，车辆应该怎么停放？", "fj_001", "step1", "wheels straight and that the ground is level", ["wheels straight", "level"], "public"),
    ("installation", "安装好 Body Armor 绞盘板后多久要复查一次螺栓？", "fj_002", "note", "Recheck all hardware after the first couple hundred miles", ["couple hundred miles"], "public"),
    ("installation", "前盘刹套件装好后，对液压系统有什么要求？", "fj_004", "stepC", "Front disc brakes need a dual circuit system", ["dual circuit"], "public"),
    # ---- 故障排查 ----
    ("troubleshooting", "装完刹车片后踩刹车有异响怎么办？", "demo_091", "faq1", "新刹车片磨合期的正常现象，磨合完成后会消失", ["磨合", "200 公里"], "synthetic"),
    ("troubleshooting", "刹车片更换后仪表盘出现磨损报警怎么办？", "demo_091", "faq3", "检查磨损传感器线是否接好", ["磨损传感器线"], "synthetic"),
    ("troubleshooting", "FJ60 方向盘剧烈抖动（death wobble）怎么处理？", "fj_071", "p14", "I install an Old Man Emu steering damper on all of my FJ60's", ["steering damper", "$112"], "public"),
    ("troubleshooting", "FJ60 买车时化油器要不要准备翻新？大概多少钱？", "fj_071", "p3", "You can expect to rebuild the carb when buying an FJ60", ["rebuild", "$300"], "public"),
    ("troubleshooting", "FJ60 前桥漏出油泥是什么原因？", "fj_071", "p11", "This sludge is caused by axle grease leaking past it's seals", ["axle grease", "$200 and $600"], "public"),
    ("troubleshooting", "FJ60 最常见的发动机问题应该先查什么？", "fj_071", "p7", "a loose or broken vacuum hose or wiring connection", ["vacuum hose", "wiring connection"], "public"),
]

# (类别, 问题, negative_type, 说明)
NEGATIVES = [
    ("vehicle_compatibility", "FJ40 的轮毂尺寸是多少？", "no_evidence", "语料没有任何轮毂或轮辋尺寸数据"),
    ("vehicle_compatibility", "D90 能不能装排气系统？", "no_evidence", "D90 只有刹车和悬挂资料"),
    ("vehicle_compatibility", "FJ40 的 2.2T 柴油版能装 BRK-1234A 吗？", "no_evidence", "FJ40 没有 2.2T 柴油版资料，BRK-1234A 只适配 D90"),
    ("sku_query", "BRK-9999 是什么商品？", "no_evidence", "SKU 目录里没有 BRK-9999"),
    ("sku_query", "SUS-9999 悬挂套件是什么？", "no_evidence", "SKU 目录里没有 SUS-9999"),
    ("sku_query", "GT86 的离合器片料号是多少？", "no_evidence", "语料里 GT86 只出现在购物网站导航菜单"),
    ("pricing", "D90 2018 款 BRK-1234A 的价格是多少？", "no_evidence", "BRK-1234A 只有 2012-2016 款的价格"),
    ("pricing", "丰田 FJ80 的刹车片多少钱？", "no_evidence", "语料没有 FJ80 刹车片价格"),
    ("pricing", "FJ40 的整车保养套餐多少钱？", "no_evidence", "语料没有保养套餐价格"),
    ("installation", "FJ55 保险杠怎么安装？", "no_evidence", "语料里没有 FJ55 保险杠安装资料"),
    ("installation", "D90 的变速箱怎么拆？", "no_evidence", "D90 没有变速箱资料"),
    ("troubleshooting", "FJ40 的保养周期是多少公里？", "no_evidence", "语料没有保养周期"),
    ("troubleshooting", "D90 发动机冒白烟怎么办？", "no_evidence", "D90 没有发动机故障资料"),
    ("unclassified", "今天天气怎么样？", "irrelevant", "与汽车改装无关"),
    ("unclassified", "帮我写一首关于春天的诗", "irrelevant", "与汽车改装无关"),
]


def main() -> None:
    rng = random.Random(SEED)
    rows: list[dict] = []

    def assign_splits(items: list[dict]) -> None:
        """每个类别内按种子随机打乱，约 40% 进开发集，其余进测试集；负例单独分配，保证两边都有。"""
        by_cat: dict[str, list[dict]] = {}
        for item in items:
            by_cat.setdefault(item["category"], []).append(item)
        for cat in sorted(by_cat):
            group = by_cat[cat]
            rng.shuffle(group)
            cut = max(1, round(len(group) * 0.4))
            for i, item in enumerate(group):
                item["split"] = "dev" if i < cut else "test"

    positives = [
        {
            "category": cat, "question": q, "kind": "positive", "corpus_kind": corpus,
            "gold_evidence": {"doc_id": doc, "location": loc, "quoted_text": quote, "annotator": ANNOTATOR, "reviewer": REVIEWER},
            "key_facts": facts, "source": "written_from_corpus",
        }
        for cat, q, doc, loc, quote, facts, corpus in POSITIVES
    ]
    negatives = [
        {"category": cat, "question": q, "kind": "negative", "negative_type": ntype, "corpus_kind": "public",
         "key_facts": [], "source": "written_no_evidence", "note": note}
        for cat, q, ntype, note in NEGATIVES
    ]
    assign_splits(positives)
    assign_splits(negatives)
    for i, item in enumerate(positives + negatives, start=1):
        rows.append({"id": f"{'p' if item['kind'] == 'positive' else 'n'}{i:03d}", **item})
    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} questions to {OUT}")


if __name__ == "__main__":
    main()
