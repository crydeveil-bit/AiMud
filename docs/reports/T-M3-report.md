# T-M3 报告：模拟玩家与模拟指标

- 负责：L2（Opus）。编码：三个 Sonnet 子代理，分别负责 A 策略与 `simulate`、B `sim_metrics`、C 一键检查。
- 日期：2026-12-12。
- 依据：C0 v1.0-rc3 第 11.3、13.2、13.5、17.4 节（第 13.5 节按 58ee76f、第 13.2 节 info_drought 按 f13bcf6 修订后实现，见第 7、8 节）；任务书 `docs/tasks/phase0/T-M3-simulation.md`。

## 1. 交付

| 文件 | 内容 |
|---|---|
| `src/aimud/sim/__init__.py` | 惰性导出 |
| `src/aimud/sim/policies.py` | `derive_seed`；`SimStatic`（CP 集合、行为查表、静态场景图、反向 BFS 距离）；`RandomPolicy`、`GreedyExplorerPolicy`、`InformedPolicy`（继承贪心型，只重写 `pick_candidate`）、`SpeedrunnerPolicy` |
| `src/aimud/sim/runner.py` | `simulate`，签名按 C0 第 11.3 节 |
| `src/aimud/sim/metrics.py` | `sim_metrics` 与各口径的纯函数（`p90_nearest_rank`、`longest_false_run`、`edit_distance`、`route_sequence`、`mean_pairwise_edit_distance`、`true_end_rate`） |
| `src/aimud/sim/__main__.py` | `python -m aimud.sim check <scenario> [--scale] [--metrics] [--runs N] [--json]` |
| `tests/sim/` | `test_policies.py`、`test_simulate.py`、`test_hub.py`、`test_metrics.py`、`test_check_cli.py`、`sim_helpers.py`，共 72 个用例（含 58ee76f 修订后新增的 7 个、f13bcf6 修订后新增的 9 个） |

**贪心与知情共用 seek。** `seek`、`due` 和探索步骤 2–4 都只在 `GreedyExplorerPolicy` 里实现一次。`InformedPolicy` 只重写候选选择这一处：先调 `plugin.informed_choice`，返回 None 时用 `rng.choice(cands)`。因此两者"何时作答"在结构上必然相同。

**一键检查** 依次执行：`load_and_validate`；通过后四种策略各跑 N 局，顺序为 random、greedy、informed、speedrunner；再算 `sim_metrics`；最后合并成一份 `Report`。
- 统计值的顺序：校验器统计、6 个模拟指标、附加的 `sim.<policy>.true_rate` / `mean_turns`。
- 耗时只在文本模式最后一行打印，不进 `Report`，所以 `--json` 两次输出逐字节相同。
- 有 error 时退出码为 1。

## 2. 验收

| # | 项 | 结果 |
|---|---|---|
| 1 | 策略逐条测试 | 通过，见 `test_policies.py`，各用例在下文列出 |
| 2 | 枢纽对照实验 | 通过。200 局：贪心型真结局率 0.335，知情型 1.0，`knowledge_gap ≈ 0.665`；两者第 1 回合都没有作答 |
| 3 | 指标口径的手算用例 | 通过，见 `test_metrics.py`，18 个用例 |
| 4 | 确定性 | 通过，见 `test_simulate.py` |
| 5 | F1 一键检查 | 通过，见第 3 节 |
| 6 | pytest / ruff / mypy | 全部通过 |

**第 1 条的用例：**
- seek 三分支：`test_seek_answers_in_place`；`test_seek_navigates_along_shortest_path`（同一用例的第二个断言覆盖"无路可走时回落到探索"）；`test_seek_shortest_path_tie_uses_scene_declaration_order`（菱形图）。
- due 与 consume_flag：`test_due_conditions_and_consume_flag`、`test_consumed_cp_not_answered_again`。
- 探索步骤：`test_explore_prefers_new_knowledge_untried_then_menu_order`、`test_explore_step3_untried_in_menu_order_and_step4_random`、`test_explore_never_picks_choice_candidates`。
- 知情型：`test_informed_picks_correct_when_derivable`、`test_informed_equals_greedy_when_not_derivable`、`test_informed_equals_greedy_outside_choice_points`。
- 速通型：`test_speedrunner_picks_min_time_plus_dist`、`test_speedrunner_tie_takes_declaration_order`、`test_speedrunner_falls_back_to_dist_safe_then_first`。

