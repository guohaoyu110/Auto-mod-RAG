# 检索检查点（任务 7.8）

- 运行时间：2026-12-20T10:52:57
- 索引构建版本：20261220_105000（891 个知识块）
- 向量模型：text-embedding-v3；配置哈希：fd799221f732
- 未调用：对话模型（问题改写未运行）、答案生成器
- 查询向量调用：7 次（只对需要检索的题目）

## 结果

- 通过 10 / 10 个检查点，失败 0 个
- 逐项检查：77 / 77 项通过

| 编号 | 问题 | 意图 | 候选来源（向量路 / 关键词路 / SKU 路） | 过滤条件 | 回退 | 结果 |
|---|---|---|---|---|---|---|
| CP01 | 卫士90能不能装刹车片？ | needs_clarification | 未检索 | 无 | — | 通过 |
| CP02 | 2015 款 D90 能不能装 BRK-1234A？ | answer | 适配路 20 / 关键词 20 / SKU 4 | 车型:['Land Rover Defender 90']；年款:[2015] | 未触发 | 通过 |
| CP03 | 2020款 D90 能不能装 BRK-1234A？ | answer | 适配路 20 / 关键词 20 / SKU 4 | 车型:['Land Rover Defender 90']；年款:[2020] | 未触发 | 通过 |
| CP04 | BRK-1234A 多少钱？ | answer | 通用路 20 / 关键词 4 / SKU 4 | 无 | 未触发 | 通过 |
| CP05 | brk1234a 多少钱？ | answer | 通用路 20 / 关键词 4 / SKU 4 | 无 | 未触发 | 通过 |
| CP06 | BRK-9999 多少钱？ | sku_not_found | 未检索 | 无 | — | 通过 |
| CP07 | BRK-1234 多少钱？ | sku_ambiguous | 未检索 | 无 | — | 通过 |
| CP08 | 我的 FJ40 想换前碟刹，要注意啥？ | answer | 适配路 20 / 关键词 20 / SKU 0 | 车型:['丰田 FJ40'] | 未触发 | 通过 |
| CP09 | 改装件装完之后，螺栓扭矩要不要复查？ | answer | 通用路 20 / 关键词 6 / SKU 0 | 无 | 未触发 | 通过 |
| CP10 | Defender 90 2.4T 能不能装 BRK-1234A？ | answer | 适配路 20 / 关键词 20 / SKU 4 | 车型:['Land Rover Defender 90']；配置:['2.4T'] | 未触发 | 通过 |

## 失败项详情

无。

## 各题 RRF 融合后前 10 名

### CP02 2015 款 D90 能不能装 BRK-1234A？

| 名次 | chunk_id | 来源文件 | 候选来源 | 向量名次 | 关键词名次 | RRF 分 |
|---|---|---|---|---|---|---|
| 1 | 86107f608529cf6b#0000 | demo_088_csv_shop_price_list.csv | 适配路、SKU路、关键词路 | 2 | 2 | 0.032258 |
| 2 | 6da4e53947f87fae#0000 | demo_089_xlsx_fitment_table.xlsx | 适配路、SKU路、关键词路 | 1 | 1 | 0.032787 |
| 3 | e12b6afeb3836082#0002 | demo_090_md_brk1234a_install_guide.md | 适配路、SKU路、关键词路 | 5 | 5 | 0.030769 |
| 4 | af9437e845d8f496#0002 | demo_091_md_brake_troubleshooting_faq.md | 适配路、SKU路、关键词路 | 4 | 7 | 0.03055 |
| 5 | e12b6afeb3836082#0000 | demo_090_md_brk1234a_install_guide.md | 适配路、关键词路 | 3 | 3 | 0.031746 |
| 6 | 3d6cc4f03f2691cd#0000 | fj_070_xlsx_sor_front_axle_other_parts.xlsx | 适配路、关键词路 | 6 | 14 | 0.028665 |
| 7 | e12b6afeb3836082#0003 | demo_090_md_brk1234a_install_guide.md | 关键词路 | — | 4 | 0.015625 |
| 8 | e12b6afeb3836082#0001 | demo_090_md_brk1234a_install_guide.md | 关键词路 | — | 6 | 0.015152 |
| 9 | aa0c58fe7600d3f9#0000 | fj_002_pdf_bodyarmor_winch_plate_install.pdf | 适配路 | 7 | — | 0.014925 |
| 10 | ded5c7055943896d#0001 | fj_079_csv_mock_parts_5.csv | 适配路 | 8 | — | 0.014706 |

