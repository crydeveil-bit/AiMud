# T-M3 报告：模拟玩家与模拟指标

- 负责：L2（Opus）。编码：三个 Sonnet 子代理，分别负责 A 策略与 `simulate`、B `sim_metrics`、C 一键检查。
- 日期：2026-12-12。
- 依据：C0 v1.0-rc3 第 11.3、13.2、13.5、17.4 节；任务书 `docs/tasks/phase0/T-M3-simulation.md`。

## 1. 交付

| 文件 | 内容 |
|---|---|
| `src/aimud/sim/__init__.py` | 惰性导出 |
| `src/aimud/sim/policies.py` | `derive_seed`；`SimStatic`（CP 集合、行为查表、静态场景图、反向 BFS 距离）；`RandomPolicy`、`GreedyExplorerPolicy`、`InformedPolicy`（继承贪心型，只重写 `pick_candidate`）、`SpeedrunnerPolicy` |
| `src/aimud/sim/runner.py` | `simulate`，签名按 C0 第 11.3 节 |
| `src/aimud/sim/metrics.py` | `sim_metrics` 与各口径的纯函数（`p90_nearest_rank`、`longest_false_run`、`edit_distance`、`route_sequence`、`mean_pairwise_edit_distance`、`true_end_rate`） |
| `src/aimud/sim/__main__.py` | `python -m aimud.sim check <scenario> [--scale] [--metrics] [--runs N] [--json]` |
| `tests/sim/` | `test_policies.py`、`test_simulate.py`、`test_hub.py`、`test_metrics.py`、`test_check_cli.py`、`sim_helpers.py`，共 56 个用例 |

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
uv run pytest tests/sim -q            → 56 passed in 35.50s
uv run ruff check src/aimud/sim tests/sim        → All checks passed!
uv run ruff format --check src/aimud/sim tests/sim → 11 files already formatted
uv run mypy src/aimud/sim             → Success: no issues found in 5 source files（strict）
```

## 3. F1 全部指标（`fixtures/micro/` 的 scale 与 metrics，500 局 × 4 策略）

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

## 4. 《沉钟镇》（`fixtures/handwritten/scenario.json`）全部指标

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

没有阻塞性问题。以下两点建议 L1 知悉：
- **(建议)** C0 第 11.3 节的 `simulate` 没有 `ScaleConfig` 入参，任务书写的"`max_total_steps + 1`"在 M3 内无从读取。现在按第 5 节第 1 条，用剧本自身的总步数代替。若 L1 认为应以规模档为准，需要改签名。
- **(观察)** 贪心探索型没有时间感知，只在 `completed_ticks ≥ ticks − 1` 时被迫去作答。在 F1 这类时钟很紧的剧本上，greedy 与 informed 都会因超时而真结局率为 0，这时 `knowledge_gap` 不再衡量推理能力。《沉钟镇》也部分受此影响（274/500 局超时）。这是 C0 第 13.5 节写死的口径，是否调整由 L1 决定（例如把条件 (b) 提前，或按 `dist_safe` 估计剩余时间）。