**第 2 条的剧本。** 枢纽剧本 `sim_helpers.hub_dict()` 由 F1 派生：把终局抉择点的三个候选搬到起始场景，改名为 `AC_platform__call_*`。它通过 `validate`，测试使用真实的 Analysis。

**第 4 条的用例：**
- `test_same_seed_is_byte_identical`：四种策略，同一种子两次 `simulate`，`RunRecord` 序列化后逐字节相同。
- `test_changing_n_does_not_change_earlier_runs`：跑 5 局与跑 10 局时，前 5 局相同。
- `test_policy_streams_are_independent`：不同策略的随机流互不影响。
- `test_different_seed_changes_random_stream`：换种子后随机流改变。

**第 6 条的命令输出：**
```
uv run pytest tests/sim -q            → 72 passed in 35.41s（f13bcf6 修订后）
uv run ruff check src/aimud/sim tests/sim        → All checks passed!
uv run ruff format --check src/aimud/sim tests/sim → 11 files already formatted
uv run mypy src/aimud/sim             → Success: no issues found in 5 source files（strict）
```

## 3. 第一轮（C0 修订前）F1 全部指标（`fixtures/micro/` 的 scale 与 metrics，500 局 × 4 策略）

`uv run python -m aimud.sim check fixtures/micro/scenario.json --scale fixtures/micro/scale.json --metrics fixtures/micro/metrics.json` → 退出码 0。F1 的 `metrics.json` 阈值为空，只计算值。

| 指标 | 值 | 指标 | 值 |
|---|---|---|---|
| state_count | 41158 | option_density | 4.5 |
| meaningful_ratio | 0.571 | info_drought_p90 | 2 |
| display_ratio | 0.045 | knowledge_gap | **0** |
| clock_pressure | 0.375 | informed_true_rate | **0** |
| luck_dependency | 0 | ending_diversity | 4 |
| cost_dilemmas | 2 | route_diversity | 0 |
| safe_min_turns | 3 | timeout_silent_turns | 0 |

各策略的真结局率与平均回合数：

| 策略 | 真结局率 | 平均回合数 |
|---|---|---|
| random | 0.038 | 7.54 |
| greedy | 0 | 8 |
| informed | 0 | 8 |
| speedrunner | 1 | 3 |

**耗时（500 局）：** random 0.24 s，greedy 0.32 s，informed 0.20 s，speedrunner 0.08 s，模拟合计约 0.85 s；validate 5.6 s。

**F1 上 knowledge_gap 与 informed_true_rate 为 0 的原因：时钟太紧，不是实现错误。** L2 逐步追踪过 greedy 与 informed 的局，每一步都符合 C0 第 13.5 节：
- 回合 1：读告示板，此时已能推出 `CN_station_debt`。
- 回合 2–3：去档案室，作答中段抉择点。
- 回合 4：探索步骤 2，取授予新知识的行为。
- 回合 5–7：探索步骤 3，按菜单顺序取未试过的行为。第 6 步后 `due(b)` 成立，但通往井的 `descend` 要等 `examine_stairs` 之后才出现在菜单里。
- 回合 8：才进入 `SC_well`，此时 8 步时钟耗尽，触发 `ED_fail_last_train`。

F1 是语义覆盖用的微型夹具，`safe_min_turns = 3`，总共只有 8 步，模拟玩家没有时间感知。不建议为 F1 改策略。

## 4. 第一轮（C0 修订前）《沉钟镇》（`fixtures/handwritten/scenario.json`）全部指标

`uv run python -m aimud.sim check fixtures/handwritten/scenario.json`（SMALL_SCALE / SMALL_METRICS，500 局 × 4）→ **退出码 1，2 个 hard error**。

