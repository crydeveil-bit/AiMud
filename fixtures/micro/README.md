# 微型夹具 F1：望乡站

用途：M1（解释器）、M2（校验器）、M3（模拟器）的单元测试、变异测试与压测。文本极简，重在覆盖 C0 的全部语义。
题材为雾中废弃小站，调查原型。文件：`scenario.json`（一个 `Scenario`）、`scale.json`（测试专用放宽的 `ScaleConfig`）、`metrics.json`（`thresholds` 为空，只计算指标值）。
V1 / V2 由 `tests/contracts/test_fixture_micro.py` 保证；V3 / V4 由 T-M2 确认。

## 1. 覆盖表（与任务书第 3 节逐行对应）

| 语义 | 任务书要求 | F1 中的落点 |
|---|---|---|
| 规模 | 3–4 个 normal 场景 + 1 个 interrupt 场景；行为 15–25 个；2 幕 | normal：`SC_platform`、`SC_archive`、`SC_well`；interrupt：`SC_whisper`；行为 22 个（7 + 7 + 6 + 2）；幕 `AT_arrival`、`AT_descent` |
| 时间 | `ticks = 4`，`steps_per_tick = 2`；最后一格事件 `end_scenario(fail)`；倒数两格各有征兆事件 | `time = {4, 2}`；第 4 格 `EV_tick_last_train` 含 `end_scenario(ED_fail_last_train)`（fail 结局）；第 3 格 `EV_tick_fog`、第 4 格 `EV_tick_last_train` 均 `is_doom_omen = true` |
| 检定 | 至少一个 `[success, failure, partial]`，一个 `[success, failure]` | 三结果：`AC_platform__count_shoes`（`RQ_perception`）、`AC_well__measure_rope`（`RQ_physique`）；二结果：`AC_archive__read_ledger`（`RQ_lore`） |
| 代价与态度 | 1 个 cost（3 档）+ 1 个 disposition（3 档）；至少一个跨档事件 | `CS_dread`（平静 / 不安 / 动摇，跨档事件 `EV_dread_peak`）；`DP_stationmaster`（敌意 / 戒备 / 默许，跨档事件 `EV_keeper_nods`） |
| 事件 | once 条件事件、on_edge 条件事件、局部事件、级联深度 2 | once：`EV_smoke`、`EV_bell`；on_edge：`EV_lamp_flicker`；局部：`EV_platform__footprints`；级联：`AC_archive__burn_ledger` → `EV_smoke`（深度 1，设 `FL_bell_rung`）→ `EV_bell`（深度 2） |
| 打断 | 一个行为 `enter_interrupt`；打断场景有恒可用的 `exit_interrupt` 行为 | `AC_platform__answer_voice` 进入 `SC_whisper`；`AC_whisper__cover_ears`（恒可用，`exit_interrupt`）；`AC_whisper__listen` 亦以 `exit_interrupt` 结尾 |
| 变量 | progress 主线、item、可逆与不可逆 flag、局部知识 | progress：`PG_descent`（`progress_spines`）；item：`IT_old_ticket`；可逆 flag：`FL_lamp_lit`、`FL_burned`、`FL_bell_rung`；不可逆 flag：`FL_ledger_settled`、`FL_well_answered`、`FL_keeper_blessing`；局部知识：`KN_platform__wet_soles` |
| 纯展示 | 1 个纯展示行为，其 `visible_when` 含负极性 `has` | `AC_archive__look_portrait`（`time_cost = 0`），`visible_when = not(has KN_ledger_names)` |
| 文本 | 多变体 `TextVariant`、叠加段落、场景 first_visit / revisit 不同 | 多变体：`SC_well` 首访、`AC_well__call_stationmaster` 的 label、`EV_smoke` 的 text；叠加段落：`OV_archive__smoke`；四个场景的 first_visit 与 revisit 均不同 |
| 调查原型 | 2 个结论；mid、final 抉择点各 1 个、各 3 个候选；final 依赖的知识各有 ≥2 条独立途径 | 结论：`CN_station_debt`、`CN_well_name`（多层）；`CP_ledger`（mid）、`CP_well`（final）；独立途径见第 5 节 |
| 结局 | true_end、survive、fail 各至少一个 | `ED_true_name`（true_end）、`ED_survive_dawn`（survive）、`ED_fail_last_train`、`ED_fail_drowned`（fail） |

