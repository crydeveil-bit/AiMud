# AiMud 契约 2.0 迁移与分幕性能验收

2026-12-13 · P1-pre · 对照代码 `fe0dd68` · 集成基线 `5757819`

**所有样本的全图峰值均低于 1 GB。《沉钟镇》单幕 42.551 秒，超过 30 秒上限 12.551 秒。** 同机 1.0 到 2.0 的保留内存估算从 3,318 降至 493 字节/真实状态。三幕压力骨架最慢一幕 3.200 秒。分幕对照、迁移回归与发行资格分别判定。

## 1. 同机单进程实测

Apple M4，32 GiB，macOS 26.5.2 arm64，CPython 3.12.15。每个输入启动一个独立进程，单线程单次完整 `validate`，不开 tracemalloc，不含解析、迁移、参照图、模拟与写盘。使用固定场景摘要，完整小数和各幕采样数见 [原始数据](p1_pre/)。MB 和 GB 分别取 10⁶ 和 10⁹ 字节。

| 输入 | 真实状态 | 合成状态 | 全程秒 | 公共秒 | 峰值 RSS MB | 保留增量 MB | 字节/状态 | 最慢幕 ≤30s | 峰值 ≤1GB |
|---|---:|---:|---:|---:|---:|---:|---:|:---:|:---:|
| [望乡站](p1_pre/micro-bench.json) | 41,158 | 20,891 | 1.905 | 0.078 | 68.452 | 24.920 | 605.5 | 是 | 是 |
| [沉钟镇](p1_pre/handwritten-bench.json) | 728,004 | 0 | 44.843 | 2.292 | 403.702 | 359.088 | 493.3 | **否** | 是 |
| [无舌钟三幕正例](p1_pre/positive-bench.json) | 645 | 0 | 0.017 | 0.003 | 43.844 | 0.590 | 914.5 | 是 | 是 |
| [三幕压力骨架](p1_pre/stress-bench.json) | 146,873 | 0 | 6.234 | 0.497 | 104.071 | 60.146 | 409.5 | 是 | 是 |

- 整图峰值用 macOS `getrusage(RUSAGE_SELF).ru_maxrss`，含进程底噪。保留增量取持有 Analysis 和 Report 时 GC 后的当前 RSS 减建图前 RSS，再除以真实状态数。这个近似量包含分配器碎片、已释放合成缓存留下的驻留页和固定开销。小图分母较小，波动更大。按 <500 字节/状态目标，沉钟镇和压力骨架达到，望乡站和三幕正例未达到。
- 以当前源幕累计正向展开、逆序性质及合成搜索的独占时间。公共时间为全程减三项合计，包含 V3、索引、插件、指标和其他公共工作。表内时间单位为秒。各行独立取整。
- 活动 RSS 在相应幕工作时采样整个进程，包含其他已驻留的幕，不能求和。使用进程 CPU 定时器，正例间隔 0.5 ms，其他 10 ms。逐幕保留增量是估计值，边列按源幕叶数分摊，剩余常驻增量按幕内状态数分摊。全图峰值独立于采样频率。

| 输入 / 源幕 | 真实状态 / 叶 | 合成状态 / 叶 | 正向 | 逆序 | 合成 | 幕合计 | 活动 RSS MB | 保留估计 MB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 望乡站 · main | 41,158 / 83,563 | 20,891 / 50,241 | 1.25285 | 0.05574 | 0.51870 | 1.82728 | 68.420 | 24.920 |
| 沉钟镇 · main | 728,004 / 2,749,438 | 0 / 0 | 39.47978 | 3.07086 | 0 | 42.55063 | 401.474 | 359.088 |
| 正例 · A | 50 / 116 | 0 / 0 | 0.00226 | 0.00016 | 0 | 0.00241 | 43.483 | 0.046 |
| 正例 · B | 155 / 259 | 0 / 0 | 0.00415 | 0.00031 | 0 | 0.00445 | 43.729 | 0.142 |
| 正例 · C | 440 / 500 | 0 / 0 | 0.00660 | 0.00061 | 0 | 0.00721 | 43.794 | 0.401 |
| 压力 · A | 12,096 / 38,864 | 0 / 0 | 0.51822 | 0.05068 | 0 | 0.56890 | 101.057 | 5.036 |
| 压力 · B | 58,937 / 220,710 | 0 / 0 | 2.94542 | 0.25452 | 0 | 3.19994 | 101.089 | 24.953 |
| 压力 · C | 75,840 / 136,832 | 0 / 0 | 1.80769 | 0.16025 | 0 | 1.96794 | 101.155 | 30.157 |

[压力骨架](stress_acts.py)从三幕正例生成，每幕 2 格 × 6 步，分别增加 5、6、5 个可独立置位的标志及上限 6、4、2 的进度变量。所有变体保持双开局和 `acts_test` 预算。两份三幕输入的三个 `W_HOOK_EXCLUSIVE` 分别报告钩子专属可见、可选、已执行动作。压力样本只代表当前技术骨架，未测试正式中档生成批次。

### 超时热点与 L1 决策

- [同机旧版](p1_pre/handwritten-bench-v1.json)的《沉钟镇》用时 47.614 秒、峰值 2,476.409 MB、每状态 3,318.0 字节。2.0 峰值下降 83.7%，保留增量下降 85.1%。原 Phase 0 的约 2.8 KB/状态来自 Windows 主机，原记录附在文末，跨机时间不用于计算改善比例。
- 本次该幕 92.8% 的幕内时间用于正向展开，剩余 7.2% 用于逆序性质。无合成搜索。公共时间中插件图检查占 2.067 秒。这一幕超过 15 万状态软目标，触发 `W_ACT_STATES`，未触及百万状态预算。即使去掉公共时间和全部逆序开销，正向本身仍超 30 秒。
- 保持逆序开销不变，正向需要压至 26.929 秒以内，约需 1.47 倍吞吐。建议 L1 优先评估 M1 后继枚举、M2 接收叶与键驻留的分段剖析，再决定是否引入 Rust/Cython。未调整预算、删减分支或改写解释器。