### CP03 2020款 D90 能不能装 BRK-1234A？

| 名次 | chunk_id | 来源文件 | 候选来源 | 向量名次 | 关键词名次 | RRF 分 |
|---|---|---|---|---|---|---|
| 1 | 86107f608529cf6b#0000 | demo_088_csv_shop_price_list.csv | 适配路、SKU路、关键词路 | 2 | 2 | 0.032258 |
| 2 | 6da4e53947f87fae#0000 | demo_089_xlsx_fitment_table.xlsx | 适配路、SKU路、关键词路 | 1 | 1 | 0.032787 |
| 3 | e12b6afeb3836082#0002 | demo_090_md_brk1234a_install_guide.md | 适配路、SKU路、关键词路 | 5 | 5 | 0.030769 |
| 4 | af9437e845d8f496#0002 | demo_091_md_brake_troubleshooting_faq.md | 适配路、SKU路、关键词路 | 4 | 7 | 0.03055 |
| 5 | e12b6afeb3836082#0000 | demo_090_md_brk1234a_install_guide.md | 适配路、关键词路 | 3 | 3 | 0.031746 |
| 6 | 3d6cc4f03f2691cd#0000 | fj_070_xlsx_sor_front_axle_other_parts.xlsx | 适配路、关键词路 | 6 | 14 | 0.028665 |
| 7 | e12b6afeb3836082#0003 | demo_090_md_brk1234a_install_guide.md | 关键词路 | — | 4 | 0.015625 |
| 8 | e12b6afeb3836082#0001 | demo_090_md_brk1234a_install_guide.md | 关键词路 | — | 6 | 0.015152 |
| 9 | ded5c7055943896d#0001 | fj_079_csv_mock_parts_5.csv | 适配路 | 7 | — | 0.014925 |
| 10 | aa0c58fe7600d3f9#0000 | fj_002_pdf_bodyarmor_winch_plate_install.pdf | 适配路 | 8 | — | 0.014706 |

### CP04 BRK-1234A 多少钱？

| 名次 | chunk_id | 来源文件 | 候选来源 | 向量名次 | 关键词名次 | RRF 分 |
|---|---|---|---|---|---|---|
| 1 | 86107f608529cf6b#0000 | demo_088_csv_shop_price_list.csv | 通用路、SKU路、关键词路 | 1 | 3 | 0.032266 |
| 2 | 6da4e53947f87fae#0000 | demo_089_xlsx_fitment_table.xlsx | 通用路、SKU路、关键词路 | 15 | 2 | 0.029462 |
| 3 | e12b6afeb3836082#0002 | demo_090_md_brk1234a_install_guide.md | SKU路、关键词路 | — | 4 | 0.015625 |
| 4 | af9437e845d8f496#0002 | demo_091_md_brake_troubleshooting_faq.md | 通用路、SKU路、关键词路 | 2 | 1 | 0.032522 |
| 5 | ded5c7055943896d#0001 | fj_079_csv_mock_parts_5.csv | 通用路 | 3 | — | 0.015873 |
| 6 | 481e7dd7ad35f838#0001 | fj_078_csv_mock_parts_4.csv | 通用路 | 4 | — | 0.015625 |
| 7 | 66201b4376f34acf#0001 | fj_073_csv_mock_parts_1.csv | 通用路 | 5 | — | 0.015385 |
| 8 | 66201b4376f34acf#0000 | fj_073_csv_mock_parts_1.csv | 通用路 | 6 | — | 0.015152 |
| 9 | 7aea3d277277e589#0001 | fj_077_xlsx_mock_parts_2.xlsx | 通用路 | 7 | — | 0.014925 |
| 10 | 7aea3d277277e589#0000 | fj_077_xlsx_mock_parts_2.xlsx | 通用路 | 8 | — | 0.014706 |

### CP05 brk1234a 多少钱？