## 2. 各元素为覆盖哪条语义而设

### 场景

| 场景 | 设置目的 |
|---|---|
| `SC_platform` | 起始场景；局部知识、局部事件、进入打断、可见性与可用性分离的行为 |
| `SC_archive` | 中段抉择点所在；叠加段落；纯展示行为；知识的第二途径 |
| `SC_well` | 第二幕；终局抉择点所在；多变体首访文本；结局出口 |
| `SC_whisper` | 打断场景；恒可用的 `exit_interrupt` 行为；知识的第二途径 |

### 行为

| 行为 | 覆盖语义 |
|---|---|
| `AC_platform__read_board` | `KN_ledger_names` 的途径 A；once 行为带知识效果 |
| `AC_platform__count_shoes` | 三结果检定；授予局部知识；cost_tag；`KN_missing_count` 的途径 A |
| `AC_platform__examine_stairs` | `add_progress`，推进主线 |
| `AC_platform__descend` | `enabled_when = progress_cmp`；`move_to` 进入第二幕（`visible_when` 为真但不可用的情形） |
| `AC_platform__to_archive` | 恒可用；场景间导航 |
| `AC_platform__answer_voice` | `enter_interrupt`；disposition_tag 降 |
| `AC_platform__light_lamp` | 可逆 flag；`visible_when = flag == false`；触发 `EV_lamp_flicker` 的 on_edge |
| `AC_archive__read_ledger` | 二结果检定；`KN_ledger_names` 的途径 B；failure 带 cost_tag |
| `AC_archive__find_receipt` | `KN_well_rope` 的途径 A |
| `AC_archive__burn_ledger` | mid 候选；设可逆 flag `FL_burned`，触发级联事件与叠加段落 |
| `AC_archive__shrine_ledger` | mid 候选（正确）；disposition_tag 升，可推动 `DP_stationmaster` 跨档 |
| `AC_archive__keep_ledger` | mid 候选；`give_item`；使 `AC_well__call_stationmaster` 的 label 变体生效 |
| `AC_archive__back` | 恒可用；返回导航 |
| `AC_archive__look_portrait` | 纯展示行为；负极性 `has` |
| `AC_well__measure_rope` | 三结果检定；`KN_well_rope` 的途径 B；heavy 代价 |
| `AC_well__call_stationmaster` | final 候选（正确）；`end_scenario(true_end)`；多变体 label |
| `AC_well__call_child` / `AC_well__call_self` | final 候选（错误）；`end_scenario(fail)` |
| `AC_well__cut_rope` | 保底出口；`end_scenario(survive)`，不依赖任何知识 |
| `AC_well__wait` | 恒可用的空耗时行为；用于超时失败路径 |
| `AC_whisper__listen` | once 行为在打断中授予知识；`KN_missing_count` 的途径 B |
| `AC_whisper__cover_ears` | 打断场景恒可用的 `exit_interrupt` |

### 事件

| 事件 | 覆盖语义 |
|---|---|
| `EV_tick_wind` | 格事件；写可逆 flag，使 `EV_lamp_flicker` 的 on_edge 可重复触发 |
| `EV_tick_fog` | 倒数第二格征兆（`is_doom_omen`） |
| `EV_tick_last_train` | 最后一格；`end_scenario(fail)`；征兆 |
| `EV_dread_peak` | `CS_dread` 升至第 2 档的跨档事件 |
| `EV_keeper_nods` | `DP_stationmaster` 升至第 2 档的跨档事件，写不可逆 flag |
| `EV_smoke` | once 条件事件；级联第 1 层；多变体文本；带 cost_tag |
| `EV_bell` | once 条件事件；级联第 2 层 |
| `EV_lamp_flicker` | on_edge 条件事件 |
| `EV_platform__footprints` | 局部事件，`when = all[at_scene, has 局部知识]` |

