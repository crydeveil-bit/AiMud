# T-M2 校验器性能实测（bench/results.md）

## 1. 环境与口径

- 机器：Windows 10 Pro 本机（AMD Ryzen 7 4800H，16 GB 内存），CPython 3.12.16（uv 管理的虚拟环境），单进程单线程。
- 校验器版本：仓库 HEAD `400df27` 时的 `src/aimud/validator`（`validate(..., timings=dict)` 产出各阶段耗时）。
- 手写剧本：`fixtures/handwritten/scenario.json`，sha256 前 12 位 `f40ab2a85041`（已提交版本，728,004 个状态）。
  SMALL_SCALE + SMALL_METRICS。注意：本表之前的 905,340 状态（约 140 秒）是 T-F2 进行中的旧版本，不再使用。
- F1：`fixtures/micro/scenario.json`（sha256 前 12 位 `029aa83c9c6b`），`fixtures/micro/scale.json` + `metrics.json`。
- 放大实验：`bench/scale_up.py` 生成，规模配置为相应放宽的 ScaleConfig（`*.scale.json`）；`*.b5m.scale.json` 仅把 `state_budget` 提到 5,000,000。
- 「状态」= 可达状态数（stats 的 `state_count`）；「合成」= 注定转移分析（doom）里产生的合成状态数。
  预算 `state_budget` 计的是 状态 + 合成状态（见 E_STATE_BUDGET 文案）。
- 耗时：不开 tracemalloc 的单次运行（`--no-memory`）；各阶段耗时来自 `validate(..., timings=)`；`properties.*` 是 `properties` 的子阶段，不重复计入总耗时。
- 内存，两种口径：
  1. tracemalloc（`--memory-only`）：峰值 = 运行期间 tracemalloc 峰值减去运行前基线；Analysis 内存 = validate 返回时的当前值减去丢弃 Analysis/Report 并 `gc.collect()` 之后的当前值（只由 Analysis 持有的存活 Python 对象）。tracemalloc 使运行慢 2–3 倍，大场景超过 10 分钟上限而无数据（表中「timeout」）。
  2. RSS（`--rss`，ctypes 调 `GetProcessMemoryInfo`，无依赖）：峰值 = `PeakWorkingSetSize`（含解释器与剧本加载底噪约 35 MB）；Analysis 近似 = validate 返回后 WorkingSetSize 减去调用前 WorkingSetSize（Analysis 仍被持有、搜索期 Graph 已释放；含未还给 OS 的分配器碎片，故是近似，通常略高于 tracemalloc 口径）。
  F1 交叉验证：tracemalloc Analysis 65 MB，RSS 近似 82 MB（高约 25%，与分配器碎片 / 未计入 tracemalloc 的内部结构相符）；峰值 tracemalloc 84 MB（净增）对 RSS 峰值 123 MB（含约 35 MB 底噪）。
  遇到 E_STATE_BUDGET 中止的运行，其 Analysis 列无意义（Analysis 为 None），RSS 峰值反映中止那一刻搜索期的内存。

## 2. 汇总表（全部运行）