## 2. 分幕与迁移

《无舌钟》参照图 6,553 状态 / 7,810 叶，投影图 645 / 875。独立 π 比对状态覆盖、菜单、转移和渲染、性质、裁剪后文本取样、同路径量与结算、故障互重放、开局来源、扩展指标与门禁。29 对路径均比较实际重放与结算。正例跑满 17 组 × 500 局。七类负例见 [增量夹具](../fixtures/acts/negative.json) 和 [断言](../tests/acts/test_negative.py)，含 256 叶通过、257 叶拒绝及跨幕前进和回退故障。

两份 1.0 原件与补录只读。对照脚本按步数分层，将每一状态的键、菜单、全部有序转移、答案、事件、故障、变体与共有性质写入 SHA-256 摘要。另在建图时逐叶记录结果和事件的文本位、变体序号。黄金生成使用 1.0 的完整分支支持集，概率权重只用于实际模拟。两份样本真实状态与转移数均同表，零故障，逐层摘要一致。望乡站合成状态从 17,188 增至 20,891，2.0 要求合成搜索不得短路。两份样本均通过菜单保底和抉择后果回归。

**发行边界。** 望乡站使用原 4 格 8 步技术配置、空阈值表和字数上限检查。沉钟镇采用正式 D2 注册表，数值硬门通过，完整 TEXT 拒绝 `OV_bridge__bowls` 的第 0 项（`E_TEXT_DEAD_VARIANT`）。原件要求石桥与 `KN_where` 同时出现，线索只在下埠授予，图中无返回石桥的可行路径。[原样板说明](../fixtures/handwritten/design.md#L520)记载的改用 `KN_bound` 尚未体现在原件。回归明确验证这一拒绝，不修改样板，两份报告的 `release_eligible` 均为 0。

### 模拟数值差异

每格 500 局，种子 20261211。1.0 用原 4 策略，2.0 每份样板均为 3 角色 × 5 策略，共 7,500 局。下表采用空装开局，显示值取整不参与阈值比较。完整矩阵与收益明细可查 [望乡站 1.0](p1_pre/micro-v1.json) / [2.0](p1_pre/micro-v2.json) 和 [沉钟镇 1.0](p1_pre/handwritten-v1.json) / [2.0](p1_pre/handwritten-v2.json)。

| 指标 | 望乡站 1.0 | 望乡站 2.0 | 沉钟镇 1.0 | 沉钟镇 2.0 |
|---|---:|---:|---:|---:|
| 知情真结局率 | 32.8% | 31.4% | 83.6% | 83.6% |
| 贪心真结局率 | 35.2% | 31.4% | 6.8% | 6.2% |
| 知情减贪心 | −0.024 | 0 | 0.768 | 0.774 |
| 贪心平均回合 | 8 | 8 | 23.080 | 23.152 |
| 知情平均回合 | 8 | 8 | 23.228 | 23.370 |
| 路径多样性 | 0 | 0 | 0.576689 | 0.582902 |
| 选项密度 / 信息干旱 p90 / 结局数 | 5 / 2 / 4 | 5 / 2 / 4 | 7 / 5 / 4 | 7 / 5 / 4 |
| 弱角色知情真结局率 | — | 31.4% | — | 64.4% |
| 强角色知情减贪心 | — | 0 | — | 0.882 |
| 回合字数 p95 | — | 63 | — | 229 |
| 保底撤离收益比 | — | 0 | — | 0.095799 |

两份样板均无钩子，`hook_knowledge_gap` 不适用。`mid_divergence` 尚未定义。望乡站基线速通 500 局均为零关键知识真结局，重复收益每局 2 分。真实试玩的恢复局数、新角色替代率、死亡损失率和首训恢复局数需独立玩家记录。模型盲测与生成流水线不在本阶段，未用模拟胜率推断泄题情况。

## 3. 复现

从仓库根目录按顺序运行。新基准仅用 Python 标准库、项目依赖和 macOS 或 Linux 的进程内存接口。验证计时和 RSS 在角色矩阵开始前封存。旧版基准使用同一个虚拟环境，从 Git 导出旧源码至临时目录。全仓 pytest 只读已提交的结构金样与数值报告，无需导出旧源码。

```bash
uv sync
uv run python bench/run_p1_pre.py handwritten --matrix
uv run python bench/run_p1_pre.py micro --matrix
uv run python bench/run_p1_pre.py positive
uv run python bench/run_p1_pre.py stress
uv run pytest tests/acts tests/migrations -q

old=$(mktemp -d)
git archive fe0dd68 src/aimud | tar -xf - -C "$old"
PYTHONPATH="$old/src" .venv/bin/python bench/legacy_p1_pre.py
PYTHONPATH="$old/src" .venv/bin/python tests/migrations/generate_v1.py
PYTHONPATH="$old/src" .venv/bin/python -m aimud.sim check fixtures/handwritten/scenario.json \
  --json > bench/p1_pre/handwritten-v1.json
PYTHONPATH="$old/src" .venv/bin/python -m aimud.sim check fixtures/micro/scenario.json \
  --scale fixtures/micro/scale.json --metrics fixtures/micro/metrics.json \
  --json > bench/p1_pre/micro-v1.json
```

---

<details>
<summary>Phase 0 原始基准与旧版复现命令（保留历史口径）</summary>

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

</details>