| 指标 | 值 | 阈值 | 结论 |
|---|---|---|---|
| state_count | 728,004（transition 2,749,440） | 预算 1,000,000 | — |
| meaningful_ratio | 0.645 | ≥ 0.35 | 达标 |
| display_ratio | 0.046 | ≤ 0.10 | 达标 |
| clock_pressure | 0.542 | 0.40–0.75 | 达标 |
| luck_dependency | 1 | ≤ 3 | 达标 |
| option_density | 7 | 3–7 | 达标（处在上限） |
| **info_drought_p90** | **8** | ≤ 5 | **未达标（hard）** |
| knowledge_gap | 0.412 | ≥ 0.40 | 达标（勉强） |
| **informed_true_rate** | **0.452** | ≥ 0.50 | **未达标（hard）** |
| ending_diversity | 4 | ≥ 3（soft） | 达标 |
| route_diversity | 1.474 | 待定 | — |
| cost_dilemmas | 4 | ≥ 2（soft） | 达标 |
| safe_min_turns | 21 | ≥ 8（soft） | 达标 |
| timeout_silent_turns | 2 | 待定 | — |

各策略的真结局率与平均回合数：

| 策略 | 真结局率 | 平均回合数 |
|---|---|---|
| random | 0.012 | 23.4 |
| greedy | 0.04 | 23.4 |
| informed | 0.452 | 24 |
| speedrunner | 1.0 | 13.6 |

**耗时：** validate 112.5 s；模拟 random 0.46 s、greedy 3.36 s、informed 0.68 s、speedrunner 0.31 s。

**诊断（供 T-F2 调整）。** 时钟为 6 格 × 4 步 = 24 步。
- **informed：**
  - 中段抉择点 `CP_river` 作答 496 次，全部正确。
  - 作答回合集中在第 21–24 回合：第 21 回合 226 次、第 22 回合 198 次、第 23 回合 56 次、第 24 回合 16 次。
  - 终局抉择点 `CP_ledger` 只有 226 局赶在第 24 回合作答，且全部正确。另外 274 局时钟耗尽，结局为 `ED_fail_reconciled`。
- **结论：** 知情型的推理没有出错，问题出在用时。探索阶段（"新知识优先、再按菜单顺序试未试过的行为"）消耗了约 20 个回合，第 20 步 `completed_ticks ≥ 5` 时 `due(b)` 才成立，剩下 4 步不够完成两个抉择点。
- **info_drought_p90 = 8：** greedy 每局最长干旱段的分布为 7：229 局、8：101 局、6：77 局、5：91 局。探索中有大量不产生新知识的回合，主要是移动和重复检定。
- **可能的方向（由 T-F2 / L1 决定）：**
  - 压缩场景之间的往返；
  - 让线索更早凑齐，使 `due(a)` 先于时间条件成立；
  - 减少终局前不授予知识的必经步；
  - 或放宽时钟。
  - `option_density = 7` 已贴着上限，增加选项需谨慎。

## 5. 实现口径（解释性选择，均未改契约）

1. **步数上限。** `simulate` 的签名不含 `ScaleConfig`，所以每局回合上限取 `idx.ticks * idx.steps_per_tick + 1`。V3 保证 `ticks × steps_per_tick ≤ max_total_steps`，因此这个上限不宽于任务书的 `max_total_steps + 1`。超出时抛 `RuntimeError`。
2. **analysis 与 plugin 的注入。** `Policy` Protocol 只有 `name` 和 `choose`。各策略额外实现了 `bind(sc, idx, analysis, plugin)`，由 `simulate` 在开局前用 `getattr` 调用。Protocol 本身没有改动。
3. **只剩候选时的探索。** 探索步骤 4 遇到 `A \ CP` 为空（A 中只剩候选）时，在 A 中 `rng.choice`。C0 未覆盖这种情况。
4. **A 为空。** 非终止状态下 A 为空时抛 `RuntimeError`，属于剧本或实现错误，应由 V4 排除。
5. **`RunRecord.seed`。** 记录的是策略流的种子 `H(sim_seed, name, i, "p")`。
6. **速通型的状态缺失。** 速通型遇到 `analysis.edges` 中没有的状态时抛 `KeyError`。由于 `Analysis` 含全部可达状态，正常情况下不会发生。
7. **指标缺少记录时。** 所需策略的记录缺失或为空时，该指标既不出值也不出问题：`option_density` 与 `knowledge_gap` 需要 greedy 和 informed，`informed_true_rate` 需要 informed，`info_drought_p90` 与 `route_diversity` 需要 greedy，`route_diversity` 还要求至少 2 局。阈值的 min 与 max 都为 None（待定）时只出值。
8. **`route_diversity` 的计算。** 对相同序列去重，再按计数加权求两两均值，结果与朴素两两均值相等（有测试）。