| 名称 | 场景 | 行为 | flag | ticks | 预算 | 状态 | 转移 | 合成 | 总耗时 s | tracemalloc 峰值 MB | tracemalloc Analysis MB | RSS 峰值 MB | RSS Analysis MB | 结果 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| f1 | 4 | 22 | 6 | 4 | 1M | 41,158 | 83,563 | 17,188 | 5.6 | 84 | 65 | 123 | 82 | 通过 |
| handwritten (f40ab2a85041) | 10 | 65 | 4 | 6 | 1M | 728,004 | 2,749,438 | 0 | 109.8 | timeout | - | 2,227 | 1,968 | 通过 |
| f1_x2 | 6 | 35 | 9 | 4 | 1M | 234,086 | 412,651 | 271,088 | 38.4 | 539 | 352 | - | - | 通过 |
| f1_x4 | 10 | 61 | 15 | 4 | 1M | - | - | - | 73.7（中止） | 1,684 | - | - | - | E_STATE_BUDGET |
| f1_x4_b5m | 10 | 61 | 15 | 4 | 5M | 947,329 | 1,538,971 | 1,525,573 | 184.3 | timeout | - | 2,654 | 2,369 | 通过 |
| f1_flags2 | 4 | 26 | 8 | 4 | 1M | 95,720 | 208,318 | 56,178 | 18.8 | 221 | 167 | - | - | 通过 |
| f1_flags4 | 4 | 30 | 10 | 4 | 1M | 209,411 | 480,538 | 160,225 | 60.2 | 521 | 381 | - | - | 通过 |
| f1_flags8 | 4 | 38 | 14 | 4 | 1M | - | - | - | 114.3（中止） | timeout | - | 2,101 | - | E_STATE_BUDGET |
| f1_flags8_b5m | 4 | 38 | 14 | 4 | 5M | 857,125 | 2,155,133 | 959,747 | 450.0 | timeout | - | 2,605 | 2,384 | 通过 |
| f1_t2 (ticks 8) | 4 | 22 | 6 | 8 | 1M | 533,236 | 1,049,279 | 0 | 43.9 | 994 | 813 | - | - | 通过 |
| f1_t3 (ticks 12) | 4 | 22 | 6 | 12 | 1M | - | - | - | 60.6（中止） | 1,570 | - | - | - | E_STATE_BUDGET |
| f1_t3_b5m | 4 | 22 | 6 | 12 | 5M | 1,115,156 | 2,151,903 | 0 | 89.8 | timeout 未测 | - | 2,186 | 1,887 | 通过 |
| f1_x2_t2 (x2 + ticks 8) | 6 | 35 | 9 | 8 | 1M | - | - | - | 67.7（中止） | 1,707 | - | - | - | E_STATE_BUDGET |
| f1_x2_t2_b5m | 6 | 35 | 9 | 8 | 5M | - | - | - | 409.8（中止） | - | - | 9,642 | - | E_STATE_BUDGET（500 万预算也超；搜索在 410 s 时越过 5,000,000 个状态） |

各运行的 error 码：除表中标注的 E_STATE_BUDGET 外均为空；所有运行 warning 为空。
f1_t3_b5m 的 tracemalloc 未测（上一版 scale 的 ticks 范围不含 12，报 E_DIM_LIMIT，已修正并重跑，只补了计时与 RSS）。
注：F1 在 `--no-memory` 单次运行中总耗时 5.6 s（验收 ≤ 10 秒，满足）。

## 3. 各阶段耗时（秒，不开 tracemalloc）

| 名称 | v3 | search | properties | 其中 dist | reach | safe_luck | doom | plugin_graph | doom 占总耗时 |
|---|---|---|---|---|---|---|---|---|---|
| f1 | 0.00 | 3.01 | 2.59 | 0.07 | 0.12 | 0.19 | 2.23 | 0.00 | 40% |
| handwritten | 0.00 | 90.48 | 19.07 | 2.69 | 3.73 | 6.53 | 6.10 | 0.04 | 6% |
| f1_x2 | 0.00 | 15.36 | 23.00 | 0.37 | 0.82 | 1.05 | 20.75 | 0.00 | 54% |
| f1_x4_b5m | 0.00 | 60.52 | 123.64 | 1.44 | 3.65 | 4.17 | 114.37 | 0.00 | 62% |
| f1_flags2 | 0.00 | 7.33 | 11.46 | 0.17 | 0.32 | 0.46 | 10.51 | 0.00 | 56% |
| f1_flags4 | 0.00 | 17.37 | 42.75 | 0.38 | 0.78 | 1.13 | 40.45 | 0.00 | 67% |
| f1_flags8_b5m | 0.00 | 78.07 | 371.73 | 1.88 | 4.04 | 5.01 | 360.78 | 0.00 | 80% |
| f1_t2 | 0.00 | 34.13 | 9.62 | 1.34 | 1.97 | 2.88 | 3.42 | 0.00 | 8% |
| f1_t3_b5m | 0.00 | 66.97 | 22.57 | 2.90 | 4.18 | 5.97 | 9.49 | 0.00 | 11% |