| 名次 | chunk_id | 来源文件 | 候选来源 | 向量名次 | 关键词名次 | RRF 分 |
|---|---|---|---|---|---|---|
| 1 | 86107f608529cf6b#0000 | demo_088_csv_shop_price_list.csv | 通用路、SKU路、关键词路 | 1 | 3 | 0.032266 |
| 2 | 6da4e53947f87fae#0000 | demo_089_xlsx_fitment_table.xlsx | SKU路、关键词路 | — | 2 | 0.016129 |
| 3 | e12b6afeb3836082#0002 | demo_090_md_brk1234a_install_guide.md | SKU路、关键词路 | — | 4 | 0.015625 |
| 4 | af9437e845d8f496#0002 | demo_091_md_brake_troubleshooting_faq.md | 通用路、SKU路、关键词路 | 2 | 1 | 0.032522 |
| 5 | ded5c7055943896d#0001 | fj_079_csv_mock_parts_5.csv | 通用路 | 3 | — | 0.015873 |
| 6 | 66201b4376f34acf#0000 | fj_073_csv_mock_parts_1.csv | 通用路 | 4 | — | 0.015625 |
| 7 | 66201b4376f34acf#0001 | fj_073_csv_mock_parts_1.csv | 通用路 | 5 | — | 0.015385 |
| 8 | 481e7dd7ad35f838#0001 | fj_078_csv_mock_parts_4.csv | 通用路 | 6 | — | 0.015152 |
| 9 | 43fb0d45811f855b#0000 | fj_074_csv_mock_parts_2.csv | 通用路 | 7 | — | 0.014925 |
| 10 | 7aea3d277277e589#0000 | fj_077_xlsx_mock_parts_2.xlsx | 通用路 | 8 | — | 0.014706 |

### CP08 我的 FJ40 想换前碟刹，要注意啥？

| 名次 | chunk_id | 来源文件 | 候选来源 | 向量名次 | 关键词名次 | RRF 分 |
|---|---|---|---|---|---|---|
| 1 | e12b6afeb3836082#0001 | demo_090_md_brk1234a_install_guide.md | 适配路、关键词路 | 2 | 2 | 0.032258 |
| 2 | e12b6afeb3836082#0003 | demo_090_md_brk1234a_install_guide.md | 适配路 | 1 | — | 0.016393 |
| 3 | 86107f608529cf6b#0001 | demo_088_csv_shop_price_list.csv | 关键词路 | — | 1 | 0.016393 |
| 4 | bde553836a0360e6#0021 | fj_054_pptx_restoring_fj40_guide.pptx | 适配路 | 3 | — | 0.015873 |
| 5 | 6da4e53947f87fae#0000 | demo_089_xlsx_fitment_table.xlsx | 关键词路 | — | 3 | 0.015873 |
| 6 | 96769e1ee5d94aa0#0000 | fj_004_pdf_fj40_front_disc_brake_conversion.pdf | 适配路 | 4 | — | 0.015625 |
| 7 | 7193f1f437fe3d2f#0072 | fj_039_md_ccot_fj40_body_parts.md | 关键词路 | — | 4 | 0.015625 |
| 8 | 9e8bc942b234fb84#0056 | fj_055_pptx_flexmotor_fj40_review.pptx | 适配路 | 5 | — | 0.015385 |
| 9 | 7193f1f437fe3d2f#0032 | fj_039_md_ccot_fj40_body_parts.md | 关键词路 | — | 5 | 0.015385 |
| 10 | 96769e1ee5d94aa0#0001 | fj_004_pdf_fj40_front_disc_brake_conversion.pdf | 适配路 | 6 | — | 0.015152 |

### CP09 改装件装完之后，螺栓扭矩要不要复查？