## 6. 契约问题

没有阻塞性问题。
- **（已裁定）** `simulate` 没有 `ScaleConfig` 入参的问题：L1 在 58ee76f 中把步数上限改为剧本总步数 + 1，与本实现一致。
- **（已裁定）** 贪心探索型缺乏时间感知的问题：L1 在 58ee76f 中修订了 `due(b)`，并新增就地停留一步。另外认可第 5 节第 2、3 条（`bind` 注入；只剩候选时在 A 中随机）。
- **（已裁定，f13bcf6）** `info_drought_p90` 把"知识已收齐之后的终局回合"也算作干旱，见第 7.2 节。在《沉钟镇》上仅终局段就有约 9 回合，超过阈值 5。是改剧本还是改口径，需要 L1 / T-F2 决定。
- **（观察）** F1 的 `knowledge_gap` 约为 0：终局抉择点所需的知识要到最后一步才可能取得，两种策略都被迫盲猜。这是 F1 夹具的性质，F1 阈值为空，不影响验收。

## 7. C0 第 13.5 节修订（58ee76f）后的实现与重跑

**实现**（`policies.py`）：
- `due(b)` 改为 `total_steps − s.step ≤ dist_true[logical_key(s)] + steps_per_tick`。状态不在 `dist_true` 中，或没有 Analysis 时，回退到 `completed_ticks ≥ ticks − 1`。Analysis 统一在 `_Base.bind` 保存，贪心、知情、速通共用。
- `seek` 新增"就地停留"一步 `_stay`：人在 `target.scene`、但候选不在 A 中时，在 A \ CP 里不含 `move_to` / `enter_interrupt` 的行为中选取，顺序为 NEW 且未试 → 未试 → 均匀随机；这类行为不存在时交给探索。贪心与知情共用。
- 步数上限已是剧本总步数 + 1，只改了 docstring。

**新增测试**（`test_policies.py`）：
- `test_due_b_uses_dist_true_plus_one_tick`
- `test_due_b_falls_back_when_state_not_in_dist_true_or_no_analysis`
- `test_stay_in_place_priority_tiers`
- `test_stay_excludes_move_and_interrupt_and_returns_none_when_empty`
- `test_informed_shares_stay_in_place_with_greedy`
- `test_retry_failed_check_then_answer`：候选需要 `FL_boat`，`hire_boat` 第一次检定失败，玩家留在原场景重试，没有 `back`，flag 置位后作答。

既有测试无需调整。质量门：63 passed；ruff、format、mypy strict 均通过。

### 7.1 F1（500 局 × 4 策略，退出码 0）

| 指标 | 修订前 | 修订后 |
|---|---|---|
| option_density | 4.5 | 5 |
| info_drought_p90 | 2 | 3 |
| knowledge_gap | 0 | **−0.024** |
| informed_true_rate | 0 | 0.328 |
| ending_diversity | 4 | 4 |
| route_diversity | 0 | 0 |

校验器的指标不变：state_count 41158、meaningful_ratio 0.571、display_ratio 0.045、clock_pressure 0.375、luck_dependency 0、cost_dilemmas 2、safe_min_turns 3、timeout_silent_turns 0。