中止的运行：f1_x4 在 search 60.8 s + properties 11.8 s 处触发预算（预算在 properties 的 doom 阶段被击穿）；f1_flags8 search 76.7 s + properties 36.3 s；f1_t3 在 search 60.6 s 触发；f1_x2_t2 search 67.7 s；f1_x2_t2_b5m search 409.8 s（均未走完）。

## 4. 放大实验增长表

放大方式见 `bench/scale_up.py` 文档字符串：副本块 = 由 SC_archive 与 SC_platform 探索类行为克隆的 2 个场景（局部知识 / flag / 事件 / 叠加段落全部改名为局部 ID），抉择点、终局、打断不复制，ticks 不变。每个块增加 2 个场景、13 个行为、3 个 flag。ticks 放大：时间格从 4 拉到 8 / 12（steps_per_tick 不变，总步数 8 → 16 / 24）。flag 实验：只在 SC_platform 增加 n 对可逆 flag 的「置位 / 复位」行为。

| 变体 | 倍数说明 | 场景 | 行为 | flag | 状态（不含合成） | 状态 + 合成 | 状态相对 F1 | 总耗时 s | s / 状态（总状态含合成） | RSS Analysis KB / 状态 | doom 占比 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| f1 | 1× | 4 | 22 | 6 | 41,158 | 58,346 | 1.0× | 5.6 | 96 µs | 2.0 KB | 40% |
| f1_x2 | 场景 2× | 6 | 35 | 9 | 234,086 | 505,174 | 5.7× | 38.4 | 76 µs | 1.5 KB（tracemalloc 口径） | 54% |
| f1_x4_b5m | 场景 4× | 10 | 61 | 15 | 947,329 | 2,472,902 | 23× | 184.3 | 75 µs | 2.5 KB（按非合成状态）/ 1.0 KB（按总状态） | 62% |
| f1_flags2 | +2 flag | 4 | 26 | 8 | 95,720 | 151,898 | 2.3× | 18.8 | 124 µs | - | 56% |
| f1_flags4 | +4 flag | 4 | 30 | 10 | 209,411 | 369,636 | 5.1× | 60.2 | 163 µs | - | 67% |
| f1_flags8_b5m | +8 flag | 4 | 38 | 14 | 857,125 | 1,816,872 | 21× | 450.0 | 248 µs | 2.8 KB（按非合成状态）/ 1.3 KB（按总状态） | 80% |
| f1_t2 | ticks 2×（8） | 4 | 22 | 6 | 533,236 | 533,236 | 13× | 43.9 | 82 µs | - | 8% |
| f1_t3_b5m | ticks 3×（12） | 4 | 22 | 6 | 1,115,156 | 1,115,156 | 27× | 89.8 | 81 µs | 1.7 KB | 11% |
| f1_x2_t2_b5m | 场景 2× 且 ticks 2× | 6 | 35 | 9 | > 5,000,000（预算击穿，中止） | - | - | 409.8（中止） | - | - | - |
| handwritten | 参照：手写剧本 | 10 | 65 | 4 | 728,004 | 728,004 | - | 109.8 | 151 µs | 2.8 KB | 6% |

说明：
- 「s / 状态」按状态 + 合成状态之和折算；handwritten 无合成状态。「KB / 状态」默认按非合成状态数（`Analysis.states` 的条数）折算，因为 Analysis 只保留这些状态；括号内另给按总状态折算的数。
- 状态数不随场景数线性增长：2× 场景 → 5.7× 状态，4× → 23× 状态（场景间可交错访问、局部 flag 组合相乘，受 8 步总预算截断）。flag 与 ticks 同样超线性：+8 对可逆 flag → 21×；ticks 3× → 27×。
- 合成状态量（doom 子图）随可逆 flag 与重复可达的场景组合暴涨；在 ticks 放大或无「注定失败」可达点的剧本中为 0。
- 不同变体的每状态耗时在 75–250 µs 区间；每状态 Analysis 内存约 1.5–2.8 KB（RSS 近似口径，含碎片）。
- 峰值 RSS 约为 Analysis 常驻 + 搜索期间图结构，约 1.1–1.3 倍；中止运行的峰值可远大于常驻（f1_x2_t2_b5m 峰值 9.6 GB，16 GB 机器）。

