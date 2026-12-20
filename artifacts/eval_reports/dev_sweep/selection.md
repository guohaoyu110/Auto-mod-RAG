# 开发集参数选择记录（任务 13.2）

只用开发集（split=dev，16 题：正例 10，负例 6）。没有运行测试集，测试集结果没有参与任何判断。

## 一、登记规则

在段 A 运行之前登记，之后没有修改。

1. **硬约束。** 开发集负例误答率不超过 `eval.max_false_answer_rate`。该值原为 null，按任务要求设为 0.10（演示验收标准），已写入 `config/pipeline.yaml`。开发集有 6 个负例，所以 0.10 实际要求 6 个负例全部拒答。
2. **排序。** 在满足硬约束的配置中，先比较正例 Hit@5，再比较 MRR，最后比较关键事实覆盖率。
3. **换默认值。** 变体相对默认组的配对差值 95% 区间不包含 0 时才更换默认值，否则保留默认值。`compare_metric` 取 Hit@5，它是规则 2 的首要指标。
4. **min_relevance 候选。** 从开发集 `top_vector_score` 的分布（正例和负例分别）中取 3 个分位点，另加默认值 0。
5. **min_filtered 不扫描。** 类别过滤默认关闭（`build_engine` 固定 `use_category=False`），回退不会触发，它对结果没有影响。
6. **SKU 命中块是否豁免阈值。** 本次不改代码，保持现状，作为待决定事项。
7. **演示约束（任务要求）。** 选中的阈值不能让任何演示问题拒答。

## 二、段 A：切块参数

运行：`artifacts/eval_reports/dev_sweep/20261220-032005-dev-experiments/`（对比表 `comparison.md`，各组报告在同目录的组名子目录中）。

每个切块变体单独重建索引到 `artifacts/index_builds/exp_<组名>/`，`build.json` 的 `failed_count` 均为 0。默认组使用 `latest`（891 块）。

| 组 | 块数 | Hit@1 | Hit@3 | Hit@5 | MRR | 关键事实 | 负例误答 | 价格一致（题数） |
|---|---|---|---|---|---|---|---|---|
| default（450/60/8） | 891 | 70.0% | 90.0% | 100.0% | 80.8% | 66.7% | 0/6 | 88.9%（9） |
| target_chars 300 | 1214 | 70.0% | 100.0% | 100.0% | 81.7% | 70.0% | 0/6 | 87.5%（8） |
| target_chars 700 | 664 | 70.0% | 100.0% | 100.0% | 81.7% | 66.7% | 0/6 | 90.0%（10） |
| overlap_chars 120 | 982 | 70.0% | 100.0% | 100.0% | 81.7% | 66.7% | 0/6 | 88.9%（9） |
| table_rows_per_chunk 4 | 965 | 50.0% | 90.0% | 100.0% | 70.8% | 71.7% | 0/6 | 87.5%（8） |
| table_rows_per_chunk 16 | 855 | 70.0% | 90.0% | 100.0% | 80.8% | 71.7% | 0/6 | 71.4%（7） |

与默认组的配对差值（该组减默认组，95% 区间）：

- **Hit@5：** 所有变体为 0，区间 [0, 0]，包含 0。
- **MRR：** target_chars 300、700 与 overlap_chars 120 为 +0.8 个百分点，区间 [0.0, +2.5]；table_rows 4 为 −10.0，区间 [−25.0, +0.8]；table_rows 16 为 0。+0.8 对应一道题的名次从第 4 变为第 3，区间下限正好为 0。
- **关键事实覆盖率：** target_chars 300 为 +3.3，区间 [−11.7, +20.0]；table_rows 4 与 16 为 +5.0，区间 [0.0, +15.0]；其余为 0。

“价格一致”的题数随切块变化，因为价格行的数量和切分不同，它不作为选择依据。

**结论：** 按规则 2 排序，target_chars 300 的 MRR 与关键事实最高，但按规则 3，Hit@5 的配对区间包含 0，不更换默认值。切块参数保留 450 / 60 / 8。

## 三、段 B：检索参数

运行：`artifacts/eval_reports/dev_sweep/20261220-032655-dev-experiments/`。切块参数为默认值，所有组共用 `latest` 索引，没有重建。

