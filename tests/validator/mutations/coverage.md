# 变异测试覆盖表

由 `test_mutations.py` 自动生成（`UPDATE_COVERAGE=1` 重写），不要手改。

算子 71 个；目标码 49 个（V3 26、V4 16、M2 指标 7）。

| 错误码 | 层 | 杀死它的算子 |
|---|---|---|
| `E_CLOCK_END_UNBOUND` | V3 | `clock_end_unbound` |
| `E_CLOCK_KEYS` | V3 | `clock_keys_event_twice` |
| `E_CONCLUSION_CYCLE` | V3 | `conclusion_cycle` |
| `E_CP_CANDIDATES` | V3 | `cp_candidates_too_few`, `cp_candidates_two_correct` |
| `E_CP_CONSUME` | V3 | `cp_consume_flag_shared`, `cp_consume_missing_set_flag`, `cp_consume_reversible_flag`, `cp_shared_candidate` |
| `E_CP_COUNT` | V3 | `cp_count_removed_mid` |
| `E_CP_GATED` | V3 | `cp_gated_by_flag_written_with_knowledge`, `cp_gated_by_inferred_knowledge` |
| `E_CP_SHARED` | V3 | `cp_shared_candidate` |
| `E_CP_UNIFORM` | V3 | `cp_consume_flag_shared`, `cp_shared_candidate`, `cp_uniform_time_cost`, `cp_uniform_visible_without_flag` |
| `E_DIM_LIMIT` | V3 | `dim_actions_too_many`, `dim_effectful_once`, `dim_irreversible_flags`, `dim_knowledge`, `dim_reversible_flags`, `dim_scenes_too_few`, `dim_ticks_out_of_range`, `dim_tiered_vars`, `dim_total_steps` |
| `E_EVENT_AT_INIT` | V3 | `event_at_init` |
| `E_FACT_CONFLICT` | V3 | `fact_conflict` |
| `E_ID_DUP` | V3 | `id_dup_action_across_scenes`, `id_dup_flag` |
| `E_INTERRUPT_EXIT` | V3 | `interrupt_exit_missing` |
| `E_INTERRUPT_NO_EXIT` | V3 | `interrupt_no_exit` |
| `E_LOCAL_EVENT_SCOPE` | V3 | `local_event_scope` |
| `E_LOCAL_SCOPE` | V3 | `id_dup_action_across_scenes`, `local_scope_global_event_condition`, `local_scope_knowledge` |
| `E_NESTED_INTERRUPT` | V3 | `nested_interrupt` |
| `E_NO_ALWAYS_ACTION` | V3 | `no_always_action` |
| `E_POLARITY` | V3 | `polarity_negative_in_enabled`, `polarity_negative_in_visible` |
| `E_REF_MISSING` | V3 | `ref_missing_candidate_action`, `ref_missing_effect_flag`, `ref_missing_fact_ref`, `ref_missing_move_scene` |
| `E_STRUCTURE` | V3 | `structure_no_survive`, `structure_start_in_second_act`, `structure_start_is_interrupt` |
| `E_TIER_EVENT_REF` | V3 | `tier_event_unreferenced` |
| `E_TIMELINE_CYCLE` | V3 | `timeline_cycle` |
| `E_TIMEOUT_OMEN_MISSING` | V3 | `timeout_omen_missing_last`, `timeout_omen_missing_penultimate` |
| `E_TIME_COST` | V3 | `time_cost_over_capacity` |
| `E_CP_MID_NO_EFFECT` | V4 | `cp_mid_no_effect` |
| `E_CP_UNINFERABLE` | V4 | `cp_uninferable` |
| `E_DEAD_ACTION` | V4 | `dead_action`, `dead_scene` |
| `E_DEAD_ENDING` | V4 | `dead_ending`, `true_end_unreachable` |
| `E_DEAD_EVENT` | V4 | `cp_mid_no_effect`, `dead_event` |
| `E_DEAD_SCENE` | V4 | `dead_scene` |
| `E_DOOM_UNCONTROLLED` | V4 | `doom_uncontrolled`, `metric_timeout_silent_turns`, `no_safe_ending` |
| `E_FAULT_REACHABLE` | V4 | `fault_progress_overflow` |
| `E_GREY_FOREVER` | V4 | `grey_forever` |
| `E_METRIC_MISSING` | V4 | `metric_missing` |
| `E_NO_SAFE_ENDING` | V4 | `doom_uncontrolled`, `no_safe_ending` |
| `E_REDUNDANCY` | V4 | `redundancy_key` |
| `E_REDUNDANCY_FINAL` | V4 | `cp_uninferable`, `redundancy_final` |
| `E_STATE_BUDGET` | V4 | `state_budget_exceeded` |
| `E_TRUE_END_UNREACHABLE` | V4 | `true_end_unreachable` |
| `W_DEAD_DISPLAY` | V4 | `dead_display` |
| `E_METRIC_CLOCK_PRESSURE` | 指标 | `metric_clock_pressure`, `metric_cost_dilemmas`, `metric_display_ratio`, `metric_luck_dependency`, `metric_meaningful_ratio`, `metric_safe_min_turns` |
| `E_METRIC_DISPLAY_RATIO` | 指标 | `metric_clock_pressure`, `metric_cost_dilemmas`, `metric_display_ratio`, `metric_luck_dependency`, `metric_meaningful_ratio`, `metric_safe_min_turns` |
| `E_METRIC_LUCK_DEPENDENCY` | 指标 | `metric_clock_pressure`, `metric_cost_dilemmas`, `metric_display_ratio`, `metric_luck_dependency`, `metric_meaningful_ratio`, `metric_safe_min_turns` |
| `E_METRIC_MEANINGFUL_RATIO` | 指标 | `metric_clock_pressure`, `metric_cost_dilemmas`, `metric_display_ratio`, `metric_luck_dependency`, `metric_meaningful_ratio`, `metric_safe_min_turns` |
| `W_METRIC_COST_DILEMMAS` | 指标 | `metric_clock_pressure`, `metric_cost_dilemmas`, `metric_display_ratio`, `metric_luck_dependency`, `metric_meaningful_ratio`, `metric_safe_min_turns` |
| `W_METRIC_SAFE_MIN_TURNS` | 指标 | `metric_clock_pressure`, `metric_cost_dilemmas`, `metric_display_ratio`, `metric_luck_dependency`, `metric_meaningful_ratio`, `metric_safe_min_turns` |
| `W_METRIC_TIMEOUT_SILENT_TURNS` | 指标 | `metric_timeout_silent_turns` |