| 名次 | chunk_id | 来源文件 | 候选来源 | 向量名次 | 关键词名次 | RRF 分 |
|---|---|---|---|---|---|---|
| 1 | af9437e845d8f496#0000 | demo_091_md_brake_troubleshooting_faq.md | 通用路、关键词路 | 9 | 2 | 0.030622 |
| 2 | e12b6afeb3836082#0001 | demo_090_md_brk1234a_install_guide.md | 通用路、关键词路 | 11 | 3 | 0.029958 |
| 3 | e12b6afeb3836082#0002 | demo_090_md_brk1234a_install_guide.md | 通用路、关键词路 | 15 | 1 | 0.029727 |
| 4 | e12b6afeb3836082#0003 | demo_090_md_brk1234a_install_guide.md | 通用路 | 1 | — | 0.016393 |
| 5 | 96769e1ee5d94aa0#0015 | fj_004_pdf_fj40_front_disc_brake_conversion.pdf | 通用路 | 2 | — | 0.016129 |
| 6 | f18f51019db4b6a5#0033 | fj_003_pdf_fj_cruiser_tube_bumper_install.pdf | 通用路 | 3 | — | 0.015873 |
| 7 | af9437e845d8f496#0001 | demo_091_md_brake_troubleshooting_faq.md | 通用路 | 4 | — | 0.015625 |
| 8 | 6da4e53947f87fae#0000 | demo_089_xlsx_fitment_table.xlsx | 关键词路 | — | 4 | 0.015625 |
| 9 | f2abeab53bd7eab1#0016 | fj_001_pdf_bodyarmor_bumper_install.pdf | 通用路 | 5 | — | 0.015385 |
| 10 | ff566c16b5b8c575#0000 | fj_072_txt_zh_wiki_landcruiser.txt | 关键词路 | — | 5 | 0.015385 |

### CP10 Defender 90 2.4T 能不能装 BRK-1234A？

| 名次 | chunk_id | 来源文件 | 候选来源 | 向量名次 | 关键词名次 | RRF 分 |
|---|---|---|---|---|---|---|
| 1 | 86107f608529cf6b#0000 | demo_088_csv_shop_price_list.csv | 适配路、SKU路、关键词路 | 2 | 2 | 0.032258 |
| 2 | 6da4e53947f87fae#0000 | demo_089_xlsx_fitment_table.xlsx | 适配路、SKU路、关键词路 | 1 | 1 | 0.032787 |
| 3 | e12b6afeb3836082#0002 | demo_090_md_brk1234a_install_guide.md | 适配路、SKU路、关键词路 | 5 | 5 | 0.030769 |
| 4 | af9437e845d8f496#0002 | demo_091_md_brake_troubleshooting_faq.md | 适配路、SKU路、关键词路 | 4 | 7 | 0.03055 |
| 5 | e12b6afeb3836082#0000 | demo_090_md_brk1234a_install_guide.md | 适配路、关键词路 | 3 | 3 | 0.031746 |
| 6 | 3d6cc4f03f2691cd#0000 | fj_070_xlsx_sor_front_axle_other_parts.xlsx | 适配路、关键词路 | 6 | 14 | 0.028665 |
| 7 | e12b6afeb3836082#0003 | demo_090_md_brk1234a_install_guide.md | 关键词路 | — | 4 | 0.015625 |
| 8 | e12b6afeb3836082#0001 | demo_090_md_brk1234a_install_guide.md | 关键词路 | — | 6 | 0.015152 |
| 9 | aa0c58fe7600d3f9#0000 | fj_002_pdf_bodyarmor_winch_plate_install.pdf | 适配路 | 7 | — | 0.014925 |
| 10 | ded5c7055943896d#0001 | fj_079_csv_mock_parts_5.csv | 适配路 | 8 | — | 0.014706 |

## 说明与局限

- 问题改写未运行：对话模型不参与本检查，关键词路只使用别名替换后的原问题。问答流程中的改写会让结果在重复提问时变化。
- 适配路与通用路不是两次独立排序：车型过滤作用于同一条向量排序。记录中的“适配路”表示该题有车型过滤，“通用路”表示没有车型。
- 类别过滤默认关闭（src/autmod/query/candidates.py），所以本次运行中回退标记不会触发。回退逻辑没有在这里测试。
- 检查 7.10 只用于“问题只有一个 SKU、没有车型、年款、配置”的题目（CP04、CP05）。其他题目的关键词路会因为车型等其他词得分为正，7.10 的字面要求不适用于这些题目。
- RRF 排名前 10 名指 SKU 纳入之后的最终证据排序（与检索器输出一致）。SKU 纳入的块最多占一半名额，与检索器规则一致。