## 5. 客观数据摘要

1. F1（41,158 状态 / 83,563 转移 / 17,188 合成状态）全量 validate 5.6 s（search 3.0 s，properties 2.6 s），Analysis 约 65 MB（tracemalloc）/ 82 MB（RSS 近似），RSS 峰值 123 MB。
2. 手写剧本（f40ab2a85041）728,004 状态、2,749,438 转移、无合成状态，总耗时 109.8 s，其中 search 90.5 s（占 82%）；RSS 峰值 2,227 MB，Analysis 近似 1,968 MB（约 2.8 KB / 状态）。
3. 在 SMALL_SCALE 的 `state_budget = 1,000,000`（状态 + 合成状态之和）下：F1 副本 4× 场景、+8 对可逆 flag、ticks 3×、场景 2× 加 ticks 2× 均触发 E_STATE_BUDGET（耗时 60–114 s 后中止）；预算提到 5,000,000 后，场景 4×、+8 flag、ticks 3× 分别以 947k / 857k / 1.12M 状态通过（耗时 184 / 450 / 90 s，RSS 峰值 2.7 / 2.6 / 2.2 GB）；场景 2× 且 ticks 2× 在 5,000,000 预算下仍被击穿（410 s，RSS 峰值 9.6 GB）。
4. 状态数对三个维度都是超线性：场景 2× → 5.7×，4× → 23×；可逆 flag +2 / +4 / +8 → 2.3× / 5.1× / 21×；ticks 2× / 3× → 13× / 27×。同样增加一倍的时间预算（总步数），状态增长（13×）比增加一倍场景（5.7×）更快；场景 2× 与 ticks 2× 叠加则超过 5,000,000 预算。
5. 每状态耗时（含合成）约 75–250 µs，每状态 Analysis 内存约 1.5–2.8 KB（RSS 近似）；两者随剧本形态变化，大致不随状态数变化，故总耗时与内存近似线性随状态数增长。
6. 合成状态（doom 阶段）在含大量可逆 flag 的变体里主导耗时：f1_flags8_b5m 的 `properties.doom` 360.8 s，占总耗时 80%，合成状态 959,747 个；ticks 放大的变体与手写剧本无合成状态，耗时主要在 search（占 60–83%）。
7. `properties` 的其余子阶段（dist / reach / safe_luck）在所有运行里合计不超过 20 s。V3 静态检查与插件 graph_checks 均 < 0.1 s。
8. tracemalloc 使运行慢约 2–3 倍：对 handwritten、f1_x4_b5m、f1_flags8_b5m、f1_x2_t2 超过 10 分钟上限未得数据；这些场景用 RSS 口径。

## 6. 重新生成与复现

```bash
UV="$APPDATA/Python/Python311/Scripts/uv.exe"
uv run python bench/scale_up.py                 # 生成 bench/generated/*.json 与 *.scale.json（确定性）
uv run python bench/run_validate.py <scenario.json> [--scale s.json] [--metrics m.json] [--no-memory] [--json]
uv run python bench/run_validate.py <scenario.json> --scale s.json --rss --json   # RSS 内存口径
uv run python bench/run_validate.py <scenario.json> --scale s.json --memory-only  # tracemalloc 口径（慢）
bash bench/run_suite.sh      # 依次跑全部（计时 + tracemalloc），结果在 bench/results/*.json
bash bench/run_rss.sh; bash bench/run_t3.sh; bash bench/run_b5m.sh   # RSS 补跑与 500 万预算补跑
uv run python bench/make_results.py             # 把 bench/results 汇总成表
```

`*.b5m.scale.json` 是把对应 `*.scale.json` 的 `state_budget` 改为 5,000,000（`f1_t3`、`f1_x4`、`f1_x2_t2`、`f1_flags8` 各一份；若 `bench/generated` 被清空，用 sed 或脚本从 `*.scale.json` 重建）。
`bench/generated/*.json` 单个均 < 1 MB（最大约 94 KB），已保留。`bench/results/*.err`（空文件）已删除。