### 变量

| 变量 | 覆盖语义 |
|---|---|
| `KN_ledger_names`、`KN_missing_count`、`KN_well_rope` | 全局知识；各有两条独立途径；`CN_station_debt`、`CN_well_name` 的支撑 |
| `KN_platform__wet_soles` | 局部知识，只能由 `SC_platform` 的行为授予，被局部事件引用 |
| `PG_descent` | progress 与 `progress_spines`；`enabled_when` 的比较对象；也是 `AT_arrival` 的接口变量 |
| `IT_old_ticket` | item；`item_cmp` 驱动文本变体 |
| `FL_lamp_lit` / `FL_burned` / `FL_bell_rung` | 可逆 flag |
| `FL_ledger_settled` / `FL_well_answered` | 不可逆 flag，兼作两个抉择点的 `consume_flag` |
| `FL_keeper_blessing` | 不可逆 flag，由跨档事件设置 |
| `CS_dread` | cost；3 档；跨档事件 |
| `DP_stationmaster` | disposition；3 档，initial 为 1（中档）；跨档事件 |

## 3. 预期通关路径

每步耗时 1，纯展示行为耗时 0。总预算 8 步（4 格，每格 2 步），累计耗时到达第 4 格时触发超时失败。

| 路径 | 行为序列 | 耗时 |
|---|---|---|
| 真结局 | `read_board` → `examine_stairs` → `descend` → `measure_rope`（success）→ `call_stationmaster` | 5 |
| 保底（survive） | `examine_stairs` → `descend` → `cut_rope` | 3 |
| 超时失败 | 在 `SC_platform` 与 `SC_archive` 间反复 `to_archive` / `back`（不触碰任何带出口的行为），累计耗时 8 步，到达第 4 格，`EV_tick_last_train` 触发 | 8 |
| 答错失败 | `examine_stairs` → `descend` → `call_child` | 3 |
| 中段分歧 | 在 `SC_archive` 选 `burn_ledger`：触发 `EV_smoke` → `EV_bell` 级联并出现叠加段落 `OV_archive__smoke`；选 `shrine_ledger` / `keep_ledger` 则不会 | 1 |

说明：真结局路径中 `read_board`（`KN_ledger_names`）与 `measure_rope`（`KN_well_rope`）使 `CN_well_name` 可推出，因为 `CN_station_debt` 只需 `KN_ledger_names` 或 `KN_missing_count` 之一。

## 4. 关键知识

| 知识 | 用途 |
|---|---|
| `KN_ledger_names` | `CN_station_debt` 的支撑之一；`AC_archive__look_portrait` 的负极性条件；多个文本变体 |
| `KN_missing_count` | `CN_station_debt` 的另一支撑 |
| `KN_well_rope` | `CN_well_name` 的支撑；`SC_well` 首访变体的条件 |

## 5. 知识的两条独立途径

两条途径的来源行为互不相同，且所在场景不同，因此满足 `indep`。

| 知识 | 途径 A | 途径 B |
|---|---|---|
| `KN_ledger_names` | `AC_platform__read_board`（`SC_platform`） | `AC_archive__read_ledger`（`SC_archive`，检定） |
| `KN_missing_count` | `AC_platform__count_shoes`（`SC_platform`，检定） | `AC_whisper__listen`（`SC_whisper`，打断场景） |
| `KN_well_rope` | `AC_archive__find_receipt`（`SC_archive`） | `AC_well__measure_rope`（`SC_well`，检定） |