| 组 | Hit@1 | Hit@3 | Hit@5 | MRR | 关键事实 | 负例误答 |
|---|---|---|---|---|---|---|
| default（rrf_k 60，min_relevance 0） | 70.0% | 100.0% | 100.0% | 81.7% | 66.7% | 0/6 |
| rrf_k 20 | 70.0% | 90.0% | 100.0% | 80.8% | 70.0% | 0/6 |
| rrf_k 100 | 70.0% | 100.0% | 100.0% | 81.7% | 71.7% | 0/6 |
| min_relevance 0.6531 | 70.0% | 100.0% | 100.0% | 81.7% | 41.7% | 0/6 |
| min_relevance 0.6677 | 70.0% | 100.0% | 100.0% | 81.7% | 41.7% | 0/6 |
| min_relevance 0.7087 | 70.0% | 100.0% | 100.0% | 81.7% | 41.7% | 0/6 |

与默认组的配对差值：

- **rrf_k 20：** Hit@5 为 0；Hit@3 −10.0，区间 [−30.0, 0.0]；MRR −0.8，区间 [−2.5, 0.0]；关键事实 +3.3，区间 [−13.3, +18.3]。
- **rrf_k 100：** Hit@5 为 0；MRR 为 0；关键事实 +5.0，区间 [0.0, +15.0]。
- **三个 min_relevance 候选：** Hit@5 为 0；关键事实 −25.0，区间 [−50.0, 0.0]。

**同一个默认配置的两次运行结果不同。** 段 A 与段 B 中默认组的 Hit@3 分别为 90.0% 与 100.0%，MRR 分别为 80.8% 与 81.7%。问题改写调用对话模型，即使温度为 0，输出关键词也不完全确定（设计文档已记录）。因此开发集上约 10 个百分点以内的差异无法区分，选择时不以它作为依据。

**结论：** rrf_k 100 的关键事实覆盖率最高（71.7%），但 Hit@5 配对区间 [0, 0] 包含 0，按规则 3 不更换默认值。rrf_k 保留 60。三个 min_relevance 候选的 Hit@5 与默认相同，关键事实下降，且违反演示约束（第四节）。

## 四、选择结果与依据

| 参数 | 选中值 | 依据 |
|---|---|---|
| `chunking.target_chars` | 450（不变） | 规则 3：Hit@5 配对区间 [0, 0] 包含 0。 |
| `chunking.overlap_chars` | 60（不变） | 同上。120 的 MRR 与 300、700 相同，Hit@5 无差异。 |
| `chunking.table_rows_per_chunk` | 8（不变） | 同上。4 的 Hit@1 和 MRR 更低；16 的价格一致率更低（71.4%，7 题）。 |
| `retrieval.rrf_k` | 60（不变） | 规则 3：rrf_k 100 只在关键事实上略高，Hit@5 区间 [0, 0] 包含 0。 |
| `retrieval.min_relevance` | 0（不变，不拒答） | 见下：所有非零候选都违反演示约束，而且会大幅降低关键事实覆盖率。 |
| `retrieval.min_filtered` | 3（不变） | 规则 5，不扫描。 |
| `eval.max_false_answer_rate` | 0.10 | 规则 1 的登记设定（原为 null）。 |

**硬约束是否满足：** 满足。默认组在开发集负例上 6/6 拒答，误答率 0%。需要说明：这些拒答是模型按答案文字写出“知识库中没有找到”完成的，不是阈值起作用的结果。

**为什么不选非零阈值：**

- 要让所有有分数的负例都被拒答，阈值必须大于 0.708679（最高的负例分数）。候选值 0.7087 满足这一点，但它拒答 5/10 个开发集正例、6/10 个演示问题。
- 候选值 0.6531、0.6677 也各拒答 2 个和 3 个演示问题（demo_4、demo_5、demo_8），违反演示约束。
- 阈值不改变 Hit@K 和 MRR（证据仍然返回），只把答案换成拒答，所以开发集关键事实覆盖率从 66.7% 降到 41.7%。
- 分数无法区分两类：负例 0.485 到 0.709，正例 0.534 到 0.775，两者重叠。`top_vector_score` 不足以作为拒答依据。

## 五、演示问题检查

`scripts/check_demo_questions.py --runs 3`：10/10 通过，30 次运行全部通过。检查时的配置与选中值一致（阈值 0，`latest` 索引，`rrf_k` 60）。

## 六、min_relevance 候选值（登记于段 B 运行之前）

由默认 `latest` 索引的开发集 `top_vector_score` 得到（完整精度见 `top_scores_dev.json`）。