各策略的真结局率：

| 策略 | 修订前 | 修订后 |
|---|---|---|
| random | 0.038 | 0.038 |
| greedy | 0 | 0.352 |
| informed | 0 | 0.328 |
| speedrunner | 1 | 1 |

**知情型作答回合：** `CP_ledger` 全部在第 3 回合，500 次都正确；`CP_well` 全部在第 8 回合，也就是最后一步，正确 164 次、错误 336 次。

贪心型作答回合相同，`CP_ledger` 正确 151 次，`CP_well` 正确 176 次。

**解读：** `CP_well` 依赖的 `KN_well_rope` 要在 `SC_well` 里取得，而玩家到达井边时已是最后一步。`due(b)` 迫使两种策略在最后一步盲猜（约 1/3），所以 knowledge_gap ≈ 0，−0.024 是抽样噪声。中段抉择点答对与否在 F1 中不影响真结局。F1 是语义覆盖夹具，阈值为空，不建议为它调整策略。

**耗时：** random 0.26 s、greedy 0.35 s、informed 0.24 s、speedrunner 0.09 s；validate 5.8 s。

### 7.2 《沉钟镇》（SMALL，500 局 × 4 策略，退出码 1，1 个 hard error）

| 指标 | 修订前 | 修订后 | 阈值 | 结论 |
|---|---|---|---|---|
| state_count | 728,004 | 728,004 | 预算 1,000,000 | — |
| meaningful_ratio | 0.645 | 0.645 | ≥ 0.35 | 达标 |
| display_ratio | 0.046 | 0.046 | ≤ 0.10 | 达标 |
| clock_pressure | 0.542 | 0.542 | 0.40–0.75 | 达标 |
| luck_dependency | 1 | 1 | ≤ 3 | 达标 |
| option_density | 7 | 7 | 3–7 | 达标（处在上限） |
| **info_drought_p90** | 8 | **14** | ≤ 5 | **未达标（hard）** |
| knowledge_gap | 0.412 | 0.768 | ≥ 0.40 | 达标 |
| informed_true_rate | 0.452 | 0.836 | ≥ 0.50 | 达标 |
| ending_diversity | 4 | 4 | ≥ 3（soft） | 达标 |
| route_diversity | 1.474 | 0.577 | 待定 | — |
| cost_dilemmas | 4 | 4 | ≥ 2（soft） | 达标 |
| safe_min_turns | 21 | 21 | ≥ 8（soft） | 达标 |
| timeout_silent_turns | 2 | 2 | 待定 | — |

各策略的真结局率：

| 策略 | 修订前 | 修订后 | 修订后平均回合数 |
|---|---|---|---|
| random | 0.012 | 0.012 | 23.4 |
| greedy | 0.04 | 0.068 | 23.1 |
| informed | 0.452 | 0.836 | 23.2 |
| speedrunner | 1 | 1 | 13.6 |

**知情型结局：** `ED_true_settled` 418、`ED_fail_reconciled` 52、`ED_survive_boat` 25、`ED_fail_taken` 5。

| 抉择点 | 作答回合分布 | 正确 / 错误 |
|---|---|---|
| `CP_river`（mid） | 第 20 回合 307、第 21 回合 154、第 22 回合 14 | 440 / 35 |
| `CP_ledger`（final） | 第 23 回合 276、第 24 回合 150 | 418 / 8 |

贪心型的 `CP_river` 作答回合几乎相同（第 20 回合 318、第 21 回合 158、第 22 回合 15），正确 148 / 错误 343。`CP_ledger` 作答 140 次（第 23 回合 90、第 24 回合 50），正确 34。

知情型那 35 + 8 次错答，发生在 `due(b)` 触发时结论尚不可推出、只能盲猜的局。

**耗时：** validate 115.3 s；模拟 random 0.46 s、greedy 3.50 s、informed 0.69 s、speedrunner 0.36 s。

