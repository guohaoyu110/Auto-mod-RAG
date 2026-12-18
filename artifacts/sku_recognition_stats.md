# SKU 编码识别：语料统计（任务 3.3 返工）

只读统计。未修改 corpus、manifest 或任何源文档。

## 范围与口径

- 文档：corpus/manifest.yaml 中的 35 份，全部解析成功。
- 片段：经 remove_repeated_lines 清洗后的 3004 个片段，对每个片段的 text 运行 `KnownSkuRecognizer.scan`。
- 命中次数：每次出现计一次。同一编码出现在多个片段或多份文档中（例如同一零件表的 csv 与 xlsx 版本）时，重复计入。

## 各类命中数量

| 类别 | 命中次数 | 去重标准化编码数 | 含命中的片段数 |
|---|---|---|---|
| A 原厂编号 `\d{5}-\d{5}` | 219 | 90 | 109 |
| B 供应商编号（两种形式合计：短形式 `\d{3}-\d{2}[A-Z]` 218 次，长形式 `\d{3}-\d{2}-[A-Z0-9]{2,6}-[A-Z0-9]{1,4}` 1 次） | 219 | 96 | 200 |
| C 已知前缀编号 | 0 | 0 | 0 |

B 类合计 219 次、去重 96 种。C 类在语料中没有任何命中：语料里没有 BRK、SUS、EXH、ECU 等前缀后接数字的编码，所以 C 类目前没有语料验证。

## 命中最多的前 10 个候选（供人工核对）

| 次数 | 原始写法 | 标准化 | 类别 | 来源文件（首次出现） |
|---|---|---|---|---|
| 8 | 168-11B | 16811B | B | fj_042_txt_sor_fj60_fuel_tank_parts.txt |
| 8 | 034-01F | 03401F | B | fj_064_csv_sor_engine_block_parts.csv |
| 8 | 034-01G | 03401G | B | fj_064_csv_sor_engine_block_parts.csv |
| 8 | 034-03B | 03403B | B | fj_067_xlsx_sor_engine_ring_set.xlsx |
| 7 | 034-01A | 03401A | B | fj_064_csv_sor_engine_block_parts.csv |
| 7 | 034-03C | 03403C | B | fj_067_xlsx_sor_engine_ring_set.xlsx |
| 6 | 034-01D | 03401D | B | fj_064_csv_sor_engine_block_parts.csv |
| 6 | 034-01H | 03401H | B | fj_064_csv_sor_engine_block_parts.csv |
| 6 | 034-01J | 03401J | B | fj_064_csv_sor_engine_block_parts.csv |
| 6 | 168-20A | 16820A | B | fj_065_csv_sor_fuel_tank_parts.csv |

A 类的最高次数是 4，例如 15115-56030、15122-56030、15121-56030、41204-60010。

## 按文件的命中分布

| 文件 | A | B |
|---|---|---|
| fj_025_pdf_toyota_gr_fj40_revival_parts.pdf | 173 | 0 |
| fj_032_pdf_toyota_gr_fj60_revival_parts.pdf | 46 | 0 |
| fj_064_csv_sor_engine_block_parts.csv | 0 | 61 |
| fj_065_csv_sor_fuel_tank_parts.csv | 0 | 46 |
| fj_067_xlsx_sor_engine_ring_set.xlsx | 0 | 38 |
| fj_070_xlsx_sor_front_axle_other_parts.xlsx | 0 | 24 |
| fj_066_xlsx_sor_front_axle_wheel_stud.xlsx | 0 | 22 |
| fj_063_csv_sor_front_axle_parts.csv | 0 | 19 |
| fj_042_txt_sor_fj60_fuel_tank_parts.txt | 0 | 9 |

## 人工核对要点

- B 类命中全部来自 SOR 零件表，前缀集中在 034、168、080 三组。前 10 个候选都是 B 类短形式。
- A 类命中全部来自两份 Toyota 复刻件 PDF。
- 在已看过的范围内（前 10 候选与各文件的命中来源）没有发现明显误判，日期、年款区间、100-20 PSI 和车型代号都没有命中。其余候选未逐条核对，语料中的 B 类共 96 种编码，需要人工抽查。
- 已知局限：C 类的数字段允许空格分隔并附带字母数字尾缀（例如 `ECU 1234 2025`）。若前缀后面紧跟英文单词，例如 "BRK 1234 and"，尾缀会吞掉单词。语料中 C 类没有命中，所以这一点尚未在语料中出现。