| 候选 | 取值 | 依据 |
|---|---|---|
| 默认 | 0 | 不拒答。 |
| 正例 P25 | 0.6531 | 正例 10 个分数的 25% 分位（线性插值 0.653108，取四位小数）。 |
| 负例 P50 | 0.6677 | 有分数的 5 个负例的中位数（0.667730）。 |
| 负例最大值 | 0.7087 | 负例最大分数 0.708679，向上取四位小数，使最高的负例也被拒答。 |

分数分布：

- 正例：0.5337、0.6062、0.6380、0.6985、0.7020、0.7155、0.7201、0.7347、0.7484、0.7751。
- 负例：0.4853、0.6510、0.6677、0.6966、0.7087；n035 是 SKU 未找到，不检索，没有分数。
- 演示问题：最低 demo_5 为 0.6372，最高 demo_10 为 0.7756。

`top_score_dist.py` 生成了这些分数。它只调用向量接口，不调用对话模型。

## 七、未选项与待决定事项

1. **SKU 命中块是否豁免阈值（规则 6）。** 未改代码。阈值为 0 时没有影响，但若将来启用阈值，需要先决定。
2. **`retrieval.min_relevance` 没有接入配置加载。** `config.py` 不读取这个键。引擎的阈值只通过 `build_engine(min_relevance=...)` 或实验组覆盖项传入，默认 0。选中值 0 与引擎默认一致，所以没有写入 `pipeline.yaml`，避免新增一个不被读取的键。若将来要启用阈值，需要在 `config.py` 与 `build_engine` 接线，这超出本次文件边界。
3. **`reranking.min_relevance_score`（0.5）未接线，未改动。** 它应被删除或注释。
4. **阈值在当前数据上不可用。** 开发集的分数无法分开正例和负例（第四节）。若要靠阈值拒答，需要更多负例或其他信号。
5. **开发集只有 16 题，结果有噪声。** 同一配置两次运行相差约 1 题的名次，所以本次没有把小于约 10 个百分点的差异当作选择依据。
6. **批量化未采用。** 每次请求 10 条文本（阿里百炼 `text-embedding-v3` 的上限）得到的向量与逐条调用的余弦相似度最低为 0.9999987，并非逐位相同，不满足“结果不变”的条件（`batch_equivalence_check.json`）。最终改为逐条请求、4 路并发，每个请求只含一段文本，与 `build_index` 发出的请求相同。单条请求重算的向量与已存向量的余弦相似度为 1.0。
7. **`latest` 索引未重建。** 默认切块不变，`latest` 仍是 891 块（构建版本 20261220_105000）。

## 八、改动的文件

- `config/pipeline.yaml`：`eval.max_false_answer_rate` 由 null 改为 0.10；`rrf_k` 与 `min_relevance` 的注释。数值未变。
- `config/experiments.yaml`：改为段 A 与段 B 的组，默认组与 `pipeline.yaml` 一致。移除了 `min_filtered` 组，以及此前未运行的 `min_relevance` 占位值（0.3、0.5）。
- `scripts/run_eval.py`：新增 `--report-root`；新增 `prewarm_embedding_cache`（4 路并发的单条向量预计算）。
- `tests/unit/test_run_eval.py`：新增预计算测试。
- `tests/unit/test_config.py`：项目配置中 `max_false_answer_rate` 的断言由 None 改为 0.1。
- `artifacts/eval_reports/dev_sweep/`：两次运行的报告、`top_scores_dev.json`、`top_score_dist.py`、`batch_equivalence_check.json`、`experiments_B.yaml`、本文件。
- `artifacts/index_builds/exp_*`：5 个切块变体索引。
- `artifacts/embed_cache.sqlite`：新增向量缓存行。
- `src/autmod/models/gateway.py`：曾尝试批量化，已撤回，与原来一致。

## 九、运行命令

```
env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python scripts/run_eval.py --split dev --experiments config/experiments.yaml --report-root artifacts/eval_reports/dev_sweep   # 段 A（运行时文件只含默认组与切块组；段 B 的组之后才加入，重跑会一并运行段 B 的组）
env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python scripts/run_eval.py --split dev --experiments artifacts/eval_reports/dev_sweep/experiments_B.yaml --report-root artifacts/eval_reports/dev_sweep   # 段 B
env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python artifacts/eval_reports/dev_sweep/top_score_dist.py   # 分数分布
env -i HOME="$HOME" PATH="$PATH" PYTHONPATH=src .venv/bin/python scripts/check_demo_questions.py --runs 3   # 演示检查
```
