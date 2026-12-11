# 任务书：T-M1 解释器

- **目标**：实现 C0 第 11 节的全部函数，作为整个项目**唯一**的状态推进语义（CLAUDE.md 原则 7）。
- **范围**：`src/aimud/interpreter/**`、`tests/interpreter/**`。
- **输入 / 输出契约**：C0 第 5–7 节（条件、效果、文本选择）、第 8 节（剧本模型）、第 9 节（状态）、第 10 节（Oracle）、第 11 节（解释器接口与执行顺序）。
- **依赖**：T-C0 已完成（`aimud.contracts`、`fixtures/micro/`）。
- **禁区**：不修改 `aimud.contracts`；不实现任何校验规则（V3 / V4 属于 T-M2）；不依赖 `aimud.oracle`（测试中自写桩 oracle）。

## 1. 交付的函数

`aimud.interpreter` 导出并实现 C0 `interpreter_api.py` 中的全部签名：
`initial_state`、`menu`、`step`、`successors`、`eval_condition`、`select_variant`、`active_overlays`、`render_opening`、`render_turn`、`resolve_text`。

实现要点：
- `step` 严格按 C0 第 11.1 节 8 个步骤与事件队列算法；每一步在代码中用注释标出对应的 C0 小节编号。
- `successors`：内部实现穷举预言机，按深度优先枚举全部答案组合；每个组合独立执行一次 `step`；分支顺序按 C0 第 11 节。不得复制 `step` 的逻辑。
- 故障抛 `ScenarioFault`（附 `trace`），非法选择抛 `IllegalAction`。
- 单步内部可用可变工作副本，返回冻结的 `State`。
- 性能：避免在热路径上做 Pydantic 校验或深拷贝；条件求值可在首次使用时把 AST 编译为闭包并缓存（以 `id(cond)` 为键，缓存挂在 `ScenarioIndex` 之外的模块级弱引用表或一个显式的 `CompiledScenario` 对象里，二选一并在报告中说明）。

## 2. 验收标准

1. **逐条语义测试**：C0 第 6 节每个效果原语与每个故障码各一个测试；第 11.1 节每一步各至少一个测试，包括：
   - 第 4 步 `end_scenario`：`step` 计入 `time_cost`、tags 不处理、格事件不执行、StepLog 仍完整组装；
   - 第 5 步：饱和档位仍询问 oracle；后一个 tag 的 `actor.tiers` 是实时值；oracle 返回越界 → `F_ORACLE_CONTRACT`；
   - 第 6 步：一次跨越多个格；
   - 第 7 步：去重先于深度检查；出队时条件不再成立则跳过且不记 `fired`；on_edge 的 `edge_prev` 更新；级联深度超限 → `F_CASCADE_DEPTH`；跨档事件按产生顺序入队，升档由低到高、降档由高到低；
   - 同一步两次 `enter_interrupt` → `F_NESTED_INTERRUPT`；
   - `move_to` 从打断场景中离开时清空 `return_scene`；`F_ACT_BACKWARD` 按 `cur_act` 判定。
2. **文本**：`select_variant` 的 first-match 与 default；结果文本按效果执行前的状态选变体；事件文本按该事件执行前；`render_opening` 与 `render_turn` 的四种情况（结束、进入新场景首访、重访、留在原场景只追加新命中的叠加段落）。
3. **日志字段**：`action_changed`、`knowledge_before_action`、`knowledge_after_action`、`event_knowledge_before`、`event_knowledge_after`、`tier_crossings`、`ticks_crossed`、`entered_new_scene`、`rendered` 各有断言。
4. **C0 第 9.2 节引理**：在 F1 上，对所有纯展示行为，`logical_key(后继) == logical_key(原状态)`。
5. **一致性性质测试**（hypothesis，F1 上随机游走 ≥ 500 条，每条到终止）：
   - 每一步 `step(s, a, 随机oracle)` 的结果，恰好等于 `successors(s, a)` 中 trace 相同的那个分支的结果；
   - 每条非展示转移 `s′.step > s.step`；
   - `successors` 的分支 trace 两两不同，且按字典序排列；
   - 同一种子重放两次结果逐字节相同（比较 `logical_key_bytes` 与 StepLog 的 JSON）。
6. **菜单**：once 行为用过后不出现；`enabled_when` 不成立时为灰色项；已结束状态返回空列表。
7. **性能基准**（只记录、不设门槛）：在 F1 上测 `successors` 每秒调用次数，写入报告。
8. `uv run pytest tests/interpreter`、`ruff`、`mypy --strict src/aimud/interpreter` 通过。

## 3. 交付物

代码 + 测试 + `docs/reports/T-M1-report.md`（含性能基准数据与第 1 节缓存方式的说明）。