**info_drought_p90 = 14 的诊断**（greedy 500 局）：
- 最后一次获得新知识的回合：第 15 回合 397 局、第 16 回合 14 局、第 9 回合 79 局、第 20 回合 7 局。
- 每局最长干旱段：8 回合 357 局、9 回合 48 局、14 回合 71 局，其余零散。14 回合及以上约占 15%，超过 10%，所以 p90 落在 14。
- 干旱段中出现最多的场景是 `SC_dock`，2245 回合。行为主要是 `AC_dock__hire`、`AC_dock__waterline`、`AC_dock__agen_vanished`，即就地停留时重试雇船与等待，然后是去钟坑的移动和终局行为。
- **结论：** 绝大多数局在第 15 回合左右拿完全部知识，之后约 9 回合的终局（等船、作答、赶往钟坑）都不产生新知识。只看这一段就已超过阈值 5。另有约 15% 的局在第 9 回合后就再无新知识。修订后的就地停留让终局更集中在码头等待，干旱段比修订前更长。
- **可能的方向（由 T-F2 / L1 决定）：**
  - 剧本侧：在码头等待与终局路途上安排授予知识的行为或事件，例如等船时的目击、钟坑前的线索；或缩短"拿完知识 → 终局"的必经步数。
  - 口径侧：是否把"已能推出全部 infer_from 之后的终局回合"排除在干旱统计之外。这属于 C0 第 13.2 节，由 L1 裁定。

## 8. info_drought 口径修订（f13bcf6）后的实现与重跑

**实现**（`metrics.py`）：
- 新增 `event_kind_map(sc)`。事件只声明在 `sc.events`，所以这张表已覆盖全部事件。
- 新增 `new_info_flags(sc, record)`。一个回合算作有新信息，满足以下任一即可：
  - `new_knowledge` 为 True；
  - `entered_new_scene` 为真，且 `scene_after` 不在本局已到过的场景中。已到过集合初始为 `{start_scene}`，每回合把 `scene_after` 加入。打断场景同样适用；
  - `events_fired` 中含 conditional 或 tier_cross 事件。
- `info_drought_p90` 改为对 `longest_false_run(new_info_flags(...))` 取 p90。`RunRecord` 不变。

**新增测试**（`test_metrics.py`）：
- `test_flags_first_entry_counts`
- `test_flags_revisit_does_not_count`
- `test_flags_tick_event_does_not_count`
- `test_flags_tier_cross_event_counts`
- `test_flags_conditional_event_counts`
- `test_flags_interrupt_scene_first_entry_counts`
- `test_flags_start_scene_previsited`
- `test_flags_new_knowledge_counts`
- `test_drought_end_to_end_mixed`

已有用例的断言没有改动，只扩展了测试辅助函数。质量门：72 passed；ruff、format、mypy strict 均通过。

**F1 重跑：** `info_drought_p90 = 2`（上一轮为 3），其余指标与第 7.1 节相同，退出码 0。

**《沉钟镇》重跑：** SMALL，500 局 × 4 策略，**退出码 0，0 error 0 warning**。
- `info_drought_p90 = 5`，恰好等于阈值 5，达标但没有余量。其余指标与第 7.2 节相同：
  - option_density 7（上限）
  - knowledge_gap 0.768
  - informed_true_rate 0.836
  - ending_diversity 4
  - route_diversity 0.577
- 耗时：validate 112.4 s；模拟 random 0.46 s、greedy 3.48 s、informed 0.67 s、speedrunner 0.34 s。

**greedy 每局最长干旱段的分布：**

| 最长干旱段 | 局数 |
|---|---|
| 4 | 263 |
| 5 | 221 |
| 6 | 8 |
| 7 | 8 |

超过 5 的 16 局（3.2%）中，最长段都落在第 15–21 回合，场景是 `SC_dock`（88 回合）与 `SC_midnight`（16 回合）。行为主要是 `AC_dock__hire`、`AC_dock__waterline`、`AC_dock__agen_vanished`、`AC_dock__agen_flood`，即在码头就地停留、等待或重试雇船。若 T-F2 要留出余量，最有效的是在这段码头等待中加一个条件事件或新信息。
